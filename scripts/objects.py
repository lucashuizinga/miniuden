"""Triangulate the 3DBAG faces and model individual measured tree crowns."""
import gzip
import json
import math
import struct

import cv2
import mapbox_earcut
import numpy as np
from rasterio.features import rasterize
from rasterio.transform import from_origin
from scipy import ndimage as ndi

from config import BUILD, HEIGHT, RAW, WIDTH, XMIN, YMIN, YMAX, XMAX
from landmarks import VENUE_BAG

TRIANGLE = struct.Struct("<9f4B")
WALLS = np.array([
    [217, 165, 126], [223, 185, 145], [208, 151, 119], [207, 151, 132],
    [227, 197, 158], [194, 131, 109], [216, 173, 126], [228, 204, 167],
])
SUN = np.array([-.72, -.44, .54])
ROOF_METAL = np.array([154, 168, 174])
ROOF_SLATE = np.array([91, 112, 124])
ROOF_TILE = np.array([177, 105, 78])
ROOF_DARK_TILE = np.array([130, 80, 68])


def rgb(colour):
    return [int(np.clip(value, 0, 255)) for value in colour]


def emit(output, vertices, colour, kind):
    output.write(TRIANGLE.pack(*vertices.ravel(), *rgb(colour), kind))


def roof_colour(ring, aerial, is_flat=False):
    centre = ring.mean(axis=0)
    pts = centre*.72 + ring*.28
    x = np.clip(pts[:, 0].astype(int), 0, WIDTH-1)
    y = np.clip(HEIGHT-1-pts[:, 1].astype(int), 0, HEIGHT-1)
    photo = np.median(aerial[y, x], axis=0)
    luminance = np.dot(photo, [.25, .6, .15])
    redness = photo[0] - photo[1]*.92 - photo[2]*.08
    if redness > 11:
        tint = ROOF_TILE if luminance > 91 or redness > 32 else ROOF_DARK_TILE
        return tint + np.clip((luminance-102)*.22, -10, 10)
    if luminance > 125:
        return ROOF_METAL + np.clip((luminance-140)*.55, -10, 26)
    cool = np.clip((luminance-95)*.50, -19, 13)
    return ROOF_SLATE + cool + (np.array([8, 7, 3]) if is_flat else 0)


def triangulate(verts, rings):
    points = verts[np.concatenate(rings)]
    outer = points[:len(rings[0])]
    # Newell's normal also works when adjacent vertices happen to be collinear.
    normal = np.cross(outer, np.roll(outer, -1, axis=0)).sum(axis=0)
    size = np.linalg.norm(normal)
    if size < 1e-5:
        return None, None, None
    normal /= size
    retain = [axis for axis in range(3) if axis != np.argmax(abs(normal))]
    flat = np.ascontiguousarray(points[:, retain])
    ends = np.cumsum([len(ring) for ring in rings], dtype=np.uint32)
    triangles = mapbox_earcut.triangulate_float64(flat, ends).reshape(-1, 3)
    return points, normal, triangles


def footprints_and_buildings(output, aerial, dtm, chm):
    footprints = []
    hits = []
    seen = set()
    for path in sorted((RAW / "3dbag").glob("*.gz")):
        with gzip.open(path) as file:
            tile = json.load(file)
        transform = tile["transform"]
        verts = (np.array(tile["vertices"], dtype=np.float64) * transform["scale"]
                 + transform["translate"] - [XMIN, YMIN, 0])
        for key, building in tile["CityObjects"].items():
            if building["type"] != "Building" or key in seen:
                continue
            bounds = building["geographicalExtent"]
            if bounds[3] < XMIN or bounds[0] > XMAX or bounds[4] < YMIN or bounds[1] > YMAX:
                continue
            outline = next((g for g in building["geometry"] if g["lod"] == "0"), None)
            if not outline:
                continue
            outlines = [[(verts[r, :2] + [XMIN, YMIN]).tolist() for r in polygon]
                        for polygon in outline["boundaries"]]
            if not outlines:
                continue
            seen.add(key)
            footprints.extend(({"type": "Polygon", "coordinates": polygon}, 1) for polygon in outlines)
            bag = key.rsplit(".", 1)[-1]
            top = bounds[5]
            hits.append((bag, outlines, top))
            base = WALLS[int(bag[-6:]) % len(WALLS)]
            if bag == VENUE_BAG:
                base = np.array([218, 147, 110])
            building_height = bounds[5] - bounds[2]
            floor_area = building["attributes"].get("b3_opp_grond") or 0
            any_faces = False
            for child in building.get("children", []):
                part = tile["CityObjects"][child]
                detail = next((g for g in part["geometry"] if g["lod"] == "2.2"), None)
                if not detail:
                    continue
                semantics = detail.get("semantics")
                if not semantics:
                    continue
                for shell, labels in zip(detail["boundaries"], semantics["values"]):
                    for rings, label in zip(shell, labels):
                        if label is None or not rings or len(rings[0]) < 3:
                            continue
                        category = semantics["surfaces"][label]["type"]
                        if category == "GroundSurface":
                            continue
                        points, normal, triangles = triangulate(verts, rings)
                        if normal is None:
                            continue
                        roof = category == "RoofSurface"
                        flat_roof = normal[2] > .96
                        tone = roof_colour(points[:len(rings[0])], aerial, flat_roof) if roof else base
                        lighting = float(np.dot(normal, SUN))
                        sunlit = max(0, lighting)
                        shade = (1-sunlit) * (.17 if roof else .30)
                        shaded = tone*(1-shade) + np.array([10, 6, -2])*sunlit + np.array([1, 5, 11])*shade
                        if roof:
                            kind = 5 if bag == VENUE_BAG else (2 if flat_roof else 7)
                        elif bag == VENUE_BAG:
                            kind = 6
                        else:
                            kind = 8 if floor_area < 39 or building_height < 3.8 else 3
                        for tri in triangles:
                            emit(output, points[tri], shaded, kind)
                            any_faces = True
            if not any_faces:
                for polygon in outline["boundaries"]:
                    flat = verts[polygon[0], :2]
                    centre = flat.mean(axis=0).astype(int)
                    cx = np.clip(centre[0], 0, WIDTH-1)
                    cy = np.clip(HEIGHT-1-centre[1], 0, HEIGHT-1)
                    ground = dtm[cy, cx]
                    height = np.clip(chm[cy, cx], 2.5, 15)
                    roof = np.column_stack((verts[np.concatenate(polygon), :2],
                                            np.full(sum(map(len, polygon)), ground + height)))
                    ends = np.cumsum([len(ring) for ring in polygon], dtype=np.uint32)
                    tris = mapbox_earcut.triangulate_float64(np.ascontiguousarray(roof[:, :2]), ends)
                    for tri in tris.reshape(-1, 3):
                        emit(output, roof[tri], roof_colour(roof, aerial, True), 2)
                    for a, b in zip(roof[:len(flat)], np.roll(roof[:len(flat)], -1, axis=0)):
                        aa, bb = a.copy(), b.copy()
                        aa[2] = bb[2] = ground
                        emit(output, np.array([aa, bb, b]), base*.87, 8)
                        emit(output, np.array([aa, b, a]), base*.87, 8)
    footprint_mask = rasterize(footprints, out_shape=(HEIGHT, WIDTH),
                               transform=from_origin(XMIN, YMAX, 1, 1), dtype=np.uint8)
    print(f"{len(seen):,} building footprints", flush=True)
    return hits, footprint_mask


TREE_PALETTE = [
    (76, 130, 77), (104, 151, 72), (107, 148, 65), (70, 125, 81),
    (121, 158, 76), (100, 147, 84), (78, 136, 89), (127, 160, 73),
    (67, 117, 83), (89, 144, 99), (111, 151, 82), (119, 149, 67),
]


def tree(output, x, y, z, height, radius, rng):
    n = 8
    phase = rng.uniform(0, 2 * math.pi)
    angles = np.arange(n)*math.tau/n + phase
    dirs = np.column_stack([np.cos(angles), np.sin(angles)])
    palette = np.asarray(TREE_PALETTE[rng.integers(len(TREE_PALETTE))])
    rings = []
    stretch = rng.uniform(.8, 1.19, 2)
    for fraction, spread in ((.32, .35), (.54, .88), (.72, 1.0), (.90, .64)):
        offset = dirs * radius * spread * stretch * rng.uniform(.77, 1.19, size=(n, 1))
        ring_z = z + height*(fraction+rng.uniform(-.075, .075, n))
        rings.append(np.column_stack([offset + [x, y], ring_z]))
    peak = np.array([x+radius*.17, y-radius*.14, z+height])
    root = np.array([x, y, z])
    for i in range(2):
        a = root.copy()
        a[i] -= max(.19, radius*.07)
        b = root.copy()
        b[i] += max(.19, radius*.07)
        c = b + [0, 0, height*.45]
        d = a + [0, 0, height*.45]
        emit(output, np.array([a, b, c]), (99, 82, 56), 4)
        emit(output, np.array([a, c, d]), (114, 98, 68), 4)
    for band, (low, high) in enumerate(zip(rings, rings[1:] + [np.tile(peak, (n, 1))])):
        for i in range(n):
            j = (i+1) % n
            away = float(np.dot((dirs[i]+dirs[j])*.5, SUN[:2]))
            tone = .70 + band*.145 + away*.22
            tint = np.array([12, 9, 1]) if band >= 1 else np.array([-6, -2, 8])
            emit(output, np.array([low[i], low[j], high[j]]), palette*tone+tint, 4)
            if band != 3:
                emit(output, np.array([low[i], high[j], high[i]]), palette*(tone+.027)+tint, 4)


def trees(output, dtm, chm, footprint_mask, types, aerial):
    rng = np.random.default_rng(116)
    excluded = cv2.dilate(footprint_mask, np.ones((3, 3), dtype=np.uint8)).astype(bool)
    green = aerial[:, :, 1].astype(np.int16) - aerial[:, :, 0].astype(np.int16)
    cover = (~excluded) & (types != 9) & (chm > 2.3) & ((green > -4) | np.isin(types, [1, 2, 13]))
    heights = np.where(cover, np.minimum(chm, 27), 0).astype(np.float32)
    smooth = cv2.GaussianBlur(heights, (0, 0), .88)
    peak = (smooth >= ndi.maximum_filter(smooth, size=5)) & (smooth > 2.4) & cover
    radius_map = cv2.distanceTransform(cover.astype(np.uint8), cv2.DIST_L2, 5)
    ypts, xpts = np.nonzero(peak)
    for row, col in zip(ypts, xpts):
        height = float(heights[row, col])
        radius = float(np.clip(min(radius_map[row, col]*.81, height*.38), 1.22, 6.7))
        tree(output, col+.5, HEIGHT-row-.5, float(dtm[row, col]), height, radius, rng)
    print(f"{len(ypts):,} measured tree crowns", flush=True)
    return len(ypts)
