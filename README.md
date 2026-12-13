# Mini Uden

[Open the isometric pixel-art map](https://lucashuizinga.github.io/miniuden/) · [Open MuzeRijk for Moosdag](https://lucashuizinga.github.io/miniuden/#muzerijk)

A 2.5 × 3 km map of Uden, starting at Buurthuis MuzeRijk in the Bitswijk. Drag or use the arrow keys to move around, scroll to zoom, and use the compass to turn the map. The viewer uses tilt-shift focus, subtle pointer-driven depth and an animated quarter turn. It follows the device's reduced-motion preference. The map includes landmark stories, a guided tour, street search, path overlays, simulated traffic and an evening mode.

## Build and preview

Install Python 3.13 or [uv](https://docs.astral.sh/uv/) and a C++17 compiler. From the project root:

```sh
./build.sh
python3 -m http.server 8000 -d site
```

Open [localhost:8000](http://localhost:8000/). The first build downloads the source files. Repeat with `./build.sh --offline` to use the local cache. For a single-view draft, use `./build.sh --offline --views 45`. On macOS, if a sandbox restricts the default uv cache, set `UV_CACHE_DIR` to a writable directory.

- [scripts/config.py](scripts/config.py) sets the RD New coordinates (EPSG:28992), rendering scale and four camera angles.
- [scripts/fetch.py](scripts/fetch.py) downloads BGT surfaces, the PDOK aerial imagery, the AHN4 terrain and surface models, checksum-verified 3DBAG tiles and the OpenStreetMap ways.
- [scripts/terrain.py](scripts/terrain.py) draws a stylised BGT surface with aerial colour and measured relief. [scripts/objects.py](scripts/objects.py) triangulates LoD2.2 roofs and walls and places tree crowns at local canopy peaks. The MuzeRijk roof has an additional aerial texture treatment to retain the solar panels.
- [render/paint.cpp](render/paint.cpp) renders the pixel map and the occlusion mask. [scripts/build_map.py](scripts/build_map.py) builds the WebP tile pyramid, indexes places and streets, and prepares traffic and walking/cycling overlays.
- [scripts/landmarks.py](scripts/landmarks.py) contains the Uden stories and their sources, plus the tour order. The viewer starts on MuzeRijk and the home button returns there.

After a full build, `./deploy.sh` publishes `site/` to GitHub Pages on `gh-pages`. The script needs an authenticated GitHub CLI and push access. Pass `owner/repo` for a different destination, and update the social preview URL in the viewer when changing the site URL.

## Data and credits

The geographic data was transformed, stylised and rendered. Building colours, traffic, façade detail and lighting are illustrative. Site attribution links are available from the map.

| Data | Source and terms |
| --- | --- |
| Building geometry | [© 3DBAG by tudelft3d and 3DGI](https://docs.3dbag.nl/en/copyright/), release v2025.09.03, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| Ground geometry | [Kadaster BGT via PDOK](https://api.pdok.nl/kadaster/bgt/ogc/v1?f=html), CC0 1.0 |
| Terrain and canopy heights | [AHN4 DSM/DTM](https://www.ahn.nl/dataroom) via PDOK, CC0 1.0 |
| Aerial colour and MuzeRijk roof detail | [Beeldmateriaal Nederland, PDOK Luchtfoto Actueel 25 cm](https://www.beeldmateriaal.nl/dataroom), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) |
| Roads, paths, water and traffic geometry | [© OpenStreetMap contributors](https://www.openstreetmap.org/copyright), [ODbL 1.0](https://opendatacommons.org/licenses/odbl/1-0/). The rendered ways extract and the processed path and traffic data are available under the same licence. |
| Landmark address positions | [Kadaster BAG via PDOK](https://api.pdok.nl/kadaster/bag/ogc/v2), Public Domain Mark 1.0 |
| Fonts | DM Sans and Space Grotesk under the SIL Open Font License 1.1. The licence notices are in `viewer/`. |

The map and pipeline take inspiration from [Isometric Helenaveen](https://github.com/jankeesvw/isometric-helenaveen) by Jankees van Woezik. The Mini Uden renderer, site and stories were written for this project.
