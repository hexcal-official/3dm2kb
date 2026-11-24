import json
import os

import pytest

from threedm2kb.knowledge import chunks, export
from threedm2kb.model import ModelStore, page


def load(cad):
    store = ModelStore(cad["root"])
    summary = store.open(cad["path"].name)
    return store, store.get(summary["source"]["model_id"])


def test_search_details_annotations_and_hidden_parent(cad):
    _, model = load(cad)
    assert model.summary()["units"] == "Millimeters"
    assert model.records[cad["hidden_id"]]["visible"] is False
    result = model.search("桌板", limit=1)
    assert result["total"] >= 2
    assert result["next_offset"] == 1
    assert model.search("产品::桌板", "layers")["items"][0]["layer_path"] == "产品::桌板"
    assert model.search("Paint", "materials")["items"][0]["evidence_kind"] == "render_material"
    assert model.search("experimental", "document")["total"] == 1
    assert model.search("prototype part", "blocks")["total"] == 1
    details = model.details([cad["placed_id"]])["items"][0]
    assert details["material"]["name"] == "Paint visualization"
    assert details["block"]["resolved"] is True
    note = model.annotations(query="设计说明")["items"][0]
    assert note["source"]["object_id"] == cad["note_id"]
    assert note["location"] == [0.0, 0.0, 0.0]
    assert model.annotations(query="finish_note")["total"] > 0
    json.dumps(model.details(list(model.objects)), allow_nan=False)


def test_nested_rotation_translation_units_and_local_coordinates(cad):
    _, model = load(cad)
    measured = model.measure([cad["placed_id"]])
    assert measured["complete"]
    assert measured["min"] == pytest.approx([80, 200, 300])
    assert measured["max"] == pytest.approx([100, 210, 330])
    assert measured["size_xyz"] == pytest.approx([20, 10, 30])
    assert measured["measured_leaf_count"] == 1
    assert model.measure([cad["placed_id"]], output_units="Inches")["size_xyz"] == pytest.approx([20 / 25.4, 10 / 25.4, 30 / 25.4])
    local = model.measure([cad["leaf_id"]])
    assert local["coordinate_space"] == "definition_local"
    assert local["min"] == [0, 0, 0]
    assert local["size_xyz"] == [10, 20, 30]
    with pytest.raises(ValueError, match="coordinate spaces"):
        model.measure([cad["leaf_id"], cad["placed_id"]])
    with pytest.raises(ValueError, match="coordinate spaces"):
        model.measure([cad["leaf_id"], cad["nested_id"]])
    layer = model.measure(layer_path="产品::桌板")
    assert layer["selected_object_count"] == 1  # No definition double counting.
    assert layer["size_xyz"] == pytest.approx([20, 10, 30])


def test_measurement_scope_and_errors(cad):
    _, model = load(cad)
    with pytest.raises(ValueError, match="No matching"):
        model.measure(layer_path="隐藏")
    assert model.measure(layer_path="隐藏", include_hidden=True)["min"] == [999, 999, 999]
    with pytest.raises(ValueError, match="Select object_ids"):
        model.measure()
    with pytest.raises(ValueError, match="Unknown object_ids"):
        model.measure(["missing"])
    with pytest.raises(ValueError, match="no measurable"):
        model.measure([cad["note_id"]])
    assert model.measure([cad["direct_id"], cad["note_id"]])["complete"] is False
    assert model.measure(point_a=[0, 0, 0], point_b=[3, 4, 0])["distance"] == 5
    with pytest.raises(ValueError, match="finite"):
        model.measure(point_a=[0, 0, 0], point_b=[float("nan"), 0, 0])
    with pytest.raises(ValueError, match="convert"):
        model.measure([cad["placed_id"]], output_units="bananas")


def test_kb_export_stable_ids_pagination_and_full_text(cad):
    _, model = load(cad)
    all_chunks = chunks(model)
    assert len({c["chunk_id"] for c in all_chunks}) == len(all_chunks)
    assert all(len(c["text"]) <= 2000 for c in all_chunks)
    assert all(c["model_units"] == "Millimeters" for c in all_chunks)
    segments = [c for c in all_chunks if ":long_note:" in c["chunk_id"]]
    reconstructed = json.loads("".join(c["text"] for c in segments))
    assert reconstructed["value"] == "材料待确认" * 1100
    assert any(c["title"] == "Leaf" for c in all_chunks)
    first = export(model, limit=2)
    assert first["items"] == all_chunks[:2]
    assert first["next_offset"] == 2
    assert export(model, offset=len(all_chunks))["next_offset"] is None
    assert "```json" in export(model, "markdown")["content"]
    assert json.loads(export(model, "jsonl", limit=1)["content"])["chunk_id"] == all_chunks[0]["chunk_id"]
    reopened = ModelStore(cad["root"])
    mid = reopened.open(cad["path"].name)["source"]["model_id"]
    assert [c["chunk_id"] for c in chunks(reopened.get(mid))] == [c["chunk_id"] for c in all_chunks]


def test_file_boundary_staleness_and_bad_files(cad, tmp_path):
    store, model = load(cad)
    assert store.open(cad["path"].name)["source"]["model_id"] == model.id
    with pytest.raises(ValueError, match="within"):
        store.open("../outside.3dm")
    outside = tmp_path.parent / f"{tmp_path.name}-outside.3dm"
    outside.write_bytes(b"not a 3dm")
    symlink = tmp_path / "link.3dm"
    symlink.symlink_to(outside)
    assert store.discover()["total"] == 1
    with pytest.raises(ValueError, match="within"):
        store.open("link.3dm")
    bad = tmp_path / "broken.3dm"
    bad.write_text("invalid")
    with pytest.raises(ValueError, match="Cannot read"):
        store.open(bad.name)
    os.utime(cad["path"], ns=(model.stat[1] + 1_000_000, model.stat[1] + 1_000_000))
    with pytest.raises(ValueError, match="changed"):
        store.get(model.id)
    fresh = store.open(cad["path"].name)
    assert fresh["source"]["model_id"] != model.id
    store.close(fresh["source"]["model_id"])
    with pytest.raises(ValueError, match="Unknown"):
        store.get(fresh["source"]["model_id"])


@pytest.mark.parametrize("offset,limit", [(-1, 20), (0, 0), (0, 101)])
def test_invalid_pagination(offset, limit):
    with pytest.raises(ValueError):
        page([], offset, limit)
