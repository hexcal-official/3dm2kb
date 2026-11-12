"""Portable, paginated knowledge chunks with explicit provenance."""

from __future__ import annotations

import json

from .model import WARNINGS, Model, page


def chunks(model: Model, query: str = "", layer_path: str | None = None,
           include_hidden: bool = True, include_definitions: bool = True) -> list[dict]:
    result = []

    def add(key: str, kind: str, title: str, value: dict, source: dict):
        text = json.dumps(value, ensure_ascii=False, allow_nan=False)
        # Bound individual chunks while preserving all text, including long notes.
        for index, start in enumerate(range(0, len(text), 2000)):
            result.append({"chunk_id": f"{model.relative_path}:{key}:{index}",
                           "title": title, "evidence_kind": kind,
                           "model_units": model.units,
                           "text": text[start:start + 2000], "part": index,
                           "source": source})

    add("model", "model_structure", "Model context", {
        "units": model.units, "archive_version": model.file.ArchiveVersion,
        "object_count": len(model.records), "warnings": WARNINGS,
    }, model.source())
    offset = 0
    while True:
        annotations = model.annotations(query, layer_path, include_hidden,
                                        include_definitions, offset, 100)
        for row in annotations["items"]:
            source = row["source"]
            key = f"{source.get('object_id', 'document')}:{row['kind']}:{row.get('key', source.get('field', 'text'))}"
            add(key, "source_text", f"{row['kind']}: {source.get('layer_path', 'document')}", row, source)
        if annotations["next_offset"] is None:
            break
        offset = annotations["next_offset"]
    offset = 0
    while True:
        layers = model.search(query, "layers", offset, 100, layer_path,
                              include_hidden=include_hidden)
        for row in layers["items"]:
            add(f"layer:{row['layer_id']}", "model_structure", row["layer_path"], row, row["source"])
        if layers["next_offset"] is None:
            break
        offset = layers["next_offset"]
    for row in model.select(query=query, layer_path=layer_path, include_hidden=include_hidden,
                            include_definitions=include_definitions):
        if row["name"] or "block" in row:
            add(f"object:{row['object_id']}", "model_structure",
                row["name"] or row["block"]["name"] or "Unnamed block instance", row,
                model.source(object_id=row["object_id"], layer_path=row["layer_path"]))
    # Definitions can carry descriptions/user text even when not placed in the scene.
    referenced = {r["block"]["definition_id"] for r in model.select(
        layer_path=layer_path, include_hidden=include_hidden,
        include_definitions=include_definitions) if "block" in r}
    if include_definitions:
        offset = 0
        while True:
            definitions = model.search(query, "blocks", offset, 100)
            for row in definitions["items"]:
                if layer_path is None or row["definition_id"] in referenced:
                    add(f"definition:{row['definition_id']}", "model_structure", row["name"],
                        row, row["source"])
            if definitions["next_offset"] is None:
                break
            offset = definitions["next_offset"]
    return result


def markdown(items: list[dict]) -> str:
    sections = []
    for item in items:
        # JSON fences retain literal source text and identifiers for downstream citation.
        value = json.dumps(item, ensure_ascii=False, indent=2, allow_nan=False)
        fence = "`" * max(3, max((len(s) for s in value.split() if set(s) == {"`"}), default=0) + 1)
        # A source may contain backticks embedded inside a JSON string.
        while fence in value:
            fence += "`"
        sections.append(f"### {item['chunk_id']}\n\n{fence}json\n{value}\n{fence}")
    return "\n\n".join(sections)


def export(model: Model, format: str = "json", query: str = "", layer_path: str | None = None,
           include_hidden: bool = True, include_definitions: bool = True,
           offset: int = 0, limit: int = 20) -> dict:
    if format not in {"json", "jsonl", "markdown"}:
        raise ValueError("format must be json, jsonl, or markdown")
    result = {"schema_version": "1.0", "source": model.source(), "units": model.units,
              "warnings": WARNINGS, "filters": {"query": query, "layer_path": layer_path,
              "include_hidden": include_hidden, "include_definitions": include_definitions},
              **page(chunks(model, query, layer_path, include_hidden, include_definitions), offset, limit)}
    if format != "json":
        items = result.pop("items")
        result["content"] = markdown(items) if format == "markdown" else "\n".join(
            json.dumps(item, ensure_ascii=False, allow_nan=False) for item in items)
    return result
