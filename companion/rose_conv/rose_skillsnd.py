"""ROSE w52 SKILL SOUNDS: the fire / hit sound of EVERY player skill in SNDS (companion-owned; the vendored rose_audio.py stays as it is).

Before w52 the zone packs carried sounds for 4 skills only (rose_audio.SKIL_SOUND_SKILLS: Power Attack, Double Slash, Mana Bolt, Cure); every other skill was silent and
its hit fell back to the plain weapon hit. The original plays (rose-offline-client `animation_sound_system.rs`, animation event flags of `rose-data-irose`):

  * SOUND_SKILL_FIRE_BULLET (action motion events 24 / 34): LIST_SKILL cell 73 `bullet_fire_sound_id`, at the caster;
  * SOUND_SKILL_HIT (event 25): cell 76 `hit_sound_id`, at the target.

(Cells 58 / 61 / 64 / 67, the casting sounds, are read by the data layer but never played by the client: they are NOT converted here; the 4 vendored skills keep theirs.)
The dummy hit sounds (cells 79 / 82) of 150 rows are the hit sound of the same row in all but a handful of cases; they follow with the hit.

Clip names are the ones GsvrRoseAudio already asks for: `skill/<base skill id>/fire` and `skill/<base skill id>/hit` (base = LIST_SKILL cell 1: the runtime keys by the base id,
`GsvrRoseSkill.SR_BASE`, so all levels of a skill share one name). 250 base ids on the retail client, 128 of them with a sound; 31 distinct FILE_SOUND rows in all
(a sound is stored once: the SNDS records of equal (file, trim) share their samples). Rows of one base with different sounds: the most common pair wins.

install() wraps rose_audio.build_clips once (idempotent, after rose_music): the vendored + music wrapper builds everything as before, this module appends the skill clips
with their own budget SKILL_BUDGET (the effects cap of the vendored code stays untouched). Clips whose file is missing / unreadable / not a wav are left out (the runtime
treats a missing name as silent, the hit falls back to the weapon hit).
"""
import collections

import rose_audio as AU

SKILL_REV = 1                            # PACK_REV step for every pack with SNDS (rose_conv/__init__.py)
SKILL_BUDGET = 3 * 1024 * 1024           # float32 bytes of the skill clips (retail: 1.7 MB with the 4 s clip cap)
SKILL_MAX_SECONDS = 4.0
COL_BASE, COL_FIRE, COL_HIT = 1, 73, 76
EVENTS = (('fire', COL_FIRE), ('hit', COL_HIT))

_orig = None


def _int(s, d=0):
    try:
        return int(float(str(s).strip()))
    except (TypeError, ValueError):
        return d


def _cell(stb, row, col):
    try:
        return stb['cells'][row][col]
    except (IndexError, KeyError, TypeError):
        return ''


def is_player_row(cells):
    """the player skill row rule of rose_effects.coverage / rose_skills (a type, an icon, a numeric page)"""
    return len(cells) > 51 and _int(cells[5]) > 0 and _int(cells[51]) > 0 and str(cells[4]).strip().isdigit()


def skill_sound_rows(skill_stb):
    """LIST_SKILL -> {base skill id: (fire FILE_SOUND row, hit FILE_SOUND row)}: the most common pair of the rows of a base (ties: the lowest level's); bases with no sound at all are left out.
    A row without a base (cell 1 empty / 0) is its own base."""
    by = collections.OrderedDict()
    if not skill_stb or 'rows' not in skill_stb or 'cells' not in skill_stb:
        return {}
    for sid in range(1, skill_stb['rows']):
        c = skill_stb['cells'][sid]
        if not is_player_row(c):
            continue
        base = _int(c[COL_BASE]) or sid
        by.setdefault(base, []).append((_int(c[COL_FIRE]), _int(c[COL_HIT])))
    out = {}
    for base, pairs in by.items():
        cnt = collections.Counter(pairs)
        best = max(cnt.values())
        pick = next(p for p in pairs if cnt[p] == best)          # first (lowest row) of the most common
        if pick[0] > 0 or pick[1] > 0:
            out[base] = pick
    return out


def plan(skill_stb, existing=()):
    """-> [(clip name, FILE_SOUND row)] ordered by how many skills use the sound (the budget drops from the end); names in `existing` are not planned again"""
    rows = skill_sound_rows(skill_stb)
    use = collections.Counter()
    for fire, hit in rows.values():
        for r in (fire, hit):
            if r > 0:
                use[r] += 1
    items = []
    for base in sorted(rows):
        for (ev, _col), r in zip(EVENTS, rows[base]):
            nm = 'skill/%d/%s' % (base, ev)
            if r > 0 and nm not in existing:
                items.append((nm, r))
    items.sort(key=lambda t: -use[t[1]])          # stable: equal use keeps the base order
    return items


def build_skill_clips(client_root, tables, sfx_rate=AU.SFX_RATE, budget=SKILL_BUDGET, existing=()):
    """-> (clips, info, warnings) in the clip dict form of rose_audio.build_clips (same `key` rule: equal (FILE_SOUND row, max seconds) = shared samples). Never raises on missing files."""
    clips, skipped, warn = [], [], []
    cache = {}
    used = 0
    for name, sid in plan(tables.get('skill'), existing):
        rel = AU.sound_path(tables, sid)
        if not rel:
            continue
        key = (sid, SKILL_MAX_SECONDS)
        if key not in cache:
            fp = AU.find_file(client_root, rel)
            if fp is None:
                cache[key] = None
                skipped.append('%s (%s missing)' % (name, rel))
                continue
            try:
                rate, smp = AU.read_wav(fp)
                if rate > sfx_rate:
                    smp = AU.resample(smp, rate, sfx_rate)
                    rate = sfx_rate
                smp, _cut = AU.trim(smp, rate, SKILL_MAX_SECONDS)
                AU.clamp_unit(smp)
                cache[key] = (rate, smp)
            except ValueError as e:
                cache[key] = None
                skipped.append('%s (%s)' % (name, e))
                continue
        if cache[key] is None:
            continue
        rate, smp = cache[key]
        add = 0 if any(c.get('key') == key for c in clips) else len(smp) * 4
        if used + add > budget:
            skipped.append('%s (skill sound budget)' % name)
            continue
        used += add
        clips.append(dict(name=name, rate=rate, samples=smp, loop=None, key=key, bits=16, source=rel))
    info = dict(skill_clips=len(clips), skill_sound_bytes=used, skill_skipped=skipped,
                skill_files=len(set(c['key'] for c in clips)))
    if skipped:
        warn.append('skill sounds: %d left out (%s%s)' % (len(skipped), skipped[0], ', ...' if len(skipped) > 1 else ''))
    return clips, info, warn


def build_clips_skills(orig, client_root, tables, zone_cells, monsters, **kw):
    """same signature + return as rose_audio.build_clips; the skill clips come after the vendored effects and the music"""
    clips, info, warn = orig(client_root, tables, zone_cells, monsters, **kw)
    extra, sinfo, swarn = build_skill_clips(client_root, tables, sfx_rate=kw.get('sfx_rate', AU.SFX_RATE), existing=set(c['name'] for c in clips))
    clips = list(clips) + extra
    uniq = {}
    for c in clips:
        uniq[(c['key'], len(c['samples'])) if c['key'] is not None else id(c)] = len(c['samples']) * 4
    info = dict(info, clips=len(clips), sample_bytes=sum(uniq.values()), effects=len([c for c in clips if not c['name'].startswith('bgm/')]), **sinfo)
    return clips, info, list(warn) + swarn


def install():
    """wraps rose_audio.build_clips once (idempotent); call after rose_music.install()"""
    global _orig
    if _orig is not None:
        return
    _orig = AU.build_clips
    orig = _orig

    def build_clips(client_root, tables, zone_cells, monsters, **kw):
        return build_clips_skills(orig, client_root, tables, zone_cells, monsters, **kw)
    build_clips.__doc__ = build_clips_skills.__doc__
    AU.build_clips = build_clips
