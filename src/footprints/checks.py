"""Geometry checks: neighbours within a distance, negative buffers, centroids."""
from .metrics import boxes_meet


def neighbours(con, r: float = 5) -> dict:
    """Count other buildings within r metres, two ways that should agree:
    buffer + ST_Intersects, and ST_DWithin on the original footprints."""
    con.execute(f"CREATE OR REPLACE TABLE buf AS SELECT bid, ST_Buffer(geom, {r}) AS geom, x0, x1, y0, y1 FROM b")

    def counts(name, a_tbl, predicate):
        con.execute(f"""CREATE OR REPLACE TABLE {name} AS
            SELECT b.bid, count(j.cb) AS n FROM b LEFT JOIN (
                SELECT a.bid AS ab, c.bid AS cb FROM {a_tbl} a JOIN b c ON {boxes_meet("a", "c", r)}
                WHERE a.bid <> c.bid AND {predicate}) j ON b.bid = j.ab
            GROUP BY b.bid""")
    counts("n_buf", "buf", "ST_Intersects(a.geom, c.geom)")
    counts("n_dw", "b", f"ST_DWithin(a.geom, c.geom, {r})")
    n = con.execute("SELECT count(*) FROM b").fetchone()[0]
    zero = con.execute("SELECT count(*) FROM n_dw WHERE n = 0").fetchone()[0]
    return {
        "radius_m": r,
        "no_neighbour": int(zero), "pct_no_neighbour": round(100 * zero / n, 1),
        "median_neighbours": float(con.execute("SELECT median(n) FROM n_dw").fetchone()[0]),
        "buffer_and_dwithin_disagree_on": int(con.execute(
            "SELECT count(*) FROM n_buf JOIN n_dw USING (bid) WHERE n_buf.n <> n_dw.n").fetchone()[0]),
        "pairs_overlapping_gt_1m2": int(con.execute(f"""
            SELECT count(*) FROM b a JOIN b c ON {boxes_meet('a', 'c')} WHERE a.bid < c.bid
              AND ST_Intersects(a.geom, c.geom) AND ST_Area(ST_Intersection(a.geom, c.geom)) > 1""").fetchone()[0]),
        "exact_duplicate_geometries": int(con.execute(f"""
            SELECT count(*) FROM b a JOIN b c ON {boxes_meet('a', 'c')}
            WHERE a.bid < c.bid AND ST_Equals(a.geom, c.geom)""").fetchone()[0]),
    }


def negative_buffers(con, radii=(-2, -5)) -> dict:
    """Shrink every footprint by |r| metres; count those that disappear."""
    n = con.execute("SELECT count(*) FROM b").fetchone()[0]
    out = {}
    for r in radii:
        empty = con.execute(f"SELECT count(*) FROM b WHERE ST_IsEmpty(ST_Buffer(geom, {r}))").fetchone()[0]
        out[f"buffer_{r}m"] = {"empty": int(empty), "pct_empty": round(100 * empty / n, 1)}
    return out


def centroids(con) -> dict:
    """How often a footprint's centroid falls outside the footprint itself.
    ST_PointOnSurface always returns a point inside, so it is the safe choice."""
    n, outside, pos_out = con.execute("""
        SELECT count(*),
               count(*) FILTER (WHERE NOT ST_Within(ST_Centroid(geom), geom)),
               count(*) FILTER (WHERE NOT ST_Intersects(ST_PointOnSurface(geom), geom))
        FROM b""").fetchone()
    return {"n_centroid_outside": int(outside), "pct_centroid_outside": round(100 * outside / n, 2),
            "n_point_on_surface_outside": int(pos_out)}
