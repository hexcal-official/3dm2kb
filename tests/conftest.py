import math
from pathlib import Path

import pytest
import rhino3dm as r


def pytest_addoption(parser):
    parser.addoption("--sample", action="store_true", help="Also test the private subjects/*.3dm files")


def pytest_collection_modifyitems(config, items):
    if not config.getoption("--sample"):
        for item in items:
            if "sample" in item.keywords:
                item.add_marker(pytest.mark.skip(reason="Use --sample to read private subjects"))


@pytest.fixture
def cad(tmp_path):
    model = r.File3dm()
    model.Settings.ModelUnitSystem = r.UnitSystem.Millimeters
    parent = r.Layer()
    parent.Name = "产品"
    parent_index = model.Layers.Add(parent)
    parent = model.Layers[parent_index]
    child = r.Layer()
    child.Name = "桌板"
    child.ParentLayerId = parent.Id
    child_index = model.Layers.Add(child)
    hidden = r.Layer()
    hidden.Name = "隐藏"
    hidden.Visible = False
    hidden_index = model.Layers.Add(hidden)
    hidden_child = r.Layer()
    hidden_child.Name = "子图层"
    hidden_child.ParentLayerId = model.Layers[hidden_index].Id
    hidden_child_index = model.Layers.Add(hidden_child)

    material = r.Material()
    material.Name = "Paint visualization"
    material_index = model.Materials.Add(material)
    attributes = r.ObjectAttributes()
    attributes.Name = "桌板 prototype"
    attributes.LayerIndex = child_index
    attributes.MaterialIndex = material_index
    attributes.MaterialSource = r.ObjectMaterialSource.MaterialFromObject
    attributes.SetUserString("status", "experimental")
    solid = r.Brep.CreateFromBoundingBox(r.BoundingBox(r.Point3d(0, 0, 0), r.Point3d(10, 20, 30)))
    solid.SetUserString("finish_note", "prototype only")
    leaf_index = model.InstanceDefinitions.Add("Leaf", "prototype part", "", "", r.Point3d(0, 0, 0), (solid,), (attributes,))
    leaf = model.InstanceDefinitions[leaf_index]
    rotated = r.InstanceReference(leaf.Id, r.Transform.Rotation(math.pi / 2, r.Vector3d(0, 0, 1), r.Point3d(0, 0, 0)))
    nested_index = model.InstanceDefinitions.Add("Assembly", "nested rotated part", "", "", r.Point3d(0, 0, 0), (rotated,), (attributes,))
    nested = model.InstanceDefinitions[nested_index]
    placed_id = model.Objects.AddInstanceObject(r.InstanceReference(nested.Id, r.Transform.Translation(100, 200, 300)), attributes)
    direct_attributes = r.ObjectAttributes()
    direct_attributes.LayerIndex = parent_index
    direct_attributes.Name = "Direct part"
    direct_id = model.Objects.AddBrep(solid, direct_attributes)
    note_id = model.Objects.AddTextDot("设计说明：不得把渲染材质当生产用料", r.Point3d(0, 0, 0), direct_attributes)
    hidden_attributes = r.ObjectAttributes()
    hidden_attributes.LayerIndex = hidden_child_index
    hidden_id = model.Objects.AddPoint(r.Point3d(999, 999, 999), hidden_attributes)
    model.Strings["product_status"] = "experimental"
    model.Strings["long_note"] = "材料待确认" * 1100
    path = tmp_path / "prototype.3dm"
    assert model.Write(str(path), 8)
    return {"root": tmp_path, "path": path, "placed_id": str(placed_id),
            "direct_id": str(direct_id), "note_id": str(note_id), "hidden_id": str(hidden_id),
            "leaf_id": str(leaf.GetObjectIds()[0]), "nested_id": str(nested.GetObjectIds()[0])}


@pytest.fixture
def sample_path():
    files = sorted((Path(__file__).resolve().parents[1] / "subjects").glob("*.3dm"))
    if not files:
        pytest.skip("No private 3DM sample in subjects/")
    return files[0]
