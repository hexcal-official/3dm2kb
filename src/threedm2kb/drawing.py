"""Write an orthographic line drawing as SVG, with hidden lines removed.

Edges come from the triangle soup: boundary edges of front-facing faces,
silhouettes where the facing of two neighbours differs, and creases between
two front-facing faces. A depth buffer then hides the parts of a segment that
sit behind other geometry, so a plan view does not read as an X-ray.

Lines and dimensions describe model geometry only; a drawing never asserts a
shipping specification, which is why the title block says so.
"""

from __future__ import annotations

import math
from pathlib import Path

from .render import CAPTION, camera
from .tessellate import triangles

VIEWS = ("front", "side", "plan", "iso")
SAMPLES = 12
UNCERTAIN = ("Hidden-line removal samples the depth buffer, so a surface seen at a "
             "grazing angle can lose or keep a line.")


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


def _edges(xyz, direction, min_angle_degrees: float):
    import numpy as np

    normals = np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0])
    lengths = np.linalg.norm(normals, axis=1)
    lengths[lengths == 0] = 1.0
    normals = normals / lengths[:, None]
    facing = normals @ np.array(direction) > 0

    quantized = np.round(xyz.reshape(-1, 3) / 0.05)
    # Welding returns ids local to the unique table; map them back to the flat
    # vertex array the projection indexes, or segments point at unrelated points.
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
    first = face[start]
    single = counts == 1
    keep[single] = facing[first[single]]
    shared = counts >= 2
    if shared.any():
        a, b = face[start[shared]], face[start[shared] + 1]
        fa, fb = facing[a], facing[b]
        silhouette = fa != fb
        both_front = fa & fb
        cosine = np.abs((normals[a] * normals[b]).sum(axis=1))
        crease = both_front & (cosine < math.cos(math.radians(min_angle_degrees)))
        keep[shared] = silhouette | crease

    ids = uniq[keep]
    return ids, first_index[corner[start][keep]]


def _depth_buffer(xyz, order, px, py, width, height):
    import numpy as np

    depth = xyz @ np.array(order["direction"])
    zbuffer = np.full((height, width), -np.inf)
    area = np.abs((px[:, 1] - px[:, 0]) * (py[:, 2] - py[:, 0])
                  - (px[:, 2] - px[:, 0]) * (py[:, 1] - py[:, 0])) / 2.0
    for index in np.nonzero(area >= 0.25)[0]:
        x0, x1, x2 = px[index]
        y0, y1, y2 = py[index]
        lo_x = max(int(min(x0, x1, x2)), 0)
        hi_x = min(int(max(x0, x1, x2)) + 1, width - 1)
        lo_y = max(int(min(y0, y1, y2)), 0)
        hi_y = min(int(max(y0, y1, y2)) + 1, height - 1)
        if lo_x > hi_x or lo_y > hi_y:
            continue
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


def write_drawing(model, *, view: str = "front", object_ids: list[str] | None = None,
                  layer_path: str | None = None, product: str | None = None,
                  width: int = 1600, height: int = 1200, min_angle: float = 20.0,
                  curve_samples: int = 8, uv_steps: int = 4, out_dir: Path,
                  clip: dict | None = None) -> dict:
    if view not in VIEWS:
        raise ValueError(f"view must be one of {', '.join(VIEWS)}.")
    if not 400 <= width <= 5000 or not 300 <= height <= 5000:
        raise ValueError("width and height must be between 400x300 and 5000x5000 pixels.")
    if product is not None:
        from .products import resolve
        selection = resolve(model, product=product)
        layer_path = selection["layer_path"]
    mesh = triangles(model, object_ids=object_ids, layer_path=layer_path,
                     curve_samples=curve_samples, uv_steps=uv_steps)
    if not mesh["triangle_count"]:
        raise ValueError("Selection produced no triangles; nothing to draw.")
    import numpy as np

    xyz = np.frombuffer(mesh["xyz"], dtype=np.float32).reshape(-1, 3, 3).astype(np.float64)
    if clip is not None:
        low = np.array(clip["min"], dtype=np.float64)
        high = np.array(clip["max"], dtype=np.float64)
        if np.any(low > high):
            raise ValueError("clip min must not exceed clip max on any axis.")
        xyz = xyz[np.all((xyz >= low) & (xyz <= high), axis=2).all(axis=1)]
        if not len(xyz):
            raise ValueError("clip removed all geometry; nothing to draw.")
    order = camera(view, None, None)
    ids, segments = _edges(xyz, order["direction"], min_angle)

    flat = xyz.reshape(-1, 3)
    u = flat @ np.array(order["right"])
    v = flat @ np.array(order["up"])
    depth = flat @ np.array(order["direction"])

    pad_left, pad_right, pad_top, pad_bottom = 110, 40, 70, 120
    span_u, span_v = float(u.max() - u.min()), float(v.max() - v.min())
    if span_u <= 0 and span_v <= 0:
        raise ValueError("Selection has no extent from this view.")
    scale = min((width - pad_left - pad_right) / max(span_u, 1e-9),
                (height - pad_top - pad_bottom) / max(span_v, 1e-9))

    def to_px(values_u, values_v):
        x = pad_left + (values_u - u.min()) * scale
        y = height - pad_bottom - (values_v - v.min()) * scale
        return x, y

    px, py = to_px(u, v)
    zbuffer, _ = _depth_buffer(xyz, order, px.reshape(-1, 3), py.reshape(-1, 3), width, height)

    # Tolerance is about one pixel of model space: a feature shallower than that
    # cannot be told apart from the surface it sits on at this resolution.
    tolerance = 1.2 / scale
    starts_2d = np.stack([px[segments[:, 0]], py[segments[:, 0]]], axis=1)
    ends_2d = np.stack([px[segments[:, 1]], py[segments[:, 1]]], axis=1)
    keep_seg = np.linalg.norm(ends_2d - starts_2d, axis=1) >= 0.7
    starts_2d, ends_2d = starts_2d[keep_seg], ends_2d[keep_seg]
    seg_depth = np.stack([depth[segments[keep_seg, 0]], depth[segments[keep_seg, 1]]], axis=1)
    hidden = _visible_runs(starts_2d, ends_2d, seg_depth, zbuffer, tolerance)
    visible = ~hidden

    padded = np.zeros((len(visible), SAMPLES + 2), dtype=np.int8)
    padded[:, 1:-1] = visible
    edges = np.diff(padded, axis=1)
    rows, run_starts = np.nonzero(edges == 1)
    _, run_ends = np.nonzero(edges == -1)
    ts = np.linspace(0.0, 1.0, SAMPLES)
    # A run starts at the first visible sample and ends at the last one, so the
    # closing edge of the mask sits one sample later than the run's end.
    t0 = ts[run_starts][:, None]
    t1 = ts[run_ends - 1][:, None]
    a0 = starts_2d[rows] * (1 - t0) + ends_2d[rows] * t0
    a1 = starts_2d[rows] * (1 - t1) + ends_2d[rows] * t1
    lengths = np.linalg.norm(a1 - a0, axis=1)
    keep_run = lengths >= 0.7
    paths = [f"M{x0:.1f} {y0:.1f}L{x1:.1f} {y1:.1f}"
             for x0, y0, x1, y1 in np.concatenate([a0[keep_run], a1[keep_run]], axis=1).round(1)]
    line_count = len(paths)

    label = product or layer_path or "selection"
    units = mesh["units"]
    dimensions = []
    if view in {"front", "side", "plan"}:
        dim_u = span_u
        dim_v = span_v
        x_left, _ = to_px(u.min(), v.min())
        _, y_bottom = to_px(u.min(), v.min())
        _, y_top = to_px(u.min(), v.max())
        dimensions.append((x_left, y_bottom + 55, width - pad_right, y_bottom + 55,
                           f"{dim_u:.1f}"))
        dimensions.append((x_left - 45, y_bottom, x_left - 45, y_top, f"{dim_v:.1f}"))

    body = "\n".join(paths)
    dim_svg = []
    for x0, y0, x1, y1, text in dimensions:
        dim_svg.append(f'<line x1="{x0:.1f}" y1="{y0:.1f}" x2="{x1:.1f}" y2="{y1:.1f}"/>')
        for x, y in ((x0, y0), (x1, y1)):
            dim_svg.append(f'<line x1="{x - 4:.1f}" y1="{y - 4:.1f}" '
                           f'x2="{x + 4:.1f}" y2="{y + 4:.1f}"/>')
        if abs(y1 - y0) < 1:
            dim_svg.append(f'<text x="{(x0 + x1) / 2:.1f}" y="{y0 - 8:.1f}" '
                           f'text-anchor="middle">{text}</text>')
        else:
            dim_svg.append(f'<text x="{x0 - 10:.1f}" y="{(y0 + y1) / 2:.1f}" '
                           f'text-anchor="end">{text}</text>')

    title = CAPTION.format(name="drawing", view=view, units=units)
    caption = (f"{title} - {mesh['triangle_count']} triangles, {line_count} visible "
               f"segments, hidden-line removal by depth sampling")
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" \
viewBox="0 0 {width} {height}">
<rect width="{width}" height="{height}" fill="#ffffff"/>
<path fill="none" stroke="#1f2933" stroke-width="0.9" stroke-linecap="round"
 d="{body}"/>
<g fill="none" stroke="#2f6bb3" stroke-width="0.9">{''.join(dim_svg)}</g>
<g fill="#2f6bb3" font-family="Hiragino Sans GB, PingFang SC, sans-serif" font-size="20">
<text x="{width / 2:.0f}" y="46" text-anchor="middle">{label} - {view}</text>
</g>
<g fill="#4a5568" font-family="Hiragino Sans GB, PingFang SC, sans-serif" font-size="15">
<text x="{pad_left - 45}" y="{height - 22}">{caption}</text>
</g>
</svg>
"""
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = _slug(f"{Path(model.source()['file']).stem}-{product or layer_path or 'selection'}"
                 f"-{view}")
    target = _target(out_dir, stem)
    target.write_text(svg, encoding="utf-8")
    output = target.relative_to(model.path.parent) if target.is_relative_to(
        model.path.parent) else target
    return {"output": output.as_posix(), "format": "svg", "bytes": target.stat().st_size,
            "view": order, "width": width, "height": height,
            "triangle_count": mesh["triangle_count"], "edge_count": int(len(ids)),
            "visible_segments": line_count, "units": units,
            "bbox": mesh["bbox"], "dimensions": [d[4] for d in dimensions],
            "method": "orthographic_edges_with_depth_sampled_hidden_line_removal",
            "caveats": [*mesh["caveats"], UNCERTAIN],
            "note": "Line art and dimensions describe model geometry; they are not a "
                    "verified specification, and no tolerances or fits are implied."}
