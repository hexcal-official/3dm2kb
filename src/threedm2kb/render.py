"""Render an orthographic view of tessellated geometry to a PNG.

This is a small z-buffer rasterizer, not a Rhino viewport capture: it shades the
triangles produced by `tessellate` with two fixed lights and flat colors per
product group. Colors are illustrative, so a rendered image never implies a
finish or a material, and the caption says it comes from model geometry.
"""

from __future__ import annotations

import math
from pathlib import Path

from .model import Model
from .tessellate import triangles

VIEWS = {
    # name: (direction the camera looks along, derived from azimuth/elevation)
    "iso": (33.0, 23.0),
    "front": (270.0, 0.0),
    "side": (0.0, 0.0),
    "plan": (270.0, 90.0),
}

PALETTE = [(96, 118, 145), (198, 121, 74), (72, 148, 138), (134, 110, 166),
           (186, 94, 90), (150, 150, 92), (104, 140, 96), (168, 128, 158)]

CAPTION = ("{name} - orthographic {view} - model geometry, not a verified "
          "specification - {units}")


def _unit(vector: tuple[float, float, float]) -> tuple[float, float, float]:
    length = math.sqrt(sum(v * v for v in vector))
    if length <= 1e-12:
        raise ValueError("Cannot build a camera from a zero-length direction.")
    return tuple(v / length for v in vector)


def _cross(a, b) -> tuple[float, float, float]:
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def camera(view: str, azimuth: float | None, elevation: float | None) -> dict:
    if view not in VIEWS:
        raise ValueError(f"view must be one of {', '.join(VIEWS)}.")
    default_az, default_el = VIEWS[view]
    az = math.radians(default_az if azimuth is None else azimuth)
    el = math.radians(default_el if elevation is None else elevation)
    direction = _unit((math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)))
    # A straight-down (or straight-up) camera has no cross product with the world
    # Z axis; pick the page axes explicitly so a plan view is exactly vertical.
    if abs(abs(direction[2]) - 1.0) <= 1e-9:
        right = (1.0, 0.0, 0.0) if direction[2] > 0 else (-1.0, 0.0, 0.0)
    else:
        right = _unit(_cross((0.0, 0.0, 1.0), direction))
    up = _cross(direction, right)
    return {"view": view, "azimuth_degrees": math.degrees(az) % 360,
            "elevation_degrees": math.degrees(el), "direction": direction,
            "right": right, "up": up}


FONT_CANDIDATES = ("/System/Library/Fonts/Hiragino Sans GB.ttc",
                   "/System/Library/Fonts/STHeiti Light.ttc",
                   "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
                   "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc")


def _caption_font(size: int, text: str):
    """Pick a font that can actually draw the caption.

    The default bitmap font has no CJK glyphs, so a picklist name would come out
    as a row of boxes; where no CJK font is installed the caption is left off
    rather than rendered as noise.
    """
    from PIL import ImageFont

    font = ImageFont.load_default(size=size)
    if text.isascii():
        return font
    for candidate in FONT_CANDIDATES:
        if Path(candidate).exists():
            try:
                return ImageFont.truetype(candidate, size=size)
            except OSError:
                continue
    return None


def _slug(text: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in text).strip("-")
    return (cleaned or "view")[:48]


def _target(out_dir: Path, stem: str) -> Path:
    """Pick a new file name; an existing render is never overwritten."""
    candidate = out_dir / f"{stem}.png"
    index = 2
    while candidate.exists():
        candidate = out_dir / f"{stem}-{index}.png"
        index += 1
    return candidate


def render_png(model: Model, *, object_ids: list[str] | None = None,
               layer_path: str | None = None, product: str | None = None,
               view: str = "iso", width: int = 1600, height: int = 1200,
               azimuth: float | None = None, elevation: float | None = None,
               curve_samples: int = 8, uv_steps: int = 4, out_dir: Path,
               background: int = 248, clip: dict | None = None,
               hide_objects: list[str] | None = None) -> dict:
    import numpy as np
    from PIL import Image, ImageDraw

    if not 200 <= width <= 4000 or not 200 <= height <= 4000:
        raise ValueError("width and height must be between 200 and 4000 pixels.")
    if not 0 <= background <= 255:
        raise ValueError("background must be a grey level between 0 and 255.")

    if product is not None:
        from .products import resolve
        selection = resolve(model, product=product)
        layer_path = selection["layer_path"]
    mesh = triangles(model, object_ids=object_ids, layer_path=layer_path,
                     curve_samples=curve_samples, uv_steps=uv_steps)
    count = mesh["triangle_count"]
    if not count:
        raise ValueError("Selection produced no triangles; nothing to render.")

    order = camera(view, azimuth, elevation)
    xyz = np.frombuffer(mesh["xyz"], dtype=np.float32).reshape(-1, 3, 3).astype(np.float64)
    right, up, direction = order["right"], order["up"], order["direction"]
    u = xyz @ np.array(right)
    v = xyz @ np.array(up)
    # `direction` points from the object toward the camera; larger depth is nearer.
    depth = xyz @ np.array(direction)

    margin = 0.06
    span_u, span_v = float(u.max() - u.min()), float(v.max() - v.min())
    if span_u <= 0 and span_v <= 0:
        raise ValueError("Selection has no visible extent from this view.")
    scale = min(width * (1 - 2 * margin) / max(span_u, 1e-9),
                height * (1 - 2 * margin) / max(span_v, 1e-9))
    px = (u - (u.max() + u.min()) / 2) * scale + width / 2
    # Image rows grow downward while `up` grows upward, so the vertical axis flips.
    py = height / 2 - (v - (v.max() + v.min()) / 2) * scale

    groups = []
    palette_for = {}
    for group in mesh["groups"]:
        root_name = (group["layer_path"] or "").split("::")[0]
        if root_name not in palette_for:
            palette_for[root_name] = PALETTE[len(palette_for) % len(PALETTE)]
        groups.append({**group, "color_rgb": palette_for[root_name]})

    face_color = np.zeros((count, 3), dtype=np.float32)
    for entry in groups:
        color = np.array(entry["color_rgb"], dtype=np.float32) / 255.0
        face_color[entry["first_triangle"]:entry["first_triangle"]
                   + entry["triangle_count"]] = color

    hidden = set(hide_objects or [])
    keep_mask = np.ones(count, dtype=bool)
    for entry in groups:
        if entry["object_id"] in hidden:
            keep_mask[entry["first_triangle"]:entry["first_triangle"]
                      + entry["triangle_count"]] = False
    if clip is not None:
        for key in ("min", "max"):
            if key not in clip or len(clip[key]) != 3:
                raise ValueError("clip needs min and max as three-number XYZ lists.")
        low = np.array(clip["min"], dtype=np.float64)
        high = np.array(clip["max"], dtype=np.float64)
        if np.any(low > high):
            raise ValueError("clip min must not exceed clip max on any axis.")
        keep_mask &= np.all((xyz >= low) & (xyz <= high), axis=2).all(axis=1)
    if not keep_mask.all():
        if not keep_mask.any():
            raise ValueError("clip and hide_objects removed all geometry; nothing to render.")
        xyz, px, py, depth = xyz[keep_mask], px[keep_mask], py[keep_mask], depth[keep_mask]
        face_color = face_color[keep_mask]
        count = int(keep_mask.sum())

    normal = np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0])
    lengths = np.linalg.norm(normal, axis=1)
    lengths[lengths == 0] = 1.0
    normal = normal / lengths[:, None]
    light_a = np.array([-0.45, -0.72, 0.75])
    light_b = np.array([0.8, 0.3, 0.35])
    shade = (0.36 + 0.5 * np.abs(normal @ light_a) ** 0.9
             + 0.2 * np.abs(normal @ light_b))
    rgb = np.clip(face_color * shade[:, None] * 255.0, 0, 255).astype(np.uint8)

    image = np.full((height, width, 3), background, dtype=np.uint8)
    zbuffer = np.full((height, width), -np.inf)

    # Keep triangles that cover at least half a pixel; dense tessellation is invisible anyway.
    area = (np.abs((px[:, 1] - px[:, 0]) * (py[:, 2] - py[:, 0])
                   - (px[:, 2] - px[:, 0]) * (py[:, 1] - py[:, 0])) / 2.0)
    keep = np.nonzero(area >= 0.5)[0]
    for index in keep:
        x0, x1, x2 = px[index]
        y0, y1, y2 = py[index]
        lo_x = max(int(math.floor(min(x0, x1, x2))), 0)
        hi_x = min(int(math.ceil(max(x0, x1, x2))), width - 1)
        lo_y = max(int(math.floor(min(y0, y1, y2))), 0)
        hi_y = min(int(math.ceil(max(y0, y1, y2))), height - 1)
        if lo_x > hi_x or lo_y > hi_y:
            continue
        denominator = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
        if abs(denominator) < 1e-12:
            continue
        gx = np.arange(lo_x, hi_x + 1) + 0.5
        gy = np.arange(lo_y, hi_y + 1)[:, None] + 0.5
        w0 = ((y1 - y2) * (gx - x2) + (x2 - x1) * (gy - y2)) / denominator
        w1 = ((y2 - y0) * (gx - x2) + (x0 - x2) * (gy - y2)) / denominator
        w2 = 1.0 - w0 - w1
        inside = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
        if not inside.any():
            continue
        z = w0 * depth[index, 0] + w1 * depth[index, 1] + w2 * depth[index, 2]
        window = zbuffer[lo_y:hi_y + 1, lo_x:hi_x + 1]
        closer = inside & (z > window)
        if not closer.any():
            continue
        window[closer] = z[closer]
        patch = image[lo_y:hi_y + 1, lo_x:hi_x + 1]
        patch[closer] = rgb[index]

    picture = Image.fromarray(image, mode="RGB")
    draw = ImageDraw.Draw(picture)
    name = product or layer_path or "selection"
    size = max(14, min(width, height) // 45)
    label = CAPTION.format(name=name, view=view, units=mesh["units"])
    font = _caption_font(size, name)
    if font is not None:
        draw.text((18, height - 34), label, fill=(60, 60, 60), font=font)

    out_dir.mkdir(parents=True, exist_ok=True)
    stem = _slug(f"{Path(model.source()['file']).stem}-{product or layer_path or 'selection'}-{view}")
    target = _target(out_dir, stem)
    picture.save(target, format="PNG")

    by_root: dict[str, dict] = {}
    for entry in groups:
        root_name = (entry["layer_path"] or "").split("::")[0]
        row = by_root.setdefault(root_name, {"product": root_name, "color_rgb": entry["color_rgb"],
                                            "object_count": 0, "triangle_count": 0})
        row["object_count"] += 1
        row["triangle_count"] += entry["triangle_count"]

    output = target.relative_to(model.path.parent) if target.is_relative_to(
        model.path.parent) else target
    return {"output": output.as_posix(), "bytes": target.stat().st_size, "view": order,
            "width": width, "height": height, "triangle_count": count,
            "rendered_triangles": int(len(keep)), "units": mesh["units"],
            "bbox": mesh["bbox"], "groups": list(by_root.values()),
            "group_count": len(by_root),
            "method": "orthographic_z_buffer_rasterization",
            "caveats": list(mesh["caveats"]),
            "note": "Flat colors identify groups; they are not materials or finishes. "
                    "Holes may be filled and curved faces look faceted."}
