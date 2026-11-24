import asyncio
import json

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from threedm2kb.cli import client_config


async def exercise(root, path):
    config = client_config(root)["mcpServers"]["3dm2kb"]
    parameters = StdioServerParameters(**config, env=None, cwd=str(root.parent))
    async with stdio_client(parameters) as (read, write), ClientSession(read, write) as session:
        init = await session.initialize()
        assert "3dm2kb" in init.serverInfo.name
        assert "next_offset" in init.instructions
        tools = await session.list_tools()
        assert {t.name for t in tools.tools} == {
            "list_models", "open_model", "get_model_summary", "list_products",
            "spec_facts", "compare_geometry", "draft_kb_card", "search_model",
            "get_object_details",
            "extract_annotations", "measure_geometry", "render_view", "export_mesh",
            "export_drawing", "export_sheet", "export_knowledge", "close_model"}

        async def call(name, **args):
            result = await session.call_tool(name, args)
            assert not result.isError, result.content
            assert result.structuredContent is not None
            return result.structuredContent

        listing = await call("list_models")
        assert path.name in [i["path"] for i in listing["items"]]
        opened = await call("open_model", path=path.name)
        mid = opened["source"]["model_id"]
        assert (await call("get_model_summary", model_id=mid))["object_count"] > 0
        for kind in ["layers", "blocks", "materials", "document"]:
            await call("search_model", model_id=mid, entity_type=kind, limit=2)
        objects = await call("search_model", model_id=mid, include_definitions=False, limit=2)
        await call("get_object_details", model_id=mid,
                   object_ids=[i["object_id"] for i in objects["items"]])
        grouped = await call("list_products", model_id=mid)
        assert grouped["product_count"] >= 1
        facts = await call("spec_facts", model_id=mid,
                           product=grouped["products"]["items"][0]["product"])
        assert facts["fact_count"] >= 1
        assert all(row["method"] for row in facts["facts"])
        rendered = await call("render_view", model_id=mid, view="front", width=400,
                              height=300,
                              product=grouped["products"]["items"][0]["product"])
        assert rendered["output"].endswith(".png")
        assert (path.parent / rendered["output"]).is_file()
        exported = await call("export_mesh", model_id=mid, format="stl",
                              product=grouped["products"]["items"][0]["product"])
        assert exported["output"].endswith(".stl")
        assert (path.parent / exported["output"]).is_file()
        drawn = await call("export_drawing", model_id=mid, view="front", width=600,
                           height=500,
                           product=grouped["products"]["items"][0]["product"])
        assert drawn["output"].endswith(".svg")
        assert (path.parent / drawn["output"]).is_file()
        sheet = await call("export_sheet", model_id=mid, width=1200, height=900,
                           product=grouped["products"]["items"][0]["product"])
        assert sheet["output"].endswith(".svg")
        assert (path.parent / sheet["output"]).is_file()
        prod_items = [item["product"] for item in grouped["products"]["items"]
                      if item["object_count"] > item["hidden_object_count"]
                      and "error" not in item.get("envelope", {})]
        other_prod = prod_items[1] if len(prod_items) > 1 else prod_items[0]
        compared = await call("compare_geometry", model_id=mid,
                              product_a=prod_items[0], product_b=other_prod)
        assert "gap_xyz" in compared and "min_bbox_distance" in compared
        card = await call("draft_kb_card", model_id=mid, product=prod_items[0],
                          artifact_paths=[rendered["output"], sheet["output"]])
        assert card["review_status"] == "cad_derived_pending_review"
        assert card["section_count"] >= 4
        annotations = await call("extract_annotations", model_id=mid, limit=2)
        assert annotations["total"] > 0
        measured = await call("measure_geometry", model_id=mid, point_a=[0, 0, 0], point_b=[3, 4, 0])
        assert measured["distance"] == 5
        solids = await call("search_model", model_id=mid, geometry_type="Brep",
                            include_definitions=False, limit=1)
        assert solids["items"]
        measured = await call("measure_geometry", model_id=mid,
                              object_ids=[solids["items"][0]["object_id"]])
        assert measured["complete"]
        assert all(v > 0 for v in measured["size_xyz"])
        bad = await session.call_tool("measure_geometry", {"model_id": mid})
        assert bad.isError
        for format in ["json", "markdown", "jsonl"]:
            package = await call("export_knowledge", model_id=mid, format=format, limit=2)
            assert package["total"] >= 2
            assert package["next_offset"] == 2
        resource = await session.read_resource(f"threedm://models/{mid}/summary")
        assert json.loads(resource.contents[0].text)["source"]["model_id"] == mid
        await session.read_resource("threedm://guide")
        prompts = await session.list_prompts()
        assert any(p.name == "answer_product_question" for p in prompts.prompts)
        await session.get_prompt("answer_product_question", {"question": "桌板多大？"})
        await call("close_model", model_id=mid)
        bad = await session.call_tool("get_model_summary", {"model_id": mid})
        assert bad.isError


def test_stdio_workflow(cad):
    asyncio.run(exercise(cad["root"], cad["path"]))


@pytest.mark.sample
def test_private_sample_stdio(sample_path):
    asyncio.run(exercise(sample_path.parent, sample_path))
