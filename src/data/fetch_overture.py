"""Download Overture Maps building footprints for a ZIP code.

Overture merges OpenStreetMap with machine-learning footprints (Microsoft,
Google): where OSM already has a building, Overture keeps the OSM one, and it
adds ML footprints only where OSM has nothing. So the number of non-OSM
footprints in a ZIP is a rough measure of what OSM is missing there.

Overture publishes GeoParquet on public S3, which DuckDB reads directly; the
bbox columns let it skip almost all of the global files.

Usage:
    python src/data/fetch_overture.py --zip 92105
"""
import argparse
import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.data.fetch_osm import RAW_DIR, UTM_CRS, fetch_zcta_boundary  # noqa: E402

RELEASE = "2026-11-18.0"
S3 = f"s3://overturemaps-us-west-2/release/{RELEASE}/theme=buildings/type=building/*"


def fetch_overture(zip_code: str) -> Path:
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    zcta_path = RAW_DIR / f"zcta_{zip_code}.parquet"
    if not zcta_path.exists():
        fetch_zcta_boundary(zip_code).to_crs(UTM_CRS).to_parquet(zcta_path)
    out = RAW_DIR / f"overture_buildings_{zip_code}.parquet"

    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial; INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2';")
    xmin, ymin, xmax, ymax = con.execute(f"""
        SELECT ST_XMin(g), ST_YMin(g), ST_XMax(g), ST_YMax(g) FROM (
          SELECT ST_Transform(geometry::GEOMETRY, '{UTM_CRS}', 'EPSG:4326', always_xy := true) AS g
          FROM '{zcta_path}')""").fetchone()
    # Download everything in the ZIP's bounding box, then keep footprints whose
    # centroid is inside the ZIP polygon (same rule for every ZIP).
    con.execute(f"""
        COPY (
          WITH o AS (
            SELECT id, subtype, class, sources[1].dataset AS source,
                   ST_Transform(geometry, 'EPSG:4326', '{UTM_CRS}', always_xy := true) AS geometry
            FROM read_parquet('{S3}', hive_partitioning = 1)
            WHERE bbox.xmin > {xmin} AND bbox.xmax < {xmax} AND bbox.ymin > {ymin} AND bbox.ymax < {ymax})
          SELECT o.* FROM o, (SELECT geometry::GEOMETRY AS g FROM '{zcta_path}') z
          WHERE ST_Intersects(ST_Centroid(o.geometry), z.g)
        ) TO '{out}' (FORMAT parquet)""")
    n = con.execute(f"SELECT count(*) FROM '{out}'").fetchone()[0]
    print(f"  saved {n:,} Overture footprints -> {out}")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--zip", required=True)
    fetch_overture(ap.parse_args().zip)
