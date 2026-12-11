#!/usr/bin/env python3
"""Decode FEng response programs and button maps without shipping game data.

navigation <container...> --out /tmp/navigation.json
Source contracts and unresolved code-driven menus: docs/nfsu2_feng_navigation.md.
"""
import argparse
import json
import math
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nfsu2_feng as F

DIRECTIONS = {'up': (0, -1, 0x72619778), 'right': (1, 0, 0xB5971BF1),
              'down': (0, 1, 0x911C0A4B), 'left': (-1, 0, 0x9120409E)}
ACCEPT, BACK = 0x0C407210, 0x911AB364
SELECT, DESELECT, SET_BUTTON = 0xABC08912, 0x55D1E635, 0x1B3909AA
OPCODES = {0: 'script', 1: 'message', 2: 'game_message', 3: 'special_message',
           0x100: 'focus', 0x101: 'input', 0x102: 'remember', 0x103: 'recall',
           0x104: 'suppress_auto_move', 0x105: 'transfer_arg', 0x106: 'transfer_all',
           0x107: 'release_arg', 0x108: 'release_all', 0x200: 'switch',
           0x201: 'push', 0x202: 'push_per_player', 0x203: 'pop', 0x204: 'push_no_input',
           0x2C0: 'mark_package', 0x2C1: 'recall_package', 0x2C2: 'clear_markers',
           0x300: 'if_script_equal', 0x301: 'if_script_not_equal', 0x500: 'else', 0x501: 'endif'}
EVIDENCE = 'PC FEPackageReader 54D1D0/5184E0; FEngine 52C7C0; FEButtonMap 5189E0/504BB0'


def controller_contract(pk, career_stage=None):
    """Code-created IconScroller options, not the reversed FNG placeholder order.
    Facts from local reconstructed MainMenu/CareerCrib/IconScroller sources.
    Callback names describe outstanding host work; they are NOT executable events.
    """
    name = pk.get('name')
    if name == 'UI_Main.fng':
        options = [('career', 'UI_StartCareer.fng', False), ('quick_race', None, False),
                   ('online', None, False), ('lan', 'UI_PC_LAN_ServerSelect.fng', True),
                   ('car_select', 'UI_QRCarSelect.fng', False), ('profile', 'UI_ProfileManager.fng', True),
                   ('options', 'UI_OptionsMain.fng', False)]
        initial = 2  # SetInitialPos is one-based; 0 means the first option.
        source = 'MainMenu.cpp UIMain::Setup/MMReact; IconScroller.cpp SetInitialPos'
    elif name == 'UI_CareerCrib.fng':
        options = [('enter_gameplay_confirmation', None, True)]
        if career_stage is None or career_stage > 1:
            options.append(('world_map', 'UI_CareerWorldMap.fng', False))
        options += [('car_select', 'UI_CareerCarSelect.fng', False), ('change_parts', None, False),
                    ('test_track_confirmation', None, True), ('rewards', 'UI_CribRewardOptionsMain.fng', False),
                    ('save', None, False), ('back_to_main_confirmation', None, True)]
        initial, source = 0, 'CareerCrib.cpp uiCareerCrib::Setup/CCReact; IconScroller.cpp SetInitialPos'
    else:
        return None
    by_hash = {o.get('hash'): o.get('guid') for o in pk['objects']}
    entries = []
    for i, (action, target, direct) in enumerate(options):
        entry = dict(action=action, target=target, direct=direct, placeholder_hash=F.fehash('OPTION_%d' % (i+1)))
        entry['guid'] = by_hash.get(entry['placeholder_hash'])
        if name == 'UI_CareerCrib.fng' and action == 'world_map':
            entry['condition'] = 'career_stage > 1'
        entries.append(entry)
    return dict(evidence=source, options=entries, initial_position=initial, remember=True,
                horizontal=True, wrap=False, skips_locked=True,
                state_resolved=name != 'UI_CareerCrib.fng' or career_stage is not None,
                deferred_accept_message=0xE1FDE1D1,
                out_events=[dict(object=o.get('guid'), message=e[0], target=e[1], time=e[2])
                            for o in pk['objects'] for s in o.get('scripts', [])
                            if s.get('hash') == 0xDE6EFF34 for e in s.get('events', [])])


def f32(n):
    return struct.unpack('<f', struct.pack('<f', n))[0]


def neighbour(buttons, current, direction, wrap=0):
    """PC 5189E0: angular penalty + distance, 60 degree cone, five wrap passes.
    Button-table order only breaks equal scores. Disabled 0x04000000 candidates
    are skipped. Coordinates are ObjData positions, NOT rendered bounding boxes.
    Caller must resolve a nonzero render context before using this rule.
    """
    if wrap not in (0, 1, 2, 3):
        raise ValueError('invalid wrap mask')
    source = next(b for b in buttons if b['id'] == current)
    vx, vy, _ = DIRECTIONS[direction]
    best, result = f32(1e30), None
    for ox, oy, mask in ((0, 0, 3), (640, 0, 1), (-640, 0, 1), (0, 480, 2), (0, -480, 2)):
        if (ox or oy) and not wrap & mask:
            continue
        x, y = f32(source['position'][0]+ox), f32(source['position'][1]+oy)
        for b in buttons:
            if b['id'] == current or b.get('flags', 0) & 0x04000000:
                continue
            dx, dy = b['position'][0]-x, b['position'][1]-y
            distance = math.hypot(dx, dy)
            if distance < f32(.0001):
                continue
            fd = f32(distance)
            dot = f32(dx/fd)*vx + dy/fd*vy
            if dot >= 0:
                dot *= dot
            score = (1-dot)*200+fd if dot >= .25 else 1500
            if score < best:
                best, result = f32(score), b['id']
    return result if best < 1500 else None


def branch_targets(responses):
    """Validate structured conditions and return false/else jump destinations."""
    stack, jumps = [], {}
    for i, r in enumerate(responses):
        op = r['type']
        if op in (0x300, 0x301):
            stack.append([i, None])
        elif op == 0x500:
            if not stack or stack[-1][1] is not None:
                raise ValueError('unmatched/duplicate response else')
            start, _ = stack[-1]
            jumps[start] = i+1
            stack[-1][1] = i
        elif op == 0x501:
            if not stack:
                raise ValueError('unmatched response endif')
            start, alternate = stack.pop()
            jumps[alternate if alternate is not None else start] = i+1
    if stack:
        raise ValueError('unterminated response condition')
    return jumps


def response_program(messages):
    result = []
    for msg in messages:
        jumps = branch_targets(msg['responses'])
        rows = []
        for i, r in enumerate(msg['responses']):
            row = dict(r, op=OPCODES.get(r['type'], 'unknown'))
            if i in jumps:
                row['jump'] = jumps[i]
            rows.append(row)
        result.append(dict(message=msg['message'], instructions=rows, unknown=msg.get('unknown', [])))
    return result


def effects(pk, guid, message, current_scripts=None, budget=256):
    """Resolve one response program's ordered effects, following message links.
    Scrp tracks/events are referenced with their original times, not flattened into
    an immediate screen switch. Host/game notifications stay explicit. This is a
    static trace, not an animation interpreter; conditions need a known script.
    """
    objects = {o['guid']: o for o in pk['objects'] if 'guid' in o}
    active = dict(current_scripts or {})
    result, queue = [], [(guid, message)]
    while queue:
        if budget <= 0:
            raise ValueError('cyclic or excessive FEng message dispatch')
        budget -= 1
        owner, msgid = queue.pop(0)
        obj = objects.get(owner)
        msgs = pk.get('responses', []) if owner is None else obj.get('responses', []) if obj else []
        program = next((p for p in response_program(msgs) if p['message'] == msgid), None)
        if program is None:
            continue
        if program['unknown']:
            result.append(dict(type=-1, op='unresolved_tags', object=owner, message=msgid))
        rows = program['instructions']
        i = 0
        while i < len(rows):
            budget -= 1
            if budget < 0:
                raise ValueError('excessive FEng response program')
            r = rows[i]; op, param = r['type'], r['param']
            if op in (0x300, 0x301):
                if owner not in active:
                    result.append(dict(type=op, op='conditional', object=owner, message=msgid, program=rows[i:]))
                    break
                passes = active[owner] == param if op == 0x300 else active[owner] != param
                i = i+1 if passes else r['jump']
                continue
            if op == 0x500:
                i = r['jump']; continue
            i += 1
            if op == 0x501:
                continue
            effect = dict(r, object=owner, message=msgid)
            if op == 0:
                script = next((s for s in obj.get('scripts', []) if s.get('hash') == param), None) if obj else None
                if script is None:
                    effect['op'] = 'missing_script'
                else:
                    active[owner] = param
                    effect['script'] = script
            elif op == 1:
                target = r['extra']
                if target == 0xFFFFFFFF:
                    effect['op'] = 'game_message'
                elif target == 0xFFFFFFFC or target == 0:
                    # null recipient from an unresolved GUID broadcasts; -4 = this package.
                    if target == 0:
                        effect['op'] = 'broadcast_message'
                    queue.append((None, param))
                    for entry in pk.get('targets', []):
                        if entry['message'] == param:
                            queue.extend((g, param) for g in entry['objects'] if g in objects)
                elif target in objects:
                    queue.append((target, param))
                else:
                    effect['op'] = 'unresolved_target'
            result.append(effect)
    return result


def decode(pk, wrap=0, career_stage=None):
    """A per-screen navigation table plus complete response/script evidence.
    Code-driven icon lists are intentionally marked unresolved, not sorted by GUID.
    """
    buttons = [dict(id=str(o['guid']), flags=o.get('flags', 0),
                    position=F.init_state(o).get('position', [0, 0, 0])[:2])
               for o in pk['objects'] if o.get('flags', 0) & 0x10000000]
    objects = {str(o['guid']): o for o in pk['objects'] if 'guid' in o}
    nodes, unresolved = {}, []
    if pk.get('buttons') is not None and pk['buttons'] != len(buttons):
        unresolved.append('Butn count differs from local objects (library expansion required)')
    for b in buttons:
        o = objects[b['id']]
        node = dict(enabled=not bool(b['flags'] & 0x04000000), effects={})
        for direction, (_, _, message) in DIRECTIONS.items():
            rows = effects(pk, o['guid'], message)
            node['effects'][direction] = rows
            suppress = b['flags'] & 0x80000 or any(r['type'] == 0x104 for r in rows)
            node[direction] = None if suppress else neighbour(buttons, b['id'], direction, wrap)
            # Explicit focus responses occur after geometric selection in the message queue.
            focus = [r for r in rows if r['type'] == 0x100]
            if focus:
                node[direction] = str(focus[-1]['param']) if focus[-1]['param'] else None
        node['effects']['accept'] = effects(pk, o['guid'], ACCEPT)
        transitions = [r for r in node['effects']['accept'] if r['type'] in (0x200, 0x201, 0x202, 0x203, 0x204)]
        if len(transitions) == 1 and transitions[0]['type'] == 0x200:
            node['target'] = transitions[0]['param']
        if b['flags'] & 0x80000 or any(r['op'] in ('game_message', 'special_message', 'conditional', 'unknown', 'unresolved_target', 'broadcast_message', 'missing_script', 'unresolved_tags')
                                     for rows in node['effects'].values() for r in rows):
            unresolved.append(b['id']+': requires game controller/state binding')
        nodes[b['id']] = node
    # Initial selection is not the first object or first button. CALL may set it by EV.
    starts = {event[1] for o in pk['objects'] for s in o.get('scripts', [])
              if s.get('hash') == F.fehash('CALL') for event in s.get('events', []) if event[0] == SET_BUTTON and event[2] == 0}
    initial = str(next(iter(starts))) if len(starts) == 1 and str(next(iter(starts))) in nodes else None
    if nodes and initial is None:
        unresolved.append('initial selection is assigned by the screen controller')
    back_effects = effects(pk, None, BACK)
    back = [r['param'] for r in back_effects if r['type'] == 0x200]
    if any(r['op'] in ('game_message', 'special_message', 'conditional', 'unknown', 'broadcast_message', 'missing_script', 'unresolved_tags', 'unresolved_target') for r in back_effects):
        unresolved.append('back requires game controller/state binding')
    return dict(evidence=EVIDENCE, initial=initial, back=back[-1] if len(back) == 1 else None,
                nodes=nodes, wrap=wrap, unresolved=unresolved, back_effects=back_effects,
                controller=controller_contract(pk, career_stage),
                package_responses=response_program(pk.get('responses', [])), targets=pk.get('targets', []),
                objects=[dict(guid=o.get('guid'), hash=o.get('hash'),
                              responses=response_program(o.get('responses', [])), scripts=o.get('scripts', []))
                         for o in pk['objects']])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('containers', nargs='+')
    ap.add_argument('--out', required=True)
    ap.add_argument('--career-stage', type=int)
    args = ap.parse_args()
    tables = {}
    for path in args.containers:
        for name, raw in F.packages(Path(path).read_bytes()):
            tables[name] = decode(F.parse_package(raw), career_stage=args.career_stage)
    Path(args.out).write_text(json.dumps(dict(version=1, screens=tables), indent=2), encoding='utf8')
    print('%d screen navigation tables' % len(tables))


if __name__ == '__main__':
    main()
