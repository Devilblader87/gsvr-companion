#!/usr/bin/env python3
"""NFSU2 tuning / garage catalog from the GLOBALB car part database (verified 2026-11-30 on the owner's install; docs/tuning.md).
Part database layout: see paints.py (container 0x80034602, PartDB). What this module adds, all found by hash linking, nothing guessed:
  * part u16 +0x06 >> 8 ("car type id" of slot 0..) -> car: the slot 0 part 'BASE KIT00' of a car has name hash bStringHash('<CAR>_BASE'),
    so a part with type id T belongs to the car whose '<CAR>_BASE' hash sits on a slot 0 part with id T (31 tuneable cars, ids 0..74).
  * the part NAME HASH (p[0]) of a visual part IS bStringHash(geometry part name without the LOD letter): body kit '<CAR>_KIT05_FRONT_BUMPER'
    (slots 1 front bumper, 2 rear bumper, 11 skirt; 9 hood '<CAR>_STYLEnn_HOOD', 14 headlights, 15 tail lights, 6 widebody '<CAR>_KITW01_BODY'),
    spoiler (slot 12) 'SPOILER_STYLEnn' (library CARS/SPOILER/GEOMETRY.BIN; body groups 31 / 64 / 69 exist, the 64 group carries the plain library hash),
    rim (slot 28) '<BRAND>_STYLEnn_<inch>_<aspect>' (library CARS/WHEELS/GEOMETRY_<BRAND>.BIN; attrs: 0xeb0101e2 inch, 0xce7d8db5 aspect,
    0x10c98090 bStringHash('<BRAND>_STYLEnn'), 0xebb03e66 brand hash = slot 67 part hash).
  * neon (slot 54) / colour palette (slot 65): RED / GREEN / BLUE attributes (keys bStringHash('RED' / 'GREEN' / 'BLUE'), 0..255).
  * vinyl layers (slot 50: '1A' ... ) + vinyl colours (slot 49): listed here; the definitions / VINYLS.BIN masks and skin baking live in tools/vinyls.py (docs/carlook.md "vinyls").
Stdlib only (vendored into the GSVR companion converter)."""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ug2geom import bhash
import paints
from carparts import NotApplicable

S_FRONT, S_REAR, S_BODY, S_HOOD, S_SKIRT, S_SPOILER, S_HEAD, S_TAIL, S_RIM, S_VINYL_COL, S_VINYL, S_NEON, S_PALETTE, S_BRAND = \
    1, 2, 6, 9, 11, 12, 14, 15, 28, 49, 50, 54, 65, 67
K_R, K_G, K_B = bhash('RED'), bhash('GREEN'), bhash('BLUE')
K_INCH, K_ASPECT, K_STYLE, K_BRAND = 0xeb0101e2, 0xce7d8db5, 0x10c98090, 0xebb03e66
KIT_SLOTS = ((S_FRONT, 'FRONT_BUMPER'), (S_REAR, 'REAR_BUMPER'), (S_SKIRT, 'SKIRT'))
SPOILER_STYLES = 40


def level_of(p):
    """upgrade level 0 stock, 1..3 (group byte 0x20 / 0x40 / 0x60, the low 5 bits are a shop sort index)."""
    return (p[2] >> 5) & 3


def car_type_ids(db, cars):
    """-> {CAR: type id} for the cars of `cars` (physics record names) that have a slot 0 'BASE KIT00' part."""
    base = {p[0]: p[3] >> 8 for p in db.parts if p[1] == 0}
    return {c: base[bhash(c + '_BASE')] for c in cars if bhash(c + '_BASE') in base}


def _rgb(a):
    return (a.get(K_R, 0) & 255, a.get(K_G, 0) & 255, a.get(K_B, 0) & 255)


def _stems(car, suffix):
    """candidate geometry stems of a car part: <CAR>_KITnn_<SUFFIX>, _STYLEnn_, _KITWnn_ (nn 0..40), keyed by bStringHash."""
    out = {}
    for n in range(0, 41):
        for pre in ('KIT%02d', 'STYLE%02d', 'KITW%02d'):
            s = '%s_%s_%s' % (car, pre % n, suffix)
            out[bhash(s)] = s
    return out


def bodykits(db, car, tid, geo_hashes=None):
    """Body kits of the car: [{name, level, front, rear, skirt}] merged by option across slots 1 / 2 / 11 (stock first). front/rear/skirt = geometry
    stem ('350Z_KIT05_FRONT_BUMPER'; the LOD letter is appended in the geometry file) or None. geo_hashes (set of the part hashes of the car's
    GEOMETRY.BIN) drops stems the file does not have; None keeps all."""
    cands = {s: _stems(car, suf) for s, suf in KIT_SLOTS}
    field = {S_FRONT: 'front', S_REAR: 'rear', S_SKIRT: 'skirt'}
    opts = {}; order = []
    for slot, _suf in KIT_SLOTS:
        for p in db.parts:
            if p[1] != slot or p[3] >> 8 != tid: continue
            stem = cands[slot].get(p[0])
            if stem is None: continue
            if geo_hashes is not None and bhash(stem + '_A') not in geo_hashes: stem = None
            key = (db.name(p), p[2])
            if key not in opts:
                opts[key] = {'name': db.name(p), 'level': level_of(p), 'front': None, 'rear': None, 'skirt': None}; order.append(key)
            opts[key][field[slot]] = stem
    return [o for o in (opts[k] for k in order) if o['front'] or o['rear'] or o['skirt']]


def spoilers(db, lib_hashes=None):
    """-> [{name, style (1..40, 0 = stock), level, geo ('SPOILER_STYLE05' or None)}], stock first. Read from the body group with the plain library
    hash (the game has the same 40 styles for the groups 31 / 64 / 69)."""
    byhash = {bhash('SPOILER_STYLE%02d' % i): i for i in range(1, SPOILER_STYLES + 1)}
    out = {}
    for p in db.parts:
        if p[1] != S_SPOILER or p[0] not in byhash: continue
        i = byhash[p[0]]
        if lib_hashes is not None and bhash('SPOILER_STYLE%02d_A' % i) not in lib_hashes: continue
        out.setdefault(i, {'name': db.name(p), 'style': i, 'level': level_of(p), 'geo': 'SPOILER_STYLE%02d' % i})
    return [{'name': 'STOCK', 'style': 0, 'level': 0, 'geo': None}] + [out[k] for k in sorted(out)]


def rims(db, libs=None):
    """Rim styles: [{name, brand, style ('<BRAND>_STYLEnn'), level, sizes: [(inch, aspect, stem)]}] in database order. libs {BRAND: set of part hashes of
    the wheel library} drops sizes the library does not have (None keeps all)."""
    brands = {p[0]: db.name(p) for p in db.parts if p[1] == S_BRAND}
    groups = {}; order = []
    for p in db.parts:
        if p[1] != S_RIM: continue
        a = db.attributes(p)
        if K_STYLE not in a or K_BRAND not in a or a[K_BRAND] not in brands: continue
        key = (brands[a[K_BRAND]], a[K_STYLE])
        if key not in groups:
            groups[key] = {'name': db.name(p), 'brand': key[0], 'level': level_of(p), 'raw': []}; order.append(key)
        groups[key]['raw'].append((a.get(K_INCH, 0), a.get(K_ASPECT, 0), p[0]))
    out = []
    for key in order:
        e = groups[key]; br, sh = key
        style = next(('%s_STYLE%02d' % (br, n) for n in range(1, 100) if bhash('%s_STYLE%02d' % (br, n)) == sh), None)
        if style is None: continue
        sizes = []
        for inch, asp, h in sorted(set(e['raw'])):
            stem = '%s_%d_%d' % (style, inch, asp)
            if bhash(stem) != h: continue                   # the part hash is the stem hash: anything else is not a geometry link
            if libs is None or bhash(stem + '_A') in libs.get(br, ()): sizes.append((inch, asp, stem))
        if sizes: out.append({'name': e['name'], 'brand': br, 'style': style, 'level': e['level'], 'sizes': sizes})
    return out


def neon(db):
    """-> [{name, rgb, level, pulse}] slot 54 (NO NEON first; the PULSE variants animate in the game)."""
    return [{'name': db.name(p), 'rgb': _rgb(db.attributes(p)), 'level': level_of(p), 'pulse': 'PULSE' in db.name(p)} for p in db.parts if p[1] == S_NEON]


def palette(db):
    """-> [{name, rgb}] slot 65 (base colours: rim / neon / vinyl colour picker)."""
    return [{'name': db.name(p), 'rgb': _rgb(db.attributes(p))} for p in db.parts if p[1] == S_PALETTE]


def vinyls(db):
    return {'layers': [db.name(p) for p in db.parts if p[1] == S_VINYL], 'colors': sum(1 for p in db.parts if p[1] == S_VINYL_COL)}


def catalog(gb, car, geo_hashes=None, spoiler_hashes=None, wheel_libs=None, db=None):
    """The tuning catalog of one car from the GLOBALB buffer: {car, type, paints, bodykits, spoilers, rims, neon, palette, vinyls}."""
    import globalb_dump
    if db is None and 0x34603 not in paints._chunks(gb):
        raise NotApplicable('%s has no tuning parts' % car.upper())
    db = db or paints.PartDB(gb)
    cars = [r[:0x20].split(b'\0')[0].decode('latin1') for r in globalb_dump.records(gb)]
    ids = car_type_ids(db, cars)
    car = car.upper()
    if car not in ids: raise NotApplicable('%s has no tuning parts' % car)
    return {'car': car, 'type': ids[car], 'paints': paints.body_paints(gb, db), 'bodykits': bodykits(db, car, ids[car], geo_hashes),
            'spoilers': spoilers(db, spoiler_hashes), 'rims': rims(db, wheel_libs), 'neon': neon(db), 'palette': palette(db), 'vinyls': vinyls(db)}


def library_hashes(install, rel):
    """set of the part hashes (bStringHash of the part name incl. LOD letter) of a GEOMETRY.BIN below CARS/."""
    import ug2geom
    with open(os.path.join(install, 'CARS', *rel.split('/')), 'rb') as fh:
        return {p['hash'] for p in ug2geom.parse(fh.read())}


def wheel_libraries(install):
    d = os.path.join(install, 'CARS', 'WHEELS'); out = {}
    for f in sorted(os.listdir(d)):
        if f.upper().startswith('GEOMETRY_') and f.upper().endswith('.BIN'):
            out[f[9:-4].upper()] = library_hashes(install, 'WHEELS/' + f)
    return out


def summary(cat):
    return {'car': cat['car'], 'type': cat['type'], 'paints': len(cat['paints']), 'bodykits': len(cat['bodykits']), 'spoilers': len(cat['spoilers']),
            'rims': len(cat['rims']), 'rim_sizes': sum(len(r['sizes']) for r in cat['rims']), 'neon': len(cat['neon']), 'palette': len(cat['palette']),
            'vinyl_layers': len(cat['vinyls']['layers'])}


if __name__ == '__main__':
    inst = sys.argv[1]; car = sys.argv[2]
    gb = open(os.path.join(inst, 'GLOBAL', 'GLOBALB.BUN'), 'rb').read()
    import ug2geom
    cg = {p['hash'] for p in ug2geom.parse(open(os.path.join(inst, 'CARS', car.upper(), 'GEOMETRY.BIN'), 'rb').read())}
    cat = catalog(gb, car, cg, library_hashes(inst, 'SPOILER/GEOMETRY.BIN'), wheel_libraries(inst))
    print(json.dumps(summary(cat)))
    if '--json' in sys.argv: print(json.dumps(cat, default=list))


def kit_parts(parts, car, kit):
    """Resolve all three source hashes atomically. Partial kits are not installable.

    Use hashes, not the truncated geometry display names (long car IDs lose _A).
    """
    byhash = {p['hash']: p for p in parts}
    out = []
    for field in ('front', 'rear', 'skirt'):
        stem = kit.get(field)
        part = byhash.get(bhash(stem + '_A')) if stem else None
        if part is None: return None
        out.append(part)
    return out


# nfsu2.tunep.<car>: swappable parts of the stock body. Part-DB slot -> (stem suffix of the DB part hash, geometry suffixes of one option's part set)
SWAP_ALT = {S_HOOD: ('HOOD_LEFT', 'HOOD_RIGHT')}      # hood styles 21..25 (shop category 34) are two pieces: <CAR>_STYLE21_HOOD_LEFT / _RIGHT
SWAP_SLOTS = ((S_HOOD, 'HOOD', ('HOOD',)),
              (S_HEAD, 'HEADLIGHT', ('HEADLIGHT_LEFT', 'HEADLIGHT_RIGHT')),
              (S_TAIL, 'BRAKELIGHT', ('BRAKELIGHT',)),
              (S_BODY, 'BODY', ('BODY', 'DOOR_LEFT', 'DOOR_RIGHT', 'DOOR_PANEL_LEFT', 'DOOR_PANEL_RIGHT', 'DOOR_SILL_LEFT', 'DOOR_SILL_RIGHT')))
SWAP_CATEGORY = {S_HOOD: (11, 34, 75), S_HEAD: (15,), S_TAIL: (14,), S_BODY: (22,)}
K_CARBON = 0x721aff7c


def swap_hashes(car):
    """{slot: [geometry hashes of the stock KIT00 part set]} (not filtered by what the geometry has)."""
    return {slot: [bhash('%s_KIT00_%s_A' % (car, s)) for s in sfx] for slot, _stem, sfx in SWAP_SLOTS}


def part_options(db, car, tid, geo_hashes):
    """Hood / headlight / tail light / widebody options of a car -> {slot: [{name, level, shop, carbon, hashes}]} in database order (stock parts left out:
    the STOCK record is the KIT00 set). hashes = geometry hashes of the whole part set (lights: left + right, widebody: body + doors + panels + sills);
    options whose set is not complete in the car's GEOMETRY.BIN are dropped. level = part byte >> 5 (0..4: the shop level; level_of() masks to 0..3 and would
    fold the level-4 'unique' parts to 0). shop = 0x34a1c category by tools/career.category_of (hood 11, 34 for group 5, 75 carbon; lights 15 / 14; widebody 22).
    A CARBONFIBRE part has no geometry stem of its own: it takes the geometry of the plain option with the same name (minus ' CARBON FIBRE')."""
    import career
    out = {}
    for slot, stem_sfx, sfx in SWAP_SLOTS:
        cands = _stems(car, stem_sfx); rows = []; plain = {}
        for p in db.parts:
            if p[1] != slot or p[3] >> 8 != tid: continue
            a = db.attributes(p)
            carbon = bool(a.get(K_CARBON))
            shop = career.category_of(slot, p[2] & 0x1F, {k: a[k] for k in (K_CARBON, 0xEBB03E66) if k in a})
            if shop not in SWAP_CATEGORY[slot]: raise ValueError('%s slot %d: unexpected shop category %d' % (car, slot, shop))
            if shop != career.SLOT_CATEGORY[slot] and not carbon and not (slot == S_HOOD and shop == 0x22): raise ValueError('shop category %d' % shop)
            stem = cands.get(p[0]); name = db.name(p); level = p[2] >> 5
            hashes = None
            if stem is not None:
                if '_KIT00_' in stem: continue                        # the stock set
                pre = stem[:-len(stem_sfx)]
                hashes = [bhash(pre + s + '_A') for s in sfx]
                if not all(h in geo_hashes for h in hashes) and slot in SWAP_ALT:
                    hashes = [bhash(pre + s + '_A') for s in SWAP_ALT[slot]]
                if not all(h in geo_hashes for h in hashes): continue
                plain[(name, level)] = hashes
            rows.append((name, level, shop, carbon, hashes))
        opts = []; seen = set()
        for name, level, shop, carbon, hashes in rows:
            if hashes is None:
                base = name[:-len(' CARBON FIBRE')] if name.endswith(' CARBON FIBRE') else name
                hashes = plain.get((base, level))
                if hashes is None: continue
            if (name, level, shop) in seen: continue
            seen.add((name, level, shop))
            opts.append({'name': name, 'level': level, 'shop': shop, 'carbon': carbon, 'hashes': hashes})
        out[slot] = opts
    return out
