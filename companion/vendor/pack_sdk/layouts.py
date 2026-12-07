"""Wire layouts extracted from comp-beta16 unitygame.py; see PROVENANCE.json."""
import math
import struct

class UnityGameError(ValueError):
    pass

PART_HDR, PART_W, PART_COLOR_W, PART_SIZE_W = 8, 80, 8, 4
PEFX_HDR, PEFX_W, PART_F_TEMPLATE = 4, 4, 256
VATX_HDR, VATX_ASSET_W, VATX_CLIP_W, VBON_W = 4, 20, 5, 8
MESH_W, TEXI_W = 8, 8
VAT_PACKED, VAT_HALF, VAT_BONE = 0, 1, 2

def _particle_info(b, nstr, nmat):
    """PART header -> (counts, offsets) or raises UnityGameError. 8 i32: version, particle count, colour / size key count, offsets, 0."""
    if len(b) < PART_HDR * 4:
        raise UnityGameError("PART header")
    w = struct.unpack_from("<%di" % PART_HDR, b, 0)
    if w[0] != 1 or w[1] < 0 or w[2] < 0 or w[3] < 0:
        raise UnityGameError("PART header values")
    need = PART_HDR * 4 + w[1] * PART_W * 4 + w[2] * PART_COLOR_W * 4 + w[3] * PART_SIZE_W * 4
    if len(b) != need:
        raise UnityGameError("PART size")
    o = PART_HDR * 4
    offs = [o, o + w[1] * PART_W * 4, o + w[1] * PART_W * 4 + w[2] * PART_COLOR_W * 4]
    if [w[4], w[5], w[6]] != offs:
        raise UnityGameError("PART offsets")
    return w[1:4], offs

def _validate_particles(s, nstr, nmat):
    """optional PART: header, particle records (material / colour and size key ranges, finite values), gradient and size key records."""
    if "PART" not in s:
        return
    counts, offs = _particle_info(s["PART"][0], nstr, nmat)
    np, ncol, nsz = counts
    b = s["PART"][0]
    for i in range(np):
        r = struct.unpack_from("<%di" % PART_W, b, offs[0] + i * PART_W * 4)
        if not (0 <= r[0] < nstr and -1 <= r[47] < nmat and 0 <= r[63] <= ncol and 0 <= r[64] and r[63] + r[64] <= ncol
                and 0 <= r[65] <= nsz and 0 <= r[66] and r[65] + r[66] <= nsz):
            raise UnityGameError("PART particle %d" % i)
        fl = struct.unpack_from("<%df" % PART_W, b, offs[0] + i * PART_W * 4)
        check = fl[2:19] + fl[20:28] + fl[29:35] + fl[38:45] + (fl[53], fl[54], fl[58], fl[59], fl[61], fl[62]) + fl[67:77]
        if not all(math.isfinite(x) for x in check):
            raise UnityGameError("PART particle %d values" % i)
    for i in range(ncol):
        f = struct.unpack_from("<5f", b, offs[1] + i * PART_COLOR_W * 4)
        if not all(math.isfinite(x) for x in f) or not 0.0 <= f[0] <= 1.0:
            raise UnityGameError("PART colour %d" % i)
    for i in range(nsz):
        f = struct.unpack_from("<2f", b, offs[2] + i * PART_SIZE_W * 4)
        if not all(math.isfinite(x) for x in f) or not 0.0 <= f[0] <= 1.0:
            raise UnityGameError("PART size %d" % i)

def pefx_section(effects):
    """effects [(name STR index, first PART record, emitter count, pool size)] -> (PEFX bytes, count)."""
    out = bytearray(struct.pack("<4i", 1, len(effects), 0, 0))
    for (nm, first, cnt, pool) in effects:
        out += struct.pack("<4i", int(nm), int(first), int(cnt), int(pool))
    return bytes(out), len(effects)

def vatx_section(assets, namer):
    """assets [dict(name, mesh, material, tex0, tex1, format, width, height, rows, frames, clips [(name, start, frames, fps, loop)], bone_first, bmin, bsize)] -> (VATX bytes, asset count)."""
    out = bytearray(struct.pack("<4i", 1, len(assets), sum(len(a["clips"]) for a in assets), 0))
    first = 0
    for a in assets:
        out += struct.pack("<13i", namer(a["name"]), int(a["mesh"]), int(a.get("material", -1)), int(a["tex0"]), int(a.get("tex1", -1)), int(a["format"]), int(a["width"]),
                           int(a["height"]), int(a["rows"]), int(a["frames"]), first, len(a["clips"]), int(a.get("bone_first", -1)))
        out += struct.pack("<6f", *(list(a.get("bmin", (0, 0, 0))) + list(a.get("bsize", (1, 1, 1))))) + struct.pack("<i", int(a.get("material_count", 1 if a.get("material", -1) >= 0 else 0)))
        first += len(a["clips"])
    for a in assets:
        for (cn, cs, cf, fps, lp) in a["clips"]:
            out += struct.pack("<3if i", namer(cn), int(cs), int(cf), float(fps), 1 if lp else 0)
    return bytes(out), len(assets)

def _validate_vatx(s, nstr, nmat, ntex):
    """optional VATX / VBON: mirror of GsvrUnityPack.LVatInfo (rule 18)."""
    if "VATX" not in s:
        if "VBON" in s:
            raise UnityGameError("VBON without VATX")
        return
    b = s["VATX"][0]
    if len(b) < VATX_HDR * 4:
        raise UnityGameError("VATX header")
    ver, na, nc, _z = struct.unpack_from("<4i", b, 0)
    if ver != 1 or na < 0 or nc < 0 or len(b) != VATX_HDR * 4 + na * VATX_ASSET_W * 4 + nc * VATX_CLIP_W * 4:
        raise UnityGameError("VATX size")
    nbon = 0
    if "VBON" in s:
        nbon = len(s["VBON"][0]) // (VBON_W * 4)
        if len(s["VBON"][0]) != nbon * VBON_W * 4:
            raise UnityGameError("VBON size")
    meshes = struct.unpack("<%di" % (s["MESH"][1] * MESH_W), s["MESH"][0])
    texi = struct.unpack("<%di" % (ntex * TEXI_W), s["TEXI"][0])
    ao = VATX_HDR * 4
    co = ao + na * VATX_ASSET_W * 4
    for i in range(na):
        w = struct.unpack_from("<20i", b, ao + i * VATX_ASSET_W * 4)
        nm, me, ma, t0, t1, fmt, tw, th, rows, frames, cf, cc, vb = w[:13]
        mcnt = w[19]
        if mcnt < 0 or (ma < 0 and mcnt != 0) or (ma >= 0 and (mcnt < 1 or ma + mcnt > nmat)):
            raise UnityGameError("VATX asset %d material range" % i)
        fl = struct.unpack_from("<6f", b, ao + i * VATX_ASSET_W * 4 + 52)
        if not (0 <= nm < nstr and 0 <= me < s["MESH"][1] and -1 <= ma < nmat and 0 <= t0 < ntex and -1 <= t1 < ntex):
            raise UnityGameError("VATX asset %d reference" % i)
        if not (0 <= fmt <= VAT_BONE and tw >= 1 and th >= 1 and rows >= 1 and frames >= 1 and cf >= 0 and cc >= 1 and cf + cc <= nc):
            raise UnityGameError("VATX asset %d fields" % i)
        vc = meshes[me * MESH_W + 1]
        if fmt != VAT_BONE and (tw * rows < vc or th != frames * rows):
            raise UnityGameError("VATX asset %d texture does not cover vertices x frames" % i)
        if fmt in (VAT_PACKED, VAT_HALF) and t1 < 0:
            raise UnityGameError("VATX asset %d needs tex1" % i)
        if fmt == VAT_BONE and not (0 <= vb <= nbon - vc):
            raise UnityGameError("VATX asset %d VBON range" % i)
        if fmt != VAT_BONE and (texi[t0 * TEXI_W + 5] & 22) != 22:
            raise UnityGameError("VATX asset %d texture must be clamp + point + linear" % i)
        if any(f != f or abs(f) == float("inf") for f in fl):
            raise UnityGameError("VATX asset %d bounds" % i)
        for k in range(cf, cf + cc):
            cn, cs, cfr, fps, lp = struct.unpack_from("<3ifi", b, co + k * VATX_CLIP_W * 4)
            if not (0 <= cn < nstr and cs >= 0 and cfr >= 1 and cs + cfr <= frames and fps > 0 and lp in (0, 1)):
                raise UnityGameError("VATX asset %d clip %d" % (i, k))

def _validate_pefx(s, nstr, npart):
    """optional PEFX: exact size, names in the string table, every effect a non-empty range of PART records that all carry PART_F_TEMPLATE."""
    if "PEFX" not in s:
        return
    b = s["PEFX"][0]
    if len(b) < PEFX_HDR * 4:
        raise UnityGameError("PEFX header")
    ver, n, _a, _b = struct.unpack_from("<4i", b, 0)
    if ver != 1 or n < 0 or len(b) != PEFX_HDR * 4 + n * PEFX_W * 4:
        raise UnityGameError("PEFX size")
    flags = {}
    if "PART" in s and npart:
        pb = s["PART"][0]
        _c, offs = _particle_info(pb, nstr, 1 << 30)
        for i in range(npart):
            flags[i] = struct.unpack_from("<i", pb, offs[0] + i * PART_W * 4 + 4)[0]
    for i in range(n):
        nm, first, cnt, pool = struct.unpack_from("<4i", b, PEFX_HDR * 4 + i * PEFX_W * 4)
        if not (0 <= nm < nstr and 0 <= first and cnt >= 1 and first + cnt <= npart and 0 <= pool <= 64):
            raise UnityGameError("PEFX effect %d" % i)
        if any(not (flags.get(k, 0) & PART_F_TEMPLATE) for k in range(first, first + cnt)):
            raise UnityGameError("PEFX effect %d: record without PART_F_TEMPLATE" % i)

def particle_section(particles, namer):
    """particles -> (PART bytes, count = particle records). Header 8 i32 (version, count, colour keys, size keys, offsets, 0);
    each record is PART_W i32 (see the field order in the docstring), colour keys 8 i32 (time + rgba), size keys 4 i32 (time, value)."""
    color_rows, size_rows, rows = [], [], []
    for p in particles:
        cfirst = len(color_rows)
        for (t, rgba) in p.get("colors", []):
            color_rows.append((float(t), tuple(float(x) for x in rgba)))
        sfirst = len(size_rows)
        for (t, v) in p.get("sizes", []):
            size_rows.append((float(t), float(v)))
        rows.append(dict(p, color_first=cfirst, color_count=len(p.get("colors", [])), size_first=sfirst, size_count=len(p.get("sizes", []))))
    o = PART_HDR * 4
    off_part = o
    o += len(rows) * PART_W * 4
    off_color = o
    o += len(color_rows) * PART_COLOR_W * 4
    off_size = o
    o += len(size_rows) * PART_SIZE_W * 4
    out = bytearray(struct.pack("<8i", 1, len(rows), len(color_rows), len(size_rows), off_part, off_color, off_size, 0))
    # PART record: 80 words. First 20 are ints, the rest mix floats; the template below makes the exact layout explicit.
    fmt = ("iiff" + "iff" * 5 + "i" + "f" * 8 + "i" + "iff" * 2 + "i" + "ii" + "ffff" + "fff" + "iii" +
           "iiiii" + "ff" + "ii" + "iff" * 2 + "iiii" + "fff" + "ffff" + "fff" + "iii")
    assert len(fmt) == PART_W, (len(fmt), PART_W)
    for p in rows:
        pos, quat, scl = p.get("pos", (0, 0, 0)), p.get("quat", (0, 0, 0, 1)), p.get("scale", (1, 1, 1))
        vals = [namer(p.get("name", "")), int(p.get("flags", 0)), float(p.get("duration", 0.0)), float(p.get("simulation_speed", 1.0)),
                int(p.get("life_state", 0)), float(p.get("life_scalar", 0.0)), float(p.get("life_min", 0.0)),
                int(p.get("speed_state", 0)), float(p.get("speed_scalar", 0.0)), float(p.get("speed_min", 0.0)),
                int(p.get("size_state", 0)), float(p.get("size_scalar", 0.0)), float(p.get("size_min", 0.0)),
                int(p.get("rot_state", 0)), float(p.get("rot_scalar", 0.0)), float(p.get("rot_min", 0.0)),
                int(p.get("gravity_state", 0)), float(p.get("gravity_scalar", 0.0)), float(p.get("gravity_min", 0.0)),
                int(p.get("max_particles", 0)),
                *[float(x) for x in p.get("start_color_min", (1, 1, 1, 1))],
                *[float(x) for x in p.get("start_color_max", (1, 1, 1, 1))],
                int(p.get("emission_enabled", 0)), int(p.get("rate_state", 0)), float(p.get("rate_scalar", 0.0)), float(p.get("rate_min", 0.0)),
                int(p.get("dist_state", 0)), float(p.get("dist_scalar", 0.0)), float(p.get("dist_min", 0.0)), int(p.get("burst_count", 0)),
                int(p.get("shape_enabled", 0)), int(p.get("shape_type", 0)), float(p.get("shape_angle", 0.0)), float(p.get("shape_radius", 0.0)),
                float(p.get("shape_thickness", 1.0)), float(p.get("shape_arc", 360.0)), *[float(x) for x in p.get("shape_scale", (1, 1, 1))],
                int(p.get("align", 0)), int(p.get("render_mode", 0)), int(p.get("material", -1)),
                int(p.get("uv_enabled", 0)), int(p.get("uv_mode", 0)), int(p.get("uv_tiles_x", 1)), int(p.get("uv_tiles_y", 1)),
                int(p.get("uv_animation", 0)), float(p.get("uv_fps", 30.0)), float(p.get("uv_cycles", 1.0)), int(p.get("uv_row_mode", 0)),
                int(p.get("uv_row_index", 0)), int(p.get("uv_frame_state", 0)), float(p.get("uv_frame_scalar", 1.0)), float(p.get("uv_frame_min", 0.0)),
                int(p.get("uv_start_state", 0)), float(p.get("uv_start_scalar", 0.0)), float(p.get("uv_start_min", 0.0)),
                int(p["color_first"]), int(p["color_count"]), int(p["size_first"]), int(p["size_count"]),
                *[float(x) for x in pos], *[float(x) for x in quat], *[float(x) for x in scl],
                int(p.get("move_with_transform", 0)), 0, 0]
        assert len(vals) == PART_W, (len(vals), PART_W)
        out += struct.pack("<" + fmt, *vals)
    for (t, rgba) in color_rows:
        out += struct.pack("<5f3i", t, *rgba[:4], 0, 0, 0)
    for (t, v) in size_rows:
        out += struct.pack("<2f2i", t, v, 0, 0)
    return bytes(out), len(rows)
