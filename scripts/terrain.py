"""Style BGT surfaces with aerial colour and derive relief and canopy from AHN4."""
import json

import cv2
import numpy as np
import rasterio
from PIL import Image
from rasterio.features import rasterize
from rasterio.transform import from_origin
from scipy import ndimage as ndi

from config import BUILD, HEIGHT, RAW, WIDTH, XMIN, YMAX
from fetch import BGT_LAYERS, raster_windows

PALETTE = [
    (164, 170, 119),  # default grass
    (145, 164, 101),  # grass
    (137, 151, 87),   # woodlands
    (190, 169, 110),  # ploughed field
    (211, 192, 154),  # sand / gravel
    (186, 168, 139),  # yard
    (150, 146, 132),  # asphalt
    (201, 188, 162),  # paving
    (185, 132, 108),  # red cycle paths
    (94, 148, 151),   # water
    (119, 158, 95),   # sports grass
    (168, 170, 151),  # transport island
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


def write_ground(aerial, dtm, chm, types):
    yy, xx = np.ogrid[:HEIGHT, :WIDTH]
    variation = np.random.default_rng(42).integers(-4, 5, size=types.shape, dtype=np.int16)
    light = cv2.GaussianBlur(cv2.cvtColor(aerial, cv2.COLOR_RGB2GRAY), (0, 0), 3)
    tone = np.clip((light.astype(np.int16)-110)//8, -9, 14)
    tone[types == 3] += np.where(((xx + yy//5) % 8)[types == 3] < 2, -11, 3)
    tone[types == 7] -= np.where(((xx % 5 == 0) | (yy % 5 == 0))[types == 7], 4, 0)
    water = types == 9
    bank_dist = cv2.distanceTransform(water.astype(np.uint8), cv2.DIST_L2, 3)
    tone[water] = np.where(bank_dist[water] < 1.5, -17, 0)
    tone += np.where(water & (yy % 7 == 0) & ((xx + yy*19) % 29 < 8), 13, 0).astype(np.int16)

    # Project the measured surface away from the afternoon sun onto the terrain.
    surface = dtm + np.minimum(chm, 45)
    shadow = np.zeros(types.shape, dtype=bool)
    for distance in range(2, 34, 2):
        sx, sy = distance, round(-distance * .66)
        target = np.s_[:HEIGHT+sy, sx:]
        source = np.s_[-sy:, :WIDTH-sx]
        shadow[target] |= surface[source] > dtm[target] + distance*.74 + .9
    shade = np.where(shadow, -25, 0).astype(np.int16)
    rgb = np.asarray(PALETTE, dtype=np.int16)[types]
    rgb += (tone + variation + shade)[:, :, None]
    rgb[:, :, 2] += np.where(shadow, 7, 0).astype(np.int16)
    np.clip(rgb, 0, 255).astype(np.uint8).tofile(BUILD / "ground.rgb")
    dtm.astype("<f4").tofile(BUILD / "terrain.f32")
