"""Rebuild every number and figure in the Quarter 1 report.

Needs the footprints for each ZIP first (see README):
    python src/data/fetch_osm.py --zip 92104        # OSM footprints + ZIP boundary
    python src/data/fetch_overture.py --zip 92104   # Overture footprints (coverage check)

Then:
    python run_report.py                            # all four ZIPs
    python run_report.py --zips 92104 --seeds 2     # quick run

Writes reports/results/*.json|csv and reports/figures/*.png.
"""
import argparse
import json
import time
from pathlib import Path

import duckdb
import geopandas as gpd
import matplotlib
import numpy as np
import pandas as pd
import shapely

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from src.footprints import checks, manipulate, metrics  # noqa: E402

ZIPS = {"92103": "Hillcrest", "92104": "North Park", "92105": "City Heights", "92037": "La Jolla"}
COLORS = {"92103": "#1f77b4", "92104": "#d62728", "92105": "#2ca02c", "92037": "#9467bd"}
OUT = Path("reports")
RAW = metrics.RAW


def to_gdf(con, sql):
    df = con.execute(f"SELECT ST_AsWKB(geom) AS wkb FROM ({sql})").df()
    return gpd.GeoSeries(shapely.from_wkb(df["wkb"].apply(bytes)), crs="EPSG:32611")


def dense_window(con, size=250):
    """The size x size m square with the most buildings."""
    x, y = con.execute(f"""
        SELECT floor(ST_X(ST_Centroid(geom))/{size})*{size}, floor(ST_Y(ST_Centroid(geom))/{size})*{size}
        FROM b GROUP BY ALL ORDER BY count(*) DESC LIMIT 1""").fetchone()
    return x, y, x + size, y + size


def coverage(z, n_osm):
    """Compare our OSM count with Overture's footprints inside the same ZIP."""
    path = RAW / f"overture_buildings_{z}.parquet"
    if not path.exists():
        return None
    by_src = dict(duckdb.sql(f"SELECT source, count(*) FROM '{path}' GROUP BY 1").fetchall())
    total = sum(by_src.values())
    ml = total - by_src.get("OpenStreetMap", 0)
    return {"osm_buildings": n_osm, "overture_total": total, "overture_by_source": by_src,
            "overture_ml_only": ml, "pct_overture_from_ml": round(100 * ml / total, 1)}


def run_zip(z, seeds, distances, figs):
    t = time.time()
    con = metrics.connect(z)
    zcta = gpd.read_parquet(RAW / f"zcta_{z}.parquet")
    area_km2 = zcta.area.iloc[0] / 1e6
    res = {"zip": z, "neighbourhood": ZIPS.get(z, ""), "area_km2": round(area_km2, 2)}
    res["basic"] = metrics.basic_stats(con)
    res["basic"]["buildings_per_km2"] = round(res["basic"]["n_buildings"] / area_km2)
    # The original Q1 setting (25% of buildings, 5 m due east, seed 180) ...
    res["shift_5m_east"] = manipulate.displacement_trial(con, 0.25, 5, 180, "east")
    res["shift_5m_north"] = manipulate.displacement_trial(con, 0.25, 5, 180, "north")
    # ... and the sweep over distances, random directions and seeds
    sweep = manipulate.displacement_sweep(con, distances, seeds, 0.25, "random")
    sweep.insert(0, "zip", z)
    res["neighbours_5m"] = checks.neighbours(con, 5)
    res["negative_buffers"] = checks.negative_buffers(con)
    res["centroids"] = checks.centroids(con)
    res["coverage"] = coverage(z, res["basic"]["n_buildings"])

    # figures from this ZIP
    box = dense_window(con)
    env = f"ST_MakeEnvelope({box[0]}, {box[1]}, {box[2]}, {box[3]})"
    figs["overview"][z] = (zcta, to_gdf(con, "SELECT geom FROM b"))
    manipulate.shift_subset(con, 0.25, 5, 180, "east")
    figs["shift"][z] = (box, to_gdf(con, f"SELECT geom FROM b WHERE ST_Intersects(geom, {env})"),
                        to_gdf(con, f"SELECT geom FROM mixed WHERE was_shifted AND ST_Intersects(geom, {env})"))
    print(f"{z}: {res['basic']['n_buildings']:,} buildings, {time.time() - t:.0f}s")
    return res, sweep


def plot_all(results, sweep, figs):
    fd = OUT / "figures"
    # 1. recall and precision vs shift distance, one line per ZIP
    g = sweep.groupby(["zip", "distance_m"]).agg(recall=("recall", "mean"), recall_sd=("recall", "std"),
                                                 precision=("precision", "mean"), precision_sd=("precision", "std")).reset_index()
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    for z, d in g.groupby("zip"):
        lab = f"{z} {ZIPS.get(z, '')}"
        axes[0].errorbar(d.distance_m, 100 * d.recall, yerr=100 * d.recall_sd, marker="o", capsize=3, label=lab, color=COLORS.get(z))
        axes[1].errorbar(d.distance_m, 100 * d.precision, yerr=100 * d.precision_sd, marker="o", capsize=3, label=lab, color=COLORS.get(z))
    for ax, t in zip(axes, ["Recall: shifted buildings caught (%)", "Precision: flagged buildings that moved (%)"]):
        ax.set_xlabel("Shift distance (m), random direction"); ax.set_title(t, fontsize=10)
        ax.set_xticks(sorted(sweep.distance_m.unique())); ax.grid(alpha=0.3); ax.set_ylim(0, 100)
    axes[0].legend(fontsize=8)
    fig.tight_layout(); fig.savefig(fd / "recall_vs_distance.png", dpi=180); plt.close(fig)

    # 2. footprint overview, one panel per ZIP
    zs = list(figs["overview"])
    fig, axes = plt.subplots(1, len(zs), figsize=(4 * len(zs), 4.5))
    for ax, z in zip(np.atleast_1d(axes), zs):
        zcta, g_ = figs["overview"][z]
        zcta.boundary.plot(ax=ax, color="black", linewidth=0.6); g_.plot(ax=ax, color=COLORS.get(z), linewidth=0)
        ax.set_title(f"{z} {ZIPS.get(z, '')}\n{len(g_):,} buildings", fontsize=10); ax.set_axis_off()
    fig.tight_layout(); fig.savefig(fd / "footprints_overview.png", dpi=180); plt.close(fig)

    # 3. the 5 m east shift in the densest 250 m window of each ZIP
    fig, axes = plt.subplots(1, len(zs), figsize=(4 * len(zs), 4.3))
    for ax, z in zip(np.atleast_1d(axes), zs):
        box, o, s = figs["shift"][z]
        o.plot(ax=ax, color="#1f77b4", alpha=0.5, linewidth=0); s.plot(ax=ax, color="#d62728", alpha=0.5, linewidth=0)
        ax.set_xlim(box[0], box[2]); ax.set_ylim(box[1], box[3]); ax.set_aspect("equal")
        ax.set_xticks([]); ax.set_yticks([]); ax.set_title(f"{z} {ZIPS.get(z, '')}", fontsize=10)
    fig.tight_layout(); fig.savefig(fd / "shift_windows.png", dpi=180); plt.close(fig)

    # 4. OSM vs Overture building counts
    cov = {z: r["coverage"] for z, r in results.items() if r["coverage"]}
    if cov:
        zz = list(cov); x = np.arange(len(zz))
        osm = [cov[z]["osm_buildings"] for z in zz]
        ov_osm = [cov[z]["overture_by_source"].get("OpenStreetMap", 0) for z in zz]
        ov_ml = [cov[z]["overture_ml_only"] for z in zz]
        fig, ax = plt.subplots(figsize=(7, 4))
        ax.bar(x - 0.2, osm, 0.4, label="Our OSM download", color="#1f77b4")
        ax.bar(x + 0.2, ov_osm, 0.4, label="Overture: from OSM", color="#aec7e8")
        ax.bar(x + 0.2, ov_ml, 0.4, bottom=ov_osm, label="Overture: ML only (not in OSM)", color="#ff7f0e")
        ax.set_xticks(x); ax.set_xticklabels([f"{z}\n{ZIPS.get(z, '')}" for z in zz]); ax.set_ylabel("Buildings")
        ax.legend(fontsize=8); ax.set_title("Building counts: OpenStreetMap vs Overture", fontsize=10)
        fig.tight_layout(); fig.savefig(fd / "coverage_osm_vs_overture.png", dpi=180); plt.close(fig)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--zips", nargs="+", default=list(ZIPS))
    ap.add_argument("--distances", nargs="+", type=float, default=[1, 2, 5, 10])
    ap.add_argument("--seeds", type=int, default=5)
    a = ap.parse_args()
    (OUT / "results").mkdir(parents=True, exist_ok=True); (OUT / "figures").mkdir(parents=True, exist_ok=True)
    figs = {"overview": {}, "shift": {}}
    results, sweeps = {}, []
    for z in a.zips:
        results[z], s = run_zip(z, list(range(a.seeds)), a.distances, figs)
        (OUT / "results" / f"{z}.json").write_text(json.dumps(results[z], indent=2))
        sweeps.append(s)
    sweep = pd.concat(sweeps)
    sweep.to_csv(OUT / "results" / "displacement_sweep.csv", index=False)
    plot_all(results, sweep, figs)
    summary = sweep.groupby(["zip", "distance_m"])[["recall", "precision"]].agg(["mean", "std"]).round(3)
    print(summary.to_string())
