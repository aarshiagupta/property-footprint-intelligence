"""Load a ZIP's OSM footprints into DuckDB and compute basic shape statistics.

Footprints come from `src/data/fetch_osm.py` and are already in UTM zone 11N
(EPSG:32611), so every distance is in metres and every area in m^2.
"""
from pathlib import Path

import duckdb

RAW = Path(__file__).resolve().parents[2] / "data" / "raw"


def connect(zip_code: str) -> duckdb.DuckDBPyConnection:
    """DuckDB connection with table `b` (bid, osm_id, building, geom) for one ZIP."""
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial;")
    path = RAW / f"osm_buildings_{zip_code}.parquet"
    con.execute(f"""
        CREATE TABLE b AS
        SELECT row_number() OVER () AS bid, id AS osm_id, building, geometry::GEOMETRY AS geom
        FROM '{path}'""")
    add_bbox(con, "b")
    return con


def add_bbox(con, table: str) -> None:
    """Store each geometry's bounding box as plain columns.

    A spatial self-join compares every pair of buildings (~117 million pairs in
    92104) in a slow nested loop. Joining on overlapping boxes first lets DuckDB
    use a fast range join, so only nearby pairs get the exact geometry test.
    """
    for col, fn in [("x0", "ST_XMin"), ("x1", "ST_XMax"), ("y0", "ST_YMin"), ("y1", "ST_YMax")]:
        con.execute(f"ALTER TABLE {table} ADD COLUMN {col} DOUBLE")
        con.execute(f"UPDATE {table} SET {col} = {fn}(geom)")


def boxes_meet(a: str, c: str, pad: float = 0) -> str:
    """SQL condition: the bounding boxes of a and c are within `pad` metres."""
    return (f"{a}.x0 - {pad} <= {c}.x1 AND {a}.x1 + {pad} >= {c}.x0 AND "
            f"{a}.y0 - {pad} <= {c}.y1 AND {a}.y1 + {pad} >= {c}.y0")


def basic_stats(con) -> dict:
    """Building count, vertex counts and footprint areas.

    ST_NPoints counts the repeated closing point of each ring, so a rectangle = 5.
    """
    v = con.execute("SELECT ST_NPoints(geom) AS npts, ST_Area(geom) AS area FROM b").df()
    return {
        "n_buildings": int(len(v)),
        "pct_5_points_rectangle_like": round(100 * (v["npts"] == 5).mean(), 1),
        "pct_over_20_points": round(100 * (v["npts"] > 20).mean(), 1),
        "vertices_max": int(v["npts"].max()),
        "area_median_m2": round(float(v["area"].median()), 1),
        "area_p10_m2": round(float(v["area"].quantile(0.10)), 1),
        "area_p90_m2": round(float(v["area"].quantile(0.90)), 1),
    }
