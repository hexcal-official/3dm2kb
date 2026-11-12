# Development

- Use project-managed Python through `uv run`; do not use system Python.
- Verify changes with `uv run ruff check .` and `uv run pytest -q`. Use `uv run pytest -q --sample` when changing parsing, measurement, provenance, or MCP behavior and a local sample exists.
- Use Conventional Commits in English, matching existing history. Keep implementation layers in separate commits for substantial work.
- `subjects/` contains private company CAD. Never commit it or extracted product data. Local knowledge outputs belong in ignored `exports/`; local MCP configuration belongs in ignored `.mcp.json`.
- Keep source CAD read-only. MCP must not upload models, follow external file references, or write to KB. CLI exports create new files exclusively and never overwrite existing files or CAD.
- Resolve file paths and enforce the configured root, including symlinks. Keep errors actionable without dumping model contents.
- Keep source text, render-material metadata, geometric calculations and verified product specifications distinct. Preserve file/object/layer provenance, model units and incomplete-measurement warnings.
- Apply nested block transforms before measuring. Do not count definition members as additional placed parts, combine unrelated local coordinate spaces, or label scene bounds as product dimensions.
- Keep stdio stdout exclusively for MCP. Put diagnostics on stderr. Paginate search/extraction/export responses and retain all source text across chunk parts.
