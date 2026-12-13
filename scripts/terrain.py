"""Style BGT surfaces with aerial colour and derive relief and canopy from AHN4."""
import json

import cv2
import numpy as np
import rasterio
from PIL import Image
from rasterio.features import rasterize
from rasterio.transform import from_origin
from scipy import ndimage as ndi

from config import HEIGHT, RAW, WIDTH, XMIN, YMAX
from fetch import BGT_LAYERS, raster_windows

PALETTE = [
    (141, 177, 108),  # ground beyond the BGT surfaces
    (123, 173, 92),   # grass
    (86, 136, 88),    # woodlands
    (194, 160, 103),  # ploughed field
    (211, 186, 143),  # sand / gravel
    (175, 156, 140),  # yard
    (120, 132, 135),  # asphalt
    (194, 181, 159),  # paving
    (187, 111, 92),   # red cycle paths
    (59, 143, 166),   # water
    (97, 156, 104),   # sports grass
    (155, 162, 146),  # transport island
    (171, 130, 113),  # brick pavers
    (111, 158, 101),  # private gardens visible in the aerial
]


def colour(layer, p):
    use = p.get("functie") or ""
    surface = p.get("fysiek_voorkomen") or ""
    material = p.get("plus_fysiek_voorkomen") or ""
    if layer == "waterdeel":
        return 9
    if layer == "ondersteunendwaterdeel":
        return 1
    if layer == "overbruggingsdeel":
        return 7
    if "fietspad" in use:
        return 8
    if "gebakken klinkers" in material:
        return 12
    if any(word in use for word in ("voetpad", "inrit", "parkeren", "woonerf", "voetgangers")):
        return 7
    if "berm" in use or "groen" in surface:
        return 1
    if "verkeerseiland" in use:
        return 11
    if "asfalt" in material or "gesloten verharding" == surface:
        return 6
    if "open verharding" == surface:
        return 7
    if any(word in surface for word in ("bos", "houtwal", "struik")):
        return 2
    if surface == "bouwland":
        return 3
    if "grasland" in surface:
        return 1
    if any(word in material for word in ("zand", "gravel", "grind")):
        return 4
    if layer == "wegdeel":
        return 6
    return 5 if layer == "onbegroeidterreindeel" else 1


def load():
    aerial = np.zeros((HEIGHT, WIDTH, 3), dtype=np.uint8)
    grids = {key: np.zeros((HEIGHT, WIDTH), dtype=np.float32) for key in ("dtm", "dsm")}
    for x, y, right, top in raster_windows():
        dst = np.s_[YMAX-top:YMAX-y, x-XMIN:right-XMIN]
        with Image.open(RAW / f"aerial/{x}_{y}.jpg") as photo:
            aerial[dst] = np.asarray(photo.resize((right-x, top-y), Image.Resampling.BOX))
        for key in grids:
            with rasterio.open(RAW / f"{key}/{x}_{y}.tif") as tile:
                data = tile.read(1, masked=True).filled(np.nan)
                data[(data < -20) | (data > 200)] = np.nan
                values = np.nan_to_num(data, nan=0.0)
                count = cv2.resize(np.isfinite(data).astype(np.float32), (right-x, top-y),
                                   interpolation=cv2.INTER_AREA)
                area = cv2.resize(values, (right-x, top-y), interpolation=cv2.INTER_AREA)
                grids[key][dst] = np.divide(area, count, out=np.full_like(area, np.nan), where=count > 0)

    terrain = grids["dtm"]
    missing = ~np.isfinite(terrain)
    nearest = ndi.distance_transform_edt(missing, return_distances=False, return_indices=True)
    terrain[missing] = terrain[tuple(nearest[:, missing])]
    terrain = cv2.GaussianBlur(terrain, (0, 0), 1.8)
    height = np.maximum(0, np.nan_to_num(grids["dsm"] - terrain, nan=0.0))
    return aerial, terrain, height


def surface_map(osm):
    burn = []
    for layer in BGT_LAYERS:
        if layer == "vegetatieobject_punt":
            continue
        for item in json.loads((RAW / f"bgt/{layer}.json").read_bytes()):
            if item["geometry"] and item["geometry"]["type"] in ("Polygon", "MultiPolygon"):
                burn.append((item["geometry"], colour(layer, item["properties"])))
    for tags, line in osm:
        if len(line) < 4 or not np.allclose(line[0], line[-1]):
            continue
        if tags.get("natural") == "water":
            burn.append(({"type": "Polygon", "coordinates": [line]}, 9))
        if tags.get("leisure") == "pitch" and tags.get("sport") in ("soccer", "football", "hockey"):
            burn.append(({"type": "Polygon", "coordinates": [line]}, 10))
    return rasterize(burn, out_shape=(HEIGHT, WIDTH), transform=from_origin(XMIN, YMAX, 1, 1),
                     fill=0, dtype=np.uint8)


def write_ground(aerial, dtm, chm, types, output):
    yy, xx = np.ogrid[:HEIGHT, :WIDTH]
    photo = cv2.GaussianBlur(aerial, (0, 0), 1.25).astype(np.int16)
    green = photo[:, :, 1] - photo[:, :, 0]
    gardens = ((types == 5) | (types == 4)) & (green > 5) & (photo[:, :, 1]-photo[:, :, 2] > 9)
    types[gardens] = 13
    light = cv2.cvtColor(photo.astype(np.uint8), cv2.COLOR_RGB2GRAY).astype(np.int16)
    tone = np.clip((light-111)//13, -7, 9)
    variation = np.random.default_rng(42).integers(-2, 3, size=types.shape, dtype=np.int16)
    lawn = np.isin(types, [0, 1, 2, 10, 13])
    tone[lawn] += np.clip(green[lawn]//3, -2, 8)
    tone[types == 3] += np.where(((xx + yy//5) % 8)[types == 3] < 2, -11, 3)
    paved = (types == 7) | (types == 12)
    tone[paved] -= np.where(((xx % 5 == 0) | (yy % 5 == 0))[paved], 6, 0)
    asphalt = types == 6
    street_core = cv2.erode(asphalt.astype(np.uint8), np.ones((3, 3), dtype=np.uint8))
    tone[asphalt & (street_core == 0)] += 8
    water = types == 9
    bank_dist = cv2.distanceTransform(water.astype(np.uint8), cv2.DIST_L2, 3)
    tone[water] = np.where(bank_dist[water] < 1.5, -24, 0)
    tone += np.where(water & (yy % 7 == 0) & ((xx + yy*19) % 29 < 8), 20, 0).astype(np.int16)

    # Project the measured surface away from the afternoon sun onto the terrain.
    surface = dtm + np.minimum(chm, 45)
    shadow = np.zeros(types.shape, dtype=bool)
    for distance in range(1, 41):
        sx, sy = distance, round(-distance * .66)
        target = np.s_[:HEIGHT+sy, sx:]
        source = np.s_[-sy:, :WIDTH-sx]
        shadow[target] |= surface[source] > dtm[target] + distance*.70 + 1.2
    rgb = np.asarray(PALETTE, dtype=np.int16)[types]
    rgb += (tone + variation)[:, :, None]
    rgb[shadow] = rgb[shadow] * [.70, .77, .87] + [4, 7, 9]
    np.clip(rgb, 0, 255).astype(np.uint8).tofile(output / "ground.rgb")
    dtm.astype("<f4").tofile(output / "terrain.f32")
