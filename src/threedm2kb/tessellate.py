"""Triangulate placed geometry for drawings, meshes and rendered views.

Rhino does not hand out render meshes for Breps through rhino3dm, so faces are
rebuilt here: planar faces from their boundary loops, curved faces by sampling
their surface. Every triangle stays in model space with nested block transforms
applied, and is clipped to the top-level object it came from, because a trimmed
surface's untrimmed domain can extend far beyond the trimmed face.
"""

from __future__ import annotations

from array import array
from typing import Any

import rhino3dm as rhino

from .model import Model

METHOD = "boundary_loop_fan_and_uv_grid_sampling"
CAVEATS = [
    "Planar faces are fanned from the outer loop, so holes and slots may be filled in.",
    "Curved faces are sampled on a coarse grid, so cylinders and fillets look faceted.",
    "Extrusions, SubD, points and curves contribute no triangles here.",
]

_DEPTH = 32
IDENTITY = [1.0, 0.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.0, 1.0]


def _matrix(transform: Any) -> list[float]:
    return [transform.M00, transform.M01, transform.M02, transform.M03,
            transform.M10, transform.M11, transform.M12, transform.M13,
            transform.M20, transform.M21, transform.M22, transform.M23,
            transform.M30, transform.M31, transform.M32, transform.M33]


def _multiply(a: list[float], b: list[float]) -> list[float]:
    return [sum(a[i * 4 + k] * b[k * 4 + j] for k in range(4)) for i in range(4) for j in range(4)]


def _point(matrix: list[float], p: Any) -> tuple[float, float, float]:
    x, y, z = p
    return (matrix[0] * x + matrix[1] * y + matrix[2] * z + matrix[3],
            matrix[4] * x + matrix[5] * y + matrix[6] * z + matrix[7],
            matrix[8] * x + matrix[9] * y + matrix[10] * z + matrix[11])


def _loop_points(brep: Any, loop: Any, samples: int) -> list[tuple[float, float, float]] | None:
    points = []
    for trim in loop.Trims:
        edge = brep.Edges[trim.EdgeIndex]
        if edge is None:
            return None
        domain = edge.Domain
        start, end = domain.T0, domain.T1
        steps = [start + (end - start) * i / samples for i in range(samples)]
        if trim.IsReversed:
            steps = [end - (end - start) * i / samples for i in range(samples)]
        for t in steps:
            p = edge.PointAt(t)
            points.append((p.X, p.Y, p.Z))
    return points


def _convex(pts: list[tuple[float, float, float]]) -> bool:
    """Reject loops whose projection turns back on itself, so the fan stays sane."""
    n = len(pts)
    if n < 3:
        return False
    nx = ny = nz = 0.0
    for i, p in enumerate(pts):
        q = pts[(i + 1) % n]
        nx += (p[1] - q[1]) * (p[2] + q[2])
        ny += (p[2] - q[2]) * (p[0] + q[0])
        nz += (p[0] - q[0]) * (p[1] + q[1])
    axis = max(range(3), key=lambda i: abs((nx, ny, nz)[i]))
    if abs((nx, ny, nz)[axis]) < 1e-9:
        return False
    sign = 0
    for i in range(n):
        a, b, c = pts[i], pts[(i + 1) % n], pts[(i + 2) % n]
        if axis == 2:
            cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
        elif axis == 1:
            cross = (b[0] - a[0]) * (c[2] - b[2]) - (b[2] - a[2]) * (c[0] - b[0])
        else:
            cross = (b[1] - a[1]) * (c[2] - b[2]) - (b[2] - a[2]) * (c[1] - b[1])
        if abs(cross) < 1e-9:
            continue
        current = 1 if cross > 0 else -1
        if sign == 0:
            sign = current
        elif current != sign:
            return False
    return True


class _Sink:
    """Collects triangles as a flat float array, clipped to one object's bounds."""

    def __init__(self) -> None:
        self.xyz = array("f")
        self.surfaces = array("i")
        self.objects = array("i")
        self.members = array("i")
        self.surface = 0
        self.object_index = 0
        self.member_index = 0
        self.clip: tuple[float, float, float, float, float, float] | None = None
        self.dropped_clip = 0
        self.dropped_degenerate = 0

    def set_clip(self, low: tuple[float, float, float],
                 high: tuple[float, float, float], margin: float) -> None:
        self.clip = (low[0] - margin, low[1] - margin, low[2] - margin,
                     high[0] + margin, high[1] + margin, high[2] + margin)

    def add(self, a, b, c) -> None:
        if self.clip:
            lo_x, lo_y, lo_z, hi_x, hi_y, hi_z = self.clip
            for p in (a, b, c):
                if not (lo_x <= p[0] <= hi_x and lo_y <= p[1] <= hi_y and lo_z <= p[2] <= hi_z):
                    self.dropped_clip += 1
                    return
        ux, uy, uz = b[0] - a[0], b[1] - a[1], b[2] - a[2]
        vx, vy, vz = c[0] - a[0], c[1] - a[1], c[2] - a[2]
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        if nx * nx + ny * ny + nz * nz < 1e-8:
            self.dropped_degenerate += 1
            return
        self.xyz.extend(a)
        self.xyz.extend(b)
        self.xyz.extend(c)
        self.surfaces.append(self.surface)
        self.objects.append(self.object_index)
        self.members.append(self.member_index)


def _member_index(spans: list[float], geometry: Any) -> int:
    """Register one leaf part and return its index.

    A drawing needs to know how large the *part* a triangle belongs to is: a
    block instance placed as one object still contains dozens of screws, and at
    sheet scale those are a smudge, not a line.
    """
    try:
        box = geometry.GetBoundingBox()
        span = max(box.Max.X - box.Min.X, box.Max.Y - box.Min.Y, box.Max.Z - box.Min.Z)
    except (AttributeError, TypeError, ValueError):
        span = 0.0
    spans.append(float(span))
    return len(spans) - 1


def _det3(matrix: list[float]) -> float:
    """Determinant of the linear part of a transform (negative means mirrored)."""
    return (matrix[0] * (matrix[5] * matrix[10] - matrix[6] * matrix[9])
            - matrix[1] * (matrix[4] * matrix[10] - matrix[6] * matrix[8])
            + matrix[2] * (matrix[4] * matrix[9] - matrix[5] * matrix[8]))


def _orient(sink: _Sink, first: int, matrix: list[float]) -> None:
    """Keep triangle winding outward through a mirroring transform.

    A negative determinant flips the winding, so every face of a mirrored part
    would be reported back-facing: such parts lost their detail lines (only the
    silhouette survived) and shaded wrong in renders.
    """
    if _det3(matrix) >= 0:
        return
    xyz = sink.xyz
    for triangle in range(first, len(xyz) // 9):
        a = triangle * 9
        for k in range(3):
            xyz[a + 3 + k], xyz[a + 6 + k] = xyz[a + 6 + k], xyz[a + 3 + k]


def _brep(brep: Any, matrix: list[float], sink: _Sink, samples: int, grid: int,
          stats: dict) -> None:
    for index, face in enumerate(brep.Faces):
        stats["faces"] += 1
        # Tag the source face so a drawing can tell a real crease from a seam
        # between two facets of the same smooth surface.
        sink.surface = index
        if face.IsPlanar() and len(face.Loops):
            stats["planar_faces"] += 1
            outer = [loop for loop in face.Loops if loop.LoopType == rhino.BrepLoopType.Outer]
            done = False
            for loop in outer or [face.Loops[0]]:
                raw = _loop_points(brep, loop, samples)
                if not raw or len(raw) < 3:
                    continue
                pts = [_point(matrix, p) for p in raw]
                if not _convex(pts):
                    continue
                centre = (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts),
                          sum(p[2] for p in pts) / len(pts))
                for i in range(len(pts)):
                    sink.add(centre, pts[i], pts[(i + 1) % len(pts)])
                done = True
            if done:
                continue
        stats["curved_faces"] += 1
        du, dv = face.Domain(0), face.Domain(1)
        us = [du.T0 + (du.T1 - du.T0) * i / grid for i in range(grid + 1)]
        vs = [dv.T0 + (dv.T1 - dv.T0) * j / grid for j in range(grid + 1)]
        rows = [[_point(matrix, (face.PointAt(u, v).X, face.PointAt(u, v).Y, face.PointAt(u, v).Z))
                 for v in vs] for u in us]
        for i in range(grid):
            for j in range(grid):
                a, b = rows[i][j], rows[i + 1][j]
                c, d = rows[i + 1][j + 1], rows[i][j + 1]
                sink.add(a, b, c)
                sink.add(a, c, d)


def _mesh(mesh: Any, matrix: list[float], sink: _Sink) -> None:
    for index, face in enumerate(mesh.Faces):
        sink.surface = index
        a, b, c, d = face
        pa = mesh.Vertices[a]
        pb = mesh.Vertices[b]
        pc = mesh.Vertices[c]
        sink.add(_point(matrix, (pa.X, pa.Y, pa.Z)), _point(matrix, (pb.X, pb.Y, pb.Z)),
                 _point(matrix, (pc.X, pc.Y, pc.Z)))
        if d != c and d != b:
            pd = mesh.Vertices[d]
            sink.add(_point(matrix, (pa.X, pa.Y, pa.Z)), _point(matrix, (pc.X, pc.Y, pc.Z)),
                     _point(matrix, (pd.X, pd.Y, pd.Z)))


def triangles(model: Model, *, object_ids: list[str] | None = None, layer_path: str | None = None,
              include_hidden: bool = False, curve_samples: int = 8, uv_steps: int = 4,
              margin: float = 3.0) -> dict:
    """Triangulate one selection into model-space triangles.

    Returns a flat float array plus the triangle count; consumers reshape it.
    """
    if not 4 <= curve_samples <= 64:
        raise ValueError("curve_samples must be between 4 and 64.")
    if not 1 <= uv_steps <= 32:
        raise ValueError("uv_steps must be between 1 and 32.")
    if object_ids is not None:
        model.validate_ids(object_ids)
        roots = list(object_ids)
    elif layer_path is not None:
        rows = model.select(layer_path=layer_path, include_hidden=include_hidden)
        roots = [row["object_id"] for row in rows if not row["is_definition_geometry"]]
    else:
        raise ValueError("Provide object_ids or layer_path.")

    sink = _Sink()
    member_spans: list[float] = []
    stats = {"objects": len(roots), "placed_leaves": 0, "faces": 0, "planar_faces": 0,
             "curved_faces": 0, "instances": 0}
    issues: list[dict] = []
    groups: list[dict] = []

    def walk(oid: str, matrix: list[float], stack: tuple[str, ...]) -> None:
        obj = model.objects.get(oid)
        if obj is None:
            issues.append({"object_id": oid, "reason": "missing block member"})
            return
        geometry = obj.Geometry
        if isinstance(geometry, rhino.InstanceReference):
            did = str(geometry.ParentIdefId)
            if did in stack or len(stack) >= _DEPTH:
                issues.append({"object_id": oid, "reason": "cyclic or excessively nested block"})
                return
            definition = model.definitions.get(did)
            if definition is None:
                issues.append({"object_id": oid, "reason": "unresolved block definition"})
                return
            if not definition.GetObjectIds():
                issues.append({"object_id": oid, "reason": "empty or externally linked block"})
                return
            stats["instances"] += 1
            combined = _multiply(matrix, _matrix(geometry.Xform))
            for child in definition.GetObjectIds():
                walk(str(child), combined, (*stack, did))
        elif isinstance(geometry, rhino.Brep):
            stats["placed_leaves"] += 1
            sink.member_index = _member_index(member_spans, geometry)
            first = len(sink.xyz) // 9
            _brep(geometry, matrix, sink, curve_samples, uv_steps, stats)
            _orient(sink, first, matrix)
        elif isinstance(geometry, rhino.Mesh):
            stats["placed_leaves"] += 1
            sink.member_index = _member_index(member_spans, geometry)
            first = len(sink.xyz) // 9
            _mesh(geometry, matrix, sink)
            _orient(sink, first, matrix)
        else:
            issues.append({"object_id": oid, "reason": f"no triangles for {type(geometry).__name__}"})

    for object_index, oid in enumerate(roots):
        obj = model.objects.get(oid)
        if obj is None:
            issues.append({"object_id": oid, "reason": "missing object"})
            continue
        try:
            # Clip to the same world bounds the tools report: a definition's own
            # box is in local coordinates, so it would cut the placed members.
            bounds = model.bounds(oid)
            sink.set_clip(tuple(bounds["min"]), tuple(bounds["max"]), margin)
        except (ValueError, TypeError):
            sink.clip = None
        start = len(sink.xyz) // 9
        sink.object_index = object_index
        walk(oid, IDENTITY, ())
        groups.append({"object_id": oid, "first_triangle": start,
                       "triangle_count": len(sink.xyz) // 9 - start,
                       "layer_path": model.records.get(oid, {}).get("layer_path")})
    sink.clip = None

    xyz = sink.xyz
    count = len(xyz) // 9
    if count:
        xs, ys, zs = xyz[0::3], xyz[1::3], xyz[2::3]
        bbox = {"min": [round(min(xs), 3), round(min(ys), 3), round(min(zs), 3)],
                "max": [round(max(xs), 3), round(max(ys), 3), round(max(zs), 3)]}
    else:
        bbox = {"min": None, "max": None}
    notes = list(CAVEATS)
    if sink.dropped_clip:
        notes.append(f"{sink.dropped_clip} triangles fell outside their own object's bounds and were dropped.")
    return {"units": model.units, "method": METHOD, "xyz": xyz, "triangle_count": count,
            "surfaces": sink.surfaces, "objects": sink.objects,
            "members": sink.members, "member_spans": member_spans,
            "bbox": bbox, "groups": groups, "stats": stats, "issues": issues[:50],
            "issue_count": len(issues), "caveats": notes,
            "dropped": {"outside_object_bounds": sink.dropped_clip,
                        "degenerate": sink.dropped_degenerate}}
