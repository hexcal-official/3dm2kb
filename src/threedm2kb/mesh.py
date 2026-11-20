"""Write tessellated geometry as a mesh file for viewers and downstream tools.

STL keeps coordinates in the model's own units and Z-up orientation. glTF (GLB)
is Y-up, so the geometry is rotated -90 degrees about X to match what viewers
expect; colors are per product group and are not materials.
"""

from __future__ import annotations

import json
import struct
from pathlib import Path

from .model import Model
from .tessellate import triangles

MAGIC = 0x46546C67
FORMATS = ("stl", "glb")


def _slug(text: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in text).strip("-")
    return (cleaned or "mesh")[:48]


def _target(out_dir: Path, stem: str, suffix: str) -> Path:
    candidate = out_dir / f"{stem}.{suffix}"
    index = 2
    while candidate.exists():
        candidate = out_dir / f"{stem}-{index}.{suffix}"
        index += 1
    return candidate


def _groups(mesh: dict) -> list[dict]:
    import numpy as np

    xyz = np.frombuffer(mesh["xyz"], dtype=np.float32).reshape(-1, 3, 3)
    rows = []
    for group in mesh["groups"]:
        start = group["first_triangle"]
        block = xyz[start:start + group["triangle_count"]]
        if not len(block):
            continue
        root = (group["layer_path"] or "").split("::")[0]
        rows.append({"product": root, "object_id": group["object_id"],
                     "triangle_count": group["triangle_count"], "xyz": block})
    return rows


def _colors(rows: list[dict]) -> list[dict]:
    from .render import PALETTE

    seen: dict[str, tuple] = {}
    for row in rows:
        seen.setdefault(row["product"], PALETTE[len(seen) % len(PALETTE)])
    return [{"product": name, "color_rgb": list(color)} for name, color in seen.items()]


def _stl(path: Path, rows: list[dict], header: str) -> None:
    import numpy as np

    with path.open("xb") as stream:
        stream.write(header.encode("ascii", "replace")[:80].ljust(80, b" "))
        total = sum(len(row["xyz"]) for row in rows)
        stream.write(struct.pack("<I", total))
        for row in rows:
            block = np.asarray(row["xyz"], dtype=np.float64)
            normal = np.cross(block[:, 1] - block[:, 0], block[:, 2] - block[:, 0])
            length = np.linalg.norm(normal, axis=1)
            length[length == 0] = 1.0
            normal = normal / length[:, None]
            for n, face in zip(normal, block, strict=True):
                stream.write(struct.pack("<12fH", *n, *face[0], *face[1], *face[2], 0))


def _glb(path: Path, rows: list[dict], colors: list[dict], name: str) -> None:
    import numpy as np

    buffer = bytearray()
    accessors, views, primitives, materials = [], [], [], []
    for name_row in colors:
        r, g, b = name_row["color_rgb"]
        materials.append({"name": name_row["product"],
                          "pbrMetallicRoughness": {"baseColorFactor": [r / 255, g / 255, b / 255, 1.0],
                                                   "metallicFactor": 0.0, "roughnessFactor": 0.9}})

    by_product: dict[str, list] = {}
    for row in rows:
        by_product.setdefault(row["product"], []).append(np.asarray(row["xyz"], dtype=np.float64))

    for product_name, blocks in by_product.items():
        block = np.concatenate(blocks, axis=0)
        # Rhino is Z-up; glTF viewers expect Y-up.
        positions = np.stack([block[..., 0], block[..., 2], -block[..., 1]], axis=-1)
        points = positions.reshape(-1, 3).astype(np.float32)
        indices = np.arange(len(points), dtype=np.uint32)
        view = len(views)
        views.append({"buffer": 0, "byteOffset": len(buffer),
                      "byteLength": points.nbytes, "target": 34962})
        buffer.extend(points.tobytes())
        views.append({"buffer": 0, "byteOffset": len(buffer),
                      "byteLength": indices.nbytes, "target": 34963})
        buffer.extend(indices.tobytes())
        accessors.append({"bufferView": view, "componentType": 5126, "count": len(points),
                          "type": "VEC3", "min": points.min(0).tolist(),
                          "max": points.max(0).tolist()})
        accessors.append({"bufferView": view + 1, "componentType": 5125,
                          "count": len(indices), "type": "SCALAR"})
        material = next(i for i, m in enumerate(materials)
                        if m["name"] == product_name)
        primitives.append({"attributes": {"POSITION": len(accessors) - 2},
                           "indices": len(accessors) - 1, "material": material})

    while len(buffer) % 4:
        buffer.append(0)
    document = {
        "asset": {"version": "2.0", "generator": "3dm2kb"},
        "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0, "name": name}],
        "meshes": [{"name": name, "primitives": primitives}],
        "materials": materials, "accessors": accessors, "bufferViews": views,
        "buffers": [{"byteLength": len(buffer)}],
    }
    payload = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode()
    payload += b" " * (-len(payload) % 4)
    total = 12 + 8 + len(payload) + 8 + len(buffer)
    with path.open("xb") as stream:
        stream.write(struct.pack("<III", MAGIC, 2, total))
        stream.write(struct.pack("<II", len(payload), 0x4E4F534A))
        stream.write(payload)
        stream.write(struct.pack("<II", len(buffer), 0x004E4942))
        stream.write(buffer)


def write_mesh(model: Model, *, format: str = "stl", object_ids: list[str] | None = None,
               layer_path: str | None = None, product: str | None = None,
               curve_samples: int = 8, uv_steps: int = 4, out_dir: Path) -> dict:
    if format not in FORMATS:
        raise ValueError(f"format must be one of {', '.join(FORMATS)}.")
    if product is not None:
        from .products import resolve
        selection = resolve(model, product=product)
        layer_path = selection["layer_path"]
    mesh = triangles(model, object_ids=object_ids, layer_path=layer_path,
                     curve_samples=curve_samples, uv_steps=uv_steps)
    rows = _groups(mesh)
    if not rows:
        raise ValueError("Selection produced no triangles; nothing to export.")
    colors = _colors(rows)
    name = product or layer_path or "selection"
    stem = _slug(f"{Path(model.source()['file']).stem}-{product or layer_path or 'selection'}")
    suffix = "stl" if format == "stl" else "glb"
    out_dir.mkdir(parents=True, exist_ok=True)
    target = _target(out_dir, stem, suffix)
    if format == "stl":
        header = f"3dm2kb {model.source()['file']} {name} units={mesh['units']}"
        _stl(target, rows, header)
    else:
        _glb(target, rows, colors, name)
    output = target.relative_to(model.path.parent) if target.is_relative_to(
        model.path.parent) else target
    return {"output": output.as_posix(), "format": format, "bytes": target.stat().st_size,
            "triangle_count": sum(row["triangle_count"] for row in rows), "units": mesh["units"],
            "bbox": mesh["bbox"], "groups": colors, "group_count": len(colors),
            "method": "binary_stl" if format == "stl" else "binary_gltf_y_up",
            "caveats": list(mesh["caveats"]),
            "note": ("STL has no unit field and keeps Z-up; the coordinates use "
                     + mesh["units"] + ".") if format == "stl" else
                    "GLB is rotated to Y-up and carries one flat-color material per product group; "
                    "the colors are illustrative, not finishes."}
