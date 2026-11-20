import json
import struct

import pytest

from threedm2kb.mesh import write_mesh
from threedm2kb.model import ModelStore


def _open(cad):
    store = ModelStore(cad["root"])
    model = store.get(store.open(cad["path"].name)["source"]["model_id"])
    return store, model


def test_binary_stl_counts_match(cad, tmp_path):
    store, model = _open(cad)
    result = write_mesh(model, layer_path="产品", out_dir=store.export_dir("exports"))
    data = (tmp_path / result["output"]).read_bytes()
    assert len(data) == 84 + 50 * result["triangle_count"]
    assert struct.unpack("<I", data[80:84])[0] == result["triangle_count"]
    assert result["format"] == "stl" and result["method"] == "binary_stl"


def test_glb_is_a_valid_single_buffer_container(cad, tmp_path):
    store, model = _open(cad)
    result = write_mesh(model, format="glb", layer_path="产品", out_dir=store.export_dir())
    data = (tmp_path / result["output"]).read_bytes()
    magic, version, total = struct.unpack("<III", data[:12])
    assert (magic, version, total) == (0x46546C67, 2, len(data))
    json_length, json_type = struct.unpack("<II", data[12:20])
    assert json_type == 0x4E4F534A
    document = json.loads(data[20:20 + json_length])
    binary_length, binary_type = struct.unpack("<II", data[20 + json_length:28 + json_length])
    assert binary_type == 0x004E4942
    assert binary_length % 4 == 0
    assert document["asset"]["version"] == "2.0"
    primitives = document["meshes"][0]["primitives"]
    assert len(primitives) == len(document["materials"]) == result["group_count"]
    for primitive in primitives:
        accessor = document["accessors"][primitive["attributes"]["POSITION"]]
        assert accessor["count"] % 3 == 0
        assert len(accessor["min"]) == len(accessor["max"]) == 3
    assert document["buffers"][0]["byteLength"] == binary_length


def test_formats_and_empty_selection_are_rejected(cad):
    store, model = _open(cad)
    with pytest.raises(ValueError, match="format must be"):
        write_mesh(model, format="obj", layer_path="产品", out_dir=store.export_dir())
    with pytest.raises(ValueError, match="no triangles"):
        write_mesh(model, layer_path="产品", object_ids=[cad["note_id"]],
                   out_dir=store.export_dir())
