"""NFSU2 (PC) sound reader/converter, stdlib only.  Reads the player's OWN install (SOUND/), never writes into it.

Formats (reverse engineered from the retail PC install, 2026-11-30; see docs/nfsu2_sound.md):

ABK  ("ABKC", SOUND/**/*.abk)  AEMS sound bank = x86-relocatable object graph (envelopes, mixer objects) + one EA "BNKl" sample bank.
    0x00 "ABKC"  0x04 u32 0x10101  0x08 u32 flags  0x14 u32 file size  0x18 u32 BNK offset (also at 0x20)  0x1c u32 0x5c
    0x24 u32 BNK byte size  0x30/0x34/0x38 u32 offsets of: relocation list, sound-object table, bank-name record (e.g. "ES61FX_SKID").
BNKl (version 5, little endian)
    0x00 "BNKl"  0x04 u16 version=5  0x06 u16 count+1  0x08 u32 data size  0x18 u32[n] offsets (relative to BNK+0x18) of the sound headers,
    n = first offset / 4.  A sound header = "PT\\0\\0" (EA platform tag, PC) followed by tagged fields (tag, len, big-endian value):
      0x06 / 0x13 / 0x1a (flags, ignored)  0xFD (marker, no length)  0x80 codec1 (2 = EA-XA)  0x84 sample rate  0x85 sample count
      0x86 loop start  0x87 loop end  0x88 data offset (relative to BNK)  0x8a ?  0xFF end.
    Sample data = EA-XA ADPCM, 15-byte frames (1 header byte: hi nibble coef index, lo nibble shift-8; 14 bytes = 28 nibbles, high nibble first),
    mono.  Every sound's stream is preceded by a 183 byte preamble (3 + 12 frames, not audio) and padded after the last frame.
GIN  ("Gnsu20", SOUND/ENGINE/GIN_*.gin)  engine pull recording for rpm based playback:
    f32 rpm_min @8, f32 rpm_max @12, u32 segments N @16, u32 @20 (=154, unknown), u32 total samples @24, u32 rate @28, u32 @32 (480),
    then N u32 cumulative sample positions A[i], then N u32 byte offsets B[i] of the segment data (relative to the end of the tables).

EA-XA decode = ffmpeg "adpcm_ea" / vgmstream ea_xa: c1=T[ci], c2=T[ci+4], v = ((nib<<28)>>shift) + c1*h1 + c2*h2, out = clip((v+0x80)>>8).
"""
import json, os, re, struct, sys, wave

XA_TABLE = (0, 240, 460, 392, 0, 0, -208, -220, 0, 1, 3, 4, 7, 8, 10, 11, 0, -1, -3, -4)
FRAME = 15            # bytes per EA-XA frame
FRAME_SAMPLES = 28
DEFAULT_RATE = 22050  # no 0x84 tag (engine/sputter banks): EA platform default for PC (assumption, vgmstream ea_schl uses the same)
PREAMBLE = 183        # bytes between the data offset field and the first audio frame (empirical, identical for every sound of the PC banks)


class SoundError(ValueError):
    pass


# ───────────────────────── EA-XA ADPCM ─────────────────────────
def decode_xa(data, n_samples=None, start=0):
    """EA-XA ADPCM (mono) -> list of int16.  data[start:] is a sequence of 15 byte frames; stops at n_samples (or the end of the data)."""
    out = []
    h1 = h2 = 0
    limit = (len(data) - start) // FRAME * FRAME_SAMPLES if n_samples is None else n_samples
    nframes = (limit + FRAME_SAMPLES - 1) // FRAME_SAMPLES
    nframes = min(nframes, (len(data) - start) // FRAME)
    t = XA_TABLE
    for f in range(nframes):
        o = start + f * FRAME
        hd = data[o]
        ci = hd >> 4
        sh = (hd & 15) + 8
        c1, c2 = t[ci], t[ci + 4]
        for by in data[o + 1:o + FRAME]:
            for nib in (by >> 4, by & 15):
                v = (nib - 16 if nib & 8 else nib) << (28 - sh) if sh <= 28 else 0   # == (nib<<28 as int32) >> sh
                v = (v * 1 + h1 * c1 + h2 * c2 + 0x80) >> 8
                if v > 32767:
                    v = 32767
                elif v < -32768:
                    v = -32768
                out.append(v)
                h2 = h1
                h1 = v
    return out[:limit]


def encode_xa(pcm):
    """test helper / round-trip encoder: int16 list -> EA-XA frames (coef index 2, brute force the shift per frame).  Lossy but decodable by decode_xa."""
    out = bytearray()
    h1 = h2 = 0
    pcm = list(pcm) + [0] * (-len(pcm) % FRAME_SAMPLES)
    for f in range(0, len(pcm), FRAME_SAMPLES):
        blk = pcm[f:f + FRAME_SAMPLES]
        best = None
        for ci in (0, 1, 2, 3):
            c1, c2 = XA_TABLE[ci], XA_TABLE[ci + 4]
            for sh in range(0, 13):
                s = sh + 8
                a, b, err, nibs = h1, h2, 0, []
                for x in blk:
                    pred = a * c1 + b * c2
                    # want ((nib<<28)>>s) + pred ~= x*256
                    q = round((x * 256 - pred) / float(1 << (28 - s)))
                    q = max(-8, min(7, q))
                    v = ((q << (28 - s)) + pred + 0x80) >> 8
                    v = max(-32768, min(32767, v))
                    err += (v - x) ** 2
                    nibs.append(q & 15)
                    b, a = a, v
                if best is None or err < best[0]:
                    best = (err, ci, sh, nibs, a, b)
        _e, ci, sh, nibs, h1, h2 = best
        out.append((ci << 4) | sh)
        for i in range(0, 28, 2):
            out.append((nibs[i] << 4) | nibs[i + 1])
    return bytes(out)


# ───────────────────────── ABK / BNKl ─────────────────────────
def tags(buf, o, end):
    """EA tagged header after 'PT\\0\\0': {tag: int} until 0xFF; 0xFD has no length byte."""
    t = {}
    while o < end:
        k = buf[o]
        o += 1
        if k == 0xFF:
            return t, o
        if k == 0xFD:
            continue
        if o >= end:
            break
        n = buf[o]
        o += 1
        if n > 8 or o + n > end:
            raise SoundError("bad tag length")
        t[k] = int.from_bytes(buf[o:o + n], "big")
        o += n
    raise SoundError("unterminated sound header")


def abk_bnk_range(buf):
    """-> (offset, size) of the BNKl inside an ABK file (or a bare BNKl)."""
    if buf[:4] == b"BNKl":
        return 0, len(buf)
    if buf[:4] != b"ABKC" or len(buf) < 0x40:
        raise SoundError("not an ABK/BNK file")
    off, size = struct.unpack_from("<2I", buf, 0x18 if False else 0x20)
    if buf[off:off + 4] != b"BNKl":
        off = buf.find(b"BNKl")
        if off < 0:
            raise SoundError("no BNKl in ABK")
        size = len(buf) - off
    return off, min(size, len(buf) - off)


def parse_bank(buf):
    """-> dict(version, sounds=[dict(index, rate, samples, loop_start, loop_end, loop, offset, nbytes, codec)]). Offsets are absolute in buf."""
    b, _size = abk_bnk_range(buf)
    if buf[b:b + 4] != b"BNKl":
        raise SoundError("bad BNK magic")
    ver, n, dsize = struct.unpack_from("<HHI", buf, b + 4)
    if ver != 5:
        raise SoundError(f"unsupported BNKl version {ver}")
    first = struct.unpack_from("<I", buf, b + 0x18)[0]
    cnt = first // 4
    if cnt < 1 or cnt > 256:
        raise SoundError("bad BNKl sound table")
    # the table offsets drift against the real headers (entries are 4-byte aligned, the offsets assume 44 bytes): walk the headers sequentially
    e = b + 0x18 + struct.unpack_from("<I", buf, b + 0x18)[0]
    sounds = []
    for i in range(cnt):
        if buf[e:e + 2] != b"PT":
            raise SoundError(f"sound {i}: no PT header")
        t, end = tags(buf, e + 4, min(len(buf), e + 0x80))
        sounds.append(dict(index=i, rate=t.get(0x84, DEFAULT_RATE), samples=t.get(0x85, 0), loop_start=t.get(0x86, 0), loop_end=t.get(0x87, 0),
                           loop=(0x87 in t and t.get(0x87, 0) > 0), codec=t.get(0x80, 0), offset=b + t.get(0x88, 0), tags={hex(k): v for k, v in t.items()}))
        e = (end + 3) & ~3
    order = sorted(range(len(sounds)), key=lambda i: sounds[i]["offset"])
    end_all = b + dsize if dsize and b + dsize <= len(buf) else len(buf)
    for k, i in enumerate(order):
        nxt = next((sounds[j]["offset"] for j in order[k + 1:] if sounds[j]["offset"] > sounds[i]["offset"]), end_all)
        sounds[i]["nbytes"] = max(0, nxt - sounds[i]["offset"])
    return dict(version=ver, bnk_offset=b, sounds=sounds)


def sound_pcm(buf, snd):
    """decoded int16 list of one parsed sound"""
    if snd["codec"] not in (2, 0) or not 4000 <= snd["rate"] <= 96000 or not snd["samples"]:
        raise SoundError("unsupported sound (codec %s)" % snd["codec"])
    start = snd["offset"] + 3 + (PREAMBLE - 3)
    need = (snd["samples"] + FRAME_SAMPLES - 1) // FRAME_SAMPLES * FRAME
    if start + need > snd["offset"] + snd["nbytes"] + FRAME:
        raise SoundError("sound data truncated")
    return decode_xa(buf, snd["samples"], start)


def write_wav(path, pcm, rate, channels=1):
    with wave.open(path, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(struct.pack("<%dh" % len(pcm), *pcm))


def bank_to_wavs(path, outdir, prefix=None):
    """decode every sound of an ABK into outdir/<prefix>_<nn>.wav; returns a manifest dict (JSON serialisable)."""
    with open(path, "rb") as fh:
        buf = fh.read()
    bank = parse_bank(buf)
    prefix = prefix or os.path.splitext(os.path.basename(path))[0]
    os.makedirs(outdir, exist_ok=True)
    items = []
    for s in bank["sounds"]:
        name = "%s_%02d.wav" % (prefix, s["index"])
        try:
            pcm = sound_pcm(buf, s)
        except SoundError as e:
            items.append(dict(index=s["index"], error=str(e)))
            continue
        write_wav(os.path.join(outdir, name), pcm, s["rate"])
        items.append(dict(index=s["index"], file=name, rate=s["rate"], samples=len(pcm), loop=s["loop"],
                          loop_start=s["loop_start"], loop_end=s["loop_end"]))
    return dict(bank=os.path.basename(path), sounds=items)


# ───────────────────────── GIN (engine pulls) ─────────────────────────
def parse_gin(buf):
    if buf[:6] != b"Gnsu20" or len(buf) < 40:
        raise SoundError("not a GIN file")
    rpm_min, rpm_max = struct.unpack_from("<2f", buf, 8)
    n, unk, total, rate, grain = struct.unpack_from("<5I", buf, 16)
    if not 1 <= n <= 512 or rate < 4000 or rate > 96000:
        raise SoundError("bad GIN header")
    base = 36
    if base + 8 * n > len(buf):
        raise SoundError("GIN tables out of bounds")
    A = struct.unpack_from("<%dI" % n, buf, base)
    B = struct.unpack_from("<%dI" % n, buf, base + 4 * n)
    data0 = base + 8 * n
    if any(B[i] > B[i + 1] for i in range(n - 1)) or data0 + B[-1] > len(buf):
        raise SoundError("GIN segment offsets not monotonic")
    return dict(rpm_min=rpm_min, rpm_max=rpm_max, segments=n, total_samples=total, rate=rate, grain=grain, unknown=unk,
                cum_samples=list(A), byte_offsets=list(B), data_offset=data0)


def gin_rpm_for_segment(g, i):
    """rpm of segment i (linear sweep rpm_min..rpm_max over the pull; the recording is a rev sweep)"""
    n = g["segments"]
    return g["rpm_min"] + (g["rpm_max"] - g["rpm_min"]) * (i / max(1, n - 1))


# ───────────────────────── install scan ─────────────────────────
CATEGORY = {"ENGINE": "engine", "SKIDS": "skid", "NOS": "nitrous", "TURBO": "turbo", "SHIFTING": "shift", "IG_GLOBAL": "ingame", "FE": "frontend",
            "GLOBAL": "frontend"}


def sound_dir(root):
    for name in os.listdir(root):
        if name.lower() == "sound" and os.path.isdir(os.path.join(root, name)):
            return os.path.join(root, name)
    raise SoundError("no SOUND folder in the install")


def scan(root):
    """-> {category: [relative abk/gin paths]} for the install (read only)."""
    sd = sound_dir(root)
    res = {}
    for d in sorted(os.listdir(sd)):
        p = os.path.join(sd, d)
        if not os.path.isdir(p):
            continue
        for f in sorted(os.listdir(p)):
            if f.lower().endswith((".abk", ".gin")):
                res.setdefault(CATEGORY.get(d.upper(), d.lower()), []).append(d + "/" + f)
    return res


# ───────────────────────── pitch / cycle estimate ─────────────────────────
def estimate_period(pcm, lo=40, hi=2400, span=4096, step=3):
    """cycle length in samples of a periodic loop (normalised autocorrelation on the middle of the sound) -> (period, strength 0..1); (0, 0) if none.
    Engine loops are exact multiples of the firing cycle, so period/rate = 1/firing frequency and playback_rate = rpm / rpm_of_loop."""
    n = len(pcm)
    if n < 2 * lo + 64:
        return 0, 0.0
    hi = min(hi, n // 3)
    m = max(0, n // 2 - span // 2)
    seg = pcm[m:m + span + hi + 1]
    w = min(span, len(seg) - hi - 1)
    if w < lo * 2:
        return 0, 0.0
    e1 = sum(x * x for x in seg[0:w:step]) ** 0.5
    vals = []
    for lag in range(lo, hi):
        c = sum(seg[i] * seg[i + lag] for i in range(0, w, step))
        e2 = sum(x * x for x in seg[lag:lag + w:step]) ** 0.5
        vals.append(c / (e1 * e2 + 1e-9))
    top = max(vals)
    if top <= 0.5:
        return 0, round(top, 3)
    # the SHORTEST lag that is a local maximum within 5 % of the best (multiples of the period correlate as well)
    for i, v in enumerate(vals):
        if v >= top * 0.95 and (i == 0 or v >= vals[i - 1]) and (i + 1 >= len(vals) or v >= vals[i + 1]):
            return lo + i, round(v, 3)
    return lo + vals.index(top), round(top, 3)


# ───────────────────────── GSNS sound pack ─────────────────────────
# The Udon side reads this with VRCStringDownloader bytes -> Buffer.BlockCopy(byte[] -> float[]) -> ONE AudioClip.Create + SetData(buf, 0) per clip (R19, P10).
# little endian: header 32 B = "GSNS", u32 version 1, u32 kind (1 engine, 2 fx), u32 N, u32 dirOffset 32, u32 flags 0, u32 file size, u32 crc32(directory)
# directory N * 52 B: char[24] name (nul padded), u32 rate, u32 samples, i32 loop_start, i32 loop_end (-1 = one shot), f32 period (cycle length in
# samples, 0 = unknown), u32 dataOffset (4-aligned, from file start), u32 strength*1000 (period confidence)
# data: mono float32 [-1, 1) per sound.
PACK_MAGIC = b"GSNS"
PACK_VERSION = 1
MAX_PACK = 100 * 1024 * 1024
DIR_ENTRY = 52

# set id -> (kind, [(subfolder, bank file stem pattern)]).  engine<NN> = the 8 rpm band loops + the SWTN (switch) bank of car NN.
SETS = {
    "skid": (2, [("SKIDS", "SKID_PAV_MB"), ("SKIDS", "SKID_PAV2_MB"), ("SKIDS", "SKIDS_DRIFT_MB"), ("SKIDS", "SKIDS_DRIFT2_MB")]),
    "nos": (2, [("NOS", "Nitrous_00_MB"), ("NOS", "Nitrous_01_MB"), ("NOS", "Hydraulics_00_MB")]),
    "turbo": (2, [("TURBO", "TURBO_SML1_0_MB"), ("TURBO", "TURBO_MED_0_MB"), ("TURBO", "TURBO_BIG_0_MB")]),
    "shift": (2, [("SHIFTING", "GEAR_SML_Base"), ("SHIFTING", "GEAR_MED_Base"), ("SHIFTING", "GEAR_LRG_Base")]),
    "crash": (2, [("IG_GLOBAL", "MB_Stich_Collision"), ("IG_GLOBAL", "MB_Stitch_Whoosh")]),
    "env": (2, [("IG_GLOBAL", "WIND_00_MB"), ("IG_GLOBAL", "ROADNOISE_00_MB"), ("IG_GLOBAL", "FX_Rain_MB"), ("IG_GLOBAL", "TRAFFIC_MB")]),
    "fx": (2, [("IG_GLOBAL", "FX_Misc_MB"), ("IG_GLOBAL", "FX_MAIN_MEM_MB"), ("IG_GLOBAL", "ENV_COMMON_MB")]),
}
SET_NAME = re.compile(r"^(engine([0-9]{2})|%s)$" % "|".join(SETS))

# GLOBALB car record order (46 records) -> CAR_NN bank number.  HYPOTHESIS (record i uses CAR_i banks 0..40), not verified against the AEMS graph.
CAR_ORDER = ('PEUGOT', 'FOCUS', 'COROLLA', '240SX', 'MIATA', 'CIVIC', 'PEUGOT106', 'CORSA', 'HUMMER', 'NAVIGATOR', 'ESCALADE', 'TIBURON', 'SENTRA', 'CELICA',
             'IS300', 'SUPRA', 'GOLF', 'A3', 'RSX', 'ECLIPSE', 'TT', 'RX8', '350Z', 'G35', '3000GT', 'GTO', 'MUSTANGGT', 'SKYLINE', 'LANCEREVO8', 'RX7',
             'IMPREZAWRX', 'TAXI', '4DR_SEDAN02', 'AMBULANCE', 'TAXI02', 'PANELVAN', 'COUPE', 'FIRETRUCK', 'PARCELVAN', 'PICKUP', '4DR_SEDAN', 'BUS', 'SUV',
             'MINIVAN', 'HATCHBACK', 'HATCHBACK02')


def car_bank_number(car_id):
    """'350z' -> 22 (hypothesis, see CAR_ORDER); None when unknown or beyond the 41 engine banks"""
    try:
        n = CAR_ORDER.index(car_id.upper())
    except ValueError:
        return None
    return n if n <= 40 else None


def find_file(folder, name):
    """case-insensitive file lookup (the PC install is Windows-cased)"""
    want = name.lower()
    for f in os.listdir(folder):
        if f.lower() == want or os.path.splitext(f)[0].lower() == want:
            return os.path.join(folder, f)
    return None


def set_banks(root, set_id):
    """-> (kind, [(abk path, name prefix)]) for a set id; missing files are skipped (other regions / versions), none at all -> SoundError"""
    m = SET_NAME.match(set_id or "")
    if not m:
        raise SoundError("unknown sound set %r (engineNN or %s)" % (set_id, "/".join(SETS)))
    sd = sound_dir(root)
    out = []
    if m.group(2) is not None:
        nn = m.group(2)
        eng = os.path.join(sd, next((d for d in os.listdir(sd) if d.upper() == "ENGINE"), "ENGINE"))
        for stem, tag in (("CAR_%s_ENG_MB_EE" % nn, "eng"), ("SWTN_CAR_%s_MB" % nn, "swtn")):
            p = find_file(eng, stem) if os.path.isdir(eng) else None
            if p:
                out.append((p, tag))
        kind = 1
    else:
        kind, lst = SETS[set_id]
        for sub, stem in lst:
            d = next((x for x in os.listdir(sd) if x.upper() == sub), None)
            p = find_file(os.path.join(sd, d), stem) if d else None
            if p:
                out.append((p, stem))
    if not out:
        raise SoundError("no sound files for set %s in this install" % set_id)
    return kind, out


def build_set(root, set_id, with_period=None):
    """decode a set -> (kind, [dict(name, rate, pcm(list int16), loop_start, loop_end, period, strength)])"""
    kind, banks = set_banks(root, set_id)
    items = []
    seen = set()
    for path, tag in banks:
        with open(path, "rb") as fh:
            buf = fh.read()
        bank = parse_bank(buf)
        for s in bank["sounds"]:
            name = ("%s%02d" % (tag.replace("_MB", "").lower()[:14] + "_", s["index"]))[:23]
            if name in seen:
                continue
            try:
                pcm = sound_pcm(buf, s)
            except SoundError:
                continue
            seen.add(name)
            period, strength = (0, 0.0)
            if (with_period if with_period is not None else kind == 1) and s["loop"]:
                period, strength = estimate_period(pcm)
            items.append(dict(name=name, rate=s["rate"], pcm=pcm, loop_start=s["loop_start"] if s["loop"] else -1,
                              loop_end=s["loop_end"] if s["loop"] else -1, period=period, strength=strength))
    if not items:
        raise SoundError("nothing decodable in set %s" % set_id)
    return kind, items


def encode_pack(kind, items):
    import zlib
    n = len(items)
    if not 1 <= n <= 1024:
        raise SoundError("bad sound count")
    dir_end = 32 + DIR_ENTRY * n
    entries, blobs, off = [], [], dir_end
    for it in items:
        name = it["name"].encode("ascii")
        if len(name) > 23:
            raise SoundError("sound name too long")
        pcm = it["pcm"]
        blob = struct.pack("<%df" % len(pcm), *[x / 32768.0 for x in pcm])
        entries.append(struct.pack("<24s2I2i fII", name, it["rate"], len(pcm), it["loop_start"], it["loop_end"], float(it.get("period", 0)), off,
                                   int(round(it.get("strength", 0) * 1000))))
        blobs.append(blob)
        off += len(blob)
    d = b"".join(entries)
    head = struct.pack("<4s7I", PACK_MAGIC, PACK_VERSION, kind, n, 32, 0, off, zlib.crc32(d) & 0xFFFFFFFF)
    return head + d + b"".join(blobs)


def decode_pack(b, check_crc=True):
    """reader / validator (the same checks the companion runs) -> dict(kind, sounds=[dict(name, rate, samples, loop_start, loop_end, period, strength, pcm(float list))])"""
    import zlib
    if len(b) < 32 or b[:4] != PACK_MAGIC:
        raise SoundError("not a GSNS pack")
    _m, ver, kind, n, doff, _fl, size, crc = struct.unpack_from("<4s7I", b, 0)
    if ver != PACK_VERSION or kind not in (1, 2) or not 1 <= n <= 1024 or doff != 32 or size != len(b) or size > MAX_PACK:
        raise SoundError("bad GSNS header")
    if 32 + DIR_ENTRY * n > len(b):
        raise SoundError("GSNS directory truncated")
    if check_crc and zlib.crc32(b[32:32 + DIR_ENTRY * n]) & 0xFFFFFFFF != crc:
        raise SoundError("GSNS directory crc mismatch")
    out = []
    for i in range(n):
        name, rate, ns, ls, le, period, off, strength = struct.unpack_from("<24s2I2i fII", b, 32 + DIR_ENTRY * i)
        if off % 4 or off < 32 + DIR_ENTRY * n or off + 4 * ns > len(b) or not 4000 <= rate <= 96000 or ns < 1:
            raise SoundError("GSNS sound %d out of bounds" % i)
        out.append(dict(name=name.split(b"\0")[0].decode("ascii"), rate=rate, samples=ns, loop_start=ls, loop_end=le, period=period,
                        strength=strength / 1000.0, pcm=list(struct.unpack_from("<%df" % ns, b, off))))
    return dict(kind=kind, sounds=out)


def validate_header(path):
    """cheap check of a GSNS file on disk (header + directory + bounds, no sample decode) -> file size; SoundError otherwise.  Used by the companion cache."""
    import zlib
    size = os.path.getsize(path)
    if size > MAX_PACK:
        raise SoundError("sound pack too large")
    with open(path, "rb") as fh:
        head = fh.read(32)
        if len(head) < 32 or head[:4] != PACK_MAGIC:
            raise SoundError("not a GSNS pack")
        _m, ver, kind, n, doff, _fl, fsize, crc = struct.unpack("<4s7I", head)
        if ver != PACK_VERSION or kind not in (1, 2) or not 1 <= n <= 1024 or doff != 32 or fsize != size:
            raise SoundError("bad GSNS header")
        d = fh.read(DIR_ENTRY * n)
    if len(d) != DIR_ENTRY * n or zlib.crc32(d) & 0xFFFFFFFF != crc:
        raise SoundError("GSNS directory damaged")
    for i in range(n):
        _name, rate, ns, _ls, _le, _p, off, _st = struct.unpack_from("<24s2I2i fII", d, DIR_ENTRY * i)
        if off % 4 or off < 32 + DIR_ENTRY * n or off + 4 * ns > size or not 4000 <= rate <= 96000 or ns < 1:
            raise SoundError("GSNS sound %d out of bounds" % i)
    return size


# ───────────────────────── engine loop mixing (reference for GsvrNfsSound.LPickLoops) ─────────────────────────
RPM_PER_CYCLE_HZ = 30.0    # HYPOTHESIS: loop period = firing interval of a 4-cylinder 4-stroke (2 firings per revolution) -> cycle_hz = rpm / 30 (V6 would be 20, V8 15)


def pick_loops(rpm, cycle_hz, width=0.6):
    """engine mix for an rpm: -> [(loop index, pitch ratio, gain)] (1-2 entries, gains equal-power normalised).
    A loop with cycle frequency f_i sounds right at f = rpm/30 when played at pitch f / f_i; loops within +-`width` octaves take part, weighted by
    1 - |log2 pitch| / width (triangular crossfade); if no loop is that close, the nearest one in log space is used with the pitch clamped to 0.5..2."""
    import math
    f = max(rpm, 1.0) / RPM_PER_CYCLE_HZ
    cand = []
    for i, hz in enumerate(cycle_hz):
        if hz and hz > 0:
            o = math.log2(f / hz)
            cand.append((abs(o), i, f / hz))
    if not cand:
        return []
    cand.sort()
    near = [(1.0 - a / width, i, p) for a, i, p in cand if a < width][:2]
    if not near:
        a, i, p = cand[0]
        return [(i, min(2.0, max(0.5, p)), 1.0)]
    norm = math.sqrt(sum(w * w for w, _i, _p in near)) or 1.0
    return [(i, p, w / norm) for w, i, p in near]


def build(set_id, root, out):
    kind, items = build_set(root, set_id)
    data = encode_pack(kind, items)
    decode_pack(data)
    tmp = out + ".tmp"
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, out)
    return len(data), len(items)


def main(argv):
    import argparse
    ap = argparse.ArgumentParser(description="NFSU2 sound bank tool (read-only on the install)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("info"); a.add_argument("file")
    b = sub.add_parser("wav"); b.add_argument("file"); b.add_argument("--out", required=True)
    c = sub.add_parser("scan"); c.add_argument("--game-root", required=True)
    e = sub.add_parser("build"); e.add_argument("set"); e.add_argument("--game-root", required=True); e.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    if args.cmd == "scan":
        print(json.dumps({k: len(v) for k, v in scan(args.game_root).items()}))
    elif args.cmd == "build":
        size, n = build(args.set, args.game_root, args.out)
        print("sound pack %s: %d sounds, %d bytes" % (args.set, n, size))
    elif args.cmd == "info":
        buf = open(args.file, "rb").read()
        if buf[:6] == b"Gnsu20":
            g = parse_gin(buf)
            print(json.dumps({k: v for k, v in g.items() if k not in ("cum_samples", "byte_offsets")}))
        else:
            for s in parse_bank(buf)["sounds"]:
                print(json.dumps({k: v for k, v in s.items() if k != "tags"}))
    else:
        print(json.dumps(bank_to_wavs(args.file, args.out)))


if __name__ == "__main__":
    main(sys.argv[1:])
