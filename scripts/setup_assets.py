#!/usr/bin/env python3
"""Download the free map assets once and build the low-zoom mosaics (~400 MB in the cache).

  NASA Blue Marble (shaded relief + bathymetry) tiles, zoom 0-7, public-domain imagery
  Natural Earth country and province borders, public domain
  Archivo typeface, SIL Open Font License
"""
import base64, hashlib, io, os, sys, tarfile, urllib.request
from pathlib import Path

CACHE = Path(os.environ.get("TIMELINE_VIDEO_CACHE", Path.home() / ".cache" / "timeline-travel-video"))
TILES_URL = "https://registry.npmjs.org/@freetiler/nasa-bluemarble/-/nasa-bluemarble-1.0.17.tgz"
TILES_SHA512 = "vq7oGAU9hP07HAYsA6jMMJL/tY3HUdbOlwV1dJi5HHoeH9AHFDw4rxLSko0csNn9Eosm4CMJ3VgbhzsSyXynaQ=="
NE = "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/v5.1.2/geojson/"
BORDERS = "ne_50m_admin_0_boundary_lines_land.geojson"
STATES = "ne_10m_admin_1_states_provinces_lines.geojson"
FONT_URL = "https://raw.githubusercontent.com/google/fonts/main/ofl/archivo/Archivo%5Bwdth%2Cwght%5D.ttf"
MOSAIC_ZOOMS = range(2, 6)  # zoom 6-7 are read tile by tile, a full zoom-7 mosaic would be 3 GB


def fetch(url):
    print("  downloading", url.rsplit("/", 1)[-1], flush=True)
    with urllib.request.urlopen(url, timeout=300) as r:
        return r.read()


def save(path, data):
    tmp = path.with_suffix(path.suffix + ".part")
    tmp.write_bytes(data)
    tmp.replace(path)


def ready():
    return (CACHE / "ok-v1").exists()


def main():
    if ready():
        print("Map assets already in", CACHE)
        return
    import cv2
    import numpy as np
    CACHE.mkdir(parents=True, exist_ok=True)
    for name, url in ((BORDERS, NE + BORDERS), (STATES, NE + STATES), ("Archivo.ttf", FONT_URL)):
        if not (CACHE / name).exists():
            save(CACHE / name, fetch(url))
    tiles = CACHE / "tiles"
    if not (tiles / "ok").exists():
        blob = fetch(TILES_URL)
        if base64.b64encode(hashlib.sha512(blob).digest()).decode() != TILES_SHA512:
            sys.exit("The tile package does not match its pinned checksum; nothing was unpacked.")
        with tarfile.open(fileobj=io.BytesIO(blob)) as tf:
            for m in tf:
                p = m.name.split("/")  # package/tiles/z/x/y.jpeg
                if not (m.isfile() and len(p) == 5 and p[1] == "tiles" and p[4].endswith(".jpeg")):
                    continue
                z, x, y = int(p[2]), int(p[3]), int(p[4][:-5])
                out = tiles / str(z) / str(x) / f"{y}.jpeg"
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(tf.extractfile(m).read())
        (tiles / "ok").touch()
    for z in MOSAIC_ZOOMS:
        n = 2 ** z
        m = np.zeros((n * 256, n * 256, 3), np.uint8)
        for x in range(n):
            for y in range(n):
                m[y * 256:y * 256 + 256, x * 256:x * 256 + 256] = cv2.imread(str(tiles / str(z) / str(x) / f"{y}.jpeg"))
        np.save(CACHE / f"z{z}.npy", m)
    (CACHE / "ok-v1").touch()
    print("Map assets ready in", CACHE)


if __name__ == "__main__":
    main()
