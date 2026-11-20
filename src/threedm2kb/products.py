"""Product grouping for placed geometry.

A group is a layer-root convention of the file author, not a bill of materials:
the tools that follow (facts, drawings, meshes) take a product name, so the
grouping has to come with its own caveat and provenance.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from .model import Model, page

GROUPING_NOTE = (
    "Objects are grouped by the root segment of their layer path. That convention comes from the "
    "file author, so a group is a drawing/organisation unit, not a certified product structure or BOM."
)

def root_of(layer_path: str) -> str:
    return layer_path.split("::", 1)[0]


def resolve(model: Model, *, product: str | None = None, layer_path: str | None = None,
            object_ids: list[str] | None = None, include_hidden: bool = False) -> dict:
    """Resolve exactly one selector into placed top-level objects."""
    if sum(v is not None for v in (product, layer_path, object_ids)) != 1:
        raise ValueError("Provide exactly one of product, layer_path, or object_ids.")
    if object_ids is not None:
        model.validate_ids(object_ids)
        records = [model.records[oid] for oid in dict.fromkeys(object_ids)]
        if any(r["is_definition_geometry"] for r in records):
            raise ValueError("object_ids must be placed objects, not block-definition members.")
        return {"label": f"{len(records)} objects", "level": "objects", "layer_path": None,
                "object_ids": [r["object_id"] for r in records], "records": records}
    if product is not None:
        roots = {root_of(r["layer_path"]) for r in model.records.values()
                 if not r["is_definition_geometry"]}
        if product not in roots:
            raise ValueError(f"Unknown product layer root {product!r}. Known roots: {sorted(roots)}")
        layer_path, level = product, "product"
    else:
        level = "layer"
    records = [r for r in model.select(layer_path=layer_path, include_hidden=include_hidden,
                                       include_definitions=False)
               if r["space"] == "ModelSpace"]
    if not records:
        raise ValueError("Selection has no placed ModelSpace objects; check the layer path.")
    return {"label": layer_path, "level": level, "layer_path": layer_path,
            "object_ids": [r["object_id"] for r in records], "records": records}


def products(model: Model, include_hidden: bool = True, offset: int = 0, limit: int = 20) -> dict:
    placed = [r for r in model.records.values()
              if not r["is_definition_geometry"] and r["space"] == "ModelSpace"
              and (include_hidden or r["visible"])]
    groups: dict[str, list[dict]] = defaultdict(list)
    for record in placed:
        groups[root_of(record["layer_path"])].append(record)
    rows = []
    for name, records in groups.items():
        blocks = Counter(r["block"]["name"] or "unnamed" for r in records if "block" in r)
        row: dict[str, Any] = {
            "product": name,
            "object_count": len(records),
            "geometry_types": dict(Counter(r["geometry_type"] for r in records)),
            "block_instances": dict(blocks.most_common(12)),
            "block_instance_count": sum(blocks.values()),
            "text_object_count": sum(bool(r["text"]) for r in records),
            "hidden_object_count": sum(not r["visible"] for r in records),
            "source": model.source(layer_path=name),
        }
        try:
            measured = model.measure(layer_path=name, include_hidden=include_hidden)
            row["envelope"] = {
                "min": measured["min"], "max": measured["max"],
                "size_xyz": measured["size_xyz"], "complete": measured["complete"],
                "issue_count": measured["issue_count"],
                "measured_leaf_count": measured["measured_leaf_count"],
                "method": measured["method"],
            }
        except ValueError as exc:
            row["envelope"] = {"error": str(exc)}
        rows.append(row)
    rows.sort(key=lambda r: (-r["object_count"], r["product"]))
    return {"source": model.source(), "units": model.units, "grouping": GROUPING_NOTE,
            "product_count": len(rows), "products": page(rows, offset, limit),
            "next_steps": ["measure_geometry(layer_path=product) for an exact envelope",
                           "search_model(layer_path=product) to page through its objects"]}
