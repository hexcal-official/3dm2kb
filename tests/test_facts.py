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

    sublayers = fact(result, "structure.sublayers")
    assert sublayers["value"][0]["layer_path"] == "产品A::台面"
    assert sublayers["evidence_kind"] == "model_structure"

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


def test_wide_shallow_panel_english_callouts_mojibake_and_kb_card(tmp_path):
    from threedm2kb.knowledge import draft_kb_card

    model = r.File3dm()
    model.Settings.ModelUnitSystem = r.UnitSystem.Millimeters
    root = r.Layer()
    root.Name = "DeskShelf"
    r_idx = model.Layers.Add(root)
    sub = r.Layer()
    sub.Name = "Top"
    sub.ParentLayerId = model.Layers[r_idx].Id
    s_idx = model.Layers.Add(sub)

    sa = r.ObjectAttributes()
    sa.LayerIndex = s_idx
    sa.Name = "Aluminium Shelf"
    # Aspect ratio 250 / 1000 = 0.25 (< 0.35, >= 0.20)
    shelf = r.Brep.CreateFromBoundingBox(r.BoundingBox(r.Point3d(0, 0, 100), r.Point3d(1000, 250, 120)))
    model.Objects.AddBrep(shelf, sa)

    ga = r.ObjectAttributes()
    ga.LayerIndex = r_idx
    ga.Name = "Bad\ufffdName"
    leg = r.Brep.CreateFromBoundingBox(r.BoundingBox(r.Point3d(50, 50, 0), r.Point3d(100, 100, 100)))
    model.Objects.AddBrep(leg, ga)
    model.Objects.AddTextDot("8xM4 threaded inserts, drill depth 12mm; Corner fillet R30", r.Point3d(0, 0, 100), sa)

    path = tmp_path / "shelf.3dm"
    assert model.Write(str(path), 8)
    store = ModelStore(tmp_path)
    loaded = store.get(store.open(path.name)["source"]["model_id"])

    res = facts(loaded, product="DeskShelf")
    assert fact(res, "geometry.panel")["value"]["size_xyz"] == pytest.approx([1000, 250, 20])
    assert fact(res, "spec.insert")["value"]["declared_count"] == 8
    assert fact(res, "spec.insert")["value"]["thread"] == "M4"
    assert fact(res, "spec.callout_feature")["value"]["code"] == "R30"
    assert res["encoding_warnings"]
    assert fact(res, "structure.encoding_notice")["evidence_kind"] == "model_structure"

    before_files = set(tmp_path.iterdir())
    card = draft_kb_card(
        loaded, product="DeskShelf",
        artifact_paths=["exports/shelf-iso.png"],
        max_section_chars=700,
    )
    assert set(tmp_path.iterdir()) == before_files
    assert card["card_id"] == "shelf.3dm:DeskShelf"
    assert card["review_status"] == "cad_derived_pending_review"
    assert card["file_fingerprint"].startswith("shelf.3dm@")
    assert all(sec["char_count"] <= 700 and len(sec["markdown"]) <= 700 for sec in card["sections"])
    assert "exports/shelf-iso.png" in card["markdown"]
    assert "Bad\ufffdName" not in card["markdown"]


@pytest.mark.sample
def test_studio_sample_sublayers_and_kb_card(sample_path):
    from pathlib import Path

    from threedm2kb.knowledge import draft_kb_card

    studio_path = Path(sample_path).parent / "Studio Plus and Gen2.3dm"
    if not studio_path.is_file():
        pytest.skip("Studio Plus and Gen2.3dm not present")
    store = ModelStore(studio_path.parent)
    loaded = store.get(store.open(studio_path.name)["source"]["model_id"])
    res = facts(loaded, product="Studio", include_hidden=True)
    sub = fact(res, "structure.sublayers")
    assert any("铝桌板" in row["layer_path"] for row in sub["value"])
    card = draft_kb_card(loaded, product="Studio")
    assert card["review_status"] == "cad_derived_pending_review"
    assert all(sec["char_count"] <= 2000 for sec in card["sections"])
