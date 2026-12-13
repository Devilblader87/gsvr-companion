#!/usr/bin/env python3
"""NFSU2 career data from GLOBAL/GLOBALB.BUN + the city shop markers (lane career, 2026-12-01; docs/career.md). Stdlib only, read-only.

Career container 0x80034a10 (first instance = the career, the second one is a short demo / trial career with the same layout) holds, all verified on the
owner's install by hash linking (bStringHash of the name strings, see tools/ug2geom.bhash):
  0x34a1d  string table (NUL separated: shop names, event names, "EV_nn", racer first names, SMS ids, sponsor names, stage ids ...)
  0x34a11  event records, 136 B (224 events)        +0x00 u32 id, +0x04 u32 key, +0x08 name hash, +0x0C u32 type bytes (b3 = kind 0 circuit 1 sprint 2 streetx 3 url
           4 drag 5 drift, b1 = 1 SUV), +0x10 u32 stage index or parent-trigger hash (url events: u16 pair), +0x14 u32 100, +0x18 up to 4 races {i16 catalogue track id, u8 flags, u8 laps}
           (count = byte +0x7E, FUN_004ffcf0), +0x28 u32 hash of "EV_nn"
           (the city start trigger zone, FUN_00527780) or an EVENT_LOCATOR / CIRCUIT_0 id, +0x30 u32 PRIZE MONEY (FUN_00541420), +0x2C u32 ?, +0x34 u32 (b0 class 1 sponsor / 2 url / 3 regular,
           b3 stage 0..5), +0x40.. five 12 B slots {u32 ref, u32 type hash 0x7710f0e0, u8 x4}: opponent references (3 to 5), +0x7C u32 flags
  0x34a12  shop records, 160 B (24): name[64], room file[32] (PARTSSHOP01.BIN ...), +0x38 u32 key, +0x3C u32 room key, +0x9C u32 (b1 = region code 1 CC .. 5 IND, b0 = tier)
  0x34a14  brand records, 68 B (35): name[32], label[32], u32 hash (part brands that sponsors / shops reference)
  0x34a18  stage records, 80 B (6 = stage 0 .. 5): +0 u32 (b0 stage, b1 sponsors, u16 value), +8 five sponsor hashes (stages 2..5), +0x28 u32 hash of the stage's closing
           event, +0x2C 16 B per-kind counts, +0x3C u32 (3 u8 thresholds), +0x40 f32 x3
  0x34a19  sponsor contracts, 16 B (20): u16 string offset, u16 RACE PAYOUT per sponsor event (FUN_00532e50), 3 requirement bytes + 1 padding byte (always 0), u32 sponsor hash,
           u16 signing CASH (FUN_00532cf0), u16 bonus (0..275; what it pays for is not traced). The 3 requirement bytes are race-kind codes (1 circuit 2 drift 3 drag 4 sprint 5 streetx) of
           the 3 "races of sponsor's choice"; INFERRED from the sponsor events of each stage, docs/career.md section 1c.
  0x34a16  DVD covers + magazine show pictures, 64 B (30): name[32] (leftovers), name hash @+0x20, u8 camera, u8 stage, u16 cash 500 @+0x24, ...
  0x34a1b  magazine / unique-item unlocks, 24 B (28): u16 a, u16 b, u32 type|threshold, u32 SMS hash, u32 picture or shop hash, u32 value, u32 kind bytes
  0x34a1e  city trigger-zone cash bonus, 12 B (59): u16 CASH (50..400), u8 cond, u8 flag index, u32 value, u32 zone key   (read_cash_zones)
  0x34a1c  part unlock + PRICE per category, 40 B (86): u32 category + 3 levels x {i16 visual points, i16 price, u8 type, u8 level, u16, u32 value}
  0x34a15  performance packages, 380 B (30): group, level, n, n x 92 B {part index, hash, PRICE}                          (read_perf_packages)
  0x34a17  SMS messages, 20 B (167): u16 string offset, u8 trigger, u8 ?, u32 ?, u32 value, u32 value2, u32 type hash      (read_sms)
  0x34a1f  car unlocks, 12 B (24): u32 car key, event hash A, event hash B                                                   (read_car_unlocks)
Shop doors in the city: STREAML4RA scenery instances XO_ShopBeam_<KIND>_* (positions in the shared city frame, same XY frame as the Paths).
Phase 1b (2026-12-01, static SPEED2.EXE analysis, docs/career.md section 1b): 0x34a1c = per-category part unlock + PRICE table, 0x34a15 = performance packages
(prices per part), 0x34a1f = car unlock by event, 0x34a1e = city trigger-zone cash bonus, 0x34a17 = SMS messages + triggers, event +0x18 = race list (catalogue track id).
Rule constants that live only in the exe code (stage targets, visual-rating curve, package discount, slot -> category) are the RULES / SLOT_CATEGORY constants
below, each with its function address; exe_rules() re-reads the data ones from the owner's SPEED2.EXE (read-only, never shipped) to verify them.
CLI: career.py dump --game-root <install> --out <dir>/career.json"""
import os, re, sys, json, struct
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bchunk import walk
from ug2geom import bhash

CAREER = 0x80034A10
KIND = {0: 'circuit', 1: 'sprint', 2: 'streetx', 3: 'url', 4: 'drag', 5: 'drift'}
CLASS = {1: 'sponsor', 2: 'url', 3: 'regular'}
# 0x34A19 +4..+6: three race-kind codes = the 3 "races of sponsor's choice" of a contract (INFERRED, docs/career.md 1c; not the event KIND ids)
REQ_KIND = {1: 'circuit', 2: 'drift', 3: 'drag', 4: 'sprint', 5: 'streetx'}
REQ_CONFIDENCE = 'INFERRED'
REGION = {1: 'CC', 2: 'UC', 3: 'SH', 4: 'IND_W', 5: 'IND_E'}
OPP_TYPE = 0x7710F0E0
EV_REC, SHOP_REC, BRAND_REC, STAGE_REC, DEAL_REC, DVD_REC, MAG_REC, SLOT_REC, OFFER_REC, GOAL_REC, CHAIN_REC = 136, 160, 68, 80, 16, 64, 24, 12, 40, 20, 12


def _cstr(b):
    return b.split(b'\0')[0].decode('latin1')


def career_chunks(buf):
    """-> {chunk id: bytes} of the FIRST 0x80034A10 container (the career); {} when absent."""
    out = {}; start = end = None
    for d, off, cid, size, k in walk(buf):
        if cid == CAREER and start is None:
            start, end = off + 8, off + 8 + size; continue
        if start is not None:
            if off >= end: break
            if d >= 1 and cid not in out: out[cid] = buf[off + 8:off + 8 + size]
    return out


def strings(c):
    """string table chunk 0x34a1d -> list of str (order kept: the racer names follow their event name)."""
    return [s.decode('latin1') for s in c.split(b'\0') if s]


def _recs(c, n):
    return [c[i * n:(i + 1) * n] for i in range(len(c) // n)]


def read_events(c, names):
    """0x34a11 -> list of dicts; names = hash->str map of the string table. `locator` = n of "EV_nn" (a city event locator, NOT the catalogue id 4000 + n:
    verified wrong, kinds and start lines do not match; the locator -> route link is open, docs/career.md)."""
    out = []
    for r in _recs(c, EV_REC):
        w = struct.unpack('<34I', r)
        nm = names.get(w[2], '?%08x' % w[2])
        ev = names.get(w[10], '')
        mm = re.match(r'EV_(\d+)$', ev)
        loc = int(mm.group(1)) if mm else None
        opp = []
        for k in range(5):
            ref, typ = w[16 + 3 * k], w[17 + 3 * k]
            if typ != OPP_TYPE: break
            opp.append({'ref': ref, 'b': list(struct.pack('<I', w[18 + 3 * k]))})
        b3 = w[3] >> 24
        cls = w[13] & 0xFF
        nr = r[0x7E]
        races = [dict(zip(('track', 'flags', 'laps'), struct.unpack_from('<hBB', r, 0x18 + 4 * i))) for i in range(min(nr, 4))]
        d = {'name': nm, 'id': w[0], 'key': w[1], 'track': races[0]['track'] if races else None, 'races': races, 'kind': KIND.get(b3, 'kind%d' % b3), 'kind_byte': b3, 'suv': bool((w[3] >> 8) & 1),
             'class': CLASS.get(cls, 'script'), 'stage': (w[13] >> 24), 'prize': w[12], 'ev': ev, 'locator': loc,
             'parent': names.get(w[4]) if w[4] > 0xFFFF else w[4], 'raw3': w[3], 'raw6': w[6], 'flags': w[31], 'opponent_refs': opp}
        out.append(d)
    return out


def attach_racers(events, strs):
    """racer first names + cutscene ids follow their event name in the string table (heuristic: capitalised words until the next upper-case token)."""
    pos = {}
    for i, s in enumerate(strs): pos.setdefault(s, i)
    for e in events:
        i = pos.get(e['name'])
        if i is None: continue
        racers = []; scene = None; j = i + 1
        while j < len(strs):
            s = strs[j]
            if re.match(r'^[A-Z][a-z]+$', s): racers.append(s)
            elif re.match(r'^SCENE\d+$', s): scene = s
            elif re.match(r'^(EV_\d+|EVENT_LOCATOR_\d+|CIRCUIT_0|0)$', s): pass
            else: break
            j += 1
        e['racers'] = racers
        if scene: e['scene'] = scene


def read_shops(c):
    out = []
    for r in _recs(c, SHOP_REC):
        flag = struct.unpack_from('<I', r, 0x9C)[0]
        out.append({'name': _cstr(r[:0x40]), 'room': _cstr(r[0x40:0x60]), 'key': struct.unpack_from('<I', r, 0x38)[0],
                    'region': REGION.get((flag >> 8) & 0xFF, 'r%d' % ((flag >> 8) & 0xFF)), 'tier': flag & 0xFF, 'raw': flag})
    return out


def read_brands(c):
    return [{'name': _cstr(r[:32]), 'label': _cstr(r[32:64]), 'hash': struct.unpack_from('<I', r, 64)[0]} for r in _recs(c, BRAND_REC)]


def read_stages(c, names):
    out = []
    for i, r in enumerate(_recs(c, STAGE_REC)):
        w = struct.unpack('<20I', r)
        sp = [names.get(h, '%08x' % h) for h in w[2:7] if h in names]
        out.append({'index': i, 'b0': w[0] & 0xFF, 'sponsor_count': (w[0] >> 8) & 0xFF, 'value': w[0] >> 16, 'sponsors': sp,
                    'closing_event': names.get(w[10], ''), 'kind_counts': list(struct.pack('<5I', *w[11:16])),
                    'thresholds': list(struct.pack('<I', w[16])[:3]), 'raw': list(w)})
    return out


def read_deals(c, names):
    """0x34A19 -> sponsor contracts. `req` / `req_raw` = the 3 raw requirement bytes (+4..+6), `req_pad` = the always-0 byte +7. The bytes are
    race-kind codes, not counts (REQ_KIND, docs/career.md 1c); decode them with decode_requirement() / sponsor_offers()."""
    out = []
    for r in _recs(c, DEAL_REC):
        h = struct.unpack_from('<I', r, 8)[0]
        out.append({'sponsor': names.get(h, '%08x' % h), 'id': struct.unpack_from('<H', r, 0)[0], 'race_payout': struct.unpack_from('<H', r, 2)[0],
                    'req': list(r[4:7]), 'req_raw': list(r[4:7]), 'req_pad': r[7],
                    'cash': struct.unpack_from('<H', r, 12)[0], 'bonus': struct.unpack_from('<H', r, 14)[0]})
    return out


def decode_requirement(req):
    """3 raw 0x34A19 requirement bytes -> race-kind names (REQ_KIND); unknown codes stay 'codeN'. INFERRED mapping (docs/career.md 1c)."""
    return [REQ_KIND.get(b, 'code%d' % b) for b in req]


def sponsor_offers(stages, deals, brands, events):
    """stages + 0x34A19 deals + brands + events -> {stage index: [offer, ...]} (5 per stage for stages 2..5, empty for 0..1).
    Each offer joins the deal to the stage's sponsor slot and decodes its 3 requirement bytes against the stage's class='sponsor' events:
    required_sponsor_races = number of requirement bytes (3), required_kinds = one race kind per byte, available_by_kind = sponsor
    events of that kind in the stage. The decode is INFERRED (no exe branch reading +4..6 was traced)."""
    by_brand = {b['name']: b for b in brands}
    by_sponsor = {}
    for d in deals: by_sponsor.setdefault(d['sponsor'], d)
    avail = {}
    for e in events:
        if e['class'] == 'sponsor': avail[(e['stage'], e['kind'])] = avail.get((e['stage'], e['kind']), 0) + 1
    out = {}
    for st in stages:
        offers = []
        for sp in st['sponsors']:
            d = by_sponsor.get(sp)
            if d is None: continue
            req = list(d.get('req_raw', d.get('req', [])))
            kinds = decode_requirement(req)
            need = {}
            for k in kinds: need[k] = need.get(k, 0) + 1
            have = {k: avail.get((st['index'], k), 0) for k in need}
            b = by_brand.get(sp)
            offers.append({'stage': st['index'], 'name': sp, 'brand': b['label'] if b else None,
                           'brand_hash': b['hash'] if b else None, 'signing_bonus': d['cash'], 'bonus': d['bonus'],
                           'race_payout': d['race_payout'], 'required_sponsor_races': len(req), 'requirement_bytes': req,
                           'required_kinds': kinds, 'required_by_kind': need, 'available_by_kind': have,
                           'requirement_satisfiable': all(have[k] >= n for k, n in need.items()),
                           'requirement_confidence': REQ_CONFIDENCE})
        out[st['index']] = offers
    return out


def read_dvds(c, names):
    """64 B records: the name string at +0 is only partly valid (editor leftovers), the key is the name hash at +0x20 (10 DVD covers + 20 show pictures)."""
    out = []
    for r in _recs(c, DVD_REC):
        h, w = struct.unpack_from('<2I', r, 32)
        out.append({'kind': 'dvd' if '_DVD_' in names.get(h, '') else 'show', 'name': names.get(h, '%08x' % h), 'camera': w & 0xFF, 'stage': (w >> 8) & 0xFF, 'cash': w >> 16,
                    'required': bool(r[0x35])})
    return out


def read_mags(c, names):
    out = []
    for r in _recs(c, MAG_REC):
        w = struct.unpack('<6I', r)
        out.append({'sms': names.get(w[2], '%08x' % w[2]), 'item': names.get(w[3], '%08x' % w[3]), 'stage': w[1] & 0xFF, 'threshold': w[1] >> 24,
                    'type': (w[1] >> 16) & 0xFF, 'value': w[4], 'kind_bytes': list(struct.pack('<I', w[5])), 'raw': list(w)})
    return out


UNLOCK = {0: 'never', 1: 'shop', 2: 'regular_wins', 3: 'url_wins', 4: 'sponsor_wins', 6: 'always'}
PERF_GROUPS = ('weight', 'transmission', 'nitrous', 'engine', 'turbo', 'suspension', 'brakes', 'ecu', 'tires', 'aero')   # PERF_PART_<WT|TR|NO|EN|TU|SU|BR|EC|TI|AE>_*
PERF_GROUP_CATEGORY = {0: 6, 1: 5, 2: 4, 3: 1, 4: 9, 5: 3, 6: 8, 7: 2, 8: 7, 9: 10}    # FUN_005021c0: package group -> 0x34a1c category (unlock rule)
SMS_TRIGGER = {1: 'event_won', 2: 'shop', 3: 'value', 4: 'outrun_intro', 5: 'outrun_victory', 6: 'outrun_defeat', 7: 'cover_shot', 8: 'any_shop',
               9: 'sponsor_wins', 10: 'url_wins', 12: 'regular_wins', 13: 'magazine', 14: 'dvd', 15: 'zone'}
# game CARSLOTID -> 0x34a1c category (FUN_00501920 fills DAT_00837d30[170]; FUN_00501d70 adds the special cases in category_of)
SLOT_CATEGORY = dict([(1, 18), (2, 17), (3, 19), (4, 19), (6, 22), (7, 20), (9, 11), (11, 16), (12, 12), (14, 15), (15, 14), (16, 21), (29, 13), (30, 13), (31, 33),
                      (32, 19), (34, 30), (68, 40), (69, 80), (70, 79), (71, 78), (72, 82), (73, 77), (74, 81), (75, 83), (76, 84), (93, 85), (96, 86), (153, 32),
                      (154, 25), (155, 26), (156, 27), (157, 28), (158, 27), (159, 24), (160, 35), (161, 36), (162, 29)]
                     + [(k, 31) for k in range(35, 47)] + [(k, 76) for k in range(52, 59)] + [(k, 76) for k in range(97, 153)] + [(k, 23) for k in range(163, 167)])
VINYL_CATEGORY = (0x29, 0x2A, 0x2B, 0x2C, 0x2D, 0x2E, 0x2F, 0x30, 0x31, 0x32, 0x33, 0x34, 0x35, 0x36, 0x38, 0x39, 0x3A, 0x3B, 0x41, 0x42, 0x43, 0x3C, 0x3D, 0x40,
                  0x3E, 0x37, 0x3F, 0x44)   # FUN_00501d70: slots 0x40..0x43 (vinyl layers), part byte +5 & 0x1f = vinyl group 0..27
PAINT_CATEGORY = {'GLOSS': 0x25, 'METAL': 0x26, 'PEARL': 0x27, 'MUFFLER': 0x4E, 'RIM': 0x4D, 'HOSE': 0x28}   # slot 0x3f by the part's 0xebb03e66 attribute
CARBON_CATEGORY = {7: 0x46, 9: 0x4B, 12: 0x4A, 32: 0x45}   # parts with the CARBONFIBRE attribute (0x721aff7c) != 0
# game CARSLOTID (0..169) -> part-DB slot byte (part record +4, tools/tuning.py p[1]); DAT_00802960, read by FUN_0061b980 (find a car's part for a car slot)
CARSLOT_DB = tuple(list(range(28)) + [27, 28, 28, 29, 30, 31, 60, 61, 61, 62, 62, 63, 63, 61, 61, 61, 61, 62, 62] + list(range(32, 49)) + [50] * 4 + [48] * 9 + [49] * 16
                   + [51] * 4 + [52] * 56 + [53, 54, 54, 54, 54, 55, 56, 57, 58, 59, 64, 65, 65, 65, 66, 67, 68])
UNIQUE_POINTS = {0x0B: 400, 0x0C: 400, 0x0D: 400, 0x22: 400, 0x4A: 400, 0x4B: 400, 0x16: 1000, 0x3E: 100}   # FUN_00501860: level-4 (unique) visual points
RULES = {
    # DAT_007f7ba8 (16 B per stage): wins the career status screen asks for per stage (FUN_00528a60) - regular, sponsor, URL, required covers
    'stage_targets': [[0, 0, 0, 0], [5, 0, 0, 0], [10, 3, 3, 1], [20, 3, 5, 2], [30, 3, 7, 3], [35, 3, 9, 4]],
    # DAT_007fa238 pairs (stars, points) interpolated by FUN_005234c0: 10 stars at 5000 visual points, linear
    'rating_curve': [[s, 500 * s] for s in range(11)],
    'package_discount_pct': 90, 'package_discount_megalow_pct': 80, 'megalow_shop': 'CC_MEGALOW',   # FUN_005415e0
    'debug_start_cash': 1000000,   # FUN_00551320 (debug flag only, not the career start)
    # NEW CAREER start state (docs/career.md 1d): FUN_00532830 (career reset, called by the new-game ctor FUN_005346f0 and the save loader FUN_005344d0) sets
    # cash (+0x7134) = FUN_00576090() = DAT_0086512c + DAT_00865130, two .bss words that only the cheat-code table (FUN_005760a0 via FUN_00579cb0 / FUN_0057b8b0) ever
    # writes (+200 / +1000); on a normal start both are 0, so the career starts with NO cash, stage 0 (+0x7af8 = 0), no won events, no sponsor signed. No car is granted
    # in code: FUN_00516500 builds the garage / lot list from every car record with +0x844 == 0 (all career cars; the career then hides the ones whose unlock event is not won).
    'start_cash': 0, 'start_stage': 0, 'cheat_cash': [200, 1000],
}


def category_of(slot, sub=0, attrs=None):
    """0x34a1c category of a part in game CARSLOTID `slot` (FUN_00501d70). sub = part byte +5 & 0x1f, attrs = {hash: value} (paint type / carbon / spinner)."""
    attrs = attrs or {}
    if slot == 0x3F:
        t = attrs.get(0xEBB03E66)
        for k, v in PAINT_CATEGORY.items():
            if t == bhash(k): return v
        return 0x26
    if 0x40 <= slot <= 0x43: return VINYL_CATEGORY[sub] if sub < len(VINYL_CATEGORY) else 0
    if attrs.get(0x721AFF7C): return CARBON_CATEGORY.get(slot, 0)
    if slot == 0x1D and attrs.get(0xEBB03E66) == 0xC8D1A75E: return 0x21   # SPINNER rims
    if slot == 9 and sub == 5: return 0x22
    return SLOT_CATEGORY.get(slot, 0)


def db_carslots(db_slot):
    """part-DB slot byte -> the game car slots that take parts of it (several for rims 28 (front / rear), paint 48 (body + 9 component paints), vinyl 50 (4 layers),
    decals 37..43 / 52, neon 54, audio 61..63)."""
    return [i for i, d in enumerate(CARSLOT_DB) if d == db_slot]


def price_db_part(unlocks, db_slot, byte5, attrs=None, carslot=None):
    """1:1 price of a GLOBALB part-DB part: (price, visual points, category). byte5 = part record +5 (level = >> 5, group = & 0x1f). carslot picks the
    car slot when the DB slot feeds several with different categories (paint 48, neon 54, carbon 51); default = the first car slot (body paint 0x3f, layer 1 ...).
    Category 0x4c (decals) prices stock (level 0) as level 1 (FUN_00514280)."""
    cs = carslot if carslot is not None else (db_carslots(db_slot) or [None])[0]
    if cs is None: return 0, 0, 0
    cat = category_of(cs, byte5 & 0x1F, attrs)
    lvl = byte5 >> 5
    if lvl == 0 and cat == 0x4C: lvl = 1
    return part_price(unlocks, cat, lvl), visual_points(unlocks, cat, lvl), cat


def price_table(globalb, unlocks):
    """every distinct (DB slot, level, group, paint type / carbon / spinner) of the owner's part DB -> [{carslot, category, price, points}] (compact)."""
    import paints
    db = paints.PartDB(globalb)
    keys = {}
    for p in db.parts:
        a = db.attributes(p)
        attrs = {k: a[k] for k in (0xEBB03E66, 0x721AFF7C) if k in a}
        if p[1] != 0x3F and p[1] != 48 and 0xEBB03E66 in attrs and attrs[0xEBB03E66] != 0xC8D1A75E: del attrs[0xEBB03E66]
        k = (p[1], p[2] if p[1] in (9, 50) else p[2] & 0xE0, attrs.get(0xEBB03E66, 0), 1 if attrs.get(0x721AFF7C) else 0)
        keys.setdefault(k, attrs)
    out = []
    for (slot, b5, typ, cf), attrs in sorted(keys.items()):
        opts = []
        for cs in db_carslots(slot):
            price, pts, cat = price_db_part(unlocks, slot, b5, attrs, cs)
            if not opts or opts[-1][1:] != [cat, price, pts]: opts.append([cs, cat, price, pts])
        tn = {bhash(n): n for n in list(PAINT_CATEGORY) + ['SPINNER']}.get(typ, '%08x' % typ if typ else '')
        out.append({'db_slot': slot, 'level': b5 >> 5, 'group': b5 & 0x1F, 'type': tn, 'carbon': cf,
                    'options': [dict(zip(('carslot', 'category', 'price', 'points'), o)) for o in opts]})
    return out


def read_part_unlocks(c, shops):
    """0x34a1c (FUN_00515360 / FUN_00514280 / FUN_00501860): 86 x 40 B, category 1..86, three levels of 12 B {i16 visual points, i16 PRICE, u8 unlock type,
    u8 level, u16 0, u32 value}. Type 1 shop key, 2/3/4 = regular / URL / sponsor wins in stage (value >> 16) >= value & 0xffff, 6 always, 0 never.
    -1 = none (categories 1..10 = performance, priced per package in 0x34a15)."""
    sk = {s['key']: s['name'] for s in shops}
    out = []
    for r in _recs(c, OFFER_REC):
        cat = struct.unpack_from('<I', r, 0)[0]; lv = []
        for k in range(3):
            pts, price, typ, level, _pad, val = struct.unpack_from('<hhBBHI', r, 4 + 12 * k)
            u = {'type': UNLOCK.get(typ, 't%d' % typ)}
            if typ == 1: u['shop'] = sk.get(val, '%08x' % val)
            elif typ in (2, 3, 4): u['stage'], u['count'] = val >> 16, val & 0xFFFF
            lv.append({'level': level or k + 1, 'points': None if pts == -1 else pts, 'price': None if price == -1 else price, 'unlock': u})
        out.append({'category': cat, 'levels': lv})
    return out


def read_perf_packages(c, names=None):
    """0x34a15 (loader FUN_00500000, prices FUN_00540fe0 / FUN_005415e0): 30 x 380 B {u32 group 0..9, u32 level 1..3, u32 n, n x 92 B {u32 part index 0..67,
    u32 bStringHash(<stem of PERF_PART_*>), u32 PRICE, ...}}. Buying >1 part of a package at once costs 90 % (80 % in CC_MEGALOW)."""
    names = names or {}
    out = []
    for r in _recs(c, 380):
        g, lvl, n = struct.unpack_from('<3I', r, 0)
        parts = []
        for k in range(min(n, 4)):
            idx, h, price = struct.unpack_from('<3I', r, 12 + 92 * k)
            parts.append({'index': idx, 'hash': h, 'name': names.get(h, ''), 'price': price})
        out.append({'group': PERF_GROUPS[g] if g < len(PERF_GROUPS) else 'g%d' % g, 'group_id': g, 'level': lvl, 'category': PERF_GROUP_CATEGORY.get(g, 0),
                    'parts': parts, 'price': sum(p['price'] for p in parts)})
    return out


def read_car_unlocks(c, names, cars=None, events=None):
    """0x34a1f (FUN_00513c50): 12 B {u32 car key (CarTypeInfo +0xd0 = bStringHash(car)), event hash A, event hash B}: the car stays locked in the car lot
    until the event is won (B is used instead of A when DAT_00864f24 is set, GHACK.DAT build flag; A == B on 20 of 24 rows)."""
    ck = {bhash(n): n for n in (cars or [])}
    st = {e['name']: e['stage'] for e in (events or [])}
    out = []
    for r in _recs(c, CHAIN_REC):
        k, a, b = struct.unpack('<3I', r)
        ea, eb = (names.get(h, '%08x' % h) if h else None for h in (a, b))   # hash 0: no event -> the car is never locked in that mode
        out.append({'car': ck.get(k, '%08x' % k), 'key': k, 'event': ea, 'event_alt': eb, 'stage': st.get(ea) if ea else 0})
    return out


def read_cash_zones(c):
    """0x34a1e (FUN_005283c0 / FUN_00513890 / FUN_00528370): 12 B {u16 CASH, u8 cond (1: career stage > value, 2: event value won), u8 flag index, u32 value,
    u32 zone key}: driving into the city trigger zone (type 0x13) with this key pays the cash once (flag index -> career +0x8768)."""
    out = []
    for r in _recs(c, SLOT_REC):
        cash, cond, idx, val, key = struct.unpack('<HBBII', r)
        out.append({'cash': cash, 'cond': {1: 'stage_above', 2: 'event_won'}.get(cond, 'none'), 'value': val, 'index': idx, 'zone': key})
    return out


def read_sms(c, strtab):
    """0x34a17 (FUN_005012f0, triggers FUN_00501370 / FUN_00529750..FUN_00529c40): 20 B {u16 string offset of the SMS id, u8 trigger, u8 ?, u32 ?, u32 value,
    u32 value2, u32 type hash}. value = event hash (1), stage << 16 | count (9 / 10 / 12), zone key (15: value2 = cash paid on entry, FUN_00532d40)."""
    out = []
    for r in _recs(c, GOAL_REC):
        off, trig, x, w1, v, v2, th = struct.unpack('<HBBIIII', r)
        e = strtab.find(b'\0', off)
        d = {'sms': strtab[off:e].decode('latin1') if 0 <= off < len(strtab) and e > off else '', 'trigger': SMS_TRIGGER.get(trig, 't%d' % trig), 'trigger_id': trig,
             'value': v, 'value2': v2, 'type_hash': th}
        if trig in (9, 10, 12): d['stage'], d['count'] = v >> 16, v & 0xFFFF
        out.append(d)
    return out


def part_price(unlocks, category, level):
    """cash price of one part (FUN_00514280): level 4 (unique) and stock are free, -1 = 0."""
    if level == 4 or not 1 <= level <= 3 or not 1 <= category <= len(unlocks): return 0
    p = unlocks[category - 1]['levels'][level - 1]['price']
    return p or 0


def visual_points(unlocks, category, level):
    """visual-rating points of one installed part (FUN_00501860 via FUN_005142e0)."""
    if level == 4: return UNIQUE_POINTS.get(category, 0)
    if not 1 <= level <= 3 or not 1 <= category <= len(unlocks): return 0
    return unlocks[category - 1]['levels'][level - 1]['points'] or 0


def star_rating(points):
    """FUN_005234c0: 0..10 stars (half stars in the UI), linear 500 points per star, capped at 5000."""
    return min(max(points, 0), 5000) / 500.0


def package_cost(prices, shop=''):
    """FUN_005415e0: (cost, saving) for buying the not-yet-owned parts of a package together."""
    tot = sum(prices)
    if len(prices) <= 1: return tot, 0
    pct = RULES['package_discount_megalow_pct'] if shop == RULES['megalow_shop'] else RULES['package_discount_pct']
    cost = tot * pct // 100
    return cost, tot - cost


def event_payout(event, deals_by_stage=None):
    """cash for winning a career event (FUN_00541420 / FUN_00532e50): sponsor events pay the signed contract's race_payout, all others the event prize."""
    if event['class'] == 'sponsor' and deals_by_stage and deals_by_stage.get(event['stage']):
        return deals_by_stage[event['stage']]['race_payout']
    return event['prize']


def car_names(globalb):
    """CarTypeInfo chunk 0x34600 (8 filler + 2192 B records): names in record order (key at +0xd0 = bStringHash(name))."""
    for d, off, cid, size, k in walk(globalb):
        if cid == 0x34600:
            body = globalb[off + 8 + size % 2192:off + 8 + size]
            return [_cstr(body[i:i + 32]) for i in range(0, len(body) - 2191, 2192)]
    return []


def _pe_reader(exe):
    pe = struct.unpack_from('<I', exe, 0x3C)[0]
    ns, osz = struct.unpack_from('<H', exe, pe + 6)[0], struct.unpack_from('<H', exe, pe + 20)[0]
    base = struct.unpack_from('<I', exe, pe + 52)[0]
    secs = [struct.unpack_from('<4I', exe, pe + 24 + osz + 40 * i + 8) for i in range(ns)]

    def rd(va, n):
        for vs, rva, rs, raw in secs:
            if base + rva <= va and va + n <= base + rva + rs: return exe[raw + va - base - rva:raw + va - base - rva + n]
        raise ValueError('va %x not in a file section' % va)
    return rd


def exe_rules(exe):
    """re-read the data-backed rule tables from the owner's SPEED2.EXE (build Feb 9 2005): -> {stage_targets, rating_curve, ok}. Read-only; the exe is never shipped."""
    rd = _pe_reader(exe)
    st = [list(struct.unpack('<4i', rd(0x7F7BA8 + 16 * s, 16))) for s in range(6)]
    rc = [list(struct.unpack('<2i', rd(0x7FA238 + 8 * i, 8))) for i in range(11)]
    cd = struct.unpack('<170i', rd(0x802960, 680))
    return {'stage_targets': st, 'rating_curve': rc, 'carslot_db_ok': cd == CARSLOT_DB,
            'ok': st == RULES['stage_targets'] and rc == RULES['rating_curve'] and cd == CARSLOT_DB}


def exe_start(exe):
    """verifies the start-state evidence in the owner's SPEED2.EXE (build Feb 9 2005): FUN_00576090 = DAT_0086512c + DAT_00865130, the only writers are the two cheat
    constants 200 / 1000 (FUN_005760a0), the career reset FUN_00532830 stores the sum into +0x7134 right after calling it -> {ok, cheat_cash}."""
    rd = _pe_reader(exe)
    sum_fn = rd(0x576090, 14) == bytes.fromhex('a12c5186008b0d3051860003c1c3')
    c1 = struct.unpack_from('<I', rd(0x5760BC, 10), 6)[0]; c2 = struct.unpack_from('<I', rd(0x5760F0, 10), 6)[0]
    reset = rd(0x532908, 1) == b'\xe8' and rd(0x53290d, 2) == b'\x89\x86' and struct.unpack('<I', rd(0x53290f, 4))[0] == 0x7134
    return {'ok': bool(sum_fn and reset and [c2, c1] == RULES['cheat_cash']), 'cheat_cash': [c2, c1]}


def start_state(car_names_list, car_unlocks):
    """new-career start (docs/career.md 1d): {cash, stage, free_cars}. free_cars = the career cars that have no unlock event (car_unlocks rows with event None are
    never locked, and cars without a 0x34A1F row are free): the 8 tuner cars the lot offers from the first minute."""
    locked = {u['car'] for u in car_unlocks if u['event']}
    cars = [n for n in car_names_list[:31] if n not in locked]
    return {'cash': RULES['start_cash'], 'stage': RULES['start_stage'], 'free_cars': cars}


def perf_part_names(exe):
    """{bStringHash(stem): 'PERF_PART_<stem>'} from the exe string pool (68 performance part labels)."""
    return {bhash(m.group().decode()[10:]): m.group().decode() for m in re.finditer(rb'PERF_PART_[A-Z0-9_]+', exe)}


def shop_beams(streaml4ra, join=90.0):
    """STREAML4RA scenery instances XO_ShopBeam_<KIND>_* -> [{kind, x, y, z, n}] (instances of one shop clustered within `join` m)."""
    import scenery
    pts = []
    for s in scenery.sections(streaml4ra):
        for inst in s['insts']:
            nm = s['infos'][inst['info']][0]
            m = re.match(r'XO_ShopBeam_([A-Z]+)', nm)
            if m: pts.append((m.group(1), inst['pos']))
    out = []
    for kind, p in pts:
        for o in out:
            if o['kind'] == kind and (o['x'] - p[0]) ** 2 + (o['y'] - p[1]) ** 2 < join * join:
                n = o['n']; o['x'] = (o['x'] * n + p[0]) / (n + 1); o['y'] = (o['y'] * n + p[1]) / (n + 1); o['z'] = (o['z'] * n + p[2]) / (n + 1); o['n'] = n + 1
                break
        else:
            out.append({'kind': kind, 'x': p[0], 'y': p[1], 'z': p[2], 'n': 1})
    for o in out:
        for k in 'xyz': o[k] = round(o[k], 1)
    return sorted(out, key=lambda o: (o['kind'], o['x']))


def ev_locators(paths_bin):
    """Paths<id>.bin (any city event) container 0x3414a: 100 B records after the hash of "EV_nn": {nn: [x, y, z]} (ints, city frame) = the 110 event locators."""
    h2n = {}
    for n in range(1, 200):
        h2n[bhash('EV_%d' % n)] = n; h2n[bhash('EV_%02d' % n)] = n
    out = {}
    for d, off, cid, size, k in walk(paths_bin):
        if cid != 0x3414A: continue
        body = paths_bin[off + 8:off + 8 + size]
        for i in range(0, len(body) - 16, 4):
            n = h2n.get(struct.unpack_from('<I', body, i)[0])
            if n and n not in out: out[n] = list(struct.unpack_from('<3i', body, i + 4))
    return out


def read_career(globalb, streaml4ra=None, paths=None, perf_names=None):
    ch = career_chunks(globalb)
    if 0x34A11 not in ch: raise ValueError('career container 0x80034a10 not found')
    strs = strings(ch[0x34A1D])
    names = {bhash(s): s for s in strs}
    ev = read_events(ch[0x34A11], names)
    attach_racers(ev, strs)
    shops = read_shops(ch[0x34A12])
    res = {'version': 2, 'events': ev, 'shops': shops, 'brands': read_brands(ch[0x34A14]), 'stages': read_stages(ch[0x34A18], names),
           'sponsor_deals': read_deals(ch[0x34A19], names), 'dvds': read_dvds(ch[0x34A16], names), 'magazines': read_mags(ch[0x34A1B], names),
           'part_unlocks': read_part_unlocks(ch.get(0x34A1C, b''), shops), 'perf_packages': read_perf_packages(ch.get(0x34A15, b''), perf_names),
           'car_unlocks': read_car_unlocks(ch.get(0x34A1F, b''), names, car_names(globalb), ev), 'cash_zones': read_cash_zones(ch.get(0x34A1E, b'')),
           'sms': read_sms(ch.get(0x34A17, b''), ch[0x34A1D]), 'rules': RULES, 'carslot_db': list(CARSLOT_DB), 'slot_category': {str(k): v for k, v in sorted(SLOT_CATEGORY.items())},
           'strings': len(strs)}
    offers = sponsor_offers(res['stages'], res['sponsor_deals'], res['brands'], ev)
    for st in res['stages']: st['offers'] = offers.get(st['index'], [])
    try: res['part_prices'] = price_table(globalb, res['part_unlocks'])
    except (KeyError, struct.error, IndexError): res['part_prices'] = []   # no part DB (synthetic input)
    if streaml4ra is not None: res['shop_beams'] = shop_beams(streaml4ra)
    if paths is not None: res['ev_locators'] = ev_locators(paths)
    return res


def _find(root, rel):
    cur = root
    for part in rel.split('/'):
        hit = [n for n in os.listdir(cur) if n.lower() == part.lower()] if os.path.isdir(cur) else []
        if not hit: return None
        cur = os.path.join(cur, hit[0])
    return cur


def main(argv):
    if len(argv) < 2 or argv[0] != 'dump' or '--game-root' not in argv or '--out' not in argv:
        print(__doc__.split('\n')[-1]); return 2
    root = argv[argv.index('--game-root') + 1]; out = argv[argv.index('--out') + 1]
    g = open(_find(root, 'GLOBAL/GLOBALB.BUN'), 'rb').read()
    sp = _find(root, 'TRACKS/STREAML4RA.BUN')
    s = open(sp, 'rb').read() if sp else None
    pp = _find(root, 'TRACKS/ROUTESL4RA/Paths4011.bin')
    xp = _find(root, 'SPEED2.EXE')
    exe = open(xp, 'rb').read() if xp else None
    res = read_career(g, s, open(pp, 'rb').read() if pp else None, perf_part_names(exe) if exe else None)
    if exe:
        try: res['exe_check'] = exe_rules(exe)
        except (ValueError, struct.error) as ex: res['exe_check'] = {'ok': False, 'reason': str(ex)}
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, 'w') as f: json.dump(res, f, indent=1)
    print('events %d shops %d brands %d stages %d deals %d offers %d dvds %d mags %d part unlocks %d packages %d car unlocks %d cash zones %d sms %d beams %s -> %s' % (
        len(res['events']), len(res['shops']), len(res['brands']), len(res['stages']), len(res['sponsor_deals']), sum(len(s['offers']) for s in res['stages']),
        len(res['dvds']), len(res['magazines']), len(res['part_unlocks']), len(res['perf_packages']), len(res['car_unlocks']), len(res['cash_zones']),
        len(res['sms']), len(res.get('shop_beams', [])), out))
    print('exe check', res.get('exe_check', {}).get('ok'))
    print('locators', len(res.get('ev_locators', {})))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
