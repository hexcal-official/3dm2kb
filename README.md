# 3dm2kb — Rhino 3DM MCP Server

**English** | [简体中文](README.zh-CN.md)

> [Hexcal](https://www.hexcal.com/) creates products for modern workspaces, including the Hexcal Studio series, standing desks, monitor arms, and desk accessories. 3dm2kb helps agents investigate product design files and turn CAD evidence into traceable knowledge.

A local [Model Context Protocol](https://modelcontextprotocol.io/) server for Rhino `.3dm` files. Search design information, inspect annotations, measure selected geometry, and export knowledge with source references. Built with the official [rhino3dm](https://www.rhino3d.com/features/rhino3dm/) library and [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk). No Rhino installation or API key required; models stay local.

## Features

- **Local MCP server**: seventeen tools, workflow resources, and a product-question prompt over stdio.
- **CAD search**: inspect objects, layers, block definitions, annotations (with locations where present), and properties without Rhino.
- **Traceable evidence**: retain file, object, layer, and unit references; distinguish source text, model structure, and geometry calculations.
- **Knowledge export & KB cards**: retrieve paginated raw chunks (`export_knowledge`), draft bounded read-only Markdown product cards (`draft_kb_card`), or export JSON, JSONL, Markdown, and cards with the CLI.
- **Products, facts & clearance**: group placed objects into layer-root assemblies with immediate sublayers (`list_products`), derive citable facts (`spec_facts`), and check per-axis clearance or overlap between two selections (`compare_geometry`).
- **Images, drawings & sheets**: use cached Rhino meshes (or hole-bridging earcut + UV fallback) to write orthographic PNG renders, SVG line drawings with partial hidden-line splitting, multi-view sheets, and STL/GLB meshes; every export is a new file and states that it depicts model geometry, not a released specification.
- **Read-only access**: restrict reads to a configured root, enforce paths after resolving symlinks, and leave source CAD untouched. No model uploads or external file reference traversal.

Current version: `0.1.0`. Transport: local stdio.

## Quick start

Requires [uv](https://docs.astral.sh/uv/) and Python 3.11+. Run these commands from the project checkout; uv manages the project's Python environment.

```sh
uv sync --locked
uv run 3dm2kb doctor
uv run 3dm2kb config
uv run 3dm2kb
```

The final command starts the stdio MCP server and waits for a client. It is not an interactive CLI. Diagnostics go to stderr; stdout is reserved for the MCP protocol.

By default, the model root is `subjects/` in the current directory if it exists, or the current directory otherwise. Set an explicit access boundary with `--root /absolute/model/directory`. This is a top-level option and must precede the subcommand. The server cannot read outside this root, follow external model references, or access the network.

## Connect an MCP client

Generate a local client configuration:

```sh
uv run 3dm2kb config > .mcp.json
```

To use a different model directory:

```sh
uv run 3dm2kb --root /absolute/model/directory config > .mcp.json
```

The output is standard `mcpServers` JSON with the absolute paths to the project's Python interpreter and model root. Clients that support project-level `.mcp.json` can read it directly; for other clients, register a local stdio server using its `command` and `args` fields. The generated command works from other working directories without requiring uv on the client's PATH.

Regenerate the configuration after moving the checkout or rebuilding the environment. `.mcp.json` is ignored by Git. Generating it does not change global client settings or load the server into an existing chat; registration depends on your client.

### Agent workflow

The server exposes startup instructions, the `threedm://guide` resource, the `threedm://models/{model_id}/summary` resource template, and the `answer_product_question` prompt.

1. Call `list_models()` and pass a returned `path` to `open_model(path)`.
2. Retain `source.model_id` for subsequent calls.
3. Call `list_products(model_id)` to see layer-root assemblies, envelopes, and immediate sublayer breakdowns.
4. Call `spec_facts(model_id, product=...)` (or `layer_path=...`) to gather derived geometry facts, sublayers, and declared callouts; use `compare_geometry` when checking spacing or overlap between two parts/assemblies, and `search_model` / `extract_annotations` / `measure_geometry` for deeper evidence.
5. Call `render_view`, `export_drawing`, `export_sheet`, or `export_mesh` when visual illustrations or multi-view drawings help answer a customer question.
6. Call `draft_kb_card` (read-only, bounded sections with `card_id`, `file_fingerprint`, `review_status="cad_derived_pending_review"`, and retrieval keywords) to hand findings to a downstream KB layer without writing to disk.
7. Cite the file, object ID, layer, and evidence type in every answer, and explicitly state CAD unknowns.

Model IDs are valid only for the current server process. Up to two models can remain open. Reopening an unchanged file reuses the loaded model; `close_model` releases its memory. Reopen a file after it changes to avoid mixing stale geometry with current file data. The first read of a large file can take several seconds; later queries reuse its in-memory index.

## MCP reference

| Tool | Purpose |
| --- | --- |
| `list_models` | Discover `.3dm` files under the root, with filename search and pagination |
| `open_model` | Open a file and return `source.model_id`, units, object counts, and next steps |
| `get_model_summary` | Read structure, tolerances, sample layers, and text availability |
| `search_model` | Search objects, layers, block definitions, render materials, or document properties |
| `get_object_details` | Inspect 1–100 object IDs, including properties, block transforms, groups, and material references |
| `extract_annotations` | Extract text, dimensions, leaders, TextDots, document notes, and object User Text, with spatial locations where available |
| `list_products` | Group placed objects into layer-root assemblies with envelopes, immediate sublayers, object counts, and block instance counts |
| `spec_facts` | Derive citable facts for one product or selection: envelope, panel, clearance below the panel, sublayers, insert/radius callouts, components, verbatim callouts |
| `compare_geometry` | Compare per-axis clearance, minimum AABB distance, center offset, and AABB overlap between two selections |
| `measure_geometry` | Compute XYZ bounds for selected objects or layers, or distance between two input coordinates, with unit conversion |
| `draft_kb_card` | Prepare a read-only, section-bounded Markdown KB card (`card_id`, `file_fingerprint`, `review_status`, unknowns, keywords) |
| `export_knowledge` | Return paginated JSON, JSONL, or Markdown raw knowledge chunks for a KB ingestion layer |
| `render_view` | Write a supersampled orthographic PNG (`iso`, `front`, `side`, `plan`) of a product, layer, or object selection |
| `export_mesh` | Write an STL (Z-up, model units) or GLB (Y-up) mesh of the same selections |
| `export_drawing` | Write an SVG line drawing with hidden-line removal, dimensions, adaptive scale bar, and caption |
| `export_sheet` | Write a single-scale multi-view SVG sheet (`front`, `side`, `plan`) with frame, title block, scale bar, and first-angle symbol |
| `close_model` | Release a loaded model without modifying the source file |

Paginated responses default to 20 items; `limit` accepts 1–100. Continue with the returned `next_offset` until it is `null`. Empty queries list entities. A full `layer_path` matches that layer and its descendants. Use geometry type names returned by the file, such as `Brep`, `InstanceReference`, or `DimLinear`.

Search includes hidden objects and block-definition geometry by default so design notes remain discoverable. Set `include_hidden=false` to exclude objects hidden directly or through parent layers. Set `include_definitions=false` to search placed top-level objects only. Definition members are not additional placed parts; search results are not a bill of materials.

### Geometry measurements

- Select `object_ids` or a `layer_path` explicitly. The server does not treat the entire scene as one product.
- Layer-based measurements select visible top-level objects by default and do not double-count block definitions. Explicit IDs select those objects even when hidden.
- Nested blocks are expanded and all instance transforms are applied to leaf geometry before computing bounds. A selected block includes all its members, including hidden members. Unrelated definition-local or layout coordinate spaces cannot be combined.
- `size_xyz` is a conservative bound aligned to the model axes. It may include auxiliary geometry and does not establish product width, depth, height, or adjustment travel. If `complete=false`, inspect `issues` before using the partial result.
- `output_units` accepts standard Rhino names such as `Millimeters`, `Centimeters`, `Meters`, and `Inches`. Omit it to retain model units. Undefined or custom units are not guessed.
- For point-to-point distance, `point_a` and `point_b` must use model units. The result is based on the supplied coordinates; it does not establish a relationship to a particular part feature.

## Knowledge export

The MCP `export_knowledge` tool returns data without writing to disk or a knowledge base. It includes document and object text, layer structure, named objects, block instances, and block definitions. It does not dump all raw geometry into context or invent verified product specifications.

Each chunk preserves:

| Field | Meaning |
| --- | --- |
| `chunk_id` | Root-relative file path + source entity ID/field + part number. Stable when reopening the same file; changes if the path or object ID changes. Useful for KB updates. |
| `source` | File, size, modification time, session model ID, and applicable object ID, layer, or field |
| `evidence_kind` | `source_text` or `model_structure`; measurements separately return `geometry_computation` |
| `model_units` | Model units retained in every chunk for independent retrieval. Annotation display scales or overrides may differ; model units do not prove a label's display units. |
| `text`, `part` | Up to 2,000 characters per part. Long records span multiple chunks; join parts in order to recover the complete source JSON record. |

Export packages retain `schema_version`, units, filters, and interpretation warnings. JSONL and Markdown also include model-context chunks. For KB updates, use the complete export and remove stale chunks for that file in your ingestion layer. The first page alone is incomplete, and a filtered export does not represent the entire file. The tool does not delete or overwrite KB records.

The CLI can inspect products, derive facts, compare clearances, export visuals/sheets, draft KB cards, and export all chunks in one operation. For a file named `product.3dm` under the root:

```sh
uv run 3dm2kb inspect product.3dm
uv run 3dm2kb products product.3dm
uv run 3dm2kb facts product.3dm --product Desk
uv run 3dm2kb compare product.3dm --product-a Desk --product-b Drawer
uv run 3dm2kb render product.3dm --product Desk --view iso
uv run 3dm2kb drawing product.3dm --product Desk --view front
uv run 3dm2kb sheet product.3dm --product Desk
uv run 3dm2kb kb-card product.3dm --product Desk --output exports/desk-card.md
uv run 3dm2kb export product.3dm --output exports/product.json
uv run 3dm2kb export product.3dm --format markdown --output exports/product.md
uv run 3dm2kb export product.3dm --format jsonl --output exports/product.jsonl
```

Use `--query` and `--layer-path` to narrow the export, `--visible-only` to exclude hidden objects, and `--placed-only` to exclude definition geometry and records. CLI exports create new files exclusively: existing files are never overwritten, and `.3dm` output paths are rejected. `subjects/`, `exports/`, and `.mcp.json` are ignored by Git.

## Evidence and scope

Design files may differ from shipped products. Text is preserved as stored and may contain dimension overrides or unresolved fields. Render-material names do not verify production materials. Geometry alone cannot establish load ratings, certifications, warranties, or weight. When evidence is missing, agents should say so and consult manuals or other knowledge sources.

3dm2kb does not call an LLM or execute instructions found in a model. Names, annotations, and properties are treated as source data to cite. This version supports structure, properties, text, geometry bounds/comparison, cached Rhino meshes with planar hole-bridging fallback, orthographic renders/drawings/multi-view sheets, mesh exports, and read-only KB draft cards. Direct writes to external knowledge bases, photorealistic material rendering, cross-version diffing, and certified engineering tolerances or load ratings are outside its scope.

## Development

```sh
uv run ruff check .
uv run pytest -q
uv run pytest -q --sample
uv build
```

The standard tests generate synthetic 3DM files in temporary directories. They cover nested block rotation and translation, units, hidden parent layers, provenance, pagination, long text, root boundaries, source changes, CLI exports, and real MCP client calls.

`--sample` additionally runs a full stdio MCP workflow against the first local `.3dm` file in `subjects/`. It skips when no private sample is present and does not download test data. Keep company CAD and extracted product information out of Git.
