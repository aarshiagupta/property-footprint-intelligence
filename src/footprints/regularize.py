"""Make footprints noisy on purpose, then try to recover them.

Footprints extracted from imagery by machine-learning models come out jagged:
many small vertices and wobbly edges instead of the straight walls and right
angles of a real building. To measure how well we can clean them up, we take
clean footprints (OSM outlines traced by people), damage them in a controlled
way, and compare each cleaned-up result with the original:

    B  --noise-->  B_noisy  --simplify + regularize-->  B_hat,   score(B_hat, B)

Regularization here = snap every edge to a small set of directions relative
to the building's main axis (0, 30, 45, 60, 90, ... degrees), then rebuild the
corners where consecutive snapped edges meet.
"""
import numpy as np
import shapely
from shapely.geometry import Polygon

ALLOWED_DEG = (0, 30, 45, 60, 90, 120, 135, 150)


def add_vertex_noise(poly: Polygon, sigma: float, spacing: float, rng) -> Polygon:
    """Insert a vertex every `spacing` metres along the outline, then move every
    vertex by Gaussian noise (sd `sigma` metres in x and y), like a jagged
    ML-extracted outline."""
    if poly.geom_type != "Polygon":
        poly = max(poly.geoms, key=lambda g: g.area)
    dense = shapely.segmentize(poly.exterior, spacing)
    xy = np.asarray(dense.coords)[:-1]
    xy = xy + rng.normal(0, sigma, xy.shape)
    noisy = Polygon(xy)
    if not noisy.is_valid:  # noise made the outline cross itself
        noisy = shapely.make_valid(noisy).buffer(0)
        if noisy.geom_type != "Polygon":
            noisy = max(getattr(noisy, "geoms", [noisy]), key=lambda g: g.area)
    return noisy


def displace(poly: Polygon, distance: float, rng) -> Polygon:
    """Move the whole footprint `distance` metres in a random direction."""
    a = rng.uniform(0, 2 * np.pi)
    return shapely.affinity.translate(poly, distance * np.cos(a), distance * np.sin(a))


def main_axis(poly: Polygon) -> float:
    """Direction (radians) of the long side of the minimum rotated rectangle."""
    xy = np.asarray(poly.minimum_rotated_rectangle.exterior.coords)
    e = np.diff(xy[:3], axis=0)
    long = e[np.argmax(np.hypot(e[:, 0], e[:, 1]))]
    return np.arctan2(long[1], long[0])


def _snap(theta, axis):
    rel = np.degrees(theta - axis) % 180
    allowed = np.array(ALLOWED_DEG + (180,))
    best = allowed[np.argmin(np.abs(rel - allowed))] % 180
    return axis + np.radians(best)


def regularize(poly: Polygon, tolerance: float = 1.0) -> Polygon:
    """Recover a clean outline from a noisy one.

    1. Simplify (Douglas-Peucker, `tolerance` m) to find the main edges.
    2. Snap each edge's direction to the nearest allowed angle relative to the
       building's main axis, and merge neighbouring edges that end up parallel.
    3. Place each edge's line at the median position of all the *noisy*
       vertices that belong to it, so the noise averages out.
    4. The new corners are where consecutive lines cross.
    """
    if poly.geom_type != "Polygon":  # keep the biggest part
        poly = max(getattr(poly, "geoms", [poly]), key=lambda g: g.area)
    simple = poly.simplify(tolerance, preserve_topology=True)
    if simple.geom_type != "Polygon":
        return simple
    xy = np.asarray(simple.exterior.coords)[:-1]
    if len(xy) < 4:
        return simple
    axis = main_axis(simple)
    dirs = [_snap(np.arctan2(q[1] - p[1], q[0] - p[0]), axis) for p, q in zip(xy, np.roll(xy, -1, axis=0))]
    # group consecutive edges with the same snapped direction
    group = [0]
    for k in range(1, len(dirs)):
        same = abs(np.sin(dirs[k] - dirs[k - 1])) < 1e-6
        group.append(group[-1] if same else group[-1] + 1)
    if len(dirs) > 1 and abs(np.sin(dirs[0] - dirs[-1])) < 1e-6 and group[-1] != 0:
        last = group[-1]
        group = [0 if g == last else g for g in group]
    ids = list(dict.fromkeys(group))  # group ids in order around the outline
    if len(ids) < 3:
        return simple
    # every noisy vertex belongs to the nearest simplified edge
    v = np.asarray(poly.exterior.coords)[:-1]
    edges = [shapely.LineString([p, q]) for p, q in zip(xy, np.roll(xy, -1, axis=0))]
    pts = shapely.points(v)
    dist = np.column_stack([shapely.distance(pts, e) for e in edges])
    owner = np.asarray(group)[dist.argmin(axis=1)]
    lines = []
    for g in ids:
        d = dirs[group.index(g)]
        u = np.array([np.cos(d), np.sin(d)])
        n = np.array([-u[1], u[0]])
        members = v[owner == g]
        if len(members) == 0:
            members = xy[[k for k, gg in enumerate(group) if gg == g]]
        lines.append((u, n, float(np.median(members @ n))))
    corners = []
    for (u1, n1, c1), (u2, n2, c2) in zip(lines, lines[1:] + lines[:1]):
        A = np.vstack([n1, n2])
        if abs(np.linalg.det(A)) < 1e-9:
            continue
        corners.append(np.linalg.solve(A, [c1, c2]))
    if len(corners) < 3:
        return simple
    out = Polygon(corners)
    # fall back to the simplified outline if snapping produced something odd
    if not out.is_valid or not (0.7 < out.area / simple.area < 1.4):
        return simple
    return out


def iou(a, b) -> float:
    u = a.union(b).area
    return a.intersection(b).area / u if u else 0.0


def corner_score(poly) -> float:
    """Share of corners within 5 degrees of 90 (or 180) -- how 'regular' a shape looks."""
    if poly.geom_type != "Polygon":
        return np.nan
    xy = np.asarray(poly.exterior.coords)[:-1]
    if len(xy) < 3:
        return np.nan
    a = np.roll(xy, 1, axis=0) - xy
    b = np.roll(xy, -1, axis=0) - xy
    cos = (a * b).sum(1) / (np.hypot(*a.T) * np.hypot(*b.T) + 1e-12)
    ang = np.degrees(np.arccos(np.clip(cos, -1, 1)))
    return float(np.mean(np.minimum(np.abs(ang - 90), np.abs(ang - 180)) <= 5))
