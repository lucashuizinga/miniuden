"""Fetch the source data for the configured RD window."""
import argparse
import gzip
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from pyproj import Transformer

from config import BOUNDS, CHUNK, CRS, RAW, XMIN, YMIN, XMAX, YMAX

RD = "http://www.opengis.net/def/crs/EPSG/0/28992"
BGT = "https://api.pdok.nl/kadaster/bgt/ogc/v1/collections"
BGT_LAYERS = (
    "begroeidterreindeel", "onbegroeidterreindeel", "wegdeel",
    "ondersteunendwegdeel", "waterdeel", "ondersteunendwaterdeel",
    "overbruggingsdeel", "vegetatieobject_punt",
)
BAG_RELEASE = "https://data.3dbag.nl/v20250903"


def get(url, preserve_encoding=False):
    for attempt in range(3):
        try:
            request = Request(url, headers={
                "User-Agent": "MiniUden/1.0 (public open-data map)",
                "Accept-Encoding": "identity" if preserve_encoding else "gzip",
            })
            with urlopen(request, timeout=100) as response:
                data = response.read()
                if not preserve_encoding and response.headers.get("Content-Encoding") == "gzip":
                    return gzip.decompress(data)
                return data
        except (OSError, EOFError):
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".part")
    temporary.write_bytes(data)
    temporary.replace(path)


def cached(path, url):
    if not path.exists():
        save(path, get(url))


def raster_windows():
    for x in range(XMIN, XMAX, CHUNK):
        for y in range(YMIN, YMAX, CHUNK):
            yield x, y, min(x + CHUNK, XMAX), min(y + CHUNK, YMAX)


def raster(layer, window):
    x, y, right, top = window
    if layer == "aerial":
        params = dict(SERVICE="WMS", VERSION="1.3.0", REQUEST="GetMap",
                      LAYERS="Actueel_ortho25", STYLES="", CRS=CRS,
                      BBOX=",".join(map(str, window)), WIDTH=(right-x)*2,
                      HEIGHT=(top-y)*2, FORMAT="image/jpeg")
        base = "https://service.pdok.nl/hwh/luchtfotorgb/wms/v1_0"
        path = RAW / f"aerial/{x}_{y}.jpg"
    else:
        params = dict(SERVICE="WCS", VERSION="2.0.1", REQUEST="GetCoverage",
                      COVERAGEID=f"{layer}_05m", SUBSET=[f"x({x},{right})", f"y({y},{top})"],
                      FORMAT="image/tiff")
        base = "https://service.pdok.nl/rws/ahn/wcs/v1_0"
        path = RAW / f"{layer}/{x}_{y}.tif"
    if path.exists():
        return
    data = get(base + "?" + urlencode(params, doseq=True))
    signatures = (b"\xff\xd8",) if layer == "aerial" else (b"II*\x00", b"MM\x00*")
    if not data.startswith(signatures):
        raise ValueError(f"{layer} at {window} did not return an image")
    save(path, data)


def bgt(layer):
    path = RAW / "bgt" / (layer + ".json")
    if path.exists():
        return
    query = urlencode({
        "bbox": ",".join(map(str, BOUNDS)), "bbox-crs": RD, "crs": RD,
        "filter": "eind_registratie IS NULL", "limit": 1000, "f": "json",
    })
    url = f"{BGT}/{layer}/items?{query}"
    features = []
    while url:
        page = json.loads(get(url))
        features.extend(f for f in page["features"]
                        if not f["properties"].get("eind_registratie"))
        url = next((link["href"] for link in page["links"] if link["rel"] == "next"), None)
    clean = [{"geometry": f["geometry"], "properties": {
        key: f["properties"].get(key) for key in
        ("functie", "plus_functie", "fysiek_voorkomen", "plus_fysiek_voorkomen", "type", "relatieve_hoogteligging")
    }} for f in features]
    save(path, json.dumps(clean, separators=(",", ":")).encode())
    print(f"BGT {layer} · {len(clean):,}", flush=True)


def osm_windows():
    tx = Transformer.from_crs(CRS, "EPSG:4326", always_xy=True)
    west, south, east, north = tx.transform_bounds(*BOUNDS, densify_pts=9)
    columns = math.ceil((east-west) / .008)
    rows = math.ceil((north-south) / .006)
    for col in range(columns):
        for row in range(rows):
            yield col, row, (
                west+(east-west)*col/columns, south+(north-south)*row/rows,
                west+(east-west)*(col+1)/columns, south+(north-south)*(row+1)/rows,
            )


OSM_TAGS = {"highway", "waterway", "natural", "water", "oneway", "access", "name",
            "leisure", "landuse", "amenity", "tourism", "historic", "sport", "bridge", "tunnel"}


def osm(col, row, bounds):
    path = RAW / f"osm/{col}_{row}.json"
    if path.exists():
        return
    url = "https://api.openstreetmap.org/api/0.6/map.json?" + urlencode({
        "bbox": ",".join(f"{n:.8f}" for n in bounds)
    })
    elements = json.loads(get(url))["elements"]
    nodes = {e["id"]: [e["lon"], e["lat"]] for e in elements if e["type"] == "node"}
    ways = []
    for element in elements:
        tags = element.get("tags", {})
        if element["type"] != "way" or not (
            "highway" in tags or "waterway" in tags or tags.get("natural") == "water"
            or tags.get("leisure") in ("pitch", "park") or tags.get("landuse") == "cemetery"
        ):
            continue
        coords = [nodes.get(i) for i in element["nodes"]]
        if len(coords) > 1 and all(p is not None for p in coords):
            ways.append({"id": element["id"], "nodes": element["nodes"], "coords": coords,
                         "tags": {k: v for k, v in tags.items() if k in OSM_TAGS}})
    save(path, json.dumps(ways, separators=(",", ":")).encode())
    print(f"OSM {col}/{row} · {len(ways):,}", flush=True)


def bags():
    import hashlib
    from pyogrio.raw import read

    index = RAW / "3dbag-index.fgb"
    cached(index, BAG_RELEASE + "/tile_index.fgb")
    _, _, _, (identifiers, hashes, urls) = read(index, bbox=BOUNDS)

    def tile(entry):
        tile_id, checksum, url = entry
        path = RAW / "3dbag" / f"{tile_id.replace('/', '-')}.city.json.gz"
        if not path.exists():
            data = get(url, preserve_encoding=True)
            if hashlib.sha256(data).hexdigest() != checksum:
                raise ValueError(f"3DBAG checksum mismatch for {tile_id}")
            save(path, data)
        print(f"3DBAG · {tile_id}", flush=True)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(tile, zip(identifiers, hashes, urls)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", choices=("raster", "bgt", "osm", "bag"), nargs="+")
    groups = parser.parse_args().only or ("raster", "bgt", "osm", "bag")
    jobs = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        if "raster" in groups:
            jobs.extend(pool.submit(raster, layer, window)
                        for window in raster_windows() for layer in ("aerial", "dsm", "dtm"))
        if "bgt" in groups:
            jobs.extend(pool.submit(bgt, layer) for layer in BGT_LAYERS)
        if "osm" in groups:
            jobs.extend(pool.submit(osm, *window) for window in osm_windows())
        if "bag" in groups:
            jobs.append(pool.submit(bags))
        for job in jobs:
            job.result()


if __name__ == "__main__":
    main()
