"""Map bounds in Rijksdriehoeksstelsel (RD New, EPSG:28992), in metres."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
# A 2.5 × 3 km window from the southern abbey to the north of Bitswijk.
BOUNDS = (169500, 407000, 172000, 410000)
CRS = "EPSG:28992"
CHUNK = 1000
HOME = "muzerijk"
VIEWS = (45, 135, 225, 315)
PIXELS_PER_METRE = 2.4

XMIN, YMIN, XMAX, YMAX = BOUNDS
WIDTH, HEIGHT = XMAX - XMIN, YMAX - YMIN
# Keep downloads for different map bounds from getting mixed together.
RAW = ROOT / "data" / "raw" / "-".join(map(str, BOUNDS))
BUILD = ROOT / "data" / "build"
SITE = ROOT / "site"
