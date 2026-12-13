#!/usr/bin/env python3
"""NFSU2 career pack for the GSVR world (companion spec nfsu2.career.all, lane career phase 2). Compact JSON built at companion time from the owner's
install with tools/career.py (the game data is never in git). Stdlib only.

usage: nfsu2_career.py build all --game-root <install> --out <file>       (same argv shape as tools/nfsu2_pack.py build)

Pack (JSON object, `career` = 1): hash (checksum of the event name table, guards saves), tg (6 x [regular, sponsor, url, covers] stage targets), close (6 closing
event indices, -1 none), ev [{n, k (0 circuit 1 sprint 2 streetx 3 url 4 drag 5 drift), c (1 sponsor 2 url 3 regular, 0 script), s stage, p prize, r [catalogue
track ids]}], cars [{c lower-case car id, e event index that unlocks it}] (cars not listed are free), deals [{n, s stage, pay, cash}], shops [{n, room, ms min
stage}], cats [{c category (1..10 = performance unlock rules of the packages, 11.. visual parts), l label, pts[3], pr[3], u[3 x [type, a, b]]}] (unlock type 0 never 1 shop (a = shop index) 2/3/4 regular / url / sponsor wins in stage
a >= b, 6 always), packs [{g group, l level, cat, n parts, t total price}], disc [90, 80, megalow shop index], star 500."""
import json, os, struct, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import career
from ug2geom import bhash

VERSION = 1
KIND_CODE = {v: k for k, v in career.KIND.items()}
CLASS_CODE = {'sponsor': 1, 'url': 2, 'regular': 3}
UNLOCK_CODE = {'never': 0, 'shop': 1, 'regular_wins': 2, 'url_wins': 3, 'sponsor_wins': 4, 'always': 6}
LABELS = {11: 'HOOD', 12: 'SPOILER', 13: 'RIMS', 14: 'TAIL LIGHTS', 15: 'HEADLIGHTS', 16: 'SIDE SKIRTS', 17: 'REAR BUMPER', 18: 'FRONT BUMPER', 22: 'WIDEBODY',
          33: 'SPINNER RIMS', 37: 'PAINT GLOSS', 38: 'PAINT METALLIC', 39: 'PAINT PEARL', 76: 'DECALS', 25: 'NEON', 26: 'NEON', 27: 'NEON', 28: 'NEON',
          85: 'CARBON', 86: 'CARBON'}
for _c in range(41, 69): LABELS[_c] = 'VINYL %d' % (_c - 40)
for _c in range(77, 85): LABELS[_c] = 'COLOUR %d' % (_c - 76)


def table_hash(names):
    h = 17
    for s in names:
        for ch in s: h = (h * 31 + ord(ch)) & 0x7FFFFFFF
        h = (h * 31 + 1) & 0x7FFFFFFF
    return h


# requirement byte (REQ_KIND, INFERRED) -> pack event kind code (0 circuit 1 sprint 2 streetx 3 url 4 drag 5 drift)
REQ_TO_KIND = {1: 0, 2: 5, 3: 4, 4: 1, 5: 2}
SMS_DELIVER = {'regular_wins', 'url_wins', 'sponsor_wins', 'event_won', 'dvd', 'magazine', 'value'}   # trigger kinds the world can evaluate (docs/career.md 1b row 7)


def fehash(s):
    """bStringHash with the UPPER-case script spelling as in tools/nfsu2_feng.py: h = h * 33 + c, seed 0xFFFFFFFF."""
    h = 0xFFFFFFFF
    for c in s.encode('latin1'): h = (h * 33 + c) & 0xFFFFFFFF
    return h


def lang_table(buf):
    """LANGUAGES/<lang>.bin chunk 0x39000 -> {label hash: text} (same layout as nfsu2_feng.string_table, stdlib only)."""
    for _d, off, cid, size, _k in career.walk(buf):
        if cid != 0x39000: continue
        bo = off + 8; _x, n, ho, so = struct.unpack_from('<4I', buf, bo); out = {}
        for i in range(n):
            h, o = struct.unpack_from('<II', buf, bo + ho + i * 8)
            a = bo + so + o; e = buf.index(b'\0', a); out[h] = buf[a:e].decode('cp1252', 'replace').replace('^', '\n')
        return out
    return {}


def load_langs(root):
    """{'en': table, 'de': table} of the owner's LANGUAGES folder (missing file = empty table, texts then stay '')."""
    out = {}
    for code, fn in (('en', 'English.bin'), ('de', 'German.bin')):
        try: out[code] = lang_table(open(career._find(root, 'LANGUAGES/' + fn), 'rb').read())
        except (OSError, ValueError, struct.error, TypeError): out[code] = {}
    return out


def extras(res, langs, idx):
    """additive pack sections (old readers ignore them): start, spons, covers, mags, sms. langs = load_langs() ({} in tests)."""
    def tx(key, code):
        return langs.get(code, {}).get(fehash(key), '')
    st = res.get('start') or {}
    out = {'start': {'cash': st.get('cash', 0), 'stage': st.get('stage', 0), 'free': [c.lower() for c in st.get('free_cars', [])]}}
    sp = [[] for _ in range(6)]
    for stg in res['stages']:
        for o in stg.get('offers', []):
            sp[stg['index']].append({'n': o['name'], 'en': tx('SPONSOR_' + o['name'], 'en') or o['name'], 'de': tx('SPONSOR_' + o['name'], 'de') or o['name'], 'cash': o['signing_bonus'],
                                     'pay': o['race_payout'], 'b': o['bonus'], 'rq': [REQ_TO_KIND.get(k, -1) for k in o['requirement_bytes']]})
    out['spons'] = sp
    cov = [{'n': d['name'], 's': d['stage'], 'k': 0 if d['kind'] == 'dvd' else 1, 'cash': d['cash'], 'rq': 1 if d['required'] else 0} for d in res['dvds']]
    cidx = {d['name']: i for i, d in enumerate(res['dvds'])}
    out['covers'] = cov
    mags = []
    for m in res['magazines']:
        mags.append({'n': m['item'], 's': m['stage'], 't': m['threshold'], 'u': m['type'], 'c': cidx.get(m['item'], -1), 'sms': m['sms']})
    out['mags'] = mags
    midx = {m['sms']: i for i, m in enumerate(mags)}
    dvd_nums = [i for i, d in enumerate(res['dvds']) if d['kind'] == 'dvd']
    sms = []
    for r in res['sms']:
        e = {'i': r['sms'], 't': r['trigger_id'], 'en': tx(r['sms'] + '_BODY', 'en'), 'de': tx(r['sms'] + '_BODY', 'de')}
        if r['trigger'] in ('regular_wins', 'url_wins', 'sponsor_wins'): e['st'], e['n'] = r['stage'], r['count']
        elif r['trigger'] == 'event_won': e['e'] = idx.get(r['value'], -1)
        elif r['trigger'] == 'dvd': e['d'] = dvd_nums[r['value'] - 1] if 1 <= r['value'] <= len(dvd_nums) else -1
        elif r['trigger'] == 'magazine': e['m'] = midx.get(r['sms'], -1)
        elif r['trigger'] == 'value': e['v'] = r['value']
        e['ok'] = 1 if r['trigger'] in SMS_DELIVER and not (r['trigger'] == 'event_won' and e.get('e', -1) < 0) else 0
        if not e['ok']: e['en'] = e['de'] = ''                       # texts only for messages the world can deliver (pack size)
        sms.append(e)
    out['sms'] = sms
    return out


def compact(res, langs=None):
    """career.read_career() result -> the pack dict."""
    ev = res['events']
    idx = {e['name']: i for i, e in enumerate(ev)}
    shops = [{'n': s['name'], 'room': s['room'], 'ms': (s['raw'] >> 8) & 0xFF} for s in res['shops']]
    sidx = {s['n']: i for i, s in enumerate(shops)}
    cats = []
    for u in res['part_unlocks']:
        lv = u['levels']
        row = {'c': u['category'], 'l': LABELS.get(u['category'], 'PART %d' % u['category']), 'pts': [x['points'] or 0 for x in lv], 'pr': [x['price'] if x['price'] is not None else -1 for x in lv], 'u': []}
        for x in lv:
            k = x['unlock']; t = UNLOCK_CODE.get(k['type'], 0)
            if t == 1: row['u'].append([1, sidx.get(k.get('shop'), -1), 0])
            elif t in (2, 3, 4): row['u'].append([t, k['stage'], k['count']])
            else: row['u'].append([t, 0, 0])
        cats.append(row)
    deals = []
    for st in res['stages']:
        for sp in st['sponsors']:
            for d in res['sponsor_deals']:
                if d['sponsor'] == sp: deals.append({'n': sp, 's': st['index'], 'pay': d['race_payout'], 'cash': d['cash']})
    cars = [{'c': c['car'].lower(), 'e': idx.get(c['event'], -1)} for c in res['car_unlocks'] if c['event']]
    out = {'career': 1, 'v': VERSION, 'hash': table_hash([e['name'] for e in ev]), 'tg': res['rules']['stage_targets'],
           'close': [idx.get(s['closing_event'], -1) for s in res['stages']],
           'ev': [{'n': e['name'], 'k': KIND_CODE.get(e['kind'], 0), 'c': CLASS_CODE.get(e['class'], 0), 's': e['stage'], 'p': e['prize'], 'r': [r['track'] for r in e['races']]} for e in ev],
           'cars': cars, 'deals': deals, 'shops': shops, 'cats': cats,
           'packs': [{'g': p['group_id'], 'l': p['level'], 'cat': p['category'], 'n': len(p['parts']), 't': p['price']} for p in res['perf_packages']],
           'groups': [g.upper() for g in career.PERF_GROUPS],
           'disc': [res['rules']['package_discount_pct'], res['rules']['package_discount_megalow_pct'], sidx.get(res['rules']['megalow_shop'], -1)], 'star': 500}
    if 'dvds' in res and 'sms' in res and 'magazines' in res:        # additive sections after every old key (old worlds and the companion validator ignore them)
        ehash = {career.bhash(e['name']) & 0xFFFFFFFF: i for i, e in enumerate(ev)}
        out.update(extras(res, langs or {}, ehash))
    return out


def build(root, out_path):
    career.price_table = lambda *a, **k: []                  # per-part DB prices are not needed here (category prices are)
    g = open(career._find(root, 'GLOBAL/GLOBALB.BUN'), 'rb').read()
    res = career.read_career(g)
    try:
        res['start'] = career.start_state(career.car_names(g), res['car_unlocks'])
    except (KeyError, TypeError): pass
    pack = compact(res, load_langs(root))
    if len(pack['ev']) < 100 or len(pack['cats']) < 50: raise SystemExit('career tables look wrong (wrong game version?)')
    with open(out_path, 'w') as f: json.dump(pack, f, separators=(',', ':'))
    return pack


def main(argv):
    if len(argv) < 3 or argv[0] != 'build' or argv[1] != 'all' or '--game-root' not in argv or '--out' not in argv:
        print(__doc__.split('\n')[-1][:0] + 'usage: nfsu2_career.py build all --game-root <install> --out <file>'); return 2
    p = build(argv[argv.index('--game-root') + 1], argv[argv.index('--out') + 1])
    print('career pack: %d events, %d cars, %d categories, %d packages' % (len(p['ev']), len(p['cars']), len(p['cats']), len(p['packs'])))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
