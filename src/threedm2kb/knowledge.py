"""Portable, paginated knowledge chunks and KB-ready product card drafting."""

from __future__ import annotations

import json
import re
from typing import Any

from .model import WARNINGS, Model, page
from .products import UNKNOWNS, facts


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


def _heading(bilingual: tuple[str, str], language: str) -> str:
    zh, en = bilingual
    if language == "zh":
        return zh
    if language == "en":
        return en
    return f"{en} / {zh}"


def _extract_keywords(facts_res: dict, units: str) -> list[str]:
    terms: list[str] = []
    seen: set[str] = set()

    def add(token: str) -> None:
        cleaned = token.strip()
        if not cleaned or "\ufffd" in cleaned or len(cleaned) < 2:
            return
        low = cleaned.casefold()
        if low not in seen:
            seen.add(low)
            terms.append(cleaned)

    def split_tokens(text: str) -> None:
        add(text)
        for part in re.split(r"[:/\s+_,，。()（）]+", text):
            if part:
                add(part)

    split_tokens(facts_res["selection"]["label"])
    add(units)
    for fact_row in facts_res["facts"]:
        kind = fact_row["kind"]
        val = fact_row["value"]
        if kind == "structure.sublayers":
            for sub in val:
                split_tokens(sub["layer_path"])
        elif kind == "structure.components":
            for name in val:
                split_tokens(name)
        elif kind == "spec.insert":
            add(val["thread"])
        elif kind == "spec.callout_feature":
            add(val["code"])
    for row in facts_res.get("callouts_declared_elsewhere", []):
        add(row["thread"])
        split_tokens(row["group"])
    for row in facts_res.get("feature_callouts_declared_elsewhere", []):
        for code in row["codes"]:
            add(code)
    for generic in ("CAD", "3DM", "dimensions", "envelope", "clearance", "panel",
                    "subassembly", "尺寸", "包络", "净空", "结构"):
        add(generic)
    return terms


def draft_kb_card(
    model: Model,
    *,
    product: str | None = None,
    layer_path: str | None = None,
    object_ids: list[str] | None = None,
    include_hidden: bool = False,
    artifact_paths: list[str] | None = None,
    language: str = "bilingual",
    max_section_chars: int = 2000,
) -> dict[str, Any]:
    """Build a read-only, heading-scoped Markdown KB card from CAD facts."""
    if language not in {"bilingual", "zh", "en"}:
        raise ValueError("language must be bilingual, zh, or en.")
    if not 500 <= max_section_chars <= 4000:
        raise ValueError("max_section_chars must be between 500 and 4000.")

    facts_res = facts(model, product=product, layer_path=layer_path,
                      object_ids=object_ids, include_hidden=include_hidden)
    sel = facts_res["selection"]
    label = sel["label"]
    card_id = f"{model.relative_path}:{label}"
    file_fingerprint = f"{model.relative_path}@{model.stat[0]}:{model.stat[1]}"
    sections: list[dict[str, Any]] = []

    def add_section(heading: str, evidence_kind: str, lines: list[str]) -> None:
        clean_lines = [line for line in lines if line]
        if not clean_lines:
            return
        groups: list[list[str]] = []
        current: list[str] = []
        # Reserve space for "## <heading> (Part 99)\n\n"
        overhead = len(heading) + 20
        budget = max(max_section_chars - overhead, 200)
        curr_len = 0
        for line in clean_lines:
            safe_line = line if len(line) <= budget else line[:budget - 1] + "…"
            step = len(safe_line) + (1 if current else 0)
            if current and curr_len + step > budget:
                groups.append(current)
                current = [safe_line]
                curr_len = len(safe_line)
            else:
                current.append(safe_line)
                curr_len += step
        if current:
            groups.append(current)
        for idx, grp in enumerate(groups, start=1):
            part_heading = heading if len(groups) == 1 else f"{heading} (Part {idx})"
            body = "\n".join(grp)
            full_block = f"## {part_heading}\n\n{body}"
            if len(full_block) > max_section_chars:
                max_body = max_section_chars - len(part_heading) - 5
                body = body[:max_body - 1] + "…"
                full_block = f"## {part_heading}\n\n{body}"
            sections.append({
                "heading": part_heading,
                "evidence_kind": evidence_kind,
                "char_count": len(full_block),
                "content": body,
                "markdown": full_block,
            })

    # 1. Overview & Provenance
    overview = [
        f"- **card_id**: `{card_id}`",
        "- **review_status**: `cad_derived_pending_review`",
        f"- **source_file**: `{model.relative_path}`",
        f"- **file_fingerprint**: `{file_fingerprint}`",
        f"- **model_units**: `{model.units}`",
        f"- **selection**: `{label}` (`{sel['level']}`, {sel['object_count']} placed objects)",
        "- Note / 说明: Derived directly from CAD model geometry and stored annotations; not a released shipping specification.",
    ]
    add_section(_heading(("概览与来源", "Overview & Provenance"), language), "model_structure", overview)

    # 2. Geometry Facts
    geom_lines = []
    for f in facts_res["facts"]:
        if f["kind"].startswith("geometry."):
            geom_lines.append(f"- **{f['kind']}**: {f['statement']} (`method`: `{f['method']}`)")
            geom_lines.append(f"  - *Limitation*: {f['limitations']}")
    add_section(_heading(("几何事实", "Geometry Facts"), language), "geometry_computation", geom_lines)

    # 3. Structure & Sub-assemblies
    struct_lines = []
    for f in facts_res["facts"]:
        if f["kind"] == "structure.sublayers":
            struct_lines.append(f"- {f['statement']}")
            for sub in f["value"]:
                size_note = (f", bbox `{' x '.join(str(v) for v in sub['size_xyz'])} {sub['units']}`"
                             if "size_xyz" in sub else "")
                struct_lines.append(
                    f"  - `{sub['layer_path']}`: {sub['object_count']} objs "
                    f"(visible {sub['visible_count']}, hidden {sub['hidden_count']}{size_note})"
                )
        elif f["kind"] == "structure.components":
            struct_lines.append(f"- **Block instances / 块实例**: {f['statement']}")
        elif f["kind"] == "structure.encoding_notice":
            struct_lines.append(f"- **Encoding notice / 编码提醒**: {f['statement']}")
    add_section(_heading(("结构与子装配", "Structure & Sub-assemblies"), language), "model_structure", struct_lines)

    # 4. Declared Callouts & Annotations
    callout_lines = []
    for f in facts_res["facts"]:
        if f["kind"] in {"spec.insert", "spec.callout_feature"}:
            callout_lines.append(f"- **{f['kind']}**: {f['statement']}")
        elif f["kind"] == "text.callouts":
            for item in f["value"][:20]:
                text_val = str(item["value"]).replace("\n", " ").strip()
                if text_val:
                    callout_lines.append(f"- `{item.get('layer_path') or 'selection'}`: {text_val}")
    for row in facts_res.get("callouts_declared_elsewhere", []):
        depth_str = f", drill depth {row['drill_depth']} {row['units']}" if row.get("drill_depth") else ""
        callout_lines.append(
            f"- **Elsewhere (`{row['group_kind']}:{row['group']}`)**: "
            f"{row['declared_count']} x {row['thread']}{depth_str} — verify applicability to this variant."
        )
    for row in facts_res.get("feature_callouts_declared_elsewhere", []):
        callout_lines.append(
            f"- **Elsewhere (`{row['group_kind']}:{row['group']}`)**: "
            f"{', '.join(row['codes'])} — verify applicability to this variant."
        )
    add_section(_heading(("标注与声明规格", "Declared Callouts & Annotations"), language), "source_text", callout_lines)

    # 5. Visual Artifacts (when provided)
    if artifact_paths:
        art_lines = [
            f"- `{p}` (model geometry illustration/drawing only; colors are illustrative, not finishes)"
            for p in artifact_paths if str(p).strip()
        ]
        add_section(_heading(("附图资产", "Visual Artifacts"), language), "model_structure", art_lines)

    # 6. Boundaries & AI Usage Rules
    rule_lines = [
        f"- **Unknown from CAD / CAD 无法证明**: {item}" for item in UNKNOWNS
    ]
    rule_lines.extend([
        "- Do not treat a single CAD pose envelope (`size_xyz`) as adjustable lift travel or verified shipping dimensions.",
        "- Do not cite render-material names or image pseudo-colors as production materials or finishes.",
        "- Verify `callouts_declared_elsewhere` belong to the queried product variant before quoting to a customer.",
        f"- Check `file_fingerprint` (`{file_fingerprint}`) when updating an existing KB entry.",
    ])
    add_section(_heading(("使用边界与 AI 规则", "Boundaries & AI Usage Rules"), language), "policy", rule_lines)

    # 7. Retrieval Keywords
    keywords = _extract_keywords(facts_res, model.units)
    kw_lines = [", ".join(keywords)]
    add_section(_heading(("检索关键词", "Retrieval Keywords"), language), "index_terms", kw_lines)

    full_md = f"# {label} ({model.relative_path})\n\n" + "\n\n".join(s["markdown"] for s in sections)
    return {
        "schema_version": "1.0",
        "card_id": card_id,
        "review_status": "cad_derived_pending_review",
        "language": language,
        "source": model.source(**({"layer_path": sel["layer_path"]} if sel["layer_path"] else {})),
        "file_fingerprint": file_fingerprint,
        "units": model.units,
        "selection": sel,
        "max_section_chars": max_section_chars,
        "section_count": len(sections),
        "sections": sections,
        "markdown": full_md,
        "warnings": WARNINGS,
        "next_steps": [
            "search target KB for card_id or product keywords before writing, and amend existing record rather than appending duplicates",
            "keep review_status=cad_derived_pending_review until verified by a product owner or datasheet",
            "re-run draft_kb_card when file_fingerprint changes",
        ],
    }
