"""Q2 proposal data check: NSI structure records vs Overture building footprints.

Shows we can (1) get both datasets, (2) they contain the fields we need, and
(3) they line up well enough to plant errors into. One column per ZIP in the
proposal's feasibility table.

Usage (from the repo root, after `python src/data/fetch_overture.py --zip <ZIP>`):
    python notebooks/proposal/prelim_nsi_overture.py --zips 92103 92104 92105 92037

Downloads NSI records from the free USACE API (GeoJSON, no account) into
data/raw/nsi_<ZIP>.csv, then compares them with data/raw/overture_buildings_<ZIP>.parquet.
Writes notebooks/proposal/prelim_results.json.
"""
import argparse
import csv
import json
import urllib.request
from pathlib import Path

import duckdb

RAW = Path("data/raw")
NSI_API = "https://nsi.sec.usace.army.mil/nsiapi/structures"
KEYS = ["fd_id", "occtype", "st_damcat", "bldgtype", "sqft", "num_story", "source",
        "ftprntsrc", "ftprntsqft", "med_yr_blt", "val_struct", "x", "y"]


def connect():
    con = duckdb.connect()
    con.execute("INSTALL spatial; LOAD spatial;")
    return con


def download_nsi(con, z):
    out = RAW / f"nsi_{z}.csv"
    if out.exists():
        return out
    xmin, ymin, xmax, ymax = con.execute(f"""
        SELECT ST_XMin(g), ST_YMin(g), ST_XMax(g), ST_YMax(g) FROM (
          SELECT ST_Transform(geometry::GEOMETRY, 'EPSG:32611', 'EPSG:4326', always_xy := true) AS g
          FROM '{RAW}/zcta_{z}.parquet')""").fetchone()
    ring = f"{xmin},{ymin},{xmax},{ymin},{xmax},{ymax},{xmin},{ymax},{xmin},{ymin}"
    with urllib.request.urlopen(f"{NSI_API}?bbox={ring}&fmt=fc", timeout=300) as r:
        feats = json.load(r)["features"]
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(KEYS)
        for ft in feats:
            w.writerow([ft["properties"].get(k) for k in KEYS])
    return out


def analyse(con, z):
    nsi = download_nsi(con, z)
    for t in ["zcta", "fp", "nsi", "pip", "outside", "size_chk"]:
        con.execute(f"DROP TABLE IF EXISTS {t}")
    con.execute(f"CREATE TABLE zcta AS SELECT geometry::GEOMETRY AS g FROM '{RAW}/zcta_{z}.parquet'")
    # Overture file is already in UTM and limited to footprints whose centroid is in the ZIP
    con.execute(f"""CREATE TABLE fp AS SELECT ROW_NUMBER() OVER () AS fid, class, source, geometry::GEOMETRY AS g
                    FROM '{RAW}/overture_buildings_{z}.parquet'""")
    con.execute(f"""CREATE TABLE nsi AS
        SELECT *, ST_Transform(ST_Point(x, y), 'EPSG:4326', 'EPSG:32611', always_xy := true) AS g
        FROM read_csv_auto('{nsi}')""")
    con.execute("DELETE FROM nsi WHERE NOT ST_Intersects(g, (SELECT g FROM zcta))")

    # which footprint (if any) contains each record
    con.execute("CREATE TABLE pip AS SELECT n.fd_id, f.fid FROM nsi n JOIN fp f ON ST_Within(n.g, f.g)")
    # records outside every footprint: distance to the nearest one (searching 200 m)
    con.execute("""CREATE TABLE outside AS
        SELECT n.fd_id, (SELECT min(ST_Distance(n.g, f.g)) FROM fp f WHERE ST_DWithin(n.g, f.g, 200)) AS d
        FROM nsi n WHERE fd_id NOT IN (SELECT fd_id FROM pip)""")
    # size check: single-family homes that are the only record in their footprint
    con.execute("""CREATE TABLE size_chk AS
        SELECT (n.sqft / n.num_story) / (ST_Area(f.g) * 10.7639) AS ratio
        FROM pip p JOIN nsi n USING (fd_id) JOIN fp f USING (fid)
        WHERE fid IN (SELECT fid FROM pip GROUP BY fid HAVING count(*) = 1)
          AND n.occtype LIKE 'RES1%' AND n.num_story > 0""")

    q = lambda sql: con.execute(sql).fetchall()
    one = lambda sql: q(sql)[0][0]
    n = one("SELECT count(*) FROM nsi")
    inside = one("SELECT count(DISTINCT fd_id) FROM pip")
    per_fp = dict(q("""SELECT least(k, 2), count(*) FROM (
                         SELECT f.fid, count(p.fd_id) AS k FROM fp f LEFT JOIN pip p USING (fid) GROUP BY 1)
                       GROUP BY 1"""))
    return {
        "zip": z,
        "nsi_records": n,
        "nsi_by_damage_category": dict(q("SELECT st_damcat, count(*) FROM nsi GROUP BY 1 ORDER BY 2 DESC")),
        "nsi_by_source": dict(q("SELECT source, count(*) FROM nsi GROUP BY 1 ORDER BY 2 DESC")),
        "overture_footprints": one("SELECT count(*) FROM fp"),
        "overture_by_source": dict(q("SELECT source, count(*) FROM fp GROUP BY 1 ORDER BY 2 DESC")),
        "overture_with_class_tag": one("SELECT count(*) FROM fp WHERE class IS NOT NULL"),
        "nsi_inside_a_footprint": inside,
        "pct_inside": round(100 * inside / n, 1),
        "outside_total": one("SELECT count(*) FROM outside"),
        "outside_median_dist_m": round(one("SELECT median(d) FROM outside"), 1),
        "outside_within_5m": one("SELECT count(*) FILTER (WHERE d <= 5) FROM outside"),
        "footprints_with_0_1_2plus_records": [per_fp.get(0, 0), per_fp.get(1, 0), per_fp.get(2, 0)],
        "agr1_records": one("SELECT count(*) FROM nsi WHERE occtype = 'AGR1'"),
        "agr1_by_source": dict(q("SELECT source, count(*) FROM nsi WHERE occtype = 'AGR1' GROUP BY 1")),
        "res1_single_match_n": one("SELECT count(*) FROM size_chk"),
        "res1_median_sqft_per_story_over_footprint": round(one("SELECT median(ratio) FROM size_chk"), 2),
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--zips", nargs="+", default=["92103", "92104", "92105", "92037"])
    zips = ap.parse_args().zips
    con = connect()
    res = {z: analyse(con, z) for z in zips}
    out = Path("notebooks/proposal/prelim_results.json")
    out.write_text(json.dumps(res, indent=2))
    print(json.dumps(res, indent=2))
