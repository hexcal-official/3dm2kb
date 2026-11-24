"""Write an orthographic line drawing as SVG, with hidden lines removed.

Edges come from either the visible union outline in the depth buffer (default)
or the triangle mesh edges, with occluded silhouettes of behind-parts drawn
dashed.  Lines and dimensions describe model geometry only; a drawing never
asserts a shipping specification.
"""

from __future__ import annotations

import html
import math
from pathlib import Path

from .render import CAPTION, camera
from .tessellate import triangles

VIEWS = ("front", "side", "plan", "iso")
SAMPLES = 12
UNCERTAIN = ("Hidden-line removal samples the depth buffer, so a surface seen at a "
             "grazing angle can lose or keep a line.")
_UNIT_SHORT = {
    "Millimeters": "mm",
    "Centimeters": "cm",
    "Meters": "m",
    "Inches": "in",
    "Feet": "ft",
}
_SCALE_STEPS = (1.0, 2.0, 5.0, 10.0, 20.0, 50.0, 100.0, 200.0, 500.0, 1000.0, 2000.0, 5000.0)


def _merge(starts, ends, kinds, *, angle_tolerance: float = 1.5,
           offset_tolerance: float = 0.6, gap: float = 0.8):
    """Collapse collinear, overlapping and duplicated screen-space segments."""
    import numpy as np

    if not len(starts):
        return starts, ends, kinds
    direction = ends - starts
    length = np.linalg.norm(direction, axis=1)
    keep = length > 1e-9
    starts, ends, kinds = starts[keep], ends[keep], kinds[keep]
    direction, length = direction[keep], length[keep]
    if not len(starts):
        return starts, ends, kinds
    unit = direction / length[:, None]
    angle = np.degrees(np.arctan2(unit[:, 1], unit[:, 0]))
    flip = (unit[:, 1] < -1e-9) | ((np.abs(unit[:, 1]) <= 1e-9) & (unit[:, 0] < 0))
    unit = np.where(flip[:, None], -unit, unit)
    angle = np.where(flip, angle + 180.0, angle)
    offset = unit[:, 0] * starts[:, 1] - unit[:, 1] * starts[:, 0]
    order = np.lexsort((offset, angle))
    angle, offset, unit, starts, ends, kinds = (angle[order], offset[order], unit[order],
                                                starts[order], ends[order], kinds[order])
    groups: list = []
    current: list = []
    for index in range(len(angle)):
        if current:
            first = current[0]
            if (abs(angle[index] - angle[first]) > angle_tolerance
                    or abs(offset[index] - offset[first]) > offset_tolerance):
                groups.append(np.array(current))
                current = []
        current.append(index)
    if current:
        groups.append(np.array(current))
    out_start, out_end, out_kind = [], [], []
    for group in groups:
        axis_vector = unit[group[0]]
        origin = offset[group[0]] * np.array([-axis_vector[1], axis_vector[0]])
        lo = np.minimum(starts[group] @ axis_vector, ends[group] @ axis_vector)
        hi = np.maximum(starts[group] @ axis_vector, ends[group] @ axis_vector)
        order_in = np.argsort(lo)
        lo, hi, kind = lo[order_in], hi[order_in], kinds[group][order_in]
        run_lo, run_hi = lo[0], hi[0]
        run_kind = kind[0]
        for index in range(1, len(lo)):
            if lo[index] <= run_hi + gap:
                run_hi = max(run_hi, hi[index])
                run_kind = max(run_kind, kind[index])
                continue
            out_start.append(origin + axis_vector * run_lo)
            out_end.append(origin + axis_vector * run_hi)
            out_kind.append(run_kind)
            run_lo, run_hi, run_kind = lo[index], hi[index], kind[index]
        out_start.append(origin + axis_vector * run_lo)
        out_end.append(origin + axis_vector * run_hi)
        out_kind.append(run_kind)
    return (np.array(out_start), np.array(out_end),
            np.array(out_kind, dtype=np.int8))


def _path(starts, ends) -> str:
    return " ".join(f"M{x0:.1f} {y0:.1f}L{x1:.1f} {y1:.1f}"
                    for (x0, y0), (x1, y1) in zip(starts.round(1), ends.round(1), strict=True))


def _slug(text: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in text).strip("-")
    return (cleaned or "drawing")[:48]


def _target(out_dir: Path, stem: str) -> Path:
    candidate = out_dir / f"{stem}.svg"
    index = 2
    while candidate.exists():
        candidate = out_dir / f"{stem}-{index}.svg"
        index += 1
    return candidate


def _edges(xyz, direction, min_angle_degrees: float, *, surfaces=None, objects=None,
           small_objects=None):
    """Project triangles and keep the edges a drawing should show."""
    import numpy as np

    normals = np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    lengths[lengths == 0] = 1.0
    normals = normals / lengths[:, None]
    facing = normals @ np.array(direction) > 0

    quantized = np.round(xyz.reshape(-1, 3) / 0.05)
    _, first_index, inverse = np.unique(quantized, axis=0, return_index=True,
                                        return_inverse=True)
    tri = inverse.reshape(-1, 3)
    corner = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])
    face = np.tile(np.arange(len(tri)), 3)
    pair = np.sort(corner, axis=1)
    key = pair[:, 0].astype(np.int64) * (inverse.max() + 1) + pair[:, 1]
    order = np.argsort(key, kind="stable")
    key, corner, face = key[order], corner[order], face[order]
    uniq, start, counts = np.unique(key, return_index=True, return_counts=True)

    keep = np.zeros(len(uniq), dtype=bool)
    outline = np.zeros(len(uniq), dtype=bool)
    first = face[start]
    single = counts == 1
    keep[single] = facing[first[single]]
    outline[single] = True
    shared = counts >= 2
    if shared.any():
        slots = np.flatnonzero(shared)
        a, b = face[start[slots]], face[start[slots] + 1]
        fa, fb = facing[a], facing[b]
        silhouette = fa != fb
        both_front = fa & fb
        cosine = np.abs((normals[a] * normals[b]).sum(axis=1))
        crease = both_front & (cosine < math.cos(math.radians(min_angle_degrees)))
        if surfaces is not None and objects is not None:
            same_surface = (surfaces[a] == surfaces[b]) & (objects[a] == objects[b])
            crease &= ~same_surface
        if small_objects is not None and objects is not None:
            crease &= ~small_objects[objects[a]]
        keep[slots] = silhouette | crease
        outline[slots] = silhouette

    ids = uniq[keep]
    return ids, first_index[corner[start][keep]], outline[keep].astype(np.int8)


def _detail_dimensions(tri_u, tri_v, objects, size_u, size_v):
    """Second dimension chain: the floor footprint and the panel above it."""
    import numpy as np

    lo_v = float(np.min(tri_v))
    band = tri_v <= lo_v + 0.1 * size_v
    found = {"span": None, "panel": None}
    if bool(band.any()):
        uu = tri_u[band]
        span = float(uu.max() - uu.min())
        if 0.3 * size_u <= span < 0.995 * size_u:
            found["span"] = (span, float(uu.min()), float(uu.max()))
    panel = None
    for index in np.unique(objects):
        mask = objects == index
        uu = tri_u[mask]
        vv = tri_v[mask]
        width = float(uu.max() - uu.min())
        height = float(vv.max() - vv.min())
        if (width >= 0.5 * size_u and height <= max(40.0, 0.05 * size_v)
                and vv.min() > lo_v + 0.2 * size_v):
            if panel is None or vv.min() > panel[1]:
                panel = (height, float(vv.min()))
    found["panel"] = panel
    return found


def _depth_buffer(xyz, order, px, py, width, height):
    import numpy as np

    depth = xyz @ np.array(order["direction"])
    zbuffer = np.full((height, width), -np.inf)
    if not len(px):
        return zbuffer, depth
    area = np.abs((px[:, 1] - px[:, 0]) * (py[:, 2] - py[:, 0])
                  - (px[:, 2] - px[:, 0]) * (py[:, 1] - py[:, 0])) / 2.0
    lo_xs = np.maximum(np.floor(px.min(axis=1)).astype(np.int64), 0)
    hi_xs = np.minimum(np.ceil(px.max(axis=1)).astype(np.int64), width - 1)
    lo_ys = np.maximum(np.floor(py.min(axis=1)).astype(np.int64), 0)
    hi_ys = np.minimum(np.ceil(py.max(axis=1)).astype(np.int64), height - 1)
    active = (area >= 0.25) & (lo_xs <= hi_xs) & (lo_ys <= hi_ys)
    for index in np.nonzero(active)[0]:
        x0, x1, x2 = px[index]
        y0, y1, y2 = py[index]
        lo_x = int(lo_xs[index])
        hi_x = int(hi_xs[index])
        lo_y = int(lo_ys[index])
        hi_y = int(hi_ys[index])
        denominator = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(denominator) < 1e-12:
            continue
        gx = np.arange(lo_x, hi_x + 1) + 0.5
        gy = np.arange(lo_y, hi_y + 1)[:, None] + 0.5
        w0 = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) / denominator
        w1 = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) / denominator
        inside = (w0 >= 0) & (w1 >= 0) & (w0 + w1 <= 1)
        if not inside.any():
            continue
        z = (w0 * depth[index, 0] + w1 * depth[index, 1]
             + (1.0 - w0 - w1) * depth[index, 2])
        window = zbuffer[lo_y:hi_y + 1, lo_x:hi_x + 1]
        window[inside] = np.maximum(window[inside], z[inside])
    return zbuffer, depth


def _simplify(points, tolerance):
    """Ramer-Douglas-Peucker on a polyline, iteratively (no recursion limit)."""
    import numpy as np

    points = np.asarray(points, dtype=float)
    if len(points) < 3:
        return points
    keep = np.zeros(len(points), dtype=bool)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        first, last = stack.pop()
        if last <= first + 1:
            continue
        chunk = points[first + 1:last]
        a, b = points[first], points[last]
        span = b - a
        length = float(np.hypot(*span))
        if length < 1e-9:
            distance = np.hypot(*(chunk - a).T)
        else:
            distance = np.abs(span[0] * (chunk[:, 1] - a[1])
                              - span[1] * (chunk[:, 0] - a[0])) / length
        worst = int(np.argmax(distance))
        if distance[worst] > tolerance:
            index = first + 1 + worst
            keep[index] = True
            stack.append((first, index))
            stack.append((index, last))
    return points[keep]


def _rotate_closed_to_corner(points: list) -> list:
    """Rotate a closed loop so simplification starts on a corner, not mid-edge."""
    ring = points[:-1]
    n = len(ring)
    if n < 3:
        return points
    for i in range(n):
        a = ring[(i - 1) % n]
        b = ring[i]
        c = ring[(i + 1) % n]
        dx1, dy1 = b[0] - a[0], b[1] - a[1]
        dx2, dy2 = c[0] - b[0], c[1] - b[1]
        if abs(dx1 * dy2 - dy1 * dx2) > 1e-6:
            rotated = ring[i:] + ring[:i]
            return [*rotated, rotated[0]]
    return points


def _chain(starts, ends, tolerance=0.75):
    """Stitch undirected grid boundary edges into continuous polylines and loops."""
    import numpy as np

    if not len(starts):
        return []

    def key(point):
        return (round(float(point[0]), 2), round(float(point[1]), 2))

    adj: dict[tuple[float, float], list[tuple[int, tuple[float, float], object]]] = {}
    for index in range(len(starts)):
        ks = key(starts[index])
        ke = key(ends[index])
        adj.setdefault(ks, []).append((index, ke, ends[index]))
        adj.setdefault(ke, []).append((index, ks, starts[index]))

    def pick_next(curr_k, prev_pt, curr_pt, used):
        cands = [(idx, nxt_k, nxt_pt) for idx, nxt_k, nxt_pt in adj.get(curr_k, ())
                 if not used[idx]]
        if not cands:
            return None
        if len(cands) == 1 or prev_pt is None:
            return cands[0]
        dx, dy = float(curr_pt[0] - prev_pt[0]), float(curr_pt[1] - prev_pt[1])
        norm = math.hypot(dx, dy)
        if norm < 1e-9:
            return cands[0]
        ux, uy = dx / norm, dy / norm
        best = cands[0]
        best_dot = -2.0
        for cand in cands:
            nx, ny = float(cand[2][0] - curr_pt[0]), float(cand[2][1] - curr_pt[1])
            n_len = math.hypot(nx, ny)
            dot = (ux * nx + uy * ny) / max(n_len, 1e-9)
            if dot > best_dot:
                best_dot = dot
                best = cand
        return best

    used = np.zeros(len(starts), dtype=bool)
    chains = []
    for seed in range(len(starts)):
        if used[seed]:
            continue
        used[seed] = True
        points = [starts[seed], ends[seed]]
        # Walk forward.
        while True:
            picked = pick_next(key(points[-1]), points[-2], points[-1], used)
            if picked is None:
                break
            used[picked[0]] = True
            points.append(picked[2])
        # Walk backward if not closed.
        if key(points[0]) != key(points[-1]):
            while True:
                picked = pick_next(key(points[0]), points[1], points[0], used)
                if picked is None:
                    break
                used[picked[0]] = True
                points.insert(0, picked[2])
        if key(points[0]) == key(points[-1]) and len(points) >= 4:
            points = _rotate_closed_to_corner(points)
        chains.append(_simplify(np.array(points), tolerance))
    return [chain for chain in chains if len(chain) >= 2]


def _trace_outline(zbuffer, tolerance, min_length=0.0, *, simplify_tolerance: float = 0.75):
    """Trace the outline of whatever the depth buffer sees."""
    import numpy as np

    seen = np.isfinite(zbuffer)
    depth = np.where(seen, zbuffer, 0.0)
    vertical = (seen[:, :-1] != seen[:, 1:]) | (
        np.abs(depth[:, :-1] - depth[:, 1:]) > tolerance)
    vertical &= seen[:, :-1] | seen[:, 1:]
    horizontal = (seen[:-1, :] != seen[1:, :]) | (
        np.abs(depth[:-1, :] - depth[1:, :]) > tolerance)
    horizontal &= seen[:-1, :] | seen[1:, :]

    ys, xs = np.nonzero(vertical)
    starts = np.stack([xs + 1.0, ys], axis=1)
    ends = np.stack([xs + 1.0, ys + 1.0], axis=1)
    ys, xs = np.nonzero(horizontal)
    starts = np.concatenate([starts, np.stack([xs, ys + 1.0], axis=1)])
    ends = np.concatenate([ends, np.stack([xs + 1.0, ys + 1.0], axis=1)])
    chains = _chain(starts, ends, tolerance=simplify_tolerance)
    if min_length:
        kept = []
        for chain in chains:
            length = float(np.sum(np.hypot(*np.diff(chain, axis=0).T)))
            if length >= min_length:
                kept.append(chain)
        chains = kept
    return chains


def _resample_chain(chain, step: float = 1.5):
    """Densify polyline segments so partial occlusion is detected mid-edge."""
    import numpy as np

    pts = [chain[0]]
    for a, b in zip(chain[:-1], chain[1:], strict=True):
        seg = math.hypot(float(b[0] - a[0]), float(b[1] - a[1]))
        n = max(1, int(math.ceil(seg / step)))
        for k in range(1, n + 1):
            t = k / n
            pts.append((a[0] * (1.0 - t) + b[0] * t, a[1] * (1.0 - t) + b[1] * t))
    return np.asarray(pts, dtype=float)


def _hidden_chains(xyz, objects, order, px, py, width, height, zbuffer, tolerance,
                   relief, min_chain_px):
    """Split each object's contour into its occluded (hidden) spans."""
    import numpy as np

    hidden = []
    for index in np.unique(objects):
        mask = objects == index
        if int(np.count_nonzero(mask)) < 2:
            continue
        own, _ = _depth_buffer(xyz[mask], order, px[mask], py[mask], width, height)
        for chain in _trace_outline(own, relief, max(6.0, min_chain_px * 0.5), simplify_tolerance=0.4):
            pts = _resample_chain(chain, step=1.5)
            closed = (len(pts) >= 4
                      and math.hypot(pts[0, 0] - pts[-1, 0], pts[0, 1] - pts[-1, 1]) <= 1.0)
            occluded = np.zeros(len(pts), dtype=bool)
            for idx, (x, y) in enumerate(pts):
                # Contour edges lie on pixel borders, so sample the 2x2 pixels
                # straddling (x, y) where `own` is finite (inside this object).
                x0 = max(int(math.floor(x - 0.5)), 0)
                x1 = min(int(math.floor(x + 0.5)), width - 1)
                y0 = max(int(math.floor(y - 0.5)), 0)
                y1 = min(int(math.floor(y + 0.5)), height - 1)
                own_patch = own[y0:y1 + 1, x0:x1 + 1]
                valid = np.isfinite(own_patch)
                if not valid.any():
                    continue
                front_patch = zbuffer[y0:y1 + 1, x0:x1 + 1]
                front_valid = front_patch[valid]
                finite_front = front_valid[np.isfinite(front_valid)]
                if not len(finite_front):
                    continue
                own_val = float(own_patch[valid].max())
                front_val = float(finite_front.min())
                if front_val > own_val + tolerance:
                    occluded[idx] = True

            if not occluded.any():
                continue
            if occluded.all():
                sub_chains = [chain]
            else:
                if closed and occluded[0] and occluded[-1]:
                    first_vis = int(np.flatnonzero(~occluded)[0])
                    pts = np.concatenate([pts[first_vis:-1], pts[:first_vis + 1]], axis=0)
                    occluded = np.concatenate([occluded[first_vis:-1], occluded[:first_vis + 1]])
                sub_chains = []
                for start_i, end_i in _runs(occluded):
                    if end_i <= start_i:
                        continue
                    sub_chains.append(_simplify(pts[start_i:end_i + 1], 0.75))

            for sub in sub_chains:
                if len(sub) < 2:
                    continue
                length = float(np.sum(np.hypot(*np.diff(sub, axis=0).T)))
                if length >= min_chain_px:
                    hidden.append(sub)
    return hidden


def _drop_near_visible(hidden, visible, tolerance=3.0):
    """Drop hidden chains that only repeat an edge already drawn solid."""
    if not hidden or not visible:
        return hidden
    occupied = set()
    for chain in visible:
        pts = _resample_chain(chain, step=tolerance)
        for x, y in pts:
            occupied.add((int(round(x / tolerance)), int(round(y / tolerance))))
    kept = []
    for chain in hidden:
        pts = _resample_chain(chain, step=tolerance)
        near = sum(1 for x, y in pts
                   if (int(round(x / tolerance)), int(round(y / tolerance))) in occupied)
        if near / max(len(pts), 1) < 0.25:
            kept.append(chain)
    return kept


def _visible_runs(starts, ends, depths, zbuffer, tolerance, samples=SAMPLES):
    """Return, per segment, a boolean matrix of samples that are not occluded."""
    import numpy as np

    ts = np.linspace(0.0, 1.0, samples)
    xs = starts[:, 0][:, None] * (1 - ts) + ends[:, 0][:, None] * ts
    ys = starts[:, 1][:, None] * (1 - ts) + ends[:, 1][:, None] * ts
    zs = depths[:, 0][:, None] * (1 - ts) + depths[:, 1][:, None] * ts
    tol = tolerance
    height, width = zbuffer.shape
    ix = np.clip(xs.astype(np.int64), 0, width - 1)
    iy = np.clip(ys.astype(np.int64), 0, height - 1)
    return zbuffer[iy, ix] > zs + tol


def _runs(mask):
    """Index ranges (inclusive) where a 1-D boolean mask is true."""
    import numpy as np

    jumps = np.flatnonzero(np.diff(np.r_[0, mask.astype(np.int8), 0]))
    return list(zip(jumps[::2], jumps[1::2] - 1, strict=True))


def _choose_scale_bar(scale: float, available_w: float) -> float:
    target = min(140.0, max(50.0, 0.15 * available_w))
    in_range = [c for c in _SCALE_STEPS if 40.0 <= c * scale <= min(280.0, 0.35 * available_w)]
    pool = in_range or list(_SCALE_STEPS)
    return min(pool, key=lambda c: abs(c * scale - target))


def write_drawing(model, *, view: str = "front", object_ids: list[str] | None = None,
                  layer_path: str | None = None, product: str | None = None,
                  width: int = 1600, height: int = 1200, min_angle: float = 20.0,
                  curve_samples: int = 8, uv_steps: int = 4, out_dir: Path,
                  clip: dict | None = None, hide_objects: list[str] | None = None,
                  small_part_mm: float = 20.0,
                  min_feature_px: float = 1.5, min_object_mm: float = 20.0,
                  min_part_mm: float = 6.0, mode: str = "outline",
                  relief_px: float = 3.0, min_chain_px: float = 9.0,
                  supersample: int = 2, annotate: bool = True, detail: bool = True,
                  show_hidden: bool = True, hidden_min_px: float = 20.0) -> dict:
    if view not in VIEWS:
        raise ValueError(f"view must be one of {', '.join(VIEWS)}.")
    if mode not in ("outline", "edges"):
        raise ValueError('mode must be "outline" or "edges".')
    if not 1 <= supersample <= 3:
        raise ValueError("supersample must be between 1 and 3.")
    if not 400 <= width <= 5000 or not 300 <= height <= 5000:
        raise ValueError("width and height must be between 400x300 and 5000x5000 pixels.")
    if product is not None:
        from .products import resolve
        selection = resolve(model, product=product)
        layer_path = selection["layer_path"]

    mesh = triangles(
        model, object_ids=object_ids, layer_path=layer_path,
        curve_samples=curve_samples, uv_steps=uv_steps,
        hide_objects=hide_objects,
        min_object_mm=min_object_mm,
        min_part_mm=min_part_mm,
    )
    if not mesh["triangle_count"]:
        raise ValueError("Selection produced no triangles; nothing to draw.")
    import numpy as np

    xyz = np.frombuffer(mesh["xyz"], dtype=np.float32).reshape(-1, 3, 3).astype(np.float64)
    surfaces = np.frombuffer(mesh["surfaces"], dtype=np.int32) if mesh.get("surfaces") else None
    objects = np.frombuffer(mesh["objects"], dtype=np.int32) if mesh.get("objects") else None
    members = np.frombuffer(mesh["members"], dtype=np.int32) if mesh.get("members") else None
    spans = [float(np.ptp(xyz[g["first_triangle"]:g["first_triangle"] + g["triangle_count"]]
                          .reshape(-1, 3), axis=0).max())
             if g["triangle_count"] else 0.0 for g in mesh["groups"]]
    small = np.array([span < small_part_mm for span in spans], dtype=bool)

    if clip is not None:
        for key in ("min", "max"):
            if key not in clip or len(clip[key]) != 3:
                raise ValueError("clip needs min and max as three-number XYZ lists.")
        low = np.array(clip["min"], dtype=np.float64)
        high = np.array(clip["max"], dtype=np.float64)
        if np.any(low > high):
            raise ValueError("clip min must not exceed clip max on any axis.")
        keep_clip = np.all((xyz >= low) & (xyz <= high), axis=2).all(axis=1)
        if not keep_clip.any():
            raise ValueError("clip removed all geometry; nothing to draw.")
        xyz = xyz[keep_clip]
        if surfaces is not None:
            surfaces = surfaces[keep_clip]
        if objects is not None:
            objects = objects[keep_clip]
        if members is not None:
            members = members[keep_clip]

    order = camera(view, None, None)
    flat = xyz.reshape(-1, 3)
    u = flat @ np.array(order["right"])
    v = flat @ np.array(order["up"])
    depth = flat @ np.array(order["direction"])

    pad_left, pad_right, pad_top, pad_bottom = 120, 52, 78, 132
    span_u, span_v = float(u.max() - u.min()), float(v.max() - v.min())
    if span_u <= 0 and span_v <= 0:
        raise ValueError("Selection has no extent from this view.")
    available_w = max(width - pad_left - pad_right, 1)
    available_h = max(height - pad_top - pad_bottom, 1)
    scale = min(available_w / max(span_u, 1e-9), available_h / max(span_v, 1e-9))
    slack_x = (available_w - span_u * scale) / 2.0
    slack_y = (available_h - span_v * scale) / 2.0

    def to_px(values_u, values_v):
        x = pad_left + slack_x + (values_u - u.min()) * scale
        y = pad_top + slack_y + (v.max() - values_v) * scale
        return x, y

    px, py = to_px(u, v)
    zbuffer, _ = _depth_buffer(xyz, order, px.reshape(-1, 3), py.reshape(-1, 3), width, height)

    tolerance = 1.2 / scale
    candidate_edges = 0
    hidden_path = ""
    hidden_count = 0
    if mode == "outline":
        ss = supersample
        if ss > 1:
            zbuffer_ss, _ = _depth_buffer(xyz, order, (px * ss).reshape(-1, 3),
                                          (py * ss).reshape(-1, 3), width * ss, height * ss)
            chains = _trace_outline(zbuffer_ss, relief_px / scale, min_chain_px * ss)
            chains = [[(x / ss, y / ss) for x, y in chain] for chain in chains]
        else:
            chains = _trace_outline(zbuffer, relief_px / scale, min_chain_px)
        line_count = int(sum(len(chain) - 1 for chain in chains))
        chain_count = len(chains)
        if show_hidden and objects is not None:
            hidden = _hidden_chains(xyz, objects, order, px.reshape(-1, 3),
                                    py.reshape(-1, 3), width, height, zbuffer,
                                    tolerance, relief_px / scale, hidden_min_px)
            hidden = _drop_near_visible(hidden, chains)
            hidden_count = len(hidden)
            hidden_path = " ".join(
                f"M{chain[0][0]:.1f} {chain[0][1]:.1f}"
                + "".join(f"L{x:.1f} {y:.1f}" for x, y in chain[1:])
                for chain in hidden)
        outline_path = " ".join(
            f"M{chain[0][0]:.1f} {chain[0][1]:.1f}"
            + "".join(f"L{x:.1f} {y:.1f}" for x, y in chain[1:])
            for chain in chains)
        crease_path = ""
    else:
        ids, segments, kinds = _edges(xyz, order["direction"], min_angle, surfaces=surfaces,
                                      objects=objects, small_objects=small)
        candidate_edges = int(len(ids))
        starts_2d = np.stack([px[segments[:, 0]], py[segments[:, 0]]], axis=1)
        ends_2d = np.stack([px[segments[:, 1]], py[segments[:, 1]]], axis=1)
        keep_seg = np.linalg.norm(ends_2d - starts_2d, axis=1) >= 0.7
        starts_2d, ends_2d = starts_2d[keep_seg], ends_2d[keep_seg]
        seg_depth = np.stack([depth[segments[keep_seg, 0]], depth[segments[keep_seg, 1]]], axis=1)
        occluded = _visible_runs(starts_2d, ends_2d, seg_depth, zbuffer, tolerance)
        visible = ~occluded

        padded = np.zeros((len(visible), SAMPLES + 2), dtype=np.int8)
        padded[:, 1:-1] = visible
        edges = np.diff(padded, axis=1)
        rows, run_starts = np.nonzero(edges == 1)
        _, run_ends = np.nonzero(edges == -1)
        ts = np.linspace(0.0, 1.0, SAMPLES)
        t0 = ts[run_starts][:, None]
        t1 = ts[run_ends - 1][:, None]
        a0 = starts_2d[rows] * (1 - t0) + ends_2d[rows] * t0
        a1 = starts_2d[rows] * (1 - t1) + ends_2d[rows] * t1
        lengths = np.linalg.norm(a1 - a0, axis=1)
        keep_run = lengths >= max(0.8, min_feature_px)
        a0, a1 = a0[keep_run], a1[keep_run]
        run_kind = kinds[keep_seg][rows][keep_run]
        a0, a1, run_kind = _merge(a0, a1, run_kind)
        line_count = int(len(a0))
        chain_count = line_count
        outline_path = _path(a0[run_kind == 1], a1[run_kind == 1])
        crease_path = _path(a0[run_kind == 0], a1[run_kind == 0])

    label = product or layer_path or "selection"
    units = mesh["units"]
    unit_short = _UNIT_SHORT.get(units, units)
    dimensions = []
    derived: dict = {}
    measured = None
    if view in {"front", "side", "plan"}:
        if clip is not None:
            dim_u, dim_v = span_u, span_v
            derived["dimension_source"] = "clipped_view_geometry"
        elif hide_objects:
            kept_ids = [g["object_id"] for g in mesh["groups"] if g["triangle_count"] > 0]
            if kept_ids:
                if len(kept_ids) <= 100:
                    measured = model.measure(object_ids=kept_ids)
                    size = measured["size_xyz"]
                else:
                    lo_b = [math.inf, math.inf, math.inf]
                    hi_b = [-math.inf, -math.inf, -math.inf]
                    for oid in kept_ids:
                        try:
                            b = model.bounds(oid)
                        except ValueError:
                            continue
                        lo_b = [min(a, c) for a, c in zip(lo_b, b["min"], strict=True)]
                        hi_b = [max(a, c) for a, c in zip(hi_b, b["max"], strict=True)]
                    size = [b - a for a, b in zip(lo_b, hi_b, strict=True)]
                dim_u, dim_v = {"front": (size[0], size[2]), "plan": (size[0], size[1]),
                                "side": (size[1], size[2])}[view]
                derived["dimension_source"] = "cad_bounds_excluding_hidden"
            else:
                dim_u, dim_v = span_u, span_v
        else:
            try:
                measured = model.measure(object_ids=object_ids, layer_path=layer_path)
            except (ValueError, TypeError):
                measured = None
            if measured is not None:
                size = measured["size_xyz"]
                dim_u, dim_v = {"front": (size[0], size[2]), "plan": (size[0], size[1]),
                                "side": (size[1], size[2])}[view]
            else:
                dim_u, dim_v = None, None

        if dim_u is not None and dim_v is not None:
            x0, y_bottom = to_px(u.min(), v.min())
            x1, _ = to_px(u.max(), v.min())
            _, y_top = to_px(u.min(), v.max())
            offset = 52
            y_dim = y_bottom + offset
            dimensions.append((x0, y_dim, x1, y_dim, f"{dim_u:.1f}", offset))
            x_dim = x0 - offset
            dimensions.append((x_dim, y_bottom, x_dim, y_top, f"{dim_v:.1f}", offset))
            if detail and view == "front" and objects is not None:
                detail_parts = _detail_dimensions(
                    u.reshape(-1, 3), v.reshape(-1, 3), objects, dim_u, dim_v)
                base = detail_parts["span"]
                if base is not None:
                    extra = 104
                    xa, y = to_px(base[1], v.min())
                    xb, _ = to_px(base[2], v.min())
                    dimensions.append((xa, y + extra, xb, y + extra, f"{base[0]:.1f}", extra))
                    derived["footprint_span"] = round(base[0], 1)
                under = detail_parts["panel"]
                if under is not None:
                    derived["largest_flat_panel_thickness"] = round(under[0], 1)
                    derived["clearance_above_lowest_geometry"] = round(
                        under[1] - float(v.min()), 1)

    dim_svg = []
    dim_text_style = ('fill="#2f6bb3" font-family="Hiragino Sans GB, PingFang SC, sans-serif" '
                      'font-size="16" stroke="none"')
    for x0, y0, x1, y1, text, offset in dimensions:
        safe_text = html.escape(text, quote=True)
        if abs(y1 - y0) < 1:
            for x in (x0, x1):
                dim_svg.append(f'<line x1="{x:.1f}" y1="{y0 - offset + 6:.1f}" '
                               f'x2="{x:.1f}" y2="{y0 + 6:.1f}"/>')
            dim_svg.append(f'<text x="{(x0 + x1) / 2:.1f}" y="{y0 - 9:.1f}" '
                           f'text-anchor="middle" {dim_text_style}>{safe_text}</text>')
        else:
            for y in (y0, y1):
                dim_svg.append(f'<line x1="{x0 - 6:.1f}" y1="{y:.1f}" '
                               f'x2="{x0 + offset - 6:.1f}" y2="{y:.1f}"/>')
            dim_svg.append(f'<text x="{x0 - 9:.1f}" y="{(y0 + y1) / 2:.1f}" '
                           f'text-anchor="end" dominant-baseline="middle" '
                           f'{dim_text_style}>{safe_text}</text>')
        dim_svg.append(f'<line x1="{x0:.1f}" y1="{y0:.1f}" x2="{x1:.1f}" y2="{y1:.1f}"/>')
        for x, y in ((x0, y0), (x1, y1)):
            dim_svg.append(f'<line x1="{x - 5:.1f}" y1="{y - 5:.1f}" '
                           f'x2="{x + 5:.1f}" y2="{y + 5:.1f}"/>')

    title = CAPTION.format(name="drawing", view=view, units=units)
    if mode == "outline":
        caption = (f"{title} - {mesh['triangle_count']} triangles, {chain_count} contour "
                   f"chains traced at {supersample}x")
    else:
        caption = (f"{title} - {mesh['triangle_count']} triangles, {line_count} visible "
                   f"segments, hidden-line removal by depth sampling")

    scale_svg = ""
    caption_svg = ""
    title_svg = ""
    if annotate:
        safe_label = html.escape(label, quote=True)
        safe_caption = html.escape(caption, quote=True)
        title_svg = (f'<g fill="#2f6bb3" font-family="Hiragino Sans GB, PingFang SC, '
                     f'sans-serif" font-size="20"><text x="{width / 2:.0f}" y="46" '
                     f'text-anchor="middle">{safe_label} - {html.escape(view, quote=True)}</text></g>')
        bar_units = _choose_scale_bar(scale, available_w)
        bar_px = bar_units * scale
        bar_y = height - 62.0
        bar_x = pad_left - 60
        scale_label = html.escape(f"{bar_units:g} {unit_short}", quote=True)
        scale_svg = (f'<line x1="{bar_x:.1f}" y1="{bar_y:.1f}" x2="{bar_x + bar_px:.1f}" '
                     f'y2="{bar_y:.1f}"/><line x1="{bar_x:.1f}" y1="{bar_y - 6:.1f}" '
                     f'x2="{bar_x:.1f}" y2="{bar_y + 6:.1f}"/>'
                     f'<line x1="{bar_x + bar_px:.1f}" y1="{bar_y - 6:.1f}" '
                     f'x2="{bar_x + bar_px:.1f}" y2="{bar_y + 6:.1f}"/>'
                     f'<text x="{bar_x:.1f}" y="{bar_y + 22:.1f}" '
                     f'fill="#2f6bb3" font-family="Hiragino Sans GB, PingFang SC, sans-serif" '
                     f'font-size="15" stroke="none">{scale_label}</text>')
        caption_svg = (f'<g fill="#4a5568" font-family="Hiragino Sans GB, PingFang SC, '
                       f'sans-serif" font-size="15"><text x="{pad_left - 45}" '
                       f'y="{height - 22}">{safe_caption}</text></g>')

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" \
viewBox="0 0 {width} {height}">
<rect width="{width}" height="{height}" fill="#ffffff"/>
<g fill="none" stroke="#1f2933" stroke-linecap="round">
<path class="edge outline" stroke-width="1.1" d="{outline_path}"/>
<path class="edge crease" stroke-width="0.55" d="{crease_path}"/>
<path class="edge hidden" stroke-width="0.75" stroke-dasharray="12 5" d="{hidden_path}"/>
</g>
<g fill="none" stroke="#2f6bb3" stroke-width="0.9">{''.join(dim_svg)}{scale_svg}</g>
{title_svg}
{caption_svg}
</svg>
"""
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = _slug(f"{Path(model.source()['file']).stem}-{product or layer_path or 'selection'}"
                 f"-{view}")
    target = _target(out_dir, stem)
    target.write_text(svg, encoding="utf-8")
    output = target.relative_to(model.path.parent) if target.is_relative_to(
        model.path.parent) else target

    if clip is not None:
        arr_xyz = xyz.reshape(-1, 3)
        bbox = {
            "min": [round(float(v), 3) for v in arr_xyz.min(axis=0).tolist()],
            "max": [round(float(v), 3) for v in arr_xyz.max(axis=0).tolist()],
        }
    else:
        bbox = mesh["bbox"]

    return {"output": output.as_posix(), "format": "svg", "bytes": target.stat().st_size,
            "view": order, "width": width, "height": height,
            "triangle_count": int(len(xyz)), "edge_count": int(candidate_edges),
            "visible_segments": line_count, "chain_count": chain_count,
            "hidden_chain_count": hidden_count, "units": units,
            "bbox": bbox, "dimensions": [d[4] for d in dimensions],
            "derived_dimensions": derived,
            "scale_mm_per_px": round(1.0 / scale, 4),
            "method": ("orthographic_outline_traced_from_the_depth_buffer"
                       if mode == "outline" else
                       "orthographic_edges_with_depth_sampled_hidden_line_removal"),
            "caveats": [*mesh["caveats"], UNCERTAIN],
            "note": "Line art and dimensions describe model geometry; they are not a "
                    "verified specification, and no tolerances or fits are implied."}
