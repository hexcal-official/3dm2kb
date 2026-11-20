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


def test_outline_mode_draws_the_visible_union(cad, tmp_path):
    store, model = _open(cad)
    result = write_drawing(model, layer_path="产品", view="front", width=600, height=500,
                           out_dir=store.export_dir())
    root = _root(tmp_path / result["output"])
    assert (int(root.get("width")), int(root.get("height"))) == (600, 500)
    body = "".join(node.get("d", "") for node in root.iter(f"{SVG}path")
                   if "edge" in (node.get("class") or ""))
    assert body.count("M") == result["chain_count"] > 0
    assert result["visible_segments"] >= result["chain_count"]
    texts = [node.text for node in root.iter(f"{SVG}text")]
    assert result["dimensions"][0] in texts and result["dimensions"][1] in texts
    assert result["method"] == "orthographic_outline_traced_from_the_depth_buffer"
    # The dimension is the measured size, not the triangle envelope.
    measured = model.measure(layer_path="产品")["size_xyz"]
    assert float(result["dimensions"][0]) == pytest.approx(round(measured[0], 1))
    assert result["scale_mm_per_px"] > 0
    assert any("not a verified specification" in text for text in texts)


def test_edge_mode_hides_what_the_depth_buffer_covers(cad, tmp_path):
    store, model = _open(cad)
    # The fixture stacks a placed instance above the direct part, so a plan view
    # must drop most edges and keep far fewer than it collects.
    result = write_drawing(model, layer_path="产品", view="plan", width=600, height=500,
                           out_dir=store.export_dir(), mode="edges")
    assert result["visible_segments"] < result["edge_count"]
    assert result["bytes"] > 0


def test_clip_and_view_are_validated(cad):
    store, model = _open(cad)
    with pytest.raises(ValueError, match="mode must be"):
        write_drawing(model, layer_path="产品", out_dir=store.export_dir(), mode="sketch")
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


def test_detail_dimensions_read_the_footprint_and_the_panel():
    from threedm2kb.drawing import _detail_dimensions

    # Two feet on the ground between 100 and 900, and a 25 mm panel overhead.
    tri_u = np.array([[100.0, 900.0, 500.0], [0.0, 1000.0, 500.0]])
    tri_v = np.array([[0.0, 0.0, 10.0], [400.0, 400.0, 425.0]])
    objects = np.array([0, 1])
    found = _detail_dimensions(tri_u, tri_v, objects, 1000.0, 500.0)
    assert found["span"] is not None and found["span"][0] == pytest.approx(800.0)
    assert found["panel"] is not None and found["panel"][0] == pytest.approx(25.0)
    # A footprint as wide as the part itself says nothing; it must not be drawn.
    tri_u = np.where(tri_u > 0, 1000.0, 0.0)
    assert _detail_dimensions(tri_u, tri_v, objects, 1000.0, 500.0)["span"] is None
