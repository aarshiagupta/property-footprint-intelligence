"""Q2 proposal preliminary results: can noisy footprints be cleaned up, and can
two noisy "snapshots" of the same area tell new, demolished, changed and
unchanged buildings apart?

We use OSM footprints as the truth B (they are traced by people, so walls are
straight and corners square) and simulate what an imagery segmentation model
would give us at two dates:

  Experiment 1 (cleanup): B -> add vertex noise -> regularize -> compare with B.
  Experiment 2 (change):  make two snapshots of a ZIP. Between them, 5% of
      buildings are demolished, 5% are new, 5% get an extension; every
      footprint in both snapshots is independently noisy and displaced up to
      1, 5 or 10 m (as if extracted twice from different images). Then match the
      snapshots and classify every building.

Usage (from the repo root, after `python src/data/fetch_osm.py --zip <ZIP>`):
    python notebooks/proposal/prelim_change_detection.py --zips 92103 92104 92105 92037
"""
import argparse
import json
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import Polygon, box

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from src.footprints.regularize import (add_vertex_noise, corner_score, displace,  # noqa: E402
                                       iou, regularize)

RAW = Path("data/raw")
OUT = Path("notebooks/proposal")


def load(z, n, rng):
    g = gpd.read_parquet(RAW / f"osm_buildings_{z}.parquet").to_crs("EPSG:32611")
    polys = [p if p.geom_type == "Polygon" else max(p.geoms, key=lambda q: q.area) for p in g.geometry]
    polys = [Polygon(p.exterior) for p in polys if p.area > 20]  # drop sheds/slivers, ignore holes
    # a contiguous block of the n buildings nearest a random building, so
    # neighbours are present and matching is as hard as in a real snapshot
    c = np.array([[p.centroid.x, p.centroid.y] for p in polys])
    seed = c[rng.integers(len(c))]
    idx = np.argsort(np.hypot(*(c - seed).T))[:n]
    return [polys[i] for i in idx]


def cleanup(polys, sigmas, tol, rng):
    rows = []
    for s in sigmas:
        for b in polys:
            noisy = add_vertex_noise(b, s, 1.0, rng)
            reg = regularize(noisy, tol)
            rows.append({"sigma_m": s, "iou_noisy": iou(noisy, b), "iou_regularized": iou(reg, b),
                         "hausdorff_noisy": b.hausdorff_distance(noisy), "hausdorff_regularized": b.hausdorff_distance(reg),
                         "area_ratio_noisy": noisy.area / b.area, "area_ratio_regularized": reg.area / b.area,
                         "vertices_true": len(b.exterior.coords) - 1,
                         "vertices_noisy": len(noisy.exterior.coords) - 1,
                         "vertices_regularized": len(reg.exterior.coords) - 1 if reg.geom_type == "Polygon" else np.nan,
                         "square_corners_true": corner_score(b), "square_corners_noisy": corner_score(noisy),
                         "square_corners_regularized": corner_score(reg)})
    return pd.DataFrame(rows)


def extension(b, rng):
    """Attach a 3-5 m deep addition along one side of the minimum rotated rectangle."""
    rect = np.asarray(b.minimum_rotated_rectangle.exterior.coords)[:4]
    k = rng.integers(4)
    p, q = rect[k], rect[(k + 1) % 4]
    u = (q - p) / np.linalg.norm(q - p)
    n = np.array([u[1], -u[0]])
    if Polygon(rect).contains(shapely.Point((p + q) / 2 + 0.1 * n)):
        n = -n
    d = rng.uniform(3, 5)
    a = p + (q - p) * 0.2
    c = p + (q - p) * 0.8
    add = Polygon([a, c, c + d * n, a + d * n])
    out = b.union(add).buffer(0)
    return out if out.geom_type == "Polygon" else b.union(add.buffer(0.01)).convex_hull


def change_experiment(polys, sigma, tol, rng, max_shift=1.0, frac=0.05, match_iou=0.3, same_shape_iou=0.75):
    n = len(polys)
    role = np.array(["unchanged"] * n, dtype=object)
    perm = rng.permutation(n)
    k = int(frac * n)
    role[perm[:k]] = "demolished"
    role[perm[k:2 * k]] = "new"
    role[perm[2 * k:3 * k]] = "changed"

    def snapshot(geoms):
        return [regularize(add_vertex_noise(displace(g, rng.uniform(0, max_shift), rng), sigma, 1.0, rng), tol) for g in geoms]

    t1_ids = [i for i in range(n) if role[i] != "new"]
    t2_ids = [i for i in range(n) if role[i] != "demolished"]
    t1 = snapshot([polys[i] for i in t1_ids])
    t2 = snapshot([extension(polys[i], rng) if role[i] == "changed" else polys[i] for i in t2_ids])

    def classify(aligned):
        """Match snapshots and label every building.

        naive:   match by overlap (IoU) in place; a displaced building may not
                 overlap its own earlier footprint at all.
        aligned: candidates are snapshot-1 footprints whose centroid is within
                 10 m; each pair is compared after moving one onto the other's
                 centroid, so displacement does not count as a shape change.
        """
        c1 = np.array([[g.centroid.x, g.centroid.y] for g in t1])
        tree = shapely.STRtree(t1)
        pairs = []
        for j, g in enumerate(t2):
            if aligned:
                cand = np.where(np.hypot(*(c1 - [g.centroid.x, g.centroid.y]).T) <= 10)[0]
            else:
                cand = tree.query(g)
            for c in cand:
                h = t1[c]
                if aligned:
                    h = shapely.affinity.translate(h, g.centroid.x - h.centroid.x, g.centroid.y - h.centroid.y)
                pairs.append((iou(g, h), j, int(c)))
        pred, used1, used2 = {}, set(), set()
        for v, j, c in sorted(pairs, reverse=True):  # greedy one-to-one matching, best pairs first
            if v < match_iou or j in used2 or c in used1:
                continue
            used1.add(c); used2.add(j)
            pred[t2_ids[j]] = "unchanged" if v >= same_shape_iou else "changed"
        for j in range(len(t2)):
            if j not in used2:
                pred[t2_ids[j]] = "new"
        for i, tid in enumerate(t1_ids):
            if i not in used1:
                pred[tid] = "demolished"
        return pred

    results = {}
    for name in ["naive", "aligned"]:
        pred = classify(name == "aligned")
        df = pd.DataFrame({"true": [role[i] for i in pred], "pred": list(pred.values())})
        out = {}
        for cls in ["unchanged", "changed", "new", "demolished"]:
            tp = ((df.true == cls) & (df.pred == cls)).sum()
            out[cls] = {"recall": round(tp / max((df.true == cls).sum(), 1), 3),
                        "precision": round(tp / max((df.pred == cls).sum(), 1), 3),
                        "n_true": int((df.true == cls).sum())}
        out["accuracy"] = round(float((df.true == df.pred).mean()), 3)
        results[name] = out
    return results


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--zips", nargs="+", default=["92103", "92104", "92105", "92037"])
    ap.add_argument("--n", type=int, default=1000, help="buildings sampled per ZIP")
    ap.add_argument("--tol", type=float, default=1.0)
    a = ap.parse_args()
    rng = np.random.default_rng(180)
    clean, change = [], {}
    for z in a.zips:
        polys = load(z, a.n, rng)
        c = cleanup(polys, [0.25, 0.5, 1.0], a.tol, rng)
        c.insert(0, "zip", z)
        clean.append(c)
        change[z] = {f"sigma={s} m, shift<={d} m": change_experiment(polys, s, a.tol, rng, d)
                     for s in [0.25, 0.5] for d in [1.0, 5.0, 10.0]}
        print(z, "done")
    clean = pd.concat(clean)
    summary = clean.groupby("sigma_m").median(numeric_only=True).round(3)
    summary_zip = clean.groupby(["zip", "sigma_m"])[["iou_noisy", "iou_regularized"]].median().round(3)
    print(summary.T.to_string())
    print(summary_zip.to_string())
    print(json.dumps(change, indent=1))
    (OUT / "prelim_change_detection.json").write_text(json.dumps(
        {"cleanup_median_by_sigma": summary.reset_index().to_dict("records"),
         "cleanup_median_by_zip": summary_zip.reset_index().to_dict("records"),
         "change_detection": change}, indent=2))
