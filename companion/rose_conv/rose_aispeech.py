"""ROSE w47 SPEECH + TRANSFORM (companion-owned, like rose_aidrop.py: the vendored converter files stay byte-identical to rose-vrchat): the texts of the monsters' AI speech
actions (AIP 3 "say" / 29 "message") and the actors of their "transform" action (AIP 10). docs/design/rose_w47_speech.md

1. SPEECH TABLE. rose-offline ai_database.rs: 3DDATA/AI/AI_S.STB is a WIDE (UTF-16LE) STB, row = string id, English in cell 1 (like the STL: 0 ko, 1 en, 2 ja, 3 zh-trad,
   4 zh-simp, the fallbacks of rose_text.pick). Action 3 = Say(string id) (client side only), action 29 = Message(type 0 say / 1 shout / 2 announce, string id). The vendored
   rose_aips.norm_act already keeps both ids: (3, 0, 0, 0, id, ...) and (29, type, 0, 0, id, ...). This module appends the texts of the ids the section's programs use to the
   AIPS section as a TRAILER (the 12 header words are all taken since w20):
       16 bytes at the very end of the section:  4s 'SPCH' ; u32 count ; u32 tableOff ; u32 version (1)
       table at tableOff (4-byte aligned), sorted by string id: u16 id ; u16 len ; u32 off (UTF-8 bytes, off relative to tableOff + count * 8; equal texts stored once)
   Japanese goes to the TXJA overlay (rose_text domain D_AISAY = 20, sub 0, key = string id); German reads English (no client text). A pack without the trailer = no speech.
   Cut at MAX_TEXT bytes; `<` is replaced (the runtime shows rich text). No text of the game is committed: everything is read from the player's own client.
   `install()` wraps rose_aips.build_section; it must be installed AFTER rose_npcskills / rose_aidrop (the trailer has to stay the last bytes of the section).
2. TRANSFORM ACTORS. Action 10 names an npc id (rose-offline ai_action_transform_npc: the entity gets that npc; the client changes its model). The target must be an actor of the
   zone pack, so `transform_ids` adds the targets of the zone's programs to the zone's actors (the SUMMONS hook rose_skills.zone_summon_ids is wrapped; same skeleton budget).
"""
import struct

import rose_aips
import rose_skills
import rose_text as TX
import rosefmt as F

MAGIC = b'SPCH'
FOOT = struct.Struct('<4sIII')          # magic, count, tableOff, version
REC = struct.Struct('<HHI')
VERSION = 1
MAX_TEXT = 300
MAX_LINES = 512
OP_SAY, OP_MESSAGE, OP_TRANSFORM = 3, 29, 10
D_AISAY = 20                            # rose_text domain (GsvrRoseText.D_AISAY)
assert FOOT.size == 16 and REC.size == 8


# ------------------------------------------------------------------ wide STB
def _wide(b):
    """a wide cell: UTF-16LE up to the first 00 00 pair (rose-offline decode_string)"""
    for i in range(0, len(b) - 1, 2):
        if b[i] == 0 and b[i + 1] == 0:
            b = b[:i]
            break
    return b.decode('utf-16-le', 'replace')


def stb_wide(d):
    """3DDATA/AI/AI_S.STB (rose-offline StbFile with is_wide: every u16-length string counts BYTES and is UTF-16LE) -> dict(rows, cols, cells) like rosefmt.stb"""
    if d[:3] != b'STB':
        raise ValueError('not an STB')
    ver = chr(d[3])
    dpos, rows, cols, _h = struct.unpack_from('<4I', d, 4)
    p = 20
    p += 4 if ver == '0' else 2 * (cols + 1)

    def s16():
        nonlocal p
        n, = struct.unpack_from('<H', d, p)
        v = d[p + 2:p + 2 + n]
        if len(v) != n:
            raise ValueError('short STB string')
        p += 2 + n
        return _wide(v)
    for _ in range(cols):
        s16()
    s16()
    for _ in range(rows - 1):
        s16()
    p = dpos
    cells = [[s16() for _ in range(cols - 1)] for _ in range(rows - 1)]
    return dict(rows=rows - 1, cols=cols - 1, cells=cells)


# ------------------------------------------------------------------ speech ids
def clean_line(t):
    """a script line as the world shows it: NULs / CR removed, rich-text brackets replaced, newlines kept as a space, cut to MAX_TEXT UTF-8 bytes"""
    t = str(t).replace('\x00', '').replace('\r', '').replace('\n', ' ').replace('<', '‹').replace('>', '›').strip()
    b = t.encode('utf-8')[:MAX_TEXT]
    while b:
        try:
            return b.decode('utf-8')
        except UnicodeDecodeError:
            b = b[:-1]
    return ''


def speech_ids(programs):
    """programs (rose_aips.decode form) -> sorted string ids of their say / message actions"""
    out = set()
    for pr in programs:
        for evlist in pr['triggers']:
            for _c, acts in evlist:
                for a in acts:
                    if a[0] in (OP_SAY, OP_MESSAGE) and 0 <= a[4] <= 65535:
                        out.add(a[4])
    return sorted(out)


def transform_targets_of(programs):
    """programs -> sorted npc ids of their transform actions"""
    out = set()
    for pr in programs:
        for evlist in pr['triggers']:
            for _c, acts in evlist:
                for a in acts:
                    if a[0] == OP_TRANSFORM and a[4] > 0:
                        out.add(a[4])
    return sorted(out)


def append_table(aips, lines):
    """aips = AIPS bytes, lines = [(id, text)] -> AIPS bytes + the SPCH table and footer (unchanged without a text)"""
    items = sorted((int(i), clean_line(t)) for i, t in lines if 0 <= int(i) <= 65535)
    items = [(i, t) for i, t in items if t][:MAX_LINES]
    if not items:
        return aips
    out = bytearray(aips)
    out += b'\0' * (-len(out) % 4)
    off = len(out)
    recs = bytearray()
    blob = bytearray()
    seen = {}
    for i, t in items:
        b = t.encode('utf-8')
        if b not in seen:
            seen[b] = len(blob)
            blob += b
        recs += REC.pack(i, len(b), seen[b])
    out += recs + blob
    out += b'\0' * (-len(out) % 4)
    out += FOOT.pack(MAGIC, len(items), off, VERSION)
    return bytes(out)


def dec_table(d):
    """-> {string id: text}; {} without a trailer or with a bad one (same bounds as GsvrRoseAi.SpeechCount / SpeechText)"""
    if len(d) < rose_aips.HDR.size + FOOT.size:
        return {}
    mg, n, off, ver = FOOT.unpack_from(d, len(d) - FOOT.size)
    end = len(d) - FOOT.size
    if mg != MAGIC or ver != VERSION or n <= 0 or n > MAX_LINES or off < rose_aips.HDR.size or off + n * REC.size > end:
        return {}
    base = off + n * REC.size
    out = {}
    for i in range(n):
        sid, ln, o = REC.unpack_from(d, off + i * REC.size)
        if base + o + ln <= end:
            out[sid] = bytes(d[base + o: base + o + ln]).decode('utf-8', 'replace')
    return out


def ai_s_rows(vfs):
    """-> (dict(rows, cols, cells), warning or None) of 3DDATA/AI/AI_S.STB"""
    try:
        return stb_wide(vfs.read('3DDATA/AI/AI_S.STB')), None
    except KeyError:
        return None, 'AI_S.STB missing'
    except (ValueError, struct.error, IndexError) as e:
        return None, 'AI_S.STB: %s' % e


def line_of(stb, sid, lang):
    """string id -> the text of language `lang` (rose_text.EN / JA, the pick fallbacks); '' when the row is missing"""
    if stb is None or not (0 <= sid < stb['rows']):
        return ''
    return TX.pick(stb['cells'][sid][:5], lang)


def build_with_speech(orig, vfs, side_actors, stb_reader):
    """the wrapper body: orig(...) -> (section or None, warnings, info); the AIPS section gets the speech table of the ids its programs use"""
    sec, warn, info = orig(vfs, side_actors, stb_reader)
    if sec is None:
        return sec, warn, info
    tag, ver, count, data = sec
    try:
        _npcs, programs = rose_aips.decode(data)
    except (rose_aips.AipsError, ValueError, struct.error, IndexError) as e:
        return sec, list(warn) + ['AIPS speech: %s' % e], info
    ids = speech_ids(programs)
    if not ids:
        return sec, warn, info
    stb, w = ai_s_rows(vfs)
    if stb is None:
        return sec, list(warn) + ['AIPS speech: %s' % w], info
    lines = []
    for sid in ids:
        en = line_of(stb, sid, TX.EN)
        if en.strip():
            lines.append((sid, en))
            TX.note(D_AISAY, sid, 0, clean_line(en), clean_line(line_of(stb, sid, TX.JA)))
    info = dict(info, speech=len(lines))
    return (tag, ver, count, append_table(data, lines)), warn, info


# ------------------------------------------------------------------ transform actors
def program_paths(vfs, base_ids):
    """npc ids -> the AIP file paths of their LIST_NPC ai column (16); [] without the tables"""
    try:
        npc = F.stb(vfs.read('3DDATA/STB/LIST_NPC.STB'))
        ai = F.stb(vfs.read('3DDATA/STB/FILE_AI.STB'))
    except (KeyError, ValueError, struct.error, IndexError):
        return []
    paths = set()
    for nid in base_ids:
        if not (0 <= nid < npc['rows']):
            continue
        c = npc['cells'][nid]
        try:
            aid = int(str(c[16]).strip()) if len(c) > 16 and str(c[16]).strip() else 0
        except ValueError:
            aid = 0
        if 0 < aid < ai['rows'] and ai['cells'][aid]:
            p = ai['cells'][aid][0]
            if p:
                paths.add(p)
    return sorted(paths)


def transform_ids(vfs, base_ids):
    """npc ids that the transform actions of the programs of `base_ids` name (not in base_ids yet; followed up to three levels: the target's own program may name the way back)"""
    have = set(base_ids)
    new = set()
    frontier = set(have)
    for _ in range(3):
        progs = []
        for path in program_paths(vfs, frontier):
            try:
                progs.append(rose_aips.program(vfs.read(path)))
            except Exception:           # a bad file loses its own transform only (build_section warns about it)
                continue
        found = set(transform_targets_of(progs)) - have - new
        if not found:
            break
        new |= found
        frontier = found
    return sorted(new)


def zone_ids_with_transform(orig, vfs, base_ids):
    """rose_skills.zone_summon_ids + the transform targets of the zone's monster programs (skeleton budget of the summons)"""
    add, warn = orig(vfs, base_ids)
    have = set(base_ids) | set(add)
    try:
        want = transform_ids(vfs, have)
        npcs = F.chr_(vfs.read('3DDATA/NPC/LIST_NPC.CHR'))[3]
    except (KeyError, ValueError, struct.error, IndexError):
        return add, warn
    if not want:
        return add, warn

    def skel_of(n):
        ch = npcs.get(int(n))
        return ch['skel'] if ch else None
    extra, drop = rose_skills.pick_summon_actors(have, want, skel_of)
    if drop:
        warn = list(warn) + ['AIPS transform: %d target npcs without a model or above the skeleton budget' % len(drop)]
    return sorted(set(add) | set(extra)), warn


_orig = None
_orig_ids = None


def install():
    """wraps rose_aips.build_section and rose_skills.zone_summon_ids once (idempotent)"""
    global _orig, _orig_ids
    if _orig is None:
        _orig = rose_aips.build_section
        o = _orig

        def build_section(vfs, side_actors, stb_reader):
            return build_with_speech(o, vfs, side_actors, stb_reader)
        build_section.__doc__ = build_with_speech.__doc__
        rose_aips.build_section = build_section
    if _orig_ids is None:
        _orig_ids = rose_skills.zone_summon_ids
        z = _orig_ids

        def zone_summon_ids(vfs, base_ids):
            return zone_ids_with_transform(z, vfs, base_ids)
        zone_summon_ids.__doc__ = zone_ids_with_transform.__doc__
        rose_skills.zone_summon_ids = zone_summon_ids
