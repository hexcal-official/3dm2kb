import pytest

from threedm2kb.model import ModelStore
from threedm2kb.products import products, resolve


def load(cad):
    store = ModelStore(cad["root"])
    summary = store.open(cad["path"].name)
    return store.get(summary["source"]["model_id"])


def group(result, name):
    return next(row for row in result["products"]["items"] if row["product"] == name)


def test_products_group_by_layer_root(cad):
    model = load(cad)
    result = products(model)
    assert result["units"] == "Millimeters"
    assert "not a certified product structure" in result["grouping"]
    row = group(result, "产品")
    assert row["object_count"] == 3
    assert row["block_instance_count"] == 1
    assert row["block_instances"] == {"Assembly": 1}
    assert row["text_object_count"] == 1
    # The text dot on this layer is an annotation, so bounds are complete for geometry only.
    assert row["envelope"]["complete"] is False
    assert row["envelope"]["issue_count"] == 1
    assert row["envelope"]["min"] == pytest.approx([0, 0, 0])
    assert row["envelope"]["max"] == pytest.approx([100, 210, 330])
    assert row["envelope"]["method"] == "axis_aligned_geometry_bounding_box"
    assert row["source"]["layer_path"] == "产品"
    hidden = group(result, "隐藏")
    assert hidden["hidden_object_count"] == 1
    assert hidden["envelope"]["complete"] is True


def test_products_pagination_and_visibility(cad):
    model = load(cad)
    first = products(model, limit=1)
    assert len(first["products"]["items"]) == 1
    assert first["products"]["next_offset"] == 1
    visible = products(model, include_hidden=False)
    assert [row["product"] for row in visible["products"]["items"]] == ["产品"]
    assert products(model)["product_count"] == 2


def test_resolve_selectors(cad):
    model = load(cad)
    assert resolve(model, product="产品")["level"] == "product"
    assert resolve(model, layer_path="产品::桌板")["object_ids"] == [cad["placed_id"]]
    assert resolve(model, object_ids=[cad["placed_id"]])["label"] == "1 objects"
    with pytest.raises(ValueError, match="exactly one of product"):
        resolve(model)
    with pytest.raises(ValueError, match="exactly one of product"):
        resolve(model, product="产品", object_ids=[cad["direct_id"]])
    with pytest.raises(ValueError, match="Unknown product layer root"):
        resolve(model, product="nope")
    with pytest.raises(ValueError, match="placed objects"):
        resolve(model, object_ids=[cad["leaf_id"]])
    with pytest.raises(ValueError, match="no placed ModelSpace objects"):
        resolve(model, layer_path="产品::缺")
