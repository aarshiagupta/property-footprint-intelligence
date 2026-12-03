"""Simulate location errors by shifting footprints, and test whether an
overlap check can find the shifted buildings.

The detector: real buildings do not overlap, so a footprint that overlaps
another by more than 1 m^2 is suspicious. Footprints that already overlapped
before any shift are excluded, so only *newly* flagged buildings count.
"""
import numpy as np
import pandas as pd

from .metrics import add_bbox, boxes_meet


def shift_subset(con, fraction: float, distance: float, seed: int, direction: str = "random") -> None:
    """Create table `mixed`: a random `fraction` of buildings moved `distance` m.

    direction="east" / "north" moves every chosen building the same way
    ("east" is the original Q1 homework setting);
    direction="random" gives each chosen building its own random direction.
    """
    rng = np.random.default_rng(seed)
    ids = con.execute("SELECT bid FROM b ORDER BY bid").df()["bid"].to_numpy()
    chosen = rng.choice(ids, size=int(round(fraction * len(ids))), replace=False)
    fixed = {"east": 0.0, "north": np.pi / 2}
    theta = np.full(len(chosen), fixed[direction]) if direction in fixed else rng.uniform(0, 2 * np.pi, len(chosen))
    moves = pd.DataFrame({"bid": chosen, "dx": distance * np.cos(theta), "dy": distance * np.sin(theta)})
    con.register("moves_df", moves)
    con.execute("DROP TABLE IF EXISTS mixed")
    con.execute("""CREATE TABLE mixed AS
        SELECT b.bid, (m.bid IS NOT NULL) AS was_shifted,
               CASE WHEN m.bid IS NOT NULL THEN ST_Translate(b.geom, m.dx, m.dy) ELSE b.geom END AS geom
        FROM b LEFT JOIN moves_df m USING (bid)""")
    con.unregister("moves_df")
    add_bbox(con, "mixed")


def overlapping(con, table: str) -> set:
    """Buildings that overlap another building by more than 1 m^2."""
    return set(con.execute(f"""
        SELECT DISTINCT a.bid FROM {table} a JOIN {table} c ON {boxes_meet("a", "c")}
        WHERE a.bid <> c.bid AND ST_Intersects(a.geom, c.geom)
          AND ST_Area(ST_Intersection(a.geom, c.geom)) > 1""").df()["bid"])


def displacement_trial(con, fraction, distance, seed, direction, baseline=None) -> dict:
    """One shift + detect run. Recall = share of shifted buildings flagged;
    precision = share of newly flagged buildings that were actually shifted."""
    baseline = overlapping(con, "b") if baseline is None else baseline
    shift_subset(con, fraction, distance, seed, direction)
    shifted = set(con.execute("SELECT bid FROM mixed WHERE was_shifted").df()["bid"])
    flagged = overlapping(con, "mixed") - baseline
    tp = len(flagged & shifted)
    return {"distance_m": distance, "seed": seed, "direction": direction,
            "n_shifted": len(shifted), "newly_flagged": len(flagged),
            "recall": tp / len(shifted), "precision": tp / max(len(flagged), 1)}


def displacement_sweep(con, distances, seeds, fraction=0.25, direction="random") -> pd.DataFrame:
    """Repeat the trial over several shift distances and random seeds."""
    baseline = overlapping(con, "b")
    rows = [displacement_trial(con, fraction, d, s, direction, baseline) for d in distances for s in seeds]
    return pd.DataFrame(rows)
