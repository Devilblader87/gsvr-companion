#!/usr/bin/env python3
"""NFSU2 (PC) music (EA Trax soundtrack) converter, stdlib only.  Reads the player's OWN install (read only), never writes into it, nothing of the game is in git.

  nfsu2_music.py build index --game-root <install> --out index.json   track table (header scan only, no decoding)
  nfsu2_music.py build tNN --game-root <install> --out tNN.bin [--mono]   decode track NN (00..42, .mus stream order) -> GSNM pack
  nfsu2_music.py list <install>                                       track table (text)
  nfsu2_music.py wav <install> <track> <out.wav> [--seconds S]        decode one track to a 16 bit WAV (spot checks)
  nfsu2_music.py pack <install> <track> <out.bin> [--mono]            same as build tNN
  nfsu2_music.py check <file>                                         validate a GSNM pack or the index JSON (exit 1 on a problem)

Source (verified 2026-12-01 on the retail PC install): SDATA/sdat.viv = EA "BIG4" archive (big endian: 'BIG4', u32 archive size (LE!),
u32 count, u32 header size, then per entry u32 offset, u32 size, NUL terminated name) with pfdata/MusicSFx.mus + pfdata/MusicSFx.mpf.

MusicSFx.mpf = EA "PFDx" interactive music map, version 4 (little endian 'xDFP'): node / event / section tables, then a track table
(u32 per track + end, in 4 byte units) and a sample table of 8 byte entries (u32 .mus offset / 0x80, u32 duration in ms).  It holds no
names; NFSU2 has 43 streams = 43 EA Trax tracks (the names are in the game's credits / text banks, not here).

MusicSFx.mus = the 43 SCHl streams back to back (0x80 aligned): SCHl header ('PT' platform header, tags: 0x82 channels, 0x84 rate,
0x85 samples, 0xA0 codec2 = 0x17 EALayer3 v1), SCCl (block count), SCDl blocks, SCEl.  Every SCDl block = tag, u32 size, u32 samples,
u32 channel data offset (0) + u32 per extra channel slot (alternates 00000001 / 01000000: unused by the decoder), then EA-frames.
EA-frame (v1a) = 1 granule: u8 0x00 + MPEG common header byte (version, rate, mode, mode extension) + granule bit (+ scfsi when granule 1)
+ standard MPEG-1 granule side info minus main_data_begin, then that granule's main data (no bit reservoir), padded to a byte;
or u8 0xEE + u16 BE discard + u16 BE n + n * channels big endian s16 PCM (a PCM-only frame, 47 samples at the stream start, 0..100 at the end).
A header byte 0 ends the block (zero padding).  The blocks carry whole granules (4 per block = 2304 samples, 1199 in the first one).

Decoding = tools/nfsu2_mp3.py (MPEG-1 Layer III, own code) + the vgmstream EALayer3 rules: the first 529 + 576 decoded samples are dropped,
the start PCM block replaces output samples 0..46 (see decode_stream); output = header sample count.

GSNM pack (little endian): header 32 B = char[4] "GSNM", u32 version 1, u32 channels, u32 rate, u32 frames (samples per channel),
u32 data offset (32), u32 flags (bit 0 = downmixed to mono), u32 crc32 of the data; data = float32 LE, channels interleaved (L R L R ...),
value = int16 / 32768 (the layout AudioClip.SetData takes).
"""
import array, json, os, struct, sys, time, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import nfsu2_mp3 as MP3                                     # noqa: E402

MAGIC = b"GSNM"
HEADER = 32
VERSION = 1
FLAG_MONO = 1
VIV_PATH = ("SDATA", "sdat.viv")
MUS_NAME = "pfdata/MusicSFx.mus"
MPF_NAME = "pfdata/MusicSFx.mpf"
INDEX_PREFIX = '{"gsnm":1,"tracks":['
EALAYER3 = 0x17
DECODER_DELAY = 529 + 576                                   # vgmstream: decoded samples dropped at the stream start


class MusicError(ValueError):
    pass


def ci_path(root, *names):
    p = root
    for n in names:
        if not os.path.isdir(p):
            return None
        hit = [f for f in os.listdir(p) if f.lower() == n.lower()]
        if not hit:
            return None
        p = os.path.join(p, hit[0])
    return p


# ---------------------------------------------------------------------------------------------------------------- BIG4 archive
def read_viv(path):
    """EA BIG4/BIGF archive directory -> {name: (offset, size)} (reads only the header)"""
    with open(path, "rb") as fh:
        head = fh.read(16)
        if len(head) < 16 or head[:4] not in (b"BIG4", b"BIGF"):
            raise MusicError("%s is not a BIG archive" % os.path.basename(path))
        count, hsize = struct.unpack(">II", head[8:16])
        if count > 100000 or hsize > 1 << 24 or hsize < 16:
            raise MusicError("BIG header out of range")
        fsize = os.fstat(fh.fileno()).st_size
        d = head + fh.read(hsize - 16)
    out = {}
    p = 16
    for _ in range(count):
        if p + 9 > len(d):
            raise MusicError("BIG directory truncated")
        off, size = struct.unpack(">II", d[p:p + 8])
        e = d.index(b"\0", p + 8)
        name = d[p + 8:e].decode("latin-1").replace("\\", "/")
        p = e + 1
        if off + size > fsize:
            raise MusicError("BIG entry %s past the end of the file" % name)
        out[name] = (off, size)
    return out


def viv_entry(entries, name):
    for k, v in entries.items():
        if k.lower() == name.lower():
            return v
    return None


def read_range(path, off, size):
    with open(path, "rb") as fh:
        fh.seek(off)
        b = fh.read(size)
    if len(b) != size:
        raise MusicError("short read")
    return b


# ---------------------------------------------------------------------------------------------------------------- MPF (PFDx v4)
def parse_mpf(b):
    """PFDx version 4 (NFSU2) -> dict: version, counts, node offsets, tracks = [first sample index per track], samples = [(mus offset, ms)]"""
    if b[:4] == b"xDFP":
        le = True
    elif b[:4] == b"PFDx":
        le = False
    else:
        raise MusicError("not a PFDx music map")
    E = "<" if le else ">"
    ver, sub = b[4], b[5]
    if ver != 4:
        raise MusicError("PFDx version %d.%d (only 4 = NFSU2 is known)" % (ver, sub))
    num_tracks, num_sections, num_events, num_routers, num_vars = b[0x0d], b[0x0e], b[0x0f], b[0x10], b[0x11]
    num_nodes = struct.unpack_from(E + "H", b, 0x12)[0]
    u16 = lambda o: struct.unpack_from(E + "H", b, o)[0]
    u32 = lambda o: struct.unpack_from(E + "I", b, o)[0]
    nodes = [u16(0x20 + 2 * i) * 4 for i in range(num_nodes)]
    # same walk as vgmstream (ea_schl_map_mpf_mus.c, version 4): last node -> event table -> last event -> routers -> track table
    entry = nodes[-1]
    w = struct.unpack_from(">I", b, entry + 4)[0]
    sub_n = (w >> 20) & 0x0F if le else (w >> 15) & 0x0F
    section = entry + 0x10 + sub_n * 4
    events = [u16(section + 2 * i) * 4 for i in range(num_events)]
    entry = events[-1]
    w = struct.unpack_from(">I", b, entry + 0x0c)[0]
    sub_n = (w >> 8) & 0x3F if le else (w >> 10) & 0x3F
    section = entry + 0x10 + sub_n * 0x10 + num_routers * 4
    tracks_table = u32(section) * 4
    samples_table = tracks_table + (num_tracks + 1) * 4
    eof = u32(tracks_table + num_tracks * 4) * 4
    if not (0 < tracks_table < samples_table <= eof <= len(b)):
        raise MusicError("PFDx track table out of range")
    tracks = [(u32(tracks_table + 4 * i) * 4 - samples_table) // 8 for i in range(num_tracks)]
    samples = [(u32(o) * 0x80, u32(o + 4)) for o in range(samples_table, eof, 8)]
    return {"version": ver, "sub_version": sub, "tracks": num_tracks, "sections": num_sections, "events": num_events,
            "routers": num_routers, "vars": num_vars, "nodes": num_nodes, "node_offsets": nodes, "event_offsets": events,
            "track_first_sample": tracks, "samples": samples}


# ---------------------------------------------------------------------------------------------------------------- SCHl streams
def schl_header(b, off=0):
    """SCHl block at off -> (dict of tags, header block size)"""
    if b[off:off + 4] != b"SCHl":
        raise MusicError("no SCHl header at 0x%x" % off)
    size = struct.unpack_from("<I", b, off + 4)[0]
    if b[off + 8:off + 10] != b"PT":
        raise MusicError("SCHl without a PT platform header")
    t = {}
    p = off + 12
    end = off + size
    while p < end:
        k = b[p]
        p += 1
        if k == 0xFF:
            break
        if k in (0xFC, 0xFD, 0xFE):
            continue
        n = b[p]
        p += 1
        t[k] = int.from_bytes(b[p:p + n], "big")
        p += n
    return t, size


def stream_info(tags):
    info = {"channels": tags.get(0x82, 1), "rate": tags.get(0x84, 22050), "samples": tags.get(0x85, 0), "codec2": tags.get(0xA0, 0)}
    info["seconds"] = round(info["samples"] / float(info["rate"]), 3) if info["rate"] else 0.0
    return info


def streams(mus):
    """walk the whole .mus (bytes) -> [{index, offset, size, channels, rate, samples, seconds, codec2, blocks}]"""
    out = []
    pos = 0
    n = len(mus)
    while pos + 8 <= n:
        if mus[pos:pos + 4] != b"SCHl":
            nxt = mus.find(b"SCHl", pos)
            if nxt < 0:
                break
            pos = nxt
            continue
        tags, _hs = schl_header(mus, pos)
        start = pos
        blocks = 0
        while pos + 8 <= n:
            tg = mus[pos:pos + 4]
            sz = struct.unpack_from("<I", mus, pos + 4)[0]
            if sz < 8:
                raise MusicError("bad block size at 0x%x" % pos)
            pos += sz
            if tg == b"SCDl":
                blocks += 1
            if tg == b"SCEl":
                break
        d = stream_info(tags)
        d.update(index=len(out), offset=start, size=pos - start, blocks=blocks)
        out.append(d)
    return out


def blocks_of(stream):
    """SCDl blocks of one SCHl..SCEl stream -> [(payload start, block end, block samples)]"""
    tags, pos = schl_header(stream, 0)
    nch = tags.get(0x82, 1)
    out = []
    n = len(stream)
    while pos + 8 <= n:
        tg = stream[pos:pos + 4]
        sz = struct.unpack_from("<I", stream, pos + 4)[0]
        if sz < 8 or pos + sz > n:
            raise MusicError("bad SCxl block at 0x%x" % pos)
        if tg == b"SCDl":
            smp, cofs = struct.unpack_from("<II", stream, pos + 8)
            out.append((pos + 0x0C + 4 * nch + cofs, pos + sz, smp))
        elif tg == b"SCEl":
            break
        pos += sz
    return tags, out


# ---------------------------------------------------------------------------------------------------------------- EALayer3 v1
_RATE_IDX = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}


def eal3_frames(stream):
    """EA-frames of one stream, in order: ('G', W, bitpos, mode_ext, sides, granule, scfsi, rate, channels) per granule
    (W = nfsu2_mp3.words of the block) or ('P', discard, n, [interleaved int16]) per PCM-only frame."""
    tags, blocks = blocks_of(stream)
    if tags.get(0xA0) != EALAYER3:
        raise MusicError("stream codec 0x%x is not EALayer3 (0x17)" % tags.get(0xA0, 0))
    nch = tags.get(0x82, 1)
    getbits = MP3.getbits
    for start, end, _smp in blocks:
        blk = stream[start:end]
        W = MP3.words(blk)
        p = 0
        n = len(blk)
        while p < n:
            flag = blk[p]
            if flag == 0xEE:
                if p + 5 > n:
                    raise MusicError("truncated PCM frame")
                disc, cnt = struct.unpack_from(">HH", blk, p + 1)
                q = p + 5 + 2 * cnt * nch
                if q > n or cnt > 1152:
                    raise MusicError("PCM frame out of range")
                pcm = list(struct.unpack(">%dh" % (cnt * nch), blk[p + 5:q]))
                yield ("P", disc, cnt, pcm)
                p = q
                continue
            if flag != 0 or p + 2 > n or blk[p + 1] == 0:
                break                                       # zero padding ends the block
            bp = (p + 1) * 8
            hdr = blk[p + 1]
            ver = hdr >> 6
            if ver != 3:
                raise MusicError("EALayer3 MPEG-2/2.5 granules (LSF) are not supported")
            sri = (hdr >> 4) & 3
            if sri == 3:
                raise MusicError("bad EALayer3 sample rate index")
            rate = _RATE_IDX[ver][sri]
            mode = (hdr >> 2) & 3
            mext = hdr & 3
            ch = 1 if mode == 3 else 2
            if ch != nch:
                raise MusicError("EA-frame channel count %d != header %d" % (ch, nch))
            if mode != 1:
                mext = 0                                    # mode extension only means something in joint stereo
            if mext & 1:
                raise MusicError("intensity stereo EA-frames are not supported")
            bp += 8
            gr = getbits(W, bp, 1)
            bp += 1
            scfsi = None
            if gr:
                scfsi = [getbits(W, bp + 4 * c, 4) for c in range(ch)]
                bp += 4 * ch
            sides = []
            for c in range(ch):
                g, bp = MP3.parse_side_channel(W, bp)
                sides.append(g)
            data_bits = sum(g.part23 for g in sides)
            yield ("G", W, bp, mext, sides, gr, scfsi, rate, ch)
            bp += data_bits
            p = (bp + 7) >> 3
            if p > n:
                raise MusicError("EA-frame runs past its block")


def decode_stream(stream, max_seconds=None, raw=False):
    """one SCHl..SCEl stream (bytes) -> (array('h') interleaved int16, rate, channels), header sample count long (or max_seconds).

    vgmstream (r2168) EALayer3 v1 behaviour, matched sample for sample: the first DECODER_DELAY (529 + 576) decoded samples are dropped;
    a PCM-only frame inside the first MPEG frame (NFSU2: 47 samples, discard 47, after granule 1) replaces the decoded samples at
    (decoded so far - discard - DECODER_DELAY) = output 0..46 (the track starts exactly, without the decoder ramp); later PCM frames
    (the stream tail) are ignored, the decoded granules already cover them (they differ only in the last ~100 samples, by a few LSB).
    raw=True: every decoded granule, no PCM, no discard, no length cut (analysis)."""
    tags, _hs = schl_header(stream, 0)
    info = stream_info(tags)
    nch, rate, total = info["channels"], info["rate"], info["samples"]
    limit = total
    if max_seconds is not None:
        limit = min(total, int(max_seconds * rate))
    dec = None
    out = array.array("h")
    want = limit * nch if not raw else 1 << 62
    discard = 0 if raw else DECODER_DELAY
    rawpos = 0
    patches = []
    for fr in eal3_frames(stream):
        if fr[0] == "P":
            if not raw and rawpos <= 1152 and fr[2]:
                patches.append((rawpos - fr[1] - DECODER_DELAY, fr[3]))
            continue
        _k, W, bp, mext, sides, gr, scfsi, frate, ch = fr
        if dec is None:
            if frate != rate:
                raise MusicError("EA-frame rate %d != header rate %d" % (frate, rate))
            dec = MP3.Layer3Decoder(rate, ch)
        chans = dec.decode_granule(W, bp, mext, sides, gr, scfsi)
        rawpos += 576
        s = 0
        if discard:
            s = min(discard, 576)
            discard -= s
        if s < 576:
            if ch == 2:
                L, R = chans
                buf = [0] * (2 * (576 - s))
                buf[0::2] = L[s:]
                buf[1::2] = R[s:]
                out.extend(buf)
            else:
                out.extend(chans[0][s:])
        if len(out) >= want:
            break
    if len(out) > want:
        del out[want:]
    elif len(out) < want and not raw:
        out.extend([0] * (want - len(out)))
    for place, pcm in patches:
        a = place * nch
        if a < 0:
            pcm = pcm[-a:]
            a = 0
        b = min(len(out), a + len(pcm))
        if b > a:
            out[a:b] = array.array("h", pcm[:b - a])
    return out, rate, nch


# ---------------------------------------------------------------------------------------------------------------- install access
def find_music(root):
    """-> (viv path, mus (offset, size), mpf (offset, size)) or raise MusicError"""
    viv = ci_path(root, *VIV_PATH)
    if not viv:
        raise MusicError("SDATA/sdat.viv not in this install")
    ent = read_viv(viv)
    mus = viv_entry(ent, MUS_NAME)
    mpf = viv_entry(ent, MPF_NAME)
    if not mus:
        raise MusicError("%s not in sdat.viv" % MUS_NAME)
    return viv, mus, mpf


def input_files(root):
    viv = ci_path(root, *VIV_PATH)
    if not viv:
        return []
    st = os.stat(viv)
    return [(os.path.relpath(viv, root).replace(os.sep, "/"), st.st_size, st.st_mtime_ns)]


def track_table(root):
    """cheap: header scan only.  Track offsets from the .mpf sample table (fallback: walk the .mus block chain via seeks)"""
    viv, (moff, msize), mpf = find_music(root)
    offs = []
    if mpf:
        try:
            m = parse_mpf(read_range(viv, mpf[0], mpf[1]))
            offs = sorted(set(o for o, _ms in m["samples"] if o < msize))
        except (MusicError, struct.error, IndexError, ValueError):
            offs = []
    out = []
    with open(viv, "rb") as fh:
        if not offs:
            pos = 0
            while pos + 8 <= msize:
                fh.seek(moff + pos)
                h = fh.read(8)
                if h[:4] == b"SCHl":
                    offs.append(pos)
                if h[:4] not in (b"SCHl", b"SCCl", b"SCDl", b"SCEl"):
                    pos = (pos + 0x80) & ~0x7F
                    continue
                sz = struct.unpack_from("<I", h, 4)[0]
                if sz < 8:
                    raise MusicError("bad block size")
                pos += sz
        for i, o in enumerate(offs):
            end = offs[i + 1] if i + 1 < len(offs) else msize
            fh.seek(moff + o)
            head = fh.read(min(512, end - o))
            tags, _hs = schl_header(head, 0)
            d = stream_info(tags)
            d.update(index=i, offset=o, size=end - o)
            out.append(d)
    return out


def tracks_in(root):
    try:
        t = track_table(root)
    except (MusicError, OSError):
        return []
    return ["index"] + ["t%02d" % i for i in range(len(t))] if t else []


def read_stream(root, index):
    """one track's bytes (seek + read of its range only)"""
    t = track_table(root)
    if not 0 <= index < len(t):
        raise MusicError("track %d out of range (0..%d)" % (index, len(t) - 1))
    viv, (moff, _ms), _mpf = find_music(root)
    return read_range(viv, moff + t[index]["offset"], t[index]["size"]), t[index]


# ---------------------------------------------------------------------------------------------------------------- GSNM pack
def to_mono(pcm, channels):
    if channels == 1:
        return pcm
    L = pcm[0::2]
    R = pcm[1::2]
    return array.array("h", [(a + b) >> 1 for a, b in zip(L, R)])


def _pack_prepare(pcm, channels, mono):
    flags = 0
    if mono and channels == 2:
        pcm = to_mono(pcm, 2)
        channels = 1
        flags |= FLAG_MONO
    if channels not in (1, 2) or len(pcm) % channels:
        raise MusicError("sample count not a multiple of the channel count")
    return pcm, channels, flags


def _float_chunks(pcm, step=65536):
    sc = 1.0 / 32768.0
    for i in range(0, len(pcm), step):
        f = array.array("f", [v * sc for v in pcm[i:i + step]])
        if sys.byteorder != "little":
            f.byteswap()
        yield f.tobytes()


def write_music_pack(fh, pcm, rate, channels, mono=False):
    """stream a GSNM pack into a seekable binary file (chunked: memory = the int16 input + one chunk); returns the byte size"""
    pcm, channels, flags = _pack_prepare(pcm, channels, mono)
    frames = len(pcm) // channels
    start = fh.tell()
    fh.write(b"\0" * HEADER)
    crc = 0
    for chunk in _float_chunks(pcm):
        crc = zlib.crc32(chunk, crc)
        fh.write(chunk)
    end = fh.tell()
    fh.seek(start)
    fh.write(MAGIC + struct.pack("<7I", VERSION, channels, rate, frames, HEADER, flags, crc & 0xFFFFFFFF))
    fh.seek(end)
    return end - start


def encode_music_pack(pcm, rate, channels, mono=False):
    """interleaved int16 array -> GSNM bytes (float32 LE = int16 / 32768); small data / tests (build() streams to the file)"""
    import io
    bio = io.BytesIO()
    write_music_pack(bio, pcm, rate, channels, mono)
    return bio.getvalue()


def _check_pack_header(head, size):
    if len(head) < HEADER or head[:4] != MAGIC:
        raise MusicError("not a GSNM pack")
    ver, ch, rate, frames, doff, flags, crc = struct.unpack_from("<7I", head, 4)
    if ver != VERSION:
        raise MusicError("GSNM version %d" % ver)
    if ch not in (1, 2) or not 8000 <= rate <= 48000 or doff != HEADER or flags & ~FLAG_MONO:
        raise MusicError("GSNM header out of range")
    if size != HEADER + frames * ch * 4:
        raise MusicError("GSNM size mismatch")
    return ch, rate, frames, flags, crc


def decode_music_pack(b, check_crc=True):
    """GSNM bytes -> dict(channels, rate, frames, flags, samples = array('f') interleaved)"""
    ch, rate, frames, flags, crc = _check_pack_header(b[:HEADER], len(b))
    data = memoryview(b)[HEADER:]
    if check_crc and zlib.crc32(data) & 0xFFFFFFFF != crc:
        raise MusicError("GSNM crc mismatch")
    f = array.array("f")
    f.frombytes(data)
    if sys.byteorder != "little":
        f.byteswap()
    return {"channels": ch, "rate": rate, "frames": frames, "flags": flags, "samples": f}


def index_json(table):
    items = []
    for t in table:
        items.append(json.dumps({"i": t["index"], "sec": round(t["seconds"], 1), "rate": t["rate"], "ch": t["channels"],
                                 "frames": t["samples"], "name": ""}, separators=(",", ":")))
    return INDEX_PREFIX + ",".join(items) + "]}"


def validate_header(path):
    """companion check: GSNM pack or index JSON -> file size; raises MusicError"""
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        head = fh.read(len(INDEX_PREFIX))
    if head == INDEX_PREFIX.encode():
        with open(path, "rb") as fh:
            try:
                d = json.loads(fh.read().decode("utf-8"))
            except ValueError:
                raise MusicError("index JSON does not parse")
        tr = d.get("tracks")
        if d.get("gsnm") != 1 or not isinstance(tr, list):
            raise MusicError("index JSON without gsnm/tracks")
        for t in tr:
            if not isinstance(t, dict) or not all(k in t for k in ("i", "sec", "rate", "ch", "frames", "name")):
                raise MusicError("index entry incomplete")
        return size
    if head[:4] != MAGIC:
        raise MusicError("neither a GSNM pack nor a music index")
    with open(path, "rb") as fh:                            # streamed crc: a long track pack is ~100 MB
        _ch, _r, _f, _fl, crc = _check_pack_header(fh.read(HEADER), size)
        c = 0
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            c = zlib.crc32(chunk, c)
    if c & 0xFFFFFFFF != crc:
        raise MusicError("GSNM crc mismatch")
    return size


# ---------------------------------------------------------------------------------------------------------------- build / CLI
def parse_track_id(s):
    s = str(s)
    if s.lower().startswith("t"):
        s = s[1:]
    if not s.isdigit():
        raise MusicError("bad track id '%s' (index, t00..t42)" % s)
    return int(s)


def build(track_id, root, out, mono=False):
    tmp = out + ".part"
    if track_id == "index":
        data = index_json(track_table(root)).encode("utf-8")
        info = None
    else:
        stream, info = read_stream(root, parse_track_id(track_id))
        pcm, rate, ch = decode_stream(stream)
        del stream
        with open(tmp, "wb") as fh:
            size = write_music_pack(fh, pcm, rate, ch, mono)
        os.replace(tmp, out)
        return size, info
    with open(tmp, "wb") as fh:
        fh.write(data)
    os.replace(tmp, out)
    return len(data), info


def write_wav(path, pcm, rate, ch):
    b = pcm.tobytes() if sys.byteorder == "little" else _swapped(pcm)
    with open(path, "wb") as fh:
        fh.write(b"RIFF" + struct.pack("<I", 36 + len(b)) + b"WAVEfmt " + struct.pack("<IHHIIHH", 16, 1, ch, rate, rate * ch * 2, ch * 2, 16)
                 + b"data" + struct.pack("<I", len(b)) + b)


def _swapped(pcm):
    c = array.array("h", pcm)
    c.byteswap()
    return c.tobytes()


def main(argv):
    a = list(argv)

    def opt(name, default=None):
        if name in a:
            i = a.index(name)
            v = a[i + 1] if i + 1 < len(a) else default
            del a[i:i + 2]
            return v
        return default

    def flag(name):
        if name in a:
            a.remove(name)
            return True
        return False
    try:
        root = opt("--game-root")
        out = opt("--out")
        secs = opt("--seconds")
        mono = flag("--mono")
        if not a or a[0] in ("-h", "--help"):
            print(__doc__)
            return 0
        cmd = a[0]
        if cmd == "build" and len(a) >= 2 and root and out:
            t0 = time.time()
            size, _info = build(a[1], root, out, mono)
            print("nfsu2_music: %s -> %s (%d bytes, %.1f s)" % (a[1], out, size, time.time() - t0))
            return 0
        if cmd == "list" and (root or len(a) >= 2):
            for t in track_table(root or a[1]):
                print("t%02d  offset 0x%08x  %9d bytes  %d Hz  %d ch  %9d samples  %7.2f s" % (
                    t["index"], t["offset"], t["size"], t["rate"], t["channels"], t["samples"], t["seconds"]))
            return 0
        if cmd in ("wav", "pack") and len(a) >= 4:
            stream, info = read_stream(a[1], parse_track_id(a[2]))
            t0 = time.time()
            pcm, rate, ch = decode_stream(stream, float(secs) if secs else None)
            dt = time.time() - t0
            if cmd == "wav":
                write_wav(a[3], pcm, rate, ch)
            else:
                with open(a[3], "wb") as fh:
                    write_music_pack(fh, pcm, rate, ch, mono)
            print("nfsu2_music: t%02d %d Hz %d ch %d frames, decoded in %.1f s -> %s" % (info["index"], rate, ch, len(pcm) // ch, dt, a[3]))
            return 0
        if cmd == "check" and len(a) >= 2:
            print("ok", validate_header(a[1]))
            return 0
        print("usage: nfsu2_music.py build index|tNN --game-root <install> --out <file> [--mono] | list <install> | "
              "wav <install> <track> <out.wav> [--seconds S] | pack <install> <track> <out.bin> [--mono] | check <file>", file=sys.stderr)
        return 2
    except (MusicError, MP3.Mp3Error) as e:
        print("nfsu2_music: " + str(e), file=sys.stderr)
        return 1
    except OSError as e:
        print("nfsu2_music: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
