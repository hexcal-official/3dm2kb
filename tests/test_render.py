import struct

import pytest

from threedm2kb.model import ModelStore
from threedm2kb.render import camera, render_png


def _open(cad):
    store = ModelStore(cad["root"])
    model = store.get(store.open(cad["path"].name)["source"]["model_id"])
    return store, model


def _size(path):
    with path.open("rb") as stream:
        header = stream.read(24)
    assert header[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", header[16:24])


def test_renders_a_new_png_per_call(cad, tmp_path):
    store, model = _open(cad)
    out = store.export_dir("exports")
    first = render_png(model, layer_path="产品", view="front", width=400, height=300, out_dir=out)
    assert first["output"].startswith("exports/")
    assert first["rendered_triangles"] > 0
    assert first["groups"] and first["group_count"] == len(first["groups"])
    assert _size(tmp_path / first["output"]) == (400, 300)
    second = render_png(model, layer_path="产品", view="front", width=400, height=300, out_dir=out)
    assert second["output"] != first["output"]
    assert (tmp_path / first["output"]).exists()


def test_view_and_camera_validation(cad):
    store, model = _open(cad)
    with pytest.raises(ValueError, match="view must be"):
        render_png(model, layer_path="产品", view="top", out_dir=store.export_dir())
    order = camera("side", None, None)
    assert order["azimuth_degrees"] == 0.0
    straight_down = camera("iso", 0.0, 90.0)
    assert tuple(round(v, 6) for v in straight_down["direction"]) == (0.0, 0.0, 1.0)
    assert tuple(round(v, 6) for v in straight_down["right"]) == (1.0, 0.0, 0.0)


def test_clip_and_hide_must_keep_some_geometry(cad):
    store, model = _open(cad)
    out = store.export_dir()
    with pytest.raises(ValueError, match="nothing to render"):
        render_png(model, layer_path="产品", out_dir=out,
                   clip={"min": [-10, -10, -10], "max": [-1, -1, -1]})
    with pytest.raises(ValueError, match="nothing to render"):
        render_png(model, layer_path="产品", out_dir=out, hide_objects=[cad["placed_id"],
                                                                       cad["direct_id"]])
    with pytest.raises(ValueError, match="min and max"):
        render_png(model, layer_path="产品", out_dir=out, clip={"min": [0, 0, 0]})


def test_export_dir_stays_inside_the_root(cad):
    store, _ = _open(cad)
    assert store.export_dir("exports/renders").is_relative_to(cad["root"])
    for bad in ("/tmp/escape", "../escape", "a/../../escape", ""):
        with pytest.raises(ValueError):
            store.export_dir(bad)
    with pytest.raises(ValueError, match="directory"):
        store.export_dir("exports.3dm")


def test_plan_view_is_exactly_vertical():
    order = camera("plan", None, None)
    assert tuple(round(v, 6) for v in order["direction"]) == (0.0, 0.0, 1.0)
    assert tuple(round(v, 6) for v in order["right"]) == (1.0, 0.0, 0.0)
    assert tuple(round(v, 6) for v in order["up"]) == (0.0, 1.0, 0.0)


def test_render_reframes_after_clip_hide_prefix_and_supersample(cad, tmp_path):
    store, model = _open(cad)
    out = store.export_dir()
    for ss in (1, 2):
        res = render_png(
            model, layer_path="产品", view="iso", width=400, height=300,
            out_dir=out, hide_objects=[cad["placed_id"][:8]],
            clip={"min": [-1, -1, -1], "max": [11, 21, 31]}, supersample=ss,
        )
        assert _size(tmp_path / res["output"]) == (400, 300)
        assert res["bbox"]["max"] == pytest.approx([10, 20, 30], abs=0.1)
    with pytest.raises(ValueError, match="Unknown object id"):
        render_png(model, layer_path="产品", out_dir=out, hide_objects=["deadbeef"])
