"""Product grouping and deterministic fact derivation from placed geometry.

A group is a layer-root convention of the file author, not a bill of materials.
Every derived fact keeps its method and evidence kind so an agent can quote it
with provenance and so a wrong derivation cannot masquerade as a specification.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any

from .model import Model, page

GROUPING_NOTE = (
    "Objects are grouped by the root segment of their layer path. That convention comes from the "
    "file author, so a group is a drawing/organisation unit, not a certified product structure or BOM."
)

UNKNOWNS = [
    "Load rating, lift travel range, motor and electrical specification",
    "Production materials and finishes (render materials are visualization only)",
    "Warranty, certification, packaging and shipping weight",
    "Tolerances tighter than the model's absolute tolerance",
]

INSERT_PATTERN = re.compile(r"预埋\s*(\d+)\s*[x×X*]\s*(M\d+(?:\.\d+)?)", re.IGNORECASE)
DEPTH_PATTERN = re.compile(r"(?:挖孔深度|钻孔深度|drill\s+depth)[^0-9]{0,10}(\d+(?:\.\d+)?)", re.IGNORECASE)
DIMENSION_PATTERN = re.compile(r"^[-+]?\d+(?:\.\d+)?$")
DECLARED_PATTERN = re.compile(r"(M\d+(?:\.\d+)?)[^。\n]{0,14}?共\s*(\d+)\s*个")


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
            "next_steps": ["spec_facts(product=...) for derived dimensions and callouts",
                           "measure_geometry(layer_path=product) for a filterable envelope"]}


def _panel(box: dict, min_width: float) -> bool:
    """A broad, flat, horizontally oriented object: tabletop, shelf, cover.

    The width floor keeps screws and brackets out; the Z test keeps vertical side
    walls out, so "largest panel" means a surface with something living under it.
    """
    size = box["size"]
    plan = max(size[0], size[1])
    if plan <= 0 or min(size[0], size[1]) <= 0 or size[2] <= 0:
        return False
    return (plan >= min_width and min(size[0], size[1]) >= 0.35 * plan
            and size[2] <= 0.2 * plan)


def facts(model: Model, *, product: str | None = None, layer_path: str | None = None,
          object_ids: list[str] | None = None, include_hidden: bool = False,
          max_callouts: int = 60) -> dict:
    selection = resolve(model, product=product, layer_path=layer_path,
                        object_ids=object_ids, include_hidden=include_hidden)
    records = selection["records"]
    origin = model.source(**({"layer_path": selection["layer_path"]}
                             if selection["layer_path"] else {}))
    rows: list[dict] = []

    def add(kind: str, statement: str, value: Any, *, method: str,
            evidence_kind: str, source: dict, limitations: str) -> None:
        rows.append({"fact_id": f"{kind.rsplit('.', 1)[0]}-{len(rows) + 1}", "kind": kind,
                     "statement": statement, "value": value, "method": method,
                     "evidence_kind": evidence_kind, "source": source,
                     "limitations": limitations})

    envelope = (model.measure(layer_path=selection["layer_path"], include_hidden=include_hidden)
                if selection["layer_path"] else
                model.measure(object_ids=selection["object_ids"], include_hidden=include_hidden))
    size = [round(v, 3) for v in envelope["size_xyz"]]
    low = [round(v, 3) for v in envelope["min"]]
    high = [round(v, 3) for v in envelope["max"]]
    add("geometry.envelope",
        f"Placed geometry spans {size[0]} x {size[1]} x {size[2]} {model.units} along X/Y/Z "
        "(axis-aligned bounds).",
        {"size_xyz": size, "min": low, "max": high, "units": model.units},
        method=envelope["method"], evidence_kind=envelope["evidence_kind"], source=origin,
        limitations="Bounds cover every placed part and can include construction geometry; "
                    "they are not a product width/depth/height claim and not a travel range.")

    boxes = {}
    for record in records:
        try:
            boxes[record["object_id"]] = model.bounds(record["object_id"])
        except ValueError:
            continue
    min_width = 0.25 * max(size)
    panels = sorted(((oid, box) for oid, box in boxes.items() if _panel(box, min_width)),
                    key=lambda item: -item[1]["size"][0] * item[1]["size"][1])
    seen_panels: set[tuple] = set()
    kept_panels = []
    for oid, box in panels:
        # Repeated identical parts (two drawer sides, two shelf brackets) share one fact.
        key = (tuple(round(v, 2) for v in box["size"]),
               round(box["min"][2], 2), round(box["max"][2], 2))
        if key in seen_panels:
            continue
        seen_panels.add(key)
        kept_panels.append((oid, box))
    panels = kept_panels[:3]
    for oid, box in panels:
        name = model.records[oid]["name"] or f"unnamed {model.records[oid]['geometry_type']}"
        dims = [round(v, 3) for v in box["size"]]
        add("geometry.panel",
            f"{name!r} ({oid[:8]}) is a flat panel of {dims[0]} x {dims[1]} x {dims[2]} "
            f"{model.units}, its underside at z={round(box['min'][2], 3)}.",
            {"name": name, "object_id": oid, "size_xyz": dims,
             "min_z": round(box["min"][2], 3), "max_z": round(box["max"][2], 3),
             "units": model.units},
            method="per_object_bounds_with_panel_shape_test",
            evidence_kind="geometry_computation",
            source=model.source(object_id=oid, layer_path=model.records[oid]["layer_path"]),
            limitations="Panel shape is inferred from proportions; thickness is a bound, not a nominal.")

    if panels:
        oid, panel = panels[0]
        underside = round(panel["min"][2], 3)
        add("geometry.clearance_below_panel",
            f"The largest panel's underside (z={underside}) sits {round(underside - low[2], 3)} "
            f"{model.units} above the lowest placed geometry (z={low[2]}).",
            {"clearance": round(panel["min"][2] - low[2], 3), "units": model.units,
             "panel_object_id": oid, "datum_min_z": low[2], "panel_underside_z": underside},
            method="largest_panel_underside_minus_selection_min_z",
            evidence_kind="geometry_computation",
            source=model.source(object_id=oid, layer_path=model.records[oid]["layer_path"]),
            limitations="The datum is the lowest placed geometry, which is not necessarily the floor, "
                        "so this is not automatically floor-to-underside clearance.")

    annotations = _annotations(model, set(selection["object_ids"]))
    inserts: dict[tuple[str, str], dict] = {}
    for row in annotations:
        text = str(row.get("value") or "")
        depth = DEPTH_PATTERN.search(text)
        for count, thread in INSERT_PATTERN.findall(text):
            key = (thread.upper(), depth.group(1) if depth else "")
            entry = inserts.setdefault(key, {"thread": thread.upper(), "declared_count": 0,
                                             "drill_depth": None, "units": model.units,
                                             "texts": []})
            entry["declared_count"] += int(count)
            if depth:
                entry["drill_depth"] = float(depth.group(1))
            if text not in entry["texts"]:
                entry["texts"].append(text)
    for entry in inserts.values():
        depth = (f" with a suggested drill depth of {entry['drill_depth']} {model.units}"
                 if entry["drill_depth"] else "")
        add("spec.insert",
            f"{entry['declared_count']} x {entry['thread']} threaded inserts are declared{depth}.",
            entry, method="regex_over_annotation_text", evidence_kind="source_text",
            source=origin,
            limitations="The count is the annotation's own claim, not an audited hole count; "
                        "geometry may contain more or fewer holes.")

    elsewhere = _inserts_elsewhere(model, set(selection["object_ids"]))

    components = Counter(r["block"]["name"] or "unnamed" for r in records if "block" in r)
    if components:
        add("structure.components",
            "The selection places " + ", ".join(f"{n} x {c}" for n, c in
                                                components.most_common(8)) + ".",
            dict(components.most_common(20)), method="block_instance_count",
            evidence_kind="model_structure", source=origin,
            limitations="Block instances are drawing assemblies; their members are not separate "
                        "placed parts, and this is not a BOM.")

    notes = [row for row in annotations
             if row["kind"] in {"annotation", "user_strings", "geometry_user_strings"}
             and str(row.get("value") or "").strip()
             and not DIMENSION_PATTERN.match(str(row["value"]).strip())]
    if notes:
        add("text.callouts", f"{len(notes)} text callouts are stored in the selection.",
            [{"value": row["value"], "layer_path": row["source"].get("layer_path"),
              "object_id": row["source"].get("object_id")} for row in notes[:max_callouts]],
            method="verbatim_annotation_export", evidence_kind="source_text", source=origin,
            limitations="Stored text is preserved as written, including typos and unresolved "
                        "fields; it is not a computed measurement.")

    return {"source": model.source(), "units": model.units,
            "selection": {"label": selection["label"], "level": selection["level"],
                          "layer_path": selection["layer_path"],
                          "object_count": len(selection["object_ids"])},
            "facts": rows, "fact_count": len(rows),
            "callouts_declared_elsewhere": elsewhere, "unknowns": UNKNOWNS,
            "note": "Each fact carries a method and evidence kind. Geometry facts describe this "
                    "design file; source_text facts repeat what the file declares. Neither is a "
                    "shipping specification."}


def _annotations(model: Model, wanted: set[str]) -> list[dict]:
    rows, offset = [], 0
    while True:
        chunk = model.annotations(offset=offset, limit=100)
        rows.extend(row for row in chunk["items"]
                    if row["source"].get("object_id") in wanted)
        if chunk["next_offset"] is None:
            return rows
        offset = chunk["next_offset"]


def _inserts_elsewhere(model: Model, exclude: set[str]) -> list[dict]:
    """Insert callouts stored outside the selection, attributed to their owner.

    In the surveyed file the machining notes live inside the tabletop variant
    block definitions, so a placed-object selection never sees them. They are
    reported as declared elsewhere, per block definition or layer root, and the
    same note stored twice in one definition is counted once.
    """
    groups: dict[tuple, dict] = {}
    offset = 0
    while True:
        chunk = model.annotations(offset=offset, limit=100)
        for row in chunk["items"]:
            source = row["source"]
            oid = source.get("object_id")
            if oid is not None and oid in exclude:
                continue
            text = str(row.get("value") or "").strip()
            if not text:
                continue
            explicit = [(t.upper(), int(c)) for c, t in INSERT_PATTERN.findall(text)]
            declared = [(t.upper(), int(c)) for t, c in DECLARED_PATTERN.findall(text)]
            if not explicit and not declared:
                continue
            # Attribute to the innermost definition: a nested instance's callouts belong
            # to the definition that stores them, not to every definition above it.
            owners = [d for d in source.get("definition_ids", []) if d in model.definitions]
            if owners:
                kind, label = "block_definition", model.definitions[owners[-1]].Name
                key = ("block_definition", owners[-1])
                source_ref = model.source(definition_ids=[owners[-1]], definition_name=label)
            else:
                kind = "layer_root"
                label = root_of(source.get("layer_path") or "")
                key = ("layer_root", label)
                source_ref = model.source(layer_path=label)
            entry = groups.setdefault(key, {"group_kind": kind, "group": label,
                                            "by_text": {}, "seen": set(), "drill_depth": None,
                                            "units": model.units, "source": source_ref})
            if text in entry["seen"]:
                continue  # the same note stored twice in one definition
            entry["seen"].add(text)
            depth = DEPTH_PATTERN.search(text)
            if depth:
                entry["drill_depth"] = float(depth.group(1))
            per_thread = entry["by_text"].setdefault(text, {})
            for thread, count in explicit:
                slot = per_thread.setdefault(thread, [0, 0])
                slot[0] += count
            for thread, count in declared:
                slot = per_thread.setdefault(thread, [0, 0])
                slot[1] = max(slot[1], count)
        if chunk["next_offset"] is None:
            break
        offset = chunk["next_offset"]

    rows = []
    for entry in groups.values():
        threads = sorted({t for per_text in entry["by_text"].values() for t in per_text})
        for thread in threads:
            itemised = sum(per_text[thread][0] for per_text in entry["by_text"].values()
                           if thread in per_text)
            # "预埋22xM5" and "其余预埋孔均为M5，共22个" describe one population: take the
            # larger of the itemised sum and the declared total instead of adding both.
            declared_total = max((per_text[thread][1] for per_text in entry["by_text"].values()
                                  if thread in per_text), default=0)
            rows.append({
                "group_kind": entry["group_kind"], "group": entry["group"],
                "thread": thread, "declared_count": max(itemised, declared_total),
                "drill_depth": entry["drill_depth"], "units": entry["units"],
                "texts": list(entry["by_text"]), "source": entry["source"],
                "limitation": "Declared beyond this selection; ownership is the stated block "
                              "definition or layer, so confirm it applies to the product asked about."})
    return sorted(rows, key=lambda r: (r["group"], r["thread"]))
