import pytest
import rhino3dm as r

from threedm2kb.model import ModelStore
from threedm2kb.products import facts


@pytest.fixture
def plate(tmp_path):
    model = r.File3dm()
    model.Settings.ModelUnitSystem = r.UnitSystem.Millimeters
    root = r.Layer()
    root.Name = "产品A"
    root_index = model.Layers.Add(root)
    root = model.Layers[root_index]
    surface = r.Layer()
    surface.Name = "台面"
    surface.ParentLayerId = root.Id
    surface_index = model.Layers.Add(surface)

    surface_attributes = r.ObjectAttributes()
    surface_attributes.LayerIndex = surface_index
    surface_attributes.Name = "桌板"
    top = r.Brep.CreateFromBoundingBox(r.BoundingBox(r.Point3d(0, 0, 700), r.Point3d(1000, 600, 720)))
    model.Objects.AddBrep(top, surface_attributes)
    note_attributes = r.ObjectAttributes()
    note_attributes.LayerIndex = surface_index
    model.Objects.AddTextDot("预埋22xM5螺母，挖孔深度建议15mm", r.Point3d(0, 0, 700), note_attributes)

    leg_attributes = r.ObjectAttributes()
    leg_attributes.LayerIndex = root_index
    leg_attributes.Name = "立柱"
    leg = r.Brep.CreateFromBoundingBox(r.BoundingBox(r.Point3d(100, 100, 0), r.Point3d(160, 160, 700)))
    model.Objects.AddBrep(leg, leg_attributes)

    # An unplaced variant definition declares the inserts and the declared total in one note.
    note = r.TextDot("预埋4xM4螺母，挖孔深度建议15mm\r\n\r\n其余预埋孔均为M5，共22个。\r\n",
                     r.Point3d(0, 0, 0))
    note_attributes = r.ObjectAttributes()
    definition_index = model.InstanceDefinitions.Add(
        "变体1700", "", "", "", r.Point3d(0, 0, 0), (note,), (note_attributes,))
    assert model.InstanceDefinitions[definition_index].GetObjectIds()
    path = tmp_path / "plate.3dm"
    assert model.Write(str(path), 8)
    return {"root": tmp_path, "path": path}


def load(plate):
    store = ModelStore(plate["root"])
    summary = store.open(plate["path"].name)
    return store.get(summary["source"]["model_id"])


def kinds(result):
    return [row["kind"] for row in result["facts"]]


def fact(result, kind):
    return next(row for row in result["facts"] if row["kind"] == kind)


def test_facts_describe_one_product_with_provenance(plate):
    result = facts(load(plate), product="产品A")
    assert result["selection"]["layer_path"] == "产品A"
    assert kinds(result)[0] == "geometry.envelope"
    assert fact(result, "geometry.envelope")["value"]["size_xyz"] == pytest.approx([1000, 600, 720])

    panel = fact(result, "geometry.panel")
    assert panel["value"]["size_xyz"] == pytest.approx([1000, 600, 20])
    assert panel["value"]["min_z"] == pytest.approx(700)
    assert panel["evidence_kind"] == "geometry_computation"

    clearance = fact(result, "geometry.clearance_below_panel")
    assert clearance["value"]["clearance"] == pytest.approx(700)
    assert "not necessarily the floor" in clearance["limitations"]

    insert = fact(result, "spec.insert")
    assert insert["value"]["declared_count"] == 22
    assert insert["value"]["thread"] == "M5"
    assert insert["value"]["drill_depth"] == pytest.approx(15)
    assert insert["evidence_kind"] == "source_text"

    for row in result["facts"]:
        assert row["method"] and row["evidence_kind"] and row["source"] and row["limitations"]
    assert result["unknowns"]
    assert "shipping specification" in result["note"]


def test_facts_report_callouts_declared_elsewhere(plate):
    result = facts(load(plate), product="产品A")
    elsewhere = {(row["group"], row["thread"]): row for row in
                 result["callouts_declared_elsewhere"]}
    assert set(elsewhere) == {("变体1700", "M4"), ("变体1700", "M5")}
    assert elsewhere[("变体1700", "M4")]["declared_count"] == 4
    # "预埋4xM4..." and "其余预埋孔均为M5，共22个。" are two notes about one population.
    assert elsewhere[("变体1700", "M5")]["declared_count"] == 22
    assert elsewhere[("变体1700", "M5")]["drill_depth"] == pytest.approx(15)
    assert elsewhere[("变体1700", "M5")]["group_kind"] == "block_definition"
    assert "confirm it applies" in elsewhere[("变体1700", "M5")]["limitation"]


def test_facts_require_one_selector(plate):
    model = load(plate)
    with pytest.raises(ValueError, match="exactly one of product"):
        facts(model)
    with pytest.raises(ValueError, match="Unknown product layer root"):
        facts(model, product="nope")


@pytest.mark.sample
def test_facts_on_private_sample(sample_path):
    store = ModelStore(sample_path.parent)
    summary = store.open(sample_path.name)
    result = facts(store.get(summary["source"]["model_id"]), product="升降桌")
    panel = fact(result, "geometry.panel")
    assert panel["value"]["size_xyz"] == pytest.approx([1600, 700, 25], abs=0.01)
    declared = {(row["group"], row["thread"]): row["declared_count"]
                for row in result["callouts_declared_elsewhere"]}
    assert declared[("1600x800", "M5")] == 22
    assert declared[("1600x800", "M4")] == 4
