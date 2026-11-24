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
    assert row["sublayer_count"] == 1
    assert row["sublayers"][0]["layer_path"] == "产品::桌板"
    assert row["sublayers"][0]["object_count"] == 1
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


def test_compare_measures_clearance_and_overlap(cad, tmp_path):
    import math

    import rhino3dm as r

    from threedm2kb.products import compare

    model = load(cad)
    sep = compare(model, object_ids_a=[cad["direct_id"]], object_ids_b=[cad["placed_id"]])
    assert sep["bboxes_overlap"] is False
    assert sep["gap_xyz"] == pytest.approx([70.0, 180.0, 270.0])
    assert sep["min_bbox_distance"] == pytest.approx(math.sqrt(70**2 + 180**2 + 270**2), abs=1e-2)
    assert sep["separated_axes"] == ["X", "Y", "Z"]
    sep_in = compare(model, object_ids_a=[cad["direct_id"]], object_ids_b=[cad["placed_id"]],
                     output_units="Inches")
    assert sep_in["output_units"] == "Inches"
    assert sep_in["gap_xyz"] == pytest.approx([70 / 25.4, 180 / 25.4, 270 / 25.4], abs=1e-2)

    # Overlapping AABBs report negative per-axis overlap depths.
    f = r.File3dm()
    f.Settings.ModelUnitSystem = r.UnitSystem.Millimeters
    la = r.Layer()
    la.Name = "A"
    ia = f.Layers.Add(la)
    lb = r.Layer()
    lb.Name = "B"
    ib = f.Layers.Add(lb)
    aa = r.ObjectAttributes()
    aa.LayerIndex = ia
    ab = r.ObjectAttributes()
    ab.LayerIndex = ib
    f.Objects.AddBrep(r.Brep.CreateFromBoundingBox(r.BoundingBox(r.Point3d(0, 0, 0), r.Point3d(10, 20, 30))), aa)
    f.Objects.AddBrep(r.Brep.CreateFromBoundingBox(r.BoundingBox(r.Point3d(5, 10, 20), r.Point3d(15, 30, 40))), ab)
    ovl_path = tmp_path / "ovl.3dm"
    assert f.Write(str(ovl_path), 8)
    s2 = ModelStore(tmp_path)
    m2 = s2.get(s2.open(ovl_path.name)["source"]["model_id"])
    ovl = compare(m2, product_a="A", product_b="B")
    assert ovl["bboxes_overlap"] is True
    assert ovl["min_bbox_distance"] == 0.0
    assert ovl["gap_xyz"] == pytest.approx([-5.0, -10.0, -10.0])
    assert ovl["overlapping_axes"] == ["X", "Y", "Z"]
