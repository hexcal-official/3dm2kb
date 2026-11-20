import xml.etree.ElementTree as ET

import pytest

from threedm2kb.model import ModelStore
from threedm2kb.sheet import SHEET_VIEWS, write_sheet

SVG = "{http://www.w3.org/2000/svg}"


def _sheet(cad, **kwargs):
    store = ModelStore(cad["root"])
    model = store.get(store.open(cad["path"].name)["source"]["model_id"])
    result = write_sheet(model, layer_path="产品", out_dir=store.export_dir(), **kwargs)
    root = ET.fromstring((cad["root"] / result["output"]).read_text(encoding="utf-8"))
    return result, root


def test_sheet_holds_every_view_at_one_scale(cad):
    result, root = _sheet(cad, width=1200, height=900)
    assert (int(root.get("width")), int(root.get("height"))) == (1200, 900)
    nested = [node for node in root.iter(f"{SVG}svg") if node is not root]
    assert len(nested) == len(SHEET_VIEWS) == len(result["views"])
    texts = [node.text or "" for node in root.iter(f"{SVG}text")]
    for label in ("主视图", "左视图", "俯视图"):
        assert any(label in text for text in texts)
    assert any("投影" in text for text in texts)
    assert result["ratio"].startswith("1 : ")
    assert result["views"] == list(SHEET_VIEWS)
    # One scale for the whole sheet: each view is embedded at the sheet scale.
    scales = list(result["scale_mm_per_px"].values())
    assert len(scales) == len(result["views"])
    assert max(scales) - min(scales) < 1e-6


def test_sheet_marks_hidden_structure_only_where_asked(cad):
    result, root = _sheet(cad, width=1200, height=900)
    assert result["hidden_views"] == ["plan"]
    hidden = [node for node in root.iter(f"{SVG}path")
              if "hidden" in (node.get("class") or "") and node.get("d")]
    assert bool(hidden) == (result["hidden_chain_count"] > 0)


def test_sheet_rejects_an_unknown_view(cad):
    store = ModelStore(cad["root"])
    model = store.get(store.open(cad["path"].name)["source"]["model_id"])
    with pytest.raises(ValueError, match="views must be"):
        write_sheet(model, layer_path="产品", views=("front", "top"),
                    out_dir=store.export_dir())
