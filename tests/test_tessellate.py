import pytest

from threedm2kb.model import ModelStore
from threedm2kb.tessellate import triangles


def _open(cad):
    store = ModelStore(cad["root"])
    model = store.get(store.open(cad["path"].name)["source"]["model_id"])
    return model


def test_triangulates_placed_geometry_with_group_ranges(cad):
    mesh = triangles(_open(cad), layer_path="产品")
    assert mesh["units"] == "Millimeters"
    assert mesh["triangle_count"] > 0
    covered = sum(group["triangle_count"] for group in mesh["groups"])
    assert covered == mesh["triangle_count"]
    assert mesh["bbox"]["min"][2] <= mesh["bbox"]["max"][2]
    assert mesh["caveats"] and mesh["stats"]["objects"] >= 2


def test_annotations_and_parameters_are_rejected(cad):
    model = _open(cad)
    with pytest.raises(ValueError, match="curve_samples|uv_steps"):
        triangles(model, layer_path="产品", uv_steps=99)
    mesh = triangles(model, object_ids=[cad["note_id"]])
    assert mesh["triangle_count"] == 0
    assert mesh["issue_count"] >= 1


def test_hidden_objects_are_skipped_by_default(cad):
    model = _open(cad)
    visible = triangles(model, layer_path="隐藏::子图层")
    assert visible["triangle_count"] == 0
    both = triangles(model, layer_path="隐藏", include_hidden=True)
    assert both["triangle_count"] == 0


def test_instance_triangles_land_where_the_instance_is_placed(cad):
    model = _open(cad)
    mesh = triangles(model, object_ids=[cad["placed_id"]])
    assert mesh["triangle_count"] > 0
    bounds = model.bounds(cad["placed_id"])
    for low, value in zip(bounds["min"], mesh["bbox"]["min"], strict=True):
        assert abs(value - low) <= 3.5, (value, low)
    for high, value in zip(bounds["max"], mesh["bbox"]["max"], strict=True):
        assert abs(value - high) <= 3.5, (value, high)
