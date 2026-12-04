"""Fallback when the Overpass API is down: build the OSM footprint file for a
ZIP from the OpenStreetMap-sourced footprints in Overture.

Overture keeps OSM's own outline wherever OSM has a building, so its
OSM-sourced footprints are OSM geometry. Checked on 92103 (7,945 vs 7,966 from
Overpass) and 92105 (5,362 vs 5,364 from an Overpass download on 2 Dec 2026).

Usage (after `python src/data/fetch_overture.py --zip 92105`):
    python src/data/osm_from_overture.py --zip 92105
Writes data/raw/osm_buildings_<ZIP>.parquet in the same layout as fetch_osm.py.
"""
import argparse
from pathlib import Path

import duckdb

RAW = Path(__file__).resolve().parents[2] / "data" / "raw"

if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--zip", required=True)
    z = ap.parse_args().zip
    out = RAW / f"osm_buildings_{z}.parquet"
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial;")
    con.execute(f"""
        COPY (SELECT 'overture' AS element, id, coalesce(class, 'yes') AS building, geometry
              FROM '{RAW}/overture_buildings_{z}.parquet'
              WHERE source = 'OpenStreetMap')
        TO '{out}' (FORMAT parquet)""")
    n = con.execute(f"SELECT count(*) FROM '{out}'").fetchone()[0]
    print(f"  saved {n:,} OSM-sourced footprints from Overture -> {out}")
