"""UT2004 sounds for the converter: Sound / SoundGroup / ProceduralSound objects of the .uax packages -> mono float32 PCM (the pack's AUDI / AUDD format).
Stdlib only, read only. A Sound export is its tagged properties followed by the original RIFF/WAVE bytes (PCM 8 / 16 bit, mono or stereo; other WAV codecs are skipped);
SoundGroup = props + compact-index array of Sound references (the first one is used); ProceduralSound = a BaseSound reference + pitch variance (the base sound is used)."""
import array, struct
import ut2004_pkg as pk

MAX_SECONDS = 8.0


class SoundError(Exception):
    pass


def lookup(inst, path):
    """'Package.Group.Name' -> (Pkg, export index) or None"""
    top, _, rest = path.partition(".")
    p = inst.package(top)
    if p is None or not rest:
        return None
    i = p.find(rest)
    return (p, i) if i else None


def lookup_cls(inst, path, cls):
    """like lookup, but the export of class `cls` (MeshAnimation and SkeletalMesh share names in the .ukx packages)"""
    top, _, rest = path.partition(".")
    p = inst.package(top)
    if p is None or not rest:
        return None
    for i, e in enumerate(p.exports, 1):
        if e["name"].lower() == rest.split(".")[-1].lower() and p.clsname(e) == cls and p.full(i).lower() == rest.lower():
            return (p, i)
    return None


def wav_to_pcm(b):
    """RIFF bytes -> (rate, array('f') mono). SoundError for anything but PCM 8 / 16 bit."""
    if b[:4] != b"RIFF" or b[8:12] != b"WAVE":
        raise SoundError("not a wave")
    o = 12; fmt = None; data = None
    while o + 8 <= len(b):
        tag = b[o:o + 4]; sz = struct.unpack_from("<I", b, o + 4)[0]
        if tag == b"fmt ":
            fmt = struct.unpack_from("<HHIIHH", b, o + 8)
        elif tag == b"data":
            data = b[o + 8:o + 8 + sz]; break
        o += 8 + sz + (sz & 1)
    if fmt is None or data is None:
        raise SoundError("wave without fmt / data")
    tag, ch, rate, _br, _ba, bits = fmt
    if tag != 1 or bits not in (8, 16) or ch not in (1, 2):
        raise SoundError("unsupported wave format %d/%d bit/%d ch" % (tag, bits, ch))
    if bits == 16:
        n = len(data) // 2
        s = array.array("h"); s.frombytes(data[:n * 2])
        vals = [x / 32768.0 for x in s]
    else:
        vals = [(x - 128) / 128.0 for x in data]
    if ch == 2:
        vals = [(vals[k] + vals[k + 1]) * 0.5 for k in range(0, len(vals) - 1, 2)]
    vals = vals[:int(rate * MAX_SECONDS)]
    out = array.array("f", vals)
    return rate, out


def resolve_sound(inst, path, depth=0):
    """'Package.Group.Name' of a Sound / SoundGroup / ProceduralSound -> (rate, array('f')) or None"""
    r = lookup(inst, path)
    if r is None or depth > 4:
        return None
    p, i = r
    e = p.exports[i - 1]
    cn = p.clsname(e)
    if cn == "Sound":
        raw = bytes(p.b[e["off"]:e["off"] + e["size"]])
        k = raw.find(b"RIFF")
        if k < 0:
            return None
        try:
            return wav_to_pcm(raw[k:])
        except SoundError:
            return None
    if cn == "SoundGroup":
        rd = pk.R(p.b, e["off"]); p.props(rd, e["off"] + e["size"])
        n = rd.cidx()
        for _ in range(min(n, 64)):
            ref = rd.cidx()
            t = inst.resolve(p, ref)
            if t is not None:
                return resolve_sound(inst, t[0].name + "." + t[0].full(t[1]), depth + 1)
        return None
    if cn == "ProceduralSound":
        base = p.obj_props(i, False).get("BaseSound")
        if isinstance(base, tuple) and base[1]:
            t = inst.resolve(p, base[1])
            if t is not None:
                return resolve_sound(inst, t[0].name + "." + t[0].full(t[1]), depth + 1)
    return None
