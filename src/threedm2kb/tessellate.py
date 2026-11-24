"""Triangulate placed geometry for drawings, meshes and rendered views.

Rhino writes cached render meshes onto Brep faces and extrusions when saving a
file, which keep trimmed holes, slots and smooth fillets intact.  Where a file
has no cached mesh (for example "Save small" exports or synthetic geometry),
planar faces are triangulated from their outer and inner loops with hole
bridging and ear clipping, and curved faces are sampled on a UV grid.

Every triangle stays in model space with nested block transforms applied, and
is clipped to the top-level object it came from, because a trimmed surface's
untrimmed domain can extend far beyond the trimmed face.
"""

from __future__ import annotations

import math
from array import array
from typing import Any

import numpy as np
import rhino3dm as rhino

from .model import Model

METHOD_CACHED = "rhino_cached_render_mesh"
METHOD_MIXED = "rhino_cached_mesh_with_fallback"
METHOD_FALLBACK = "planar_earcut_with_holes_and_uv_grid_sampling"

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


def _det3(matrix: list[float]) -> float:
    """Determinant of the linear part of a transform (negative means mirrored)."""
    return (matrix[0] * (matrix[5] * matrix[10] - matrix[6] * matrix[9])
            - matrix[1] * (matrix[4] * matrix[10] - matrix[6] * matrix[8])
            + matrix[2] * (matrix[4] * matrix[9] - matrix[5] * matrix[8]))


def _world_span(geometry: Any, matrix: list[float]) -> float:
    """Upper bound on a leaf's world-space extent from its local box and transform."""
    try:
        box = geometry.GetBoundingBox()
        dx = box.Max.X - box.Min.X
        dy = box.Max.Y - box.Min.Y
        dz = box.Max.Z - box.Min.Z
    except (AttributeError, TypeError, ValueError):
        return 0.0
    sx = math.sqrt(matrix[0] ** 2 + matrix[4] ** 2 + matrix[8] ** 2) * dx
    sy = math.sqrt(matrix[1] ** 2 + matrix[5] ** 2 + matrix[9] ** 2) * dy
    sz = math.sqrt(matrix[2] ** 2 + matrix[6] ** 2 + matrix[10] ** 2) * dz
    return float(max(sx, sy, sz))


def resolve_hidden_ids(roots: list[str], hide_objects: list[str]) -> set[str]:
    """Resolve exact UUIDs or unambiguous prefixes against selected root IDs."""
    if not hide_objects:
        return set()
    by_lower = {oid.lower(): oid for oid in roots}
    hidden: set[str] = set()
    for raw in hide_objects:
        token = str(raw).strip().lower()
        if not token:
            raise ValueError("hide_objects entries must not be empty.")
        if token in by_lower:
            hidden.add(by_lower[token])
            continue
        matches = [oid for low, oid in by_lower.items()
                   if low.startswith(token) and (len(token) >= 8 or low[:8] == token)]
        if len(matches) == 1:
            hidden.add(matches[0])
        elif len(matches) > 1:
            raise ValueError(f"Ambiguous object id prefix in hide_objects: {raw}")
        else:
            raise ValueError(f"Unknown object id in hide_objects: {raw}")
    return hidden


def _dedupe_ring(pts: list[tuple[float, float, float]], tol: float = 1e-6) -> list[tuple[float, float, float]]:
    if not pts:
        return []
    tol_sq = tol * tol
    out = [pts[0]]
    for p in pts[1:]:
        q = out[-1]
        if (p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 + (p[2] - q[2]) ** 2 > tol_sq:
            out.append(p)
    if len(out) > 1:
        p, q = out[-1], out[0]
        if (p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2 + (p[2] - q[2]) ** 2 <= tol_sq:
            out.pop()
    return out


def _loop_points(brep: Any, loop: Any, samples: int) -> list[tuple[float, float, float]] | None:
    points: list[tuple[float, float, float]] = []
    edge_count = len(brep.Edges)
    for trim in loop.Trims:
        if trim.EdgeIndex < 0 or trim.EdgeIndex >= edge_count:
            continue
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
    return _dedupe_ring(points)


def _signed_area_2d(pts: list[tuple[float, float]]) -> float:
    area = 0.0
    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    return 0.5 * area


def _prune_collinear_2d(
    pts_2d: list[tuple[float, float]],
    pts_3d: list[tuple[float, float, float]],
    tol: float = 1e-8,
) -> tuple[list[tuple[float, float]], list[tuple[float, float, float]]]:
    """Drop intermediate points along straight segments while keeping corners."""
    n = len(pts_2d)
    if n <= 3:
        return pts_2d, pts_3d
    kept_2d: list[tuple[float, float]] = []
    kept_3d: list[tuple[float, float, float]] = []
    for i in range(n):
        a = pts_2d[(i - 1) % n]
        b = pts_2d[i]
        c = pts_2d[(i + 1) % n]
        ux, uy = b[0] - a[0], b[1] - a[1]
        vx, vy = c[0] - b[0], c[1] - b[1]
        lu = math.hypot(ux, uy)
        lv = math.hypot(vx, vy)
        if lu < 1e-11 or lv < 1e-11:
            continue
        cross = abs(ux * vy - uy * vx)
        dot = ux * vx + uy * vy
        if cross <= tol * lu * lv and dot > 0.0:
            continue
        kept_2d.append(b)
        kept_3d.append(pts_3d[i])
    if len(kept_2d) < 3:
        return pts_2d, pts_3d
    return kept_2d, kept_3d


def _point_in_triangle_2d(
    p: tuple[float, float],
    a: tuple[float, float],
    b: tuple[float, float],
    c: tuple[float, float],
    eps: float = 1e-10,
) -> bool:
    c1 = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
    c2 = (c[0] - b[0]) * (p[1] - b[1]) - (c[1] - b[1]) * (p[0] - b[0])
    c3 = (a[0] - c[0]) * (p[1] - c[1]) - (a[1] - c[1]) * (p[0] - c[0])
    return c1 >= -eps and c2 >= -eps and c3 >= -eps


def _bridge_hole(
    outer_2d: list[tuple[float, float]],
    outer_3d: list[tuple[float, float, float]],
    hole_2d: list[tuple[float, float]],
    hole_3d: list[tuple[float, float, float]],
) -> tuple[list[tuple[float, float]], list[tuple[float, float, float]]] | None:
    """Splice one CW hole into a CCW outer ring using Eberly's ray-casting bridge."""
    m_idx = max(range(len(hole_2d)), key=lambda i: (hole_2d[i][0], -hole_2d[i][1]))
    mx, my = hole_2d[m_idx]

    n = len(outer_2d)
    best_x = math.inf
    best_edge: tuple[int, int] | None = None
    for i in range(n):
        j = (i + 1) % n
        px, py = outer_2d[i]
        qx, qy = outer_2d[j]
        if abs(qy - py) <= 1e-11:
            if abs(py - my) <= 1e-11 and max(px, qx) >= mx - 1e-9:
                cand_x = max(min(px, qx), mx)
                if cand_x < best_x:
                    best_x = cand_x
                    best_edge = (i, j)
            continue
        if (py <= my <= qy) or (qy <= my <= py):
            t = (my - py) / (qy - py)
            ix = px + t * (qx - px)
            if ix >= mx - 1e-9 and ix < best_x:
                best_x = ix
                best_edge = (i, j)

    if best_edge is None:
        return None

    i, j = best_edge
    p = outer_2d[i]
    q = outer_2d[j]
    intersection = (best_x, my)
    if math.hypot(p[0] - best_x, p[1] - my) <= 1e-9:
        v_idx = i
    elif math.hypot(q[0] - best_x, q[1] - my) <= 1e-9:
        v_idx = j
    else:
        v_idx = i if p[0] >= q[0] else j

    v = outer_2d[v_idx]
    m_pt = (mx, my)
    # Orient triangle (M, I, V) consistently for point-in-triangle check.
    tri_area = (intersection[0] - m_pt[0]) * (v[1] - m_pt[1]) - (intersection[1] - m_pt[1]) * (v[0] - m_pt[0])
    if abs(tri_area) > 1e-12:
        ta, tb, tc = (m_pt, intersection, v) if tri_area > 0 else (m_pt, v, intersection)
        best_r = None
        best_score = (math.inf, math.inf)
        for r_idx, r in enumerate(outer_2d):
            if r_idx == v_idx:
                continue
            if math.hypot(r[0] - v[0], r[1] - v[1]) <= 1e-10:
                continue
            if math.hypot(r[0] - m_pt[0], r[1] - m_pt[1]) <= 1e-10:
                continue
            if r[0] < m_pt[0] - 1e-9:
                continue
            if _point_in_triangle_2d(r, ta, tb, tc):
                dist = math.hypot(r[0] - m_pt[0], r[1] - m_pt[1])
                ang = abs(r[1] - m_pt[1]) / max(dist, 1e-12)
                score = (ang, dist)
                if score < best_score:
                    best_score = score
                    best_r = r_idx
        if best_r is not None:
            v_idx = best_r

    hole_rot_2d = hole_2d[m_idx:] + hole_2d[:m_idx]
    hole_rot_3d = hole_3d[m_idx:] + hole_3d[:m_idx]
    merged_2d = (outer_2d[:v_idx + 1] + hole_rot_2d
                 + [hole_rot_2d[0], outer_2d[v_idx]] + outer_2d[v_idx + 1:])
    merged_3d = (outer_3d[:v_idx + 1] + hole_rot_3d
                 + [hole_rot_3d[0], outer_3d[v_idx]] + outer_3d[v_idx + 1:])
    return merged_2d, merged_3d


def _triangulate_polygon_2d(
    outer_2d: list[tuple[float, float]],
    holes_2d: list[list[tuple[float, float]]] | None = None,
    *,
    outer_3d: list[tuple[float, float, float]] | None = None,
    holes_3d: list[list[tuple[float, float, float]]] | None = None,
) -> list[tuple[int, int, int]] | list[tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]]:
    """Triangulate a 2D polygon with optional holes using hole-bridging + ear clipping.

    When ``outer_3d`` is provided, returns 3D vertex triples ``(a, b, c)``;
    otherwise returns index triples against the combined vertex ring.
    """
    return_indices = outer_3d is None
    if outer_3d is None:
        outer_3d = [(x, y, 0.0) for x, y in outer_2d]
    holes_2d = holes_2d or []
    if holes_3d is None:
        holes_3d = [[(x, y, 0.0) for x, y in hole] for hole in holes_2d]

    if len(outer_2d) < 3:
        return []
    if _signed_area_2d(outer_2d) < 0:
        outer_2d = list(reversed(outer_2d))
        outer_3d = list(reversed(outer_3d))

    outer_2d, outer_3d = _prune_collinear_2d(outer_2d, outer_3d)
    if len(outer_2d) < 3:
        return []

    norm_holes: list[tuple[float, list[tuple[float, float]], list[tuple[float, float, float]]]] = []
    for h2, h3 in zip(holes_2d, holes_3d, strict=True):
        if len(h2) < 3:
            continue
        if _signed_area_2d(h2) > 0:
            h2 = list(reversed(h2))
            h3 = list(reversed(h3))
        h2, h3 = _prune_collinear_2d(h2, h3)
        if len(h2) < 3 or abs(_signed_area_2d(h2)) <= 1e-10:
            continue
        max_x = max(p[0] for p in h2)
        norm_holes.append((max_x, h2, h3))
    norm_holes.sort(key=lambda item: -item[0])

    ring_2d = list(outer_2d)
    ring_3d = list(outer_3d)
    for _, h2, h3 in norm_holes:
        bridged = _bridge_hole(ring_2d, ring_3d, h2, h3)
        if bridged is not None:
            ring_2d, ring_3d = bridged

    n = len(ring_2d)
    if n < 3:
        return []
    indices = list(range(n))
    triangles_idx: list[tuple[int, int, int]] = []

    def same_xy(p: tuple[float, float], q: tuple[float, float]) -> bool:
        return abs(p[0] - q[0]) <= 1e-9 and abs(p[1] - q[1]) <= 1e-9

    # Remove immediate adjacent duplicates if any bridge vertex collapsed.
    cleaned: list[int] = []
    for idx in indices:
        if not cleaned or not same_xy(ring_2d[cleaned[-1]], ring_2d[idx]):
            cleaned.append(idx)
    if len(cleaned) >= 2 and same_xy(ring_2d[cleaned[0]], ring_2d[cleaned[-1]]):
        cleaned.pop()
    indices = cleaned

    for area_tol in (1e-10, 0.0):
        guard = len(indices) * len(indices) + 16
        while len(indices) >= 3 and guard > 0:
            guard -= 1
            clipped = False
            m = len(indices)
            for i in range(m):
                ia = indices[(i - 1) % m]
                ib = indices[i]
                ic = indices[(i + 1) % m]
                a, b, c = ring_2d[ia], ring_2d[ib], ring_2d[ic]
                cross = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
                if cross <= area_tol:
                    continue
                blocked = False
                for j in range(m):
                    if j in ((i - 1) % m, i, (i + 1) % m):
                        continue
                    ij = indices[j]
                    p = ring_2d[ij]
                    if same_xy(p, a) or same_xy(p, b) or same_xy(p, c):
                        continue
                    if _point_in_triangle_2d(p, a, b, c, eps=1e-9):
                        blocked = True
                        break
                if blocked:
                    continue
                if cross > 1e-10:
                    triangles_idx.append((ia, ib, ic))
                indices.pop(i)
                clipped = True
                break
            if not clipped:
                break

    if return_indices:
        return triangles_idx
    return [(ring_3d[ia], ring_3d[ib], ring_3d[ic]) for ia, ib, ic in triangles_idx]


def _planar_face(
    brep: Any,
    face: Any,
    matrix: list[float],
    samples: int,
    mirror: bool,
) -> np.ndarray | None:
    """Triangulate one planar BrepFace including its inner holes, or return None."""
    outer_loops = [loop for loop in face.Loops if loop.LoopType == rhino.BrepLoopType.Outer]
    outer_loop = outer_loops[0] if outer_loops else face.Loops[0]
    outer_raw = _loop_points(brep, outer_loop, samples)
    if not outer_raw or len(outer_raw) < 3:
        return None

    # Newell normal of the outer loop in local face space.
    nx = ny = nz = 0.0
    for i, p in enumerate(outer_raw):
        q = outer_raw[(i + 1) % len(outer_raw)]
        nx += (p[1] - q[1]) * (p[2] + q[2])
        ny += (p[2] - q[2]) * (p[0] + q[0])
        nz += (p[0] - q[0]) * (p[1] + q[1])
    nlen = math.sqrt(nx * nx + ny * ny + nz * nz)
    if nlen < 1e-9:
        return None
    normal = (nx / nlen, ny / nlen, nz / nlen)

    try:
        du, dv = face.Domain(0), face.Domain(1)
        fn = face.NormalAt((du.T0 + du.T1) * 0.5, (dv.T0 + dv.T1) * 0.5)
        fx, fy, fz = fn.X, fn.Y, fn.Z
        if face.OrientationIsReversed:
            fx, fy, fz = -fx, -fy, -fz
        if fx * fx + fy * fy + fz * fz > 1e-9:
            if fx * normal[0] + fy * normal[1] + fz * normal[2] < 0:
                normal = (-normal[0], -normal[1], -normal[2])
    except (AttributeError, TypeError, ValueError):
        pass

    ref = (1.0, 0.0, 0.0) if abs(normal[0]) < 0.9 else (0.0, 1.0, 0.0)
    ux = ref[1] * normal[2] - ref[2] * normal[1]
    uy = ref[2] * normal[0] - ref[0] * normal[2]
    uz = ref[0] * normal[1] - ref[1] * normal[0]
    ulen = math.sqrt(ux * ux + uy * uy + uz * uz)
    if ulen < 1e-12:
        return None
    axis_u = (ux / ulen, uy / ulen, uz / ulen)
    axis_v = (
        normal[1] * axis_u[2] - normal[2] * axis_u[1],
        normal[2] * axis_u[0] - normal[0] * axis_u[2],
        normal[0] * axis_u[1] - normal[1] * axis_u[0],
    )
    origin = outer_raw[0]

    def proj(pts: list[tuple[float, float, float]]) -> list[tuple[float, float]]:
        ox, oy, oz = origin
        return [
            ((p[0] - ox) * axis_u[0] + (p[1] - oy) * axis_u[1] + (p[2] - oz) * axis_u[2],
             (p[0] - ox) * axis_v[0] + (p[1] - oy) * axis_v[1] + (p[2] - oz) * axis_v[2])
            for p in pts
        ]

    outer_2d = proj(outer_raw)
    holes_2d: list[list[tuple[float, float]]] = []
    holes_3d: list[list[tuple[float, float, float]]] = []
    for loop in face.Loops:
        if loop.LoopType != rhino.BrepLoopType.Inner:
            continue
        h_raw = _loop_points(brep, loop, samples)
        if not h_raw or len(h_raw) < 3:
            continue
        holes_2d.append(proj(h_raw))
        holes_3d.append(h_raw)

    tris_local = _triangulate_polygon_2d(
        outer_2d, holes_2d, outer_3d=outer_raw, holes_3d=holes_3d
    )
    if not tris_local:
        return None
    arr = np.asarray(tris_local, dtype=np.float64)
    m = np.asarray(matrix, dtype=np.float64).reshape(4, 4)
    world = arr @ m[:3, :3].T + m[:3, 3]
    if mirror:
        world = world[:, [0, 2, 1], :]
    return world


class _Sink:
    """Collects triangles as flat typed arrays, clipped to one object's bounds."""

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
        self._int_dtype = np.dtype(f"i{self.surfaces.itemsize}")

    def set_clip(self, low: tuple[float, float, float],
                 high: tuple[float, float, float], margin: float) -> None:
        self.clip = (low[0] - margin, low[1] - margin, low[2] - margin,
                     high[0] + margin, high[1] + margin, high[2] + margin)

    def add(self, a, b, c) -> None:
        self.add_triangles(np.array([[a, b, c]], dtype=np.float64))

    def add_triangles(self, tris: np.ndarray) -> None:
        if not len(tris):
            return
        if self.clip is not None:
            lo_x, lo_y, lo_z, hi_x, hi_y, hi_z = self.clip
            in_bounds = (
                (tris[..., 0] >= lo_x) & (tris[..., 0] <= hi_x)
                & (tris[..., 1] >= lo_y) & (tris[..., 1] <= hi_y)
                & (tris[..., 2] >= lo_z) & (tris[..., 2] <= hi_z)
            ).all(axis=1)
            dropped = int((~in_bounds).sum())
            if dropped:
                self.dropped_clip += dropped
                tris = tris[in_bounds]
        if not len(tris):
            return
        cross = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
        area_sq = np.einsum("ij,ij->i", cross, cross)
        valid = area_sq >= 1e-8
        degen = int((~valid).sum())
        if degen:
            self.dropped_degenerate += degen
            tris = tris[valid]
        if not len(tris):
            return
        n = len(tris)
        self.xyz.frombytes(tris.astype(np.float32, copy=False).tobytes())
        self.surfaces.frombytes(np.full(n, self.surface, dtype=self._int_dtype).tobytes())
        self.objects.frombytes(np.full(n, self.object_index, dtype=self._int_dtype).tobytes())
        self.members.frombytes(np.full(n, self.member_index, dtype=self._int_dtype).tobytes())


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


def _append_rhino_mesh(rmesh: Any, matrix: list[float], sink: _Sink, mirror: bool) -> int:
    """Append a rhino3dm.Mesh in bulk using numpy, preserving winding."""
    vcount = len(rmesh.Vertices)
    fcount = len(rmesh.Faces)
    if not vcount or not fcount:
        return 0
    raw_pts = (rmesh.Vertices.ToPoint3dArray()
               if getattr(rmesh.Vertices, "UseDoublePrecisionVertices", False)
               else rmesh.Vertices.ToPoint3fArray())
    verts = np.fromiter(((p.X, p.Y, p.Z) for p in raw_pts), dtype=(np.float64, 3), count=vcount)
    m = np.asarray(matrix, dtype=np.float64).reshape(4, 4)
    world = verts @ m[:3, :3].T + m[:3, 3]

    faces = np.fromiter(rmesh.Faces, dtype=(np.int32, 4), count=fcount)
    valid = ((faces[:, 0] >= 0) & (faces[:, 0] < vcount)
             & (faces[:, 1] >= 0) & (faces[:, 1] < vcount)
             & (faces[:, 2] >= 0) & (faces[:, 2] < vcount))
    faces = faces[valid]
    if not len(faces):
        return 0

    tri_idx = faces[:, :3]
    quad_mask = ((faces[:, 3] != faces[:, 2]) & (faces[:, 3] != faces[:, 1])
                 & (faces[:, 3] >= 0) & (faces[:, 3] < vcount))
    if quad_mask.any():
        all_idx = np.concatenate([tri_idx, faces[quad_mask][:, [0, 2, 3]]], axis=0)
    else:
        all_idx = tri_idx

    if mirror:
        all_idx = all_idx[:, [0, 2, 1]]

    before = len(sink.xyz) // 9
    sink.add_triangles(world[all_idx])
    return len(sink.xyz) // 9 - before


def _brep(brep: Any, matrix: list[float], sink: _Sink, samples: int, grid: int,
          stats: dict, *, prefer_cached: bool = True) -> None:
    mirror = _det3(matrix) < 0
    m = np.asarray(matrix, dtype=np.float64).reshape(4, 4)
    for index, face in enumerate(brep.Faces):
        stats["faces"] += 1
        # Tag the source face so a drawing can tell a real crease from a seam
        # between two facets of the same smooth surface.
        sink.surface = index
        if prefer_cached:
            cached = face.GetMesh(rhino.MeshType.Render) or face.GetMesh(rhino.MeshType.Any)
            if cached is not None and len(cached.Faces) > 0 and len(cached.Vertices) > 0:
                _append_rhino_mesh(cached, matrix, sink, mirror)
                stats["cached_mesh_faces"] += 1
                continue
        if face.IsPlanar() and len(face.Loops):
            stats["planar_faces"] += 1
            tris = _planar_face(brep, face, matrix, samples, mirror)
            if tris is not None and len(tris) > 0:
                sink.add_triangles(tris)
                continue
        stats["curved_faces"] += 1
        du, dv = face.Domain(0), face.Domain(1)
        us = [du.T0 + (du.T1 - du.T0) * i / grid for i in range(grid + 1)]
        vs = [dv.T0 + (dv.T1 - dv.T0) * j / grid for j in range(grid + 1)]
        rows = np.array([
            [(lambda pt: (pt.X, pt.Y, pt.Z))(face.PointAt(u, v)) for v in vs]
            for u in us
        ], dtype=np.float64)
        world = rows @ m[:3, :3].T + m[:3, 3]
        a = world[:-1, :-1].reshape(-1, 3)
        b = world[1:, :-1].reshape(-1, 3)
        c = world[1:, 1:].reshape(-1, 3)
        d = world[:-1, 1:].reshape(-1, 3)
        t1 = np.stack([a, b, c], axis=1)
        t2 = np.stack([a, c, d], axis=1)
        uv_tris = np.concatenate([t1, t2], axis=0)
        if mirror:
            uv_tris = uv_tris[:, [0, 2, 1], :]
        sink.add_triangles(uv_tris)


def _mesh(mesh: Any, matrix: list[float], sink: _Sink) -> None:
    mirror = _det3(matrix) < 0
    sink.surface = 0
    _append_rhino_mesh(mesh, matrix, sink, mirror)


def _build_caveats(stats: dict, issues: list[dict], dropped_clip: int) -> list[str]:
    notes: list[str] = []
    if stats["cached_mesh_faces"]:
        notes.append("Cached Rhino render meshes from the design file were used where present; "
                     "they depict model geometry, not a verified shipping specification.")
    if stats["planar_faces"]:
        notes.append("Planar faces without cached Rhino render meshes were triangulated from "
                     "boundary loops with inner-loop hole bridging.")
    if stats["curved_faces"]:
        notes.append("Curved faces without cached Rhino render meshes were sampled on a coarse "
                     "UV grid, so those curved surfaces may look faceted.")
    if issues:
        notes.append("Non-surface objects (points, curves, annotations) contribute no triangles.")
    if not notes:
        notes.append("Triangles come directly from model geometry; they are not a verified shipping specification.")
    if dropped_clip:
        notes.append(f"{dropped_clip} triangles fell outside their own object's bounds and were dropped.")
    return notes


def triangles(model: Model, *, object_ids: list[str] | None = None, layer_path: str | None = None,
              include_hidden: bool = False, curve_samples: int = 8, uv_steps: int = 4,
              margin: float = 3.0, hide_objects: list[str] | None = None,
              min_object_mm: float = 0.0, min_part_mm: float = 0.0,
              prefer_cached: bool = True) -> dict:
    """Triangulate one selection into model-space triangles.

    Returns a flat float array plus the triangle count; consumers reshape it.
    """
    if not 4 <= curve_samples <= 64:
        raise ValueError("curve_samples must be between 4 and 64.")
    if not 1 <= uv_steps <= 32:
        raise ValueError("uv_steps must be between 1 and 32.")
    if object_ids is not None:
        model.validate_ids(object_ids)
        roots = list(dict.fromkeys(object_ids))
    elif layer_path is not None:
        rows = model.select(layer_path=layer_path, include_hidden=include_hidden)
        roots = [row["object_id"] for row in rows if not row["is_definition_geometry"]]
    else:
        raise ValueError("Provide object_ids or layer_path.")

    if hide_objects:
        hidden = resolve_hidden_ids(roots, hide_objects)
        roots = [oid for oid in roots if oid not in hidden]
        if not roots:
            raise ValueError("hide_objects removed every object; nothing to draw.")

    root_bounds: dict[str, dict | None] = {}
    if min_object_mm > 0:
        kept_roots: list[str] = []
        for oid in roots:
            try:
                bounds = model.bounds(oid)
                root_bounds[oid] = bounds
                if max(bounds["size"]) >= min_object_mm:
                    kept_roots.append(oid)
            except (ValueError, TypeError):
                root_bounds[oid] = None
                kept_roots.append(oid)
        roots = kept_roots
        if not roots:
            raise ValueError("min_object_mm removed every object; lower it.")

    def collect(effective_min_part_mm: float):
        sink = _Sink()
        member_spans: list[float] = []
        stats = {
            "objects": len(roots), "placed_leaves": 0, "faces": 0,
            "cached_mesh_faces": 0, "planar_faces": 0, "curved_faces": 0,
            "extrusions": 0, "subds": 0, "instances": 0,
        }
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
                if effective_min_part_mm > 0 and _world_span(geometry, matrix) < effective_min_part_mm:
                    return
                stats["placed_leaves"] += 1
                sink.member_index = _member_index(member_spans, geometry)
                _brep(geometry, matrix, sink, curve_samples, uv_steps, stats,
                      prefer_cached=prefer_cached)
            elif isinstance(geometry, rhino.Mesh):
                if effective_min_part_mm > 0 and _world_span(geometry, matrix) < effective_min_part_mm:
                    return
                stats["placed_leaves"] += 1
                sink.member_index = _member_index(member_spans, geometry)
                _mesh(geometry, matrix, sink)
            elif isinstance(geometry, rhino.Extrusion):
                if effective_min_part_mm > 0 and _world_span(geometry, matrix) < effective_min_part_mm:
                    return
                stats["placed_leaves"] += 1
                stats["extrusions"] += 1
                sink.member_index = _member_index(member_spans, geometry)
                cached = (geometry.GetMesh(rhino.MeshType.Render) or geometry.GetMesh(rhino.MeshType.Any)) if prefer_cached else None
                if cached is not None and len(cached.Faces) > 0 and len(cached.Vertices) > 0:
                    sink.surface = 0
                    stats["cached_mesh_faces"] += 1
                    _append_rhino_mesh(cached, matrix, sink, _det3(matrix) < 0)
                else:
                    brep = geometry.ToBrep(True)
                    if brep is not None:
                        _brep(brep, matrix, sink, curve_samples, uv_steps, stats,
                              prefer_cached=False)
                    else:
                        issues.append({"object_id": oid, "reason": "extrusion has no Brep form"})
            elif isinstance(geometry, rhino.SubD):
                if effective_min_part_mm > 0 and _world_span(geometry, matrix) < effective_min_part_mm:
                    return
                stats["placed_leaves"] += 1
                stats["subds"] += 1
                sink.member_index = _member_index(member_spans, geometry)
                sub_mesh = rhino.Mesh.CreateFromSubDControlNet(geometry)
                if sub_mesh is not None and len(sub_mesh.Faces) > 0 and len(sub_mesh.Vertices) > 0:
                    sink.surface = 0
                    _append_rhino_mesh(sub_mesh, matrix, sink, _det3(matrix) < 0)
                else:
                    issues.append({"object_id": oid, "reason": "SubD produced no control-net mesh"})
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
                bounds = root_bounds.get(oid)
                if oid not in root_bounds:
                    bounds = model.bounds(oid)
                if bounds is not None:
                    sink.set_clip(tuple(bounds["min"]), tuple(bounds["max"]), margin)
                else:
                    sink.clip = None
            except (ValueError, TypeError):
                sink.clip = None
            start = len(sink.xyz) // 9
            sink.object_index = object_index
            walk(oid, IDENTITY, ())
            groups.append({"object_id": oid, "first_triangle": start,
                           "triangle_count": len(sink.xyz) // 9 - start,
                           "layer_path": model.records.get(oid, {}).get("layer_path")})
        sink.clip = None
        return sink, member_spans, stats, issues, groups

    sink, member_spans, stats, issues, groups = collect(min_part_mm)
    # If caller asked to skip tiny fasteners inside assemblies but every object in
    # a small explicit selection fell below min_part_mm (with no min_object_mm cutoff),
    # fall back cleanly instead of producing an empty mesh.
    if not len(sink.xyz) and min_part_mm > 0 and min_object_mm == 0 and stats["placed_leaves"] == 0:
        sink, member_spans, stats, issues, groups = collect(0.0)

    xyz = sink.xyz
    count = len(xyz) // 9
    if count:
        arr = np.frombuffer(xyz, dtype=np.float32).reshape(-1, 3)
        lo = arr.min(axis=0).tolist()
        hi = arr.max(axis=0).tolist()
        bbox = {"min": [round(float(v), 3) for v in lo],
                "max": [round(float(v), 3) for v in hi]}
    else:
        bbox = {"min": None, "max": None}

    if stats["cached_mesh_faces"] > 0 and stats["planar_faces"] == 0 and stats["curved_faces"] == 0:
        method = METHOD_CACHED
    elif stats["cached_mesh_faces"] > 0:
        method = METHOD_MIXED
    else:
        method = METHOD_FALLBACK

    notes = _build_caveats(stats, issues, sink.dropped_clip)
    return {"units": model.units, "method": method, "xyz": xyz, "triangle_count": count,
            "surfaces": sink.surfaces, "objects": sink.objects,
            "members": sink.members, "member_spans": member_spans,
            "bbox": bbox, "groups": groups, "stats": stats, "issues": issues[:50],
            "issue_count": len(issues), "caveats": notes,
            "dropped": {"outside_object_bounds": sink.dropped_clip,
                        "degenerate": sink.dropped_degenerate}}
