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


@pytest.fixture
def mirrored(tmp_path):
    import rhino3dm as r

    model = r.File3dm()
    model.Settings.ModelUnitSystem = r.UnitSystem.Millimeters
    root_index = model.Layers.Add(r.Layer())
    root = model.Layers[root_index]
    root.Name = "产品"
    root_index = model.Layers.Add(root)

    attributes = r.ObjectAttributes()
    attributes.LayerIndex = root_index
    solid = r.Brep.CreateFromBoundingBox(r.BoundingBox(r.Point3d(0, 0, 0), r.Point3d(20, 10, 30)))
    model.Objects.AddBrep(solid, attributes)
    definition_index = model.InstanceDefinitions.Add(
        "Part", "mirrored part", "", "", r.Point3d(0, 0, 0), (solid,), (attributes,))
    # A mirror in X flips triangle winding unless the tessellator re-orients it.
    transform = r.Transform.Scale(r.Plane.WorldXY(), -1.0, 1.0, 1.0)
    definition = model.InstanceDefinitions[definition_index]
    placed = model.Objects.AddInstanceObject(r.InstanceReference(definition.Id, transform), attributes)
    path = tmp_path / "mirrored.3dm"
    model.Write(str(path), 7)
    return path, str(placed)


def test_mirrored_instance_keeps_outward_winding(mirrored, tmp_path):
    import numpy as np

    path, placed_id = mirrored
    store = ModelStore(tmp_path)
    model = store.get(store.open(path.name)["source"]["model_id"])
    mesh = triangles(model, object_ids=[placed_id])
    xyz = np.frombuffer(mesh["xyz"], dtype=np.float32).reshape(-1, 3, 3).astype(np.float64)
    assert mesh["triangle_count"] > 0
    centre = xyz.reshape(-1, 3).mean(axis=0)
    normals = np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0])
    outward = ((xyz.mean(axis=1) - centre) * normals).sum(axis=1)
    assert (outward > 0).mean() > 0.8


def test_planar_earcut_preserves_inner_hole_and_concave_shape():
    import math

    from threedm2kb.tessellate import _triangulate_polygon_2d

    outer = [(0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0)]
    hole_sq = [(30.0, 30.0), (70.0, 30.0), (70.0, 70.0), (30.0, 70.0)]
    tris = _triangulate_polygon_2d(outer, [hole_sq], outer_3d=[(x, y, 0.0) for x, y in outer],
                                  holes_3d=[[(x, y, 0.0) for x, y in hole_sq]])
    assert len(tris) > 0
    area = 0.0
    for a, b, c in tris:
        cx = (a[0] + b[0] + c[0]) / 3.0
        cy = (a[1] + b[1] + c[1]) / 3.0
        assert not (30.0 + 1e-6 < cx < 70.0 - 1e-6 and 30.0 + 1e-6 < cy < 70.0 - 1e-6)
        area += 0.5 * abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
    assert area == pytest.approx(10000.0 - 1600.0)

    # Multi-sided circular-like hole (octagon).
    oct_hole = [(50.0 + 10.0 * math.cos(2 * math.pi * k / 8),
                 50.0 + 10.0 * math.sin(2 * math.pi * k / 8)) for k in range(8)]
    tris_oct = _triangulate_polygon_2d(outer, [oct_hole],
                                      outer_3d=[(x, y, 0.0) for x, y in outer],
                                      holes_3d=[[(x, y, 0.0) for x, y in oct_hole]])
    oct_area = 0.5 * sum(abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
                         for a, b, c in tris_oct)
    expected_oct = 4.0 * 100.0 * math.sin(math.pi / 4.0)
    assert oct_area == pytest.approx(10000.0 - expected_oct, rel=1e-4)

    # Concave L-shape.
    l_shape = [(0.0, 0.0), (100.0, 0.0), (100.0, 40.0), (40.0, 40.0), (40.0, 100.0), (0.0, 100.0)]
    l_tris = _triangulate_polygon_2d(l_shape, [], outer_3d=[(x, y, 0.0) for x, y in l_shape], holes_3d=[])
    l_area = 0.0
    for a, b, c in l_tris:
        cx = (a[0] + b[0] + c[0]) / 3.0
        cy = (a[1] + b[1] + c[1]) / 3.0
        assert not (cx > 40.0 + 1e-6 and cy > 40.0 + 1e-6)
        l_area += 0.5 * abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
    assert l_area == pytest.approx(6400.0)


def test_extrusion_is_tessellated(tmp_path):
    import rhino3dm as r

    model = r.File3dm()
    model.Settings.ModelUnitSystem = r.UnitSystem.Millimeters
    layer = r.Layer()
    layer.Name = "产品"
    layer_idx = model.Layers.Add(layer)
    attrs = r.ObjectAttributes()
    attrs.LayerIndex = layer_idx
    rect = r.Polyline([r.Point3d(0, 0, 0), r.Point3d(100, 0, 0),
                       r.Point3d(100, 50, 0), r.Point3d(0, 50, 0),
                       r.Point3d(0, 0, 0)]).ToPolylineCurve()
    ext = r.Extrusion.Create(rect, 20.0, True)
    model.Objects.AddExtrusion(ext, attrs)
    path = tmp_path / "ext.3dm"
    assert model.Write(str(path), 8)

    store = ModelStore(tmp_path)
    loaded = store.get(store.open(path.name)["source"]["model_id"])
    mesh = triangles(loaded, layer_path="产品")
    assert mesh["triangle_count"] > 0
    assert mesh["stats"]["extrusions"] == 1
    assert mesh["bbox"]["min"] == pytest.approx([0, 0, 0], abs=0.1)
    assert mesh["bbox"]["max"] == pytest.approx([100, 50, 20], abs=0.1)


def test_cached_rhino_render_mesh_is_preferred_and_reorients_on_mirror(tmp_path):
    from types import SimpleNamespace

    import numpy as np
    import rhino3dm as r

    from threedm2kb.tessellate import IDENTITY, _brep, _Sink

    # 1. Standalone Mesh inside a mirrored InstanceReference preserves outward winding.
    model = r.File3dm()
    model.Settings.ModelUnitSystem = r.UnitSystem.Millimeters
    layer = r.Layer()
    layer.Name = "产品"
    layer_idx = model.Layers.Add(layer)
    attrs = r.ObjectAttributes()
    attrs.LayerIndex = layer_idx
    m = r.Mesh()
    for p in [(0, 0, 0), (20, 0, 0), (20, 10, 0), (0, 10, 0),
              (0, 0, 30), (20, 0, 30), (20, 10, 30), (0, 10, 30)]:
        m.Vertices.Add(*p)
    for f in [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]:
        m.Faces.AddFace(*f)
    def_idx = model.InstanceDefinitions.Add(
        "MeshBox", "", "", "", r.Point3d(0, 0, 0), (m,), (attrs,))
    definition = model.InstanceDefinitions[def_idx]
    transform = r.Transform.Scale(r.Plane.WorldXY(), -1.0, 1.0, 1.0)
    placed_id = model.Objects.AddInstanceObject(r.InstanceReference(definition.Id, transform), attrs)
    path = tmp_path / "cached.3dm"
    assert model.Write(str(path), 8)

    store = ModelStore(tmp_path)
    loaded = store.get(store.open(path.name)["source"]["model_id"])
    mesh = triangles(loaded, object_ids=[str(placed_id)])
    xyz = np.frombuffer(mesh["xyz"], dtype=np.float32).reshape(-1, 3, 3).astype(np.float64)
    centre = xyz.reshape(-1, 3).mean(axis=0)
    normals = np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0])
    outward = ((xyz.mean(axis=1) - centre) * normals).sum(axis=1)
    assert (outward > 0).all()

    # 2. BrepFace with a cached Render mesh uses _append_rhino_mesh directly.
    sink = _Sink()
    stats = {"faces": 0, "cached_mesh_faces": 0, "planar_faces": 0, "curved_faces": 0}
    fake_face = SimpleNamespace(GetMesh=lambda kind: m if kind == r.MeshType.Render else None)
    _brep(SimpleNamespace(Faces=[fake_face]), IDENTITY, sink, 8, 4, stats, prefer_cached=True)
    assert stats["cached_mesh_faces"] == 1
    assert stats["planar_faces"] == 0
    assert len(sink.xyz) // 9 == 12


@pytest.mark.sample
def test_sample_uses_cached_meshes_and_extrusions(sample_path):
    store = ModelStore(sample_path.parent)
    loaded = store.get(store.open(sample_path.name)["source"]["model_id"])
    mesh = triangles(loaded, layer_path="桌下理线盒-下拉方案2.0")
    assert mesh["triangle_count"] > 0
    assert mesh["stats"]["extrusions"] > 0
    assert mesh["stats"]["cached_mesh_faces"] > 0
    assert all("holes and slots may be filled" not in c for c in mesh["caveats"])
