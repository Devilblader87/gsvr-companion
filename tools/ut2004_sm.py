"""Own UT2004 StaticMesh reader (replaces the UE Viewer / umodel export for geometry). Stdlib only, read only, UE units / UE axes.
Layout (package version 126 / 127, found by reverse engineering the shipped .usx and checked against umodel output, see test_ut2004.py / docs):
  props, BoundingBox (6 f32 + u8) + BoundingSphere (4 f32), Sections[cidx n] x (i32 f4, u16 FirstIndex, MinVertex, MaxVertex, u16 f12, u16 NumFaces), BoundingBox,
  VertexStream: cidx n x (pos 3f, normal 3f) + i32 revision;  ColorStream: cidx n x 4 bytes + i32;  AlphaStream: cidx n x 4 bytes + i32;
  UVStreams[cidx k] x (cidx n x (u f32, v f32), i32, i32);  IndexStream: cidx n x u16 + i32 ...
Section k uses Materials[k]; faces are triangle lists (indices FirstIndex .. FirstIndex + 3 NumFaces)."""
import struct
from ut2004_pkg import R


class StaticMeshError(Exception):
    pass


def read_static_mesh(p, i):
    """export i (1 based) of Pkg p -> dict(box, sections [(first, nfaces)], pos [xyz], nrm [xyz], col [rgba], uv [[(u, v)] per stream], idx [u16])"""
    e = p.exports[i - 1]
    r = R(p.b, e["off"])
    p.props(r, e["off"] + e["size"])
    end = e["off"] + e["size"]
    b = p.b
    try:
        box = struct.unpack_from("<6f", b, r.o); r.o += 25 + 16
        ns = r.cidx(); secs = []
        for _ in range(ns):
            f4, first, mn, mx, f12, nf = struct.unpack_from("<iHHHHH", b, r.o); r.o += 14
            secs.append(dict(first=first, min=mn, max=mx, nfaces=nf, f4=f4))
        r.o += 25
        nv = r.cidx()
        if nv < 0 or r.o + nv * 24 > end:
            raise StaticMeshError("vertex stream")
        pos, nrm = [], []
        for k in range(nv):
            v = struct.unpack_from("<6f", b, r.o + 24 * k)
            pos.append(v[:3]); nrm.append(v[3:])
        r.o += nv * 24 + 4
        streams = []
        for _ in range(2):                                   # colour, alpha
            nc = r.cidx()
            streams.append([tuple(b[r.o + 4 * k:r.o + 4 * k + 4]) for k in range(nc)]); r.o += nc * 4 + 4
        nuv = r.cidx(); uvs = []
        for _ in range(nuv):
            n = r.cidx()
            uvs.append([struct.unpack_from("<2f", b, r.o + 8 * k) for k in range(n)]); r.o += n * 8 + 8
        ni = r.cidx()
        if r.o + ni * 2 > end:
            raise StaticMeshError("index stream")
        idx = struct.unpack_from("<%dH" % ni, b, r.o)
    except (struct.error, IndexError) as ex:
        raise StaticMeshError(str(ex))
    return dict(box=box, sections=secs, pos=pos, nrm=nrm, col=streams[0], uv=uvs, idx=idx)


def triangles(m):
    """-> [(section, a, b, c)] vertex indices (triangle lists)"""
    out = []
    for si, s in enumerate(m["sections"]):
        for f in range(s["nfaces"]):
            k = s["first"] + 3 * f
            out.append((si, m["idx"][k], m["idx"][k + 1], m["idx"][k + 2]))
    return out
