import xml.etree.ElementTree as ET

import numpy as np
import pytest

from threedm2kb.drawing import write_drawing
from threedm2kb.model import ModelStore

SVG = "{http://www.w3.org/2000/svg}"


def _open(cad):
    store = ModelStore(cad["root"])
    model = store.get(store.open(cad["path"].name)["source"]["model_id"])
    return store, model


def _root(path):
    return ET.fromstring(path.read_text(encoding="utf-8"))


def test_draws_lines_and_dimensions(cad, tmp_path):
    store, model = _open(cad)
    result = write_drawing(model, layer_path="产品", view="front", width=600, height=500,
                           out_dir=store.export_dir())
    root = _root(tmp_path / result["output"])
    assert (int(root.get("width")), int(root.get("height"))) == (600, 500)
    body = next(iter(root.iter(f"{SVG}path"))).get("d")
    assert body.count("M") == result["visible_segments"] > 0
    texts = [node.text for node in root.iter(f"{SVG}text")]
    assert result["dimensions"][0] in texts and result["dimensions"][1] in texts
    assert result["method"].startswith("orthographic_edges")
    assert any("not a verified specification" in text for text in texts)


def test_hidden_lines_are_sampled_not_drawn_through(cad, tmp_path):
    store, model = _open(cad)
    # The fixture stacks a placed instance above the direct part, so a plan view
    # must drop most edges and keep far fewer than it collects.
    result = write_drawing(model, layer_path="产品", view="plan", width=600, height=500,
                           out_dir=store.export_dir())
    assert result["visible_segments"] < result["edge_count"]
    assert result["bytes"] > 0


def test_clip_and_view_are_validated(cad):
    store, model = _open(cad)
    with pytest.raises(ValueError, match="view must be"):
        write_drawing(model, layer_path="产品", view="back", out_dir=store.export_dir())
    with pytest.raises(ValueError, match="nothing to draw"):
        write_drawing(model, layer_path="产品", out_dir=store.export_dir(),
                      clip={"min": [-90, -90, -90], "max": [-50, -50, -50]})
    with pytest.raises(ValueError, match="min must not exceed"):
        write_drawing(model, layer_path="产品", out_dir=store.export_dir(),
                      clip={"min": [10, 10, 10], "max": [0, 0, 0]})


def test_visibility_marks_occluded_samples_only():
    zbuffer = np.full((10, 10), -np.inf)
    zbuffer[4:6, 4:6] = 100.0
    starts = np.array([[4.0, 4.0]])
    ends = np.array([[4.0, 4.0]])
    depths = np.array([[90.0, 90.0]])
    assert write_hidden(starts, ends, depths, zbuffer).all()
    nearer = np.array([[110.0, 110.0]])
    assert not write_hidden(starts, ends, nearer, zbuffer).any()


def write_hidden(starts, ends, depths, zbuffer):
    from threedm2kb.drawing import _visible_runs
    return _visible_runs(starts, ends, depths, zbuffer, tolerance=1.0)
