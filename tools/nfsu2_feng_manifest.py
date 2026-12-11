#!/usr/bin/env python3
"""Generate GSVR/feng-manifest.json (controller + state bindings) for the original NFSU2 FEng menus.

python3 tools/nfsu2_feng_manifest.py <install root> [--out <install>/GSVR/feng-manifest.json] [--report report.json]

The manifest carries no game text or pixels: only package names, element GUIDs, label/texture *hashes*,
geometry numbers derived from the FNG objects and the navigation graph. The converter resolves the hashes
against the owner's language tables (EN, DE; JA only when that table holds strings) at build time.

Why a generator and not a hand-written file: the original code-driven menus (IconScroller) place their option
icons, title and fades at run time. Evidence (reconstructed sources under nfs_refs/nfsu2-gcpc/port/game/frontend):
  MainMenu.cpp UIMain::Setup          option name/header hashes, order, initial position (last button, default 2)
  CareerCrib.cpp uiCareerCrib::Setup  garage options (world map only when career stage > 1), direct-act flags
  QRModeSelect.cpp UIQRModeSelect     race-mode options of the quick-race path (single player: 6 modes + free run)
  IconScroller.cpp                    PositionOption/ClipEdges/thumbnail_scale: spacing 40, unselected scale 0.8,
                                      strip width 480, fade at the strip edges, OPTION_MASTER hidden, header string
                                      ICON_TITLE = focused option's header hash, locked options are not selectable.
The generator replays that layout for every focus position and writes the snapshots as manifest states.
"""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nfsu2_feng as F
import nfsu2_feng_nav as NAV

CONTAINERS = ['FRONTEND/FrontB.lzc', 'GLOBAL/GLOBALB.BUN', 'GLOBAL/InGameRace.bun']
TEXTURES = ['FRONTEND/FrontB.lzc', 'GLOBAL/GlobalB.lzc', 'GLOBAL/GLOBALA.BUN', 'LANGUAGES/LanguageTextures.bin',
            'GLOBAL/InGameCommon.lzc']
LANGS = {'EN': ('English', 'cp1252'), 'DE': ('German', 'cp1252'), 'JA': ('Japanese', 'cp932')}

PLAYER_LABEL = 0xD87133BC           # "Player 1" (UI_Main resolves PLAYER_NAME to this label)
SPACING, UNSELECTED, STRIP = 40.0, 0.8, 480.0

# (texture/name hash, header hash, selectable, node) - node: dict(target?, mode?, action?)
MAIN = [
    (0x03704F3D, 0x5E7E1192, True, dict(target='UI_CareerCrib.fng')),                   # Career -> garage
    (0x4E6FBB02, 0x24909FD7, True, dict(target='UI_QRModeSelect.fng', mode='push')),   # Quick Race
    (0x771849A5, 0x7B63FF85, False, None),                                              # Online: not in VRChat
    (0xD13A2E66, 0x7294434C, False, None),                                              # LAN/split screen
    (0xB0C46023, 0xA53039A3, False, None),                                              # Customize / car select
    (0x6B303856, 0xBCB18F38, False, None),                                              # Profile manager
    (0x3058FE37, 0xED1F0B2C, False, None),                                              # Options
]
CRIB = [
    (0xA230CD88, 0x194EFA7A, True, dict(action='free_roam')),                           # Return to Explore Mode (direct)
    (0x22F2CEAB, 0x9C07CA52, True, dict(target='UI_CareerWorldMap.fng', mode='push')),  # World Map (stage > 1)
    (0xA964095B, 0x451879E2, False, None),                                              # Car Select
    (0x511F9D75, 0xABB24BBC, True, dict(action='tuning_panel')),                          # Change Parts -> our own tuning panel (GsvrNfsTunePanel), back returns to this garage
    (0x7A9B397A, 0x8513F2C0, True, dict(action='drive')),                               # Performance Tuning / Dyno = test drive
    (0x49D2E3DE, 0xCE62C0BF, False, None),                                              # View Rewards
    (0x8ADA6FD4, 0x03EC7395, False, None),                                              # Save
    (0xFC39853F, 0x046E7D84, True, dict(target='UI_Main.fng')),                         # Back to Main Menu
]
MODES = [
    (0xE9638D3E, 0x93FDEE74, True, dict(action='drive')),                               # Circuit
    (0x2521E5EB, 0xDCB9F861, True, dict(action='drive')),                               # Sprint
    (0xAAAB31E9, 0x35102EDF, True, dict(action='drive')),                               # Drag
    (0x00119144, 0xD7162CFA, True, dict(action='drive')),                               # Drift
    (0x91703AEF, 0x30DA61E1, True, dict(action='drive')),                               # Street X (ShortTrack)
    (0x3F6495C5, 0xC786C4E7, True, dict(action='drive')),                               # URL
    (0x713D99C1, 0x6F2421B7, True, dict(action='free_roam')),                           # Free run
]
SCROLLERS = {
    'UI_Main.fng': dict(options=MAIN, initial=2, role='main', title_extra=None, back=None),
    'UI_CareerCrib.fng': dict(options=CRIB, initial=1, role='garage', back='UI_Main.fng'),
    'UI_QRModeSelect.fng': dict(options=MODES, initial=1, role='race_setup', back='UI_Main.fng'),
}
ROLE_OF = {'UI_CareerWorldMap.fng': 'career_map', 'UI_CareerCarLot.fng': 'shop', 'UI_PostRaceResults.fng': 'results'}
# FNG default texts whose label is absent from the tables; closest real table entry (EN 'Event Status' / DE 'Event-Status:')
LABEL_FIXES = {'Race Status:': 0xED8CA191}
HIT = {'UI_CareerCarLot.fng': [98, 63, 128, 64], 'UI_CareerWorldMap.fng': [56, 60, 488, 38]}
ORDER = ['UI_Main.fng', 'UI_CareerCrib.fng', 'UI_CareerWorldMap.fng', 'UI_CareerCarLot.fng', 'UI_QRModeSelect.fng',
         'UI_PostRaceResults.fng']


def load(root):
    root = Path(root)
    pkgs = {}
    for c in CONTAINERS:
        for name, raw in F.packages((root/c).read_bytes()):
            pkgs.setdefault(name, raw)
    return pkgs


def tables(root):
    out = {}
    for lang, (stem, enc) in LANGS.items():
        out[lang] = F.string_table((Path(root)/'LANGUAGES'/(stem+'.bin')).read_bytes(), enc)
    return out


def hx(v):
    return '%08x' % v


def objects_by_hash(pk):
    return {o.get('hash'): o for o in pk['objects'] if 'guid' in o}


def scroller_states(pk, spec):
    """-> (focus -> element overrides). Replays IconScroller::PositionOption for each selectable focus."""
    byhash = objects_by_hash(pk)
    master = byhash[F.fehash('OPTION_MASTER')]
    fr = F.frames(pk)
    cx, cy = fr[master['guid']]['pos']
    options = spec['options']
    opts = []
    for i, (tex, header, selectable, node) in enumerate(options):
        o = byhash.get(F.fehash('OPTION_%d' % (i+1)))
        if o is None:
            raise ValueError('package has no OPTION_%d' % (i+1))
        st = F.init_state(o)
        opts.append(dict(guid=str(o['guid']), w=st['size'][0], h=st['size'][1], tex=tex, header=header,
                         selectable=selectable, node=node))
    offset = 0.0
    for o in opts:
        o['offset'] = offset
        offset += SPACING + o['w']
    title = next(o for o in pk['objects'] if o.get('hash') == F.fehash('ICON_TITLE'))
    states = {}
    for k, cur in enumerate(opts):
        if not cur['selectable']:
            continue
        els = {str(master['guid']): dict(visible=False)}
        for hidden in ('LOCK_MASTER', 'BUTTON_MASTER'):      # UpdateIconOverlay: HIDE unless the option shows a lock / fades a button in
            if F.fehash(hidden) in byhash:
                els[str(byhash[F.fehash(hidden)]['guid'])] = dict(visible=False)
        for number, hide in ((1, k == 0), (2, k == len(opts)-1)):        # IconScroller::UpdateArrows: first/last option
            arrow = byhash.get(F.fehash('SCROLLBAR_ARROW_%d' % number))
            if arrow is not None and hide:
                els[str(arrow['guid'])] = dict(visible=False)
        for o in opts:
            x = -cur['offset'] + o['offset'] + cx
            half = STRIP*.5
            visible = (cx-half) <= x <= (cx+half)
            w, h = o['w'], o['h']
            if o is not cur:
                w, h = w*UNSELECTED, h*UNSELECTED
            # thumbnail_scale: linear fade over one (shrunk) icon width at both strip edges
            sw = o['w']*UNSELECTED
            left, right = cx-half, cx+half
            if x < left or x > right: fade = 0.0
            elif x < left+sw: fade = (x-left)/sw
            elif x > right-sw: fade = (right-x)/sw
            else: fade = 1.0
            alpha = (255 if o['selectable'] else 150)*fade
            els[o['guid']] = dict(visible=bool(visible and alpha >= 1), rect=[round(x-w/2, 3), round(cy-h/2, 3), round(w, 3), round(h, 3)],
                                  texture_hash=o['tex'], rgba=[255, 255, 255, int(round(alpha))], uv=[0, 0, 1, 1])
        els[str(title['guid'])] = dict(label=hx(spec.get('title', cur['header'])))
        states[k] = els
    return opts, states


def en_index(strings):
    idx = {}
    for h, s in strings['EN'].items():
        idx.setdefault(s.strip(), []).append(h)
    return idx


def common_text_rules(pk, lay_elements, strings, idx, hidden_note):
    """Generic bindings for text the original fills from code or glyph tables."""
    rules = {}
    for e in lay_elements:
        if e['type'] != 'string' or e['alpha_effective'] <= 0 or e['hidden_offscreen']:
            continue
        found = e['label_hash'] != '00000000' and int(e['label_hash'], 16) in strings['EN']
        if found:
            continue
        g, text = str(e['guid']), e['text_default']
        t = text.strip()
        if t in LABEL_FIXES:
            rules[g] = dict(label=hx(LABEL_FIXES[t]))
        elif t.startswith('$JOY_'):
            rules[g] = dict(visible=False)                     # controller glyph token: no glyph source in a pack
            hidden_note.append((g, 'controller glyph token', t))
        elif t == 'PLAYER NAME':
            rules[g] = dict(label=hx(PLAYER_LABEL))
        elif t.startswith('$99'):
            rules[g] = dict(visible=False)                     # cash cycles with the name in the original; live value needs the host
            hidden_note.append((g, 'live cash value', t))
        elif t == 'Option title':
            pass                                                # replaced by the scroller header
        else:
            hits = idx.get(t, [])
            if hits and (e['label_hash'] != '9588bd38' or t.endswith(':')):
                rules[g] = dict(label=hx(hits[0]))              # same English text in the table -> localise through it
            elif e['label_hash'] != '9588bd38':
                rules[g] = dict(resolved=True)                  # the original draws the FNG's own default text
                hidden_note.append((g, 'FNG default text kept (label absent from the language table)', t))
            else:
                rules[g] = dict(visible=False)
                hidden_note.append((g, 'dynamic text filled by game code', t))
    return rules


def build(root):
    root = Path(root)
    pkgs = load(root)
    strings = tables(root)
    idx = en_index(strings)
    langs = [l for l in LANGS if sum(1 for v in strings[l].values() if v) > 100]
    manifest = dict(
        packages=['../'+c for c in CONTAINERS],
        textures=['../'+t for t in TEXTURES if (root/t).exists()],
        screens=ORDER, states=[], annotations={},
        languages={l: dict(strings='../LANGUAGES/%s.bin' % LANGS[l][0], encoding=LANGS[l][1],
                           fonts=['../GLOBAL/GLOBALA.BUN', '../LANGUAGES/%s.bin' % LANGS[l][0]]) for l in langs},
        notes=['hashes only; strings/textures resolved from the owner install at build time',
               'languages without strings in this install are omitted: the host keeps the existing menus for them'])
    report = dict(hidden=[], locked=[], languages=langs)
    for name in ORDER:
        pk = F.parse_package(pkgs[name])
        lay = F.layout(pk, strings['EN'])
        notes = []
        ann = dict(elements={}, role=ROLE_OF.get(name) or SCROLLERS[name]['role'])
        ann['elements'].update(common_text_rules(pk, lay['elements'], strings, idx, notes))
        report['hidden'] += [(name,)+n for n in notes]
        if name in SCROLLERS:
            spec = SCROLLERS[name]
            opts, states = scroller_states(pk, spec)
            sel = [i for i, o in enumerate(opts) if o['selectable']]
            first = spec['initial']-1
            if first not in states:
                raise ValueError('initial option is not selectable')
            ann['elements'].update(states[first])
            nodes = {}
            for pos, i in enumerate(sel):
                o = opts[i]
                n = dict(view=name+'#%d' % i, remember=True)
                n['left'] = opts[sel[pos-1]]['guid'] if pos > 0 else None
                n['right'] = opts[sel[pos+1]]['guid'] if pos+1 < len(sel) else None
                n['up'] = n['down'] = None
                n.update(o['node'] or {})
                nodes[o['guid']] = n
            base = ann['elements']
            # hit rectangles: visible in the focus snapshot -> its box; others are parked 1px (keyboard/stick only)
            parked = 0
            for g, n in nodes.items():
                el = base.get(g, {})
                if el.get('visible') and el.get('rect'):
                    n['rect'] = el['rect']
                else:
                    n['rect'] = [parked, 0, 1, 1]; parked += 1
            ann['navigation'] = dict(evidence='IconScroller.cpp PositionOption/SetSelection; %s Setup (option order, locked = not selectable)' % name,
                                     initial=opts[first]['guid'], back=spec['back'], remember=True, nodes=nodes, wrap=0, unresolved=[],
                                     surface=0)
            for i in sel:
                manifest['states'].append(dict(name=name+'#%d' % i, package=name))
                manifest['annotations'][name+'#%d' % i] = dict(elements=dict(ann['elements'], **states[i]), role='none')
            report['locked'] += [(name, i, hx(o['tex'])) for i, o in enumerate(opts) if not o['selectable']]
        else:
            if name == 'UI_CareerCarLot.fng':
                # car thumbnails are filled by the car-lot code (no static content); keep the frame, stats and arrows
                byh = objects_by_hash(pk)
                for g in ('903876', '903879'):
                    ann['elements'][g] = dict(visible=False)
            nav = NAV.decode(pk)
            node_ids = list(nav['nodes'])
            if name == 'UI_PostRaceResults.fng':
                node_ids = ['912226']        # 'Next'; the six result rows are code-filled display rows
            if len(node_ids) != 1:
                raise ValueError(name+': expected a single selection node')
            ident = node_ids[0]
            target, action = {'UI_CareerWorldMap.fng': ('UI_QRModeSelect.fng', None),
                              'UI_CareerCarLot.fng': ('UI_CareerCrib.fng', None),
                              'UI_PostRaceResults.fng': ('UI_CareerCrib.fng', None)}.get(name, (None, None))
            ann['navigation'] = dict(evidence=NAV.EVIDENCE+'; single button, accept binding by the host', initial=ident,
                                     back={'UI_CareerWorldMap.fng': 'UI_CareerCrib.fng', 'UI_CareerCarLot.fng': 'UI_CareerCrib.fng',
                                           'UI_PostRaceResults.fng': 'UI_CareerCrib.fng'}[name],
                                     remember=False, wrap=0, unresolved=[], surface=0,
                                     nodes={ident: dict(left=None, right=None, up=None, down=None, target=target, mode='push',
                                                        rect=HIT.get(name))})
        manifest['annotations'][name] = ann
    return manifest, report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('root')
    ap.add_argument('--out')
    ap.add_argument('--report')
    a = ap.parse_args()
    manifest, report = build(a.root)
    out = Path(a.out) if a.out else Path(a.root)/'GSVR'/'feng-manifest.json'
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, indent=1), encoding='utf8')
    if a.report:
        Path(a.report).write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding='utf8')
    print('wrote', out, 'screens', len(manifest['screens']), 'states', len(manifest['states']), 'languages', report['languages'])


if __name__ == '__main__':
    main()
