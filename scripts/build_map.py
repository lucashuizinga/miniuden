"""Compose the rendered map, story stops and web tiles."""
import argparse
import gzip
import json
import math
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import numpy as np
from PIL import Image
from pyproj import Transformer
from shapely.geometry import LineString, Point, Polygon, box

from config import (BOUNDS, BUILD, CRS, HEIGHT, HOME, PIXELS_PER_METRE,
                    RAW, ROOT, SITE, VIEWS, WIDTH, XMIN, YMIN)
from fetch import raster_windows
from landmarks import PLACES, TOUR
from objects import footprints_and_buildings, trees
from terrain import load, surface_map, write_ground

TILE = 512
AREA = box(*BOUNDS)


def json_out(path, content):
    path.write_text(json.dumps(content, ensure_ascii=False, separators=(",", ":")))


def osm_ways(destination):
    source = {}
    for path in sorted((RAW / "osm").glob("*.json")):
        for way in json.loads(path.read_bytes()):
            source[way["id"]] = way
    collection = {
        "type": "FeatureCollection",
        "attribution": "© OpenStreetMap contributors",
        "license": "https://opendatacommons.org/licenses/odbl/1-0/",
        "features": [
            {"type": "Feature", "id": way["id"], "properties": way["tags"],
             "geometry": {"type": "LineString", "coordinates": way["coords"]}}
            for way in source.values()
        ],
    }
    data = json.dumps(collection, separators=(",", ":"), ensure_ascii=False).encode()
    (destination / "openstreetmap-uden.geojson.gz").write_bytes(gzip.compress(data, mtime=0))
    forward = Transformer.from_crs("EPSG:4326", CRS, always_xy=True)
    ways = []
    for way in source.values():
        x, y = forward.transform(*zip(*way["coords"]))
        ways.append((way["tags"], np.column_stack((x, y))))
    print(f"{len(ways):,} OpenStreetMap ways", flush=True)
    return ways


def local_height(dtm, x, y):
    return float(dtm[np.clip(HEIGHT-1-int(y-YMIN), 0, HEIGHT-1),
                     np.clip(int(x-XMIN), 0, WIDTH-1)])


def places_for_map(ways, buildings, dtm):
    locations = []
    for place in PLACES:
        place = place.copy()
        if "osm_name" in place:
            matching = [line for tags, line in ways if tags.get("name") == place["osm_name"]
                        and len(line) > 3 and np.allclose(line[0], line[-1])]
            shape = max((Polygon(line) for line in matching), key=lambda p: p.area)
            place["xy"] = tuple(shape.representative_point().coords[0])
            place["ground"] = True
        x, y = place.pop("xy")
        point = Point(x,y)
        top = local_height(dtm, x, y)
        if not place.pop("ground", False):
            candidates = []
            for bag, polygons, z in buildings:
                if ("bag" in place and bag != place["bag"]) or z < top+1:
                    continue
                for outer, *holes in polygons:
                    xs, ys = zip(*outer)
                    if not (min(xs)-4 <= x <= max(xs)+4 and min(ys)-4 <= y <= max(ys)+4):
                        continue
                    poly = Polygon(outer, holes)
                    if not poly.is_valid:
                        continue
                    distance = poly.distance(point)
                    candidates.append((distance, -poly.area, poly, z))
            if candidates:
                _, _, polygon, top = min(candidates, key=lambda a: a[:2])
                centre = polygon.representative_point()
                x, y = centre.x, centre.y
                place["outline"] = list(polygon.simplify(.35).exterior.coords)
        place["xyz"] = [round(x,2), round(y,2), round(top,2)]
        locations.append(place)
    return locations


def projected(x, y, z, azimuth, size, scale):
    east, north = math.sin(math.radians(azimuth)), math.cos(math.radians(azimuth))
    x = x - XMIN - WIDTH/2
    y = y - YMIN - HEIGHT/2
    return (size[0]/2 + scale*(north*x-east*y),
            size[1]/2 + scale*(.5*(east*x+north*y)-.8660254*(z-18)))


def road_tracks(ways):
    roads, paths = [], []
    for tags, xy in ways:
        highway = tags.get("highway")
        if tags.get("tunnel") in ("yes", "building_passage"):
            continue
        category = {
            "motorway": 0, "trunk": 0, "primary": 0, "secondary": 0,
            "tertiary": 0, "residential": 1, "unclassified": 1, "living_street": 1,
            "cycleway": 2, "path": 2, "footway": 3, "pedestrian": 3,
        }.get(highway)
        if category is None:
            continue
        if tags.get("access") in ("private", "no"):
            continue
        line = LineString(xy).intersection(AREA)
        lines = [line] if line.geom_type == "LineString" else [
            g for g in getattr(line, "geoms", ()) if g.geom_type == "LineString"]
        for segment in lines:
            if segment.length > 10:
                paths.append([tags.get("name"), category, list(segment.simplify(.85).coords)])
            if segment.length > 35 and category < 3:
                roads.append((segment, category, tags.get("oneway", "no")))
    return roads, paths


def traffic(roads, dtm, azimuth, image, mask, scale):
    mask = np.asarray(mask)
    output = []
    for line, kind, one_way in roads:
        steps = max(2, int(line.length/4))
        coordinates = np.array([line.interpolate(i/steps, normalized=True).coords[0]
                                for i in range(steps+1)])
        track = []
        for i, (x, y) in enumerate(coordinates):
            a = coordinates[max(0,i-1)]
            b = coordinates[min(steps,i+1)]
            tangent = b-a
            tangent /= max(.001, np.linalg.norm(tangent))
            offset = 1.65 if kind < 2 else .48
            lane = []
            for direction in (1, -1):
                u, v = np.array([x,y]) + direction*offset*np.array([tangent[1],-tangent[0]])
                z = local_height(dtm, u, v) + .55
                px, py = projected(u, v, z, azimuth, image.size, scale)
                occluded = mask[int(py), int(px)] > 1
                lane.extend([round(px,1), round(py,1), int(occluded)])
            track.append(lane)
        output.append([kind, 1 if one_way == "yes" else -1 if one_way == "-1" else 0,
                       round(line.length), track])
    return output


def web_tiles(image, mask, directory):
    directory.mkdir(parents=True, exist_ok=True)
    # Position is unchanged. The mask supplies the alpha channel at the RD boundary.
    alpha = mask.point([0]+[255]*255)
    image.putalpha(alpha)
    sizes = [image.size]
    while max(sizes[-1]) > TILE:
        w, h = sizes[-1]
        sizes.append(((w+1)//2, (h+1)//2))
    for level, size in enumerate(sizes):
        overview = image if level == 0 else image.resize(size, Image.Resampling.BOX)
        folder = directory / str(level)
        folder.mkdir(exist_ok=True)
        for y in range(0, size[1], TILE):
            for x in range(0, size[0], TILE):
                tile = overview.crop((x,y,min(x+TILE,size[0]),min(y+TILE,size[1])))
                tile.save(folder / f"{x//TILE}_{y//TILE}.webp", quality=89 if level < 2 else 92,
                          method=4)
    return sizes


def compose(scale, views, destination, work):
    destination.mkdir()
    release = uuid4().hex[:12]
    for path in (ROOT / "viewer").iterdir():
        if path.is_file():
            shutil.copyfile(path, destination / path.name)
    page = destination / "index.html"
    html = page.read_text()
    for asset in ("style.css", "map.js", "muzerijk.webp", "icon.svg"):
        html = html.replace(f'\"{asset}\"', f'\"{asset}?v={release}\"')
    page.write_text(html)

    ways = osm_ways(destination)
    aerial, dtm, chm = load()
    types = surface_map(ways)
    write_ground(aerial, dtm, chm, types, work)
    # Keep the solar panels and light wells visible on the demo venue's large roof.
    roof_box = (170800, 409080, 170920, 409190)
    for left, bottom, right, top in raster_windows():
        if left <= roof_box[0] and bottom <= roof_box[1] and right >= roof_box[2] and top >= roof_box[3]:
            with Image.open(RAW / f"aerial/{left}_{bottom}.jpg") as aerial_tile:
                l, b, r, t = roof_box
                crop = aerial_tile.crop(((l-left)*2, (top-t)*2, (r-left)*2, (top-b)*2))
                (work / "venue.rgb").write_bytes(crop.convert("RGB").tobytes())
            break
    with (work / "objects.bin").open("wb") as file:
        buildings, footprint = footprints_and_buildings(file, aerial, dtm, chm)
        tree_count = trees(file, dtm, chm, footprint, types, aerial)
    landmarks = places_for_map(ways, buildings, dtm)
    roads, paths = road_tracks(ways)
    subprocess.run([os.environ.get("CXX", "c++"), "-std=c++17", "-O3",
                    str(ROOT / "render/paint.cpp"), "-o", str(work / "paint")], check=True)

    layers = {}
    Image.MAX_IMAGE_PIXELS = None
    home = next(place for place in landmarks if place["id"] == HOME)
    tile_root = f"maps/{release}"
    map_directory = destination / tile_root
    for look in views:
        prefix = work / f"view-{look}"
        subprocess.run([str(work / "paint"), str(work), str(prefix), str(WIDTH), str(HEIGHT),
                        str(scale), str(look), str(roof_box[0]-XMIN), str(roof_box[1]-YMIN)], check=True)
        image = Image.open(prefix.with_suffix(".ppm"))
        mask = Image.open(prefix.with_suffix(".pgm"))
        directory = map_directory / str(look)
        sizes = web_tiles(image, mask, directory)
        json_out(directory / "traffic.json", traffic(roads, dtm, look, image, mask, scale))
        if look == views[0]:
            px, py = projected(*home["xyz"], look, image.size, scale)
            crop = (round(px-75*scale), round(py-48*scale),
                    round(px+75*scale), round(py+47*scale))
            image.crop(crop).resize((600,380), Image.Resampling.NEAREST).save(
                destination / "muzerijk.webp", quality=93)
            social = image.crop((round(px-245*scale), round(py-123*scale),
                                 round(px+245*scale), round(py+123*scale)))
            social.resize((1200, 604)).convert("RGB").save(destination / "overview.jpg", quality=89)
        layers[look] = {"size": image.size, "levels": sizes}
        image.close()
        mask.close()
        prefix.with_suffix(".ppm").unlink()
        prefix.with_suffix(".pgm").unlink()
        print(f"View {look}° · {len(sizes)} tile levels", flush=True)
    tx = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True)
    for place in landmarks:
        lon, lat = tx.transform(*place["xyz"][:2])
        place["gps"] = [round(lat, 6), round(lon, 6)]
    for place in landmarks:
        if "outline" in place:
            place["footprint"] = [[round(x,2),round(y,2),round(local_height(dtm,x,y),2)]
                                  for x,y in place.pop("outline")]
    street_parts = []
    for name, category, points in paths:
        if name:
            heading = points[len(points)//2]
            street_parts.append([name, *[round(n,2) for n in heading],
                                 round(local_height(dtm,*heading),2), category])
    streets = dict((entry[0], entry[1:]) for entry in street_parts)
    labels = [[name, *values[:3]] for name, values in sorted(streets.items())]
    stats = {"buildings": len(buildings), "trees": tree_count, "osmWays": len(ways)}
    json_out(destination / "map.json", {"bounds": BOUNDS, "scale": scale, "tile": TILE,
                                       "tileRoot": tile_root, "views": views, "layers": layers,
                                       "home": HOME, "places": landmarks, "tour": TOUR,
                                       "streets": labels, "stats": stats})
    json_out(destination / "paths.json", [
        [name, kind, [[round(x,2), round(y,2), round(local_height(dtm,x,y),2)] for x,y in pts]]
        for name,kind,pts in paths if kind >= 2
    ])
    (destination / ".nojekyll").touch()


def build(scale, views):
    BUILD.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="render-", dir=BUILD) as directory:
        work = Path(directory)
        destination = work / "site"
        previous = work / "previous"
        compose(scale, views, destination, work)
        if SITE.exists():
            SITE.rename(previous)
        try:
            destination.rename(SITE)
        except BaseException:
            if previous.exists() and not SITE.exists():
                previous.rename(SITE)
            raise
    print(f"Ready at {SITE}", flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--scale", type=float, default=PIXELS_PER_METRE)
    cli.add_argument("--views", nargs="+", type=int, default=VIEWS, choices=VIEWS)
    args = cli.parse_args()
    build(args.scale, args.views)
