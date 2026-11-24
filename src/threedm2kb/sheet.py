"""Compose orthographic views of one selection onto a single drawing sheet.

A single view answers "what does it look like"; a sheet answers "what is it".
This module puts the front, side and plan views of one selection on a canonical
2400x1700 landscape sheet (scaled cleanly via viewBox to any requested output
size) with a frame, a title block, graphic scale bar and a first-angle
projection symbol.

The views themselves are drawn by :func:`threedm2kb.drawing.write_drawing`, so
every caveat that applies to one drawing applies here: the line art describes
this design file, not a released specification.
"""

from __future__ import annotations

import html
import re
import tempfile
from datetime import date
from pathlib import Path

from .drawing import _UNIT_SHORT, _choose_scale_bar, write_drawing

#: Canonical sheet coordinate frame.
CANONICAL_WIDTH = 2400
CANONICAL_HEIGHT = 1700

#: Views on the sheet, in first-angle layout order.
SHEET_VIEWS = ("front", "side", "plan")

#: Sheet pixels per millimetre at print scale, the 96 dpi convention.
PX_PER_MM = 0.2646

#: Cell of each view inside the canonical landscape sheet: (x, y, width, height).
CELLS = {
    "front": (70, 120, 1180, 780),
    "side": (1300, 120, 1010, 780),
    "plan": (70, 900, 1180, 660),
}

LABELS = {"front": "主视图 (front)", "side": "左视图 (side)", "plan": "俯视图 (plan)"}

NOTE = ("轮廓线由设计文件的几何直接描出，未做工艺、公差或实物校对；"
        "尺寸为模型几何的实测包络，不是已发布的规格。")


def _nested(svg: str, *, x: float, y: float, cell_w: float, cell_h: float,
            factor: float) -> str:
    """Place one view SVG in a cell, scaled by ``factor`` and centred."""
    match = re.search(r'<svg[^>]*width="([\d.]+)"[^>]*height="([\d.]+)"[^>]*>', svg)
    if match is None:
        raise ValueError("View SVG has no <svg> root to place on the sheet.")
    inner_w, inner_h = float(match.group(1)), float(match.group(2))
    draw_w, draw_h = inner_w * factor, inner_h * factor
    offset_x = x + (cell_w - draw_w) / 2.0
    offset_y = y + (cell_h - draw_h) / 2.0
    body = svg[match.end():].rsplit("</svg>", 1)[0]
    return (f'<svg x="{offset_x:.1f}" y="{offset_y:.1f}" width="{draw_w:.1f}" '
            f'height="{draw_h:.1f}" viewBox="0 0 {inner_w:.0f} {inner_h:.0f}">'
            f"{body}</svg>")


def _projection_symbol(x: float, y: float) -> str:
    """First-angle projection symbol: the truncated cone, front and side."""
    return (
        f'<g fill="none" stroke="#1f2933" stroke-width="1.4">'
        f'<circle cx="{x + 26:.1f}" cy="{y + 30:.1f}" r="22"/>'
        f'<path d="M{x + 62:.1f} {y + 4:.1f} L{x + 118:.1f} {y + 18:.1f} '
        f'L{x + 118:.1f} {y + 42:.1f} L{x + 62:.1f} {y + 56:.1f} Z"/>'
        f'<line x1="{x:.1f}" y1="{y + 30:.1f}" x2="{x + 140:.1f}" y2="{y + 30:.1f}" '
        f'stroke-dasharray="14 5 3 5"/>'
        f'</g>'
    )


def write_sheet(model, *, object_ids: list[str] | None = None, layer_path: str | None = None,
                product: str | None = None, views: tuple[str, ...] = SHEET_VIEWS,
                width: int = CANONICAL_WIDTH, height: int = CANONICAL_HEIGHT,
                out_dir: Path, clip: dict | None = None,
                hide_objects: list[str] | None = None,
                mode: str = "outline", title: str | None = None,
                curve_samples: int = 8, uv_steps: int = 4,
                min_object_mm: float = 20.0, supersample: int = 2,
                hidden_views: tuple[str, ...] = ("plan",)) -> dict:
    """Write one selection as a multi-view SVG sheet and return its metadata."""
    if not (900 <= width <= 6000 and 700 <= height <= 6000):
        raise ValueError("width and height must be between 900x700 and 6000x6000 pixels.")
    if not views:
        raise ValueError("views must include at least one view from front, side, plan.")
    unknown = [view for view in views if view not in SHEET_VIEWS]
    if unknown:
        raise ValueError(f"views must be from {', '.join(SHEET_VIEWS)}; unknown: {', '.join(unknown)}.")
    unknown_hidden = [view for view in hidden_views if view not in SHEET_VIEWS]
    if unknown_hidden:
        raise ValueError(f"hidden_views must be from {', '.join(SHEET_VIEWS)}; unknown: {', '.join(unknown_hidden)}.")
    chosen = tuple(dict.fromkeys(views))
    if mode not in ("outline", "edges"):
        raise ValueError('mode must be "outline" or "edges".')

    drawn = {}
    parts = []
    with tempfile.TemporaryDirectory() as tmp:
        views_dir = Path(tmp)
        for view in chosen:
            cell_w, cell_h = CELLS[view][2], CELLS[view][3]
            drawn[view] = write_drawing(
                model, view=view, object_ids=object_ids, layer_path=layer_path,
                product=product, width=int(cell_w), height=int(cell_h),
                out_dir=views_dir, clip=clip, hide_objects=hide_objects, mode=mode,
                curve_samples=curve_samples, uv_steps=uv_steps,
                min_object_mm=min_object_mm, supersample=supersample,
                annotate=False, show_hidden=view in hidden_views)

        # One scale for the whole sheet: views at different scales cannot be read
        # against each other, which is exactly what a three-view drawing is for.
        sheet_mm_per_px = max(item["scale_mm_per_px"] for item in drawn.values())

        mm_per_px = {}
        for view in chosen:
            source = Path(drawn[view]["output"])
            if not source.is_file():
                source = model.path.parent / source
            if not source.is_file():
                source = views_dir / source.name
            text = source.read_text(encoding="utf-8")
            x, y, cell_w, cell_h = CELLS[view]
            factor = drawn[view]["scale_mm_per_px"] / sheet_mm_per_px
            parts.append(_nested(text, x=x, y=y, cell_w=cell_w, cell_h=cell_h, factor=factor))
            mm_per_px[view] = sheet_mm_per_px
            parts.append(f'<text x="{x + cell_w / 2:.1f}" y="{y + cell_h + 34:.1f}" '
                         f'text-anchor="middle" fill="#1f2933" font-size="22">'
                         f"{html.escape(LABELS[view], quote=True)}</text>")

    front_mm_per_px = mm_per_px.get("front", next(iter(mm_per_px.values())))
    ratio = front_mm_per_px / PX_PER_MM
    if ratio < 1:
        ratio_text = f"{1 / ratio:.1f} : 1"
    else:
        ratio_text = f"1 : {ratio:.2f}"

    units = drawn[chosen[0]]["units"]
    unit_short = _UNIT_SHORT.get(units, units)
    label = title or product or layer_path or "selection"
    stamp = date.today().isoformat()
    file_name = Path(model.source()["file"]).name

    block_x, block_y, block_w, block_h = 1300, 1060, 1010, 300
    front = drawn.get("front", {})
    derived = front.get("derived_dimensions") or {}
    key_dims = []
    if derived.get("footprint_span") is not None:
        key_dims.append(f"底部跨距 {derived['footprint_span']} {unit_short}")
    if derived.get("largest_flat_panel_thickness") is not None:
        key_dims.append(f"最大平板厚 {derived['largest_flat_panel_thickness']} {unit_short}")

    rows: list[tuple[str, str | list[str]]] = [
        ("产品", label),
        ("视图", " / ".join(LABELS[view] for view in chosen)),
        ("单位", units),
        ("比例", f"{ratio_text} (96 dpi, {front_mm_per_px:.2f} {unit_short}/px)"),
        ("文件", file_name),
        ("日期", stamp),
    ]
    if key_dims:
        rows.insert(4, ("几何派生", key_dims if len(key_dims) > 1 else key_dims[0]))

    block = [
        f'<rect x="{block_x}" y="{block_y}" width="{block_w}" height="{block_h}" '
        f'fill="none" stroke="#1f2933" stroke-width="1.6"/>',
        f'<line x1="{block_x + 150}" y1="{block_y}" x2="{block_x + 150}" '
        f'y2="{block_y + block_h}" stroke="#1f2933" stroke-width="1"/>',
    ]
    line_h = block_h / len(rows)
    for index, (key, value) in enumerate(rows):
        top = block_y + index * line_h
        if index > 0:
            block.append(f'<line x1="{block_x}" y1="{top:.1f}" x2="{block_x + block_w:.1f}" '
                         f'y2="{top:.1f}" stroke="#1f2933" stroke-width="1"/>')
        block.append(f'<text x="{block_x + 14:.1f}" y="{top + line_h * 0.64:.1f}" '
                     f'fill="#1f2933" font-size="19">{html.escape(key, quote=True)}</text>')
        lines = value if isinstance(value, list) else [value]
        for line_index, line in enumerate(lines):
            dy = line_h * 0.64 + (line_index - (len(lines) - 1) / 2) * 22
            block.append(f'<text x="{block_x + 166:.1f}" y="{top + dy:.1f}" '
                         f'fill="#1f2933" font-size="19">{html.escape(str(line), quote=True)}</text>')

    hidden_count = sum(drawn[view]["hidden_chain_count"] for view in chosen)
    active_hidden = [view for view in chosen if view in hidden_views]
    if hidden_count > 0 and active_hidden:
        hidden_note = (f"虚线示{'/'.join(LABELS[v].split()[0] for v in active_hidden)}"
                       "被遮挡结构轮廓；剖切、公差与工艺需另行出图。")
    else:
        hidden_note = "未绘制被遮挡结构虚线；剖切、公差与工艺需另行出图。"
    notes = [
        NOTE,
        "几何：Rhino .3dm 设计文件；单位与比例见标题栏。",
        hidden_note,
    ]
    note_svg = "".join(
        f'<text x="{block_x + 4:.1f}" y="{block_y + block_h + 32 + index * 28:.1f}" '
        f'fill="#4a5568" font-size="19">{html.escape(line, quote=True)}</text>'
        for index, line in enumerate(notes))

    sheet_scale = 1.0 / max(sheet_mm_per_px, 1e-9)
    bar_units = _choose_scale_bar(sheet_scale, 600.0)
    bar_px = bar_units * sheet_scale
    bar_x, bar_y = 1760.0, 1586.0
    scale_label = html.escape(f"{bar_units:g} {unit_short}", quote=True)
    sheet_scale_svg = (
        f'<g fill="none" stroke="#2f6bb3" stroke-width="1.4">'
        f'<line x1="{bar_x:.1f}" y1="{bar_y:.1f}" x2="{bar_x + bar_px:.1f}" y2="{bar_y:.1f}"/>'
        f'<line x1="{bar_x:.1f}" y1="{bar_y - 8:.1f}" x2="{bar_x:.1f}" y2="{bar_y + 8:.1f}"/>'
        f'<line x1="{bar_x + bar_px:.1f}" y1="{bar_y - 8:.1f}" x2="{bar_x + bar_px:.1f}" y2="{bar_y + 8:.1f}"/>'
        f'<text x="{bar_x:.1f}" y="{bar_y + 28:.1f}" fill="#2f6bb3" stroke="none" '
        f'font-family="Hiragino Sans GB, PingFang SC, sans-serif" font-size="19">{scale_label}</text>'
        f'<text x="{bar_x:.1f}" y="{bar_y - 16:.1f}" fill="#4a5568" stroke="none" '
        f'font-family="Hiragino Sans GB, PingFang SC, sans-serif" font-size="17">参考比例尺</text>'
        f'</g>'
    )

    safe_title = html.escape(f"{label} 三视图", quote=True)
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" \
viewBox="0 0 {CANONICAL_WIDTH} {CANONICAL_HEIGHT}">
<rect width="{CANONICAL_WIDTH}" height="{CANONICAL_HEIGHT}" fill="#ffffff"/>
<g fill="none" stroke="#1f2933">
<rect x="34" y="34" width="{CANONICAL_WIDTH - 68}" height="{CANONICAL_HEIGHT - 68}" stroke-width="2.4"/>
<rect x="48" y="48" width="{CANONICAL_WIDTH - 96}" height="{CANONICAL_HEIGHT - 96}" stroke-width="0.9"/>
</g>
<text x="{CANONICAL_WIDTH / 2:.0f}" y="92" text-anchor="middle" fill="#1f2933"
 font-family="Hiragino Sans GB, PingFang SC, sans-serif" font-size="34">{safe_title}</text>
<g font-family="Hiragino Sans GB, PingFang SC, sans-serif">{''.join(parts)}</g>
<g font-family="Hiragino Sans GB, PingFang SC, sans-serif" fill="#1f2933">
{''.join(block)}
{note_svg}
</g>
<text x="{block_x + 4:.1f}" y="1538" fill="#4a5568"
 font-family="Hiragino Sans GB, PingFang SC, sans-serif" font-size="18">第一角投影 GB/T 14692</text>
{_projection_symbol(block_x, 1556)}
{sheet_scale_svg}
</svg>
"""
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = _slug(f"{Path(model.source()['file']).stem}-{label}-sheet")
    target = out_dir / f"{stem}.svg"
    suffix = 2
    while target.exists():
        target = out_dir / f"{stem}-{suffix}.svg"
        suffix += 1
    target.write_text(svg, encoding="utf-8")
    output = (target.relative_to(model.path.parent) if target.is_relative_to(model.path.parent)
              else target)
    return {"output": output.as_posix(), "format": "svg", "bytes": target.stat().st_size,
            "width": width, "height": height, "views": list(chosen),
            "scale_mm_per_px": {view: round(value, 4) for view, value in mm_per_px.items()},
            "ratio": ratio_text, "hidden_views": active_hidden, "units": units,
            "triangle_count": drawn[chosen[0]]["triangle_count"],
            "hidden_chain_count": hidden_count,
            "derived_dimensions": drawn.get("front", {}).get("derived_dimensions", {}),
            "caveats": [*drawn[chosen[0]]["caveats"]],
            "note": "Sheet geometry describes this design file; it is not a released "
                    "specification, and the views share one pose of the model."}


def _slug(text: str) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff.-]+", "-", text.strip(), flags=re.UNICODE)
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-.")
    return cleaned or "sheet"
