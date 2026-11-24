"""CLI and portable MCP client configuration."""

from __future__ import annotations

import argparse
import json
import sys
from importlib.metadata import version
from pathlib import Path

from .drawing import write_drawing
from .knowledge import chunks, draft_kb_card, markdown
from .mesh import FORMATS, write_mesh
from .model import WARNINGS, ModelStore
from .products import compare, facts, products
from .render import VIEWS, render_png
from .sheet import SHEET_VIEWS, write_sheet


def client_config(root: Path) -> dict:
    return {"mcpServers": {"3dm2kb": {"command": sys.executable, "args": [
        "-m", "threedm2kb", "--root", str(root.resolve()),
    ]}}}


def main() -> None:
    parser = argparse.ArgumentParser(description="Read Rhino .3dm files for agents and knowledge bases.")
    default_root = Path.cwd() / "subjects" if (Path.cwd() / "subjects").is_dir() else Path.cwd()
    parser.add_argument("--root", type=Path, default=default_root, help="Model directory access boundary (default: ./subjects if present, else cwd)")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("serve", help="Start stdio MCP server (default command)")
    sub.add_parser("config", help="Print MCP client JSON using absolute paths")
    sub.add_parser("doctor", help="Check dependencies and discover local model files")
    inspect = sub.add_parser("inspect", help="Read one file and print its summary as JSON")
    inspect.add_argument("path")

    prod_cmd = sub.add_parser("products", help="List layer-root product assemblies and sublayers")
    prod_cmd.add_argument("path")
    prod_cmd.add_argument("--visible-only", action="store_true")
    prod_cmd.add_argument("--offset", type=int, default=0)
    prod_cmd.add_argument("--limit", type=int, default=20)

    facts_cmd = sub.add_parser("facts", help="Derive deterministic CAD facts for a product or layer")
    facts_cmd.add_argument("path")
    facts_cmd.add_argument("--product")
    facts_cmd.add_argument("--layer-path")
    facts_cmd.add_argument("--include-hidden", action="store_true")

    cmp_cmd = sub.add_parser("compare", help="Compare clearance and overlap between two selections")
    cmp_cmd.add_argument("path")
    cmp_cmd.add_argument("--product-a")
    cmp_cmd.add_argument("--layer-path-a")
    cmp_cmd.add_argument("--product-b")
    cmp_cmd.add_argument("--layer-path-b")
    cmp_cmd.add_argument("--output-units")
    cmp_cmd.add_argument("--include-hidden", action="store_true")

    card_cmd = sub.add_parser("kb-card", help="Draft a read-only KB product card (JSON or Markdown)")
    card_cmd.add_argument("path")
    card_cmd.add_argument("--product")
    card_cmd.add_argument("--layer-path")
    card_cmd.add_argument("--include-hidden", action="store_true")
    card_cmd.add_argument("--language", choices=["bilingual", "zh", "en"], default="bilingual")
    card_cmd.add_argument("--artifact", action="append", metavar="PATH")
    card_cmd.add_argument("--max-section-chars", type=int, default=2000)
    card_cmd.add_argument("--output", type=Path)

    export = sub.add_parser("export", help="Export all KB chunks to a new local file")
    export.add_argument("path")
    export.add_argument("--output", type=Path, required=True)
    export.add_argument("--format", choices=["json", "jsonl", "markdown"], default="json")
    export.add_argument("--query", default="")
    export.add_argument("--layer-path")
    export.add_argument("--visible-only", action="store_true")
    export.add_argument("--placed-only", action="store_true")

    render = sub.add_parser("render", help="Render one product or layer to a new PNG")
    render.add_argument("path")
    render.add_argument("--product")
    render.add_argument("--layer-path")
    render.add_argument("--view", choices=sorted(VIEWS), default="iso")
    render.add_argument("--width", type=int, default=1600)
    render.add_argument("--height", type=int, default=1200)
    render.add_argument("--azimuth", type=float)
    render.add_argument("--elevation", type=float)
    render.add_argument("--hide-object", action="append", metavar="ID")
    render.add_argument("--supersample", type=int, default=2)
    render.add_argument("--out-dir", default="exports")
    render.add_argument("--clip-min", type=float, nargs=3)
    render.add_argument("--clip-max", type=float, nargs=3)

    mesh = sub.add_parser("mesh", help="Export one product or layer as a new STL or GLB file")
    mesh.add_argument("path")
    mesh.add_argument("--format", choices=list(FORMATS), default="stl")
    mesh.add_argument("--product")
    mesh.add_argument("--layer-path")
    mesh.add_argument("--out-dir", default="exports/meshes")

    drawing = sub.add_parser("drawing", help="Export one product or layer as a new SVG drawing")
    drawing.add_argument("path")
    drawing.add_argument("--product")
    drawing.add_argument("--layer-path")
    drawing.add_argument("--view", choices=["front", "side", "plan", "iso"], default="front")
    drawing.add_argument("--width", type=int, default=1600)
    drawing.add_argument("--height", type=int, default=1200)
    drawing.add_argument("--min-angle", type=float, default=20.0)
    drawing.add_argument("--mode", choices=("outline", "edges"), default="outline")
    drawing.add_argument("--hide-object", action="append", metavar="ID",
                         help="Object id (or its 8-character prefix) to leave out of the drawing")
    drawing.add_argument("--relief-px", type=float, default=3.0)
    drawing.add_argument("--min-chain-px", type=float, default=9.0)
    drawing.add_argument("--supersample", type=int, default=2)
    drawing.add_argument("--min-object-mm", type=float, default=20.0)
    drawing.add_argument("--out-dir", default="exports/drawings")
    drawing.add_argument("--clip-min", type=float, nargs=3)
    drawing.add_argument("--clip-max", type=float, nargs=3)

    sheet = sub.add_parser("sheet", help="Export one product or layer as a multi-view SVG sheet")
    sheet.add_argument("path")
    sheet.add_argument("--product")
    sheet.add_argument("--layer-path")
    sheet.add_argument("--title")
    sheet.add_argument("--width", type=int, default=2400)
    sheet.add_argument("--height", type=int, default=1700)
    sheet.add_argument("--views", nargs="+", choices=("front", "side", "plan"))
    sheet.add_argument("--mode", choices=("outline", "edges"), default="outline")
    sheet.add_argument("--hide-object", action="append", metavar="ID",
                       help="Object id (or its 8-character prefix) to leave out of the sheet")
    sheet.add_argument("--min-object-mm", type=float, default=20.0)
    sheet.add_argument("--supersample", type=int, default=2)
    sheet.add_argument("--out-dir", default="exports/drawings")
    sheet.add_argument("--clip-min", type=float, nargs=3)
    sheet.add_argument("--clip-max", type=float, nargs=3)

    args = parser.parse_args()
    try:
        if args.command in {None, "serve"}:
            from .server import create_server
            create_server(args.root).run(transport="stdio")
            return
        if args.command == "config":
            store = ModelStore(args.root)  # Reject typos in the configured root immediately.
            result = client_config(store.root)
        elif args.command == "doctor":
            store = ModelStore(args.root)
            result = {"python": sys.version.split()[0], "mcp": version("mcp"),
                      "rhino3dm": version("rhino3dm"), "root": str(store.root),
                      "models": store.discover(), "transport": "stdio", "requires_rhino": False}
        else:
            store = ModelStore(args.root)
            summary = store.open(args.path)
            model = store.get(summary["source"]["model_id"])
            if args.command == "inspect":
                result = summary
            elif args.command == "products":
                result = products(model, include_hidden=not args.visible_only,
                                  offset=args.offset, limit=args.limit)
            elif args.command == "facts":
                result = facts(model, product=args.product, layer_path=args.layer_path,
                               include_hidden=args.include_hidden)
            elif args.command == "compare":
                result = compare(
                    model,
                    product_a=args.product_a, layer_path_a=args.layer_path_a,
                    product_b=args.product_b, layer_path_b=args.layer_path_b,
                    include_hidden=args.include_hidden, output_units=args.output_units,
                )
            elif args.command == "kb-card":
                card = draft_kb_card(
                    model, product=args.product, layer_path=args.layer_path,
                    include_hidden=args.include_hidden, artifact_paths=args.artifact,
                    language=args.language, max_section_chars=args.max_section_chars,
                )
                if args.output is not None:
                    output = args.output.expanduser().resolve()
                    if output.suffix.casefold() == ".3dm":
                        raise ValueError("Knowledge card outputs cannot use a .3dm extension.")
                    output.parent.mkdir(parents=True, exist_ok=True)
                    content = (card["markdown"] if output.suffix.casefold() == ".md"
                               else json.dumps(card, ensure_ascii=False, indent=2, allow_nan=False))
                    with output.open("x", encoding="utf-8") as stream:
                        stream.write(content + "\n")
                    result = {"output": str(output), "card_id": card["card_id"],
                              "section_count": card["section_count"],
                              "review_status": card["review_status"]}
                else:
                    result = card
            elif args.command == "render":
                if (args.clip_min is None) != (args.clip_max is None):
                    raise ValueError("--clip-min and --clip-max must be supplied together.")
                clip = None if args.clip_min is None else {"min": args.clip_min,
                                                          "max": args.clip_max}
                result = render_png(model, product=args.product, layer_path=args.layer_path,
                                    view=args.view, width=args.width, height=args.height,
                                    azimuth=args.azimuth, elevation=args.elevation,
                                    hide_objects=args.hide_object, supersample=args.supersample,
                                    out_dir=store.export_dir(args.out_dir), clip=clip)
            elif args.command == "sheet":
                if (args.clip_min is None) != (args.clip_max is None):
                    raise ValueError("--clip-min and --clip-max must be supplied together.")
                clip = None if args.clip_min is None else {"min": args.clip_min,
                                                          "max": args.clip_max}
                result = write_sheet(model, product=args.product, layer_path=args.layer_path,
                                     title=args.title,
                                     views=tuple(args.views) if args.views else SHEET_VIEWS,
                                     width=args.width, height=args.height,
                                     out_dir=store.export_dir(args.out_dir), clip=clip,
                                     hide_objects=args.hide_object, mode=args.mode,
                                     min_object_mm=args.min_object_mm,
                                     supersample=args.supersample)
            elif args.command == "drawing":
                if (args.clip_min is None) != (args.clip_max is None):
                    raise ValueError("--clip-min and --clip-max must be supplied together.")
                clip = None if args.clip_min is None else {"min": args.clip_min,
                                                          "max": args.clip_max}
                result = write_drawing(model, product=args.product, layer_path=args.layer_path,
                                       view=args.view, width=args.width, height=args.height,
                                       min_angle=args.min_angle, mode=args.mode,
                                       min_object_mm=args.min_object_mm,
                                       hide_objects=args.hide_object,
                                       relief_px=args.relief_px,
                                       min_chain_px=args.min_chain_px,
                                       supersample=args.supersample,
                                       out_dir=store.export_dir(args.out_dir), clip=clip)
            elif args.command == "mesh":
                result = write_mesh(model, format=args.format, product=args.product,
                                    layer_path=args.layer_path,
                                    out_dir=store.export_dir(args.out_dir))
            else:
                output = args.output.expanduser().resolve()
                # Never overwrite a CAD file or any existing user file.
                if output.suffix.casefold() == ".3dm":
                    raise ValueError("Knowledge exports cannot use a .3dm extension.")
                output.parent.mkdir(parents=True, exist_ok=True)
                items = chunks(model, args.query, args.layer_path,
                               not args.visible_only, not args.placed_only)
                package = {"schema_version": "1.0", "source": summary["source"],
                           "units": summary["units"], "warnings": WARNINGS, "items": items,
                           "total": len(items), "next_offset": None,
                           "filters": {"query": args.query, "layer_path": args.layer_path,
                                       "include_hidden": not args.visible_only,
                                       "include_definitions": not args.placed_only}}
                if args.format == "json":
                    content = json.dumps(package, ensure_ascii=False, indent=2, allow_nan=False)
                elif args.format == "jsonl":
                    content = "\n".join(json.dumps(i, ensure_ascii=False, allow_nan=False) for i in items)
                else:
                    content = "# 3DM knowledge export\n\n" + markdown(items)
                with output.open("x", encoding="utf-8") as stream:
                    stream.write(content + "\n")
                result = {"output": str(output), "format": args.format, "chunk_count": len(items)}
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    except (ValueError, OSError, RuntimeError) as exc:
        print(f"3dm2kb: {exc}", file=sys.stderr)
        raise SystemExit(1) from None
