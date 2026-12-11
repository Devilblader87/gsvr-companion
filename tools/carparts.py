#!/usr/bin/env python3
"""PIL-free core of carfull.py (also vendored into the GSVR companion converter nfsu2_pack.py). Complete NFSU2 car: body (KIT00, LOD A) + 4 wheels (placement from the GLOBALB physics record) + material classes + paint colour.
Findings used here (verified on 350Z/SKYLINE/ECLIPSE, 2026-11-29):
 * submesh +0x1C = index into the part texture-slot list (0x134012), submesh +0x20 = index into the part MATERIAL list (0x134013). Material hashes are
   bStringHash of shader names that exist in GLOBALB chunk 0x135200 (186 x 160 B records, name @+0x14): CARSKIN = body paint, MOLDINGS, CHROME, WINDSHIELD ...
 * Wheel hub positions: GLOBALB car record +0x120 + i*0x30 = (x fwd, y side, z), i = FR, FL, RL, RR order as stored; +0x130 f0 = tyre radius/hub height.
 * Wheel library meshes (CARS/WHEELS/GEOMETRY_<BRAND>.BIN: <BRAND>_STYLEnn_<rim>_<aspect>_<LOD>) and the car's own KITnn_FRONT/REAR_WHEEL share one local frame:
   origin = hub centre on the OUTER face, the visible side (rim spokes, hub cap, tyre sidewall: normals -Y, y 0..0.03) faces -Y, the tyre barrel runs
   to +Y (~0.18, open inner side). -Y is outward for a wheel on the -Y (right) side as stored; LEFT wheels (mount y > 0) are turned 180 deg about Z.
   The physics mount (GLOBALB +0x120) is the tyre CENTRE (carfix3: outer sidewall ~flush with the fender lip on 10 cars).
   (carfix 2026-12-01: until nfsu2pack-5 the right side was turned instead -> every wheel showed its open barrel outward, stuck ~12 cm out of the
   fender and hid the rim face; Civic: fender |y| 0.84, tyre 0.78..0.96 before, 0.60..0.78 now.)
"""
import sys, os, struct, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ug2geom, globalb_dump


class NotApplicable(Exception):
    """The requested asset has no applicable original vehicle data (CLI exit 3)."""


# material name -> (rgb, alpha, kind)   kind: paint/glass/emit/skip
MAT = {
    'CARSKIN': (None, 1.0, 'paint'), 'CARBONFIBRE': (None, 1.0, 'carbon'),
    'MOLDINGS': (38, 38, 42), 'DULLPLASTIC': (48, 48, 52), 'MATTEPLASTIC': (48, 48, 52), 'SHINYPLASTIC': (30, 30, 34), 'SHINYMOLDINGS': (30, 30, 34),
    'RUBBER': (22, 22, 24), 'GRILL': (24, 24, 28), 'BOTTOM': (30, 30, 32), 'PLAINNOTHING': (60, 60, 64), 'INTERIOR': (58, 52, 46),
    'CHROME': (205, 210, 216), 'ALUMINUM': (165, 168, 172), 'MAGSILVER': (186, 190, 196), 'MAGGUNMETAL': (92, 94, 100), 'MAGCHROME': (210, 214, 220),
    'BRAKEDISC': (120, 112, 104), 'BRAKEDISC_DIFFUSE': (120, 112, 104), 'RAD': (80, 80, 84), 'HOSES': (20, 20, 20), 'ENGINE': (90, 88, 86), 'DULLENGINE': (80, 78, 76),
    'HEADLIGHT': (235, 232, 215), 'HEADLIGHTREFLECTOR': (190, 190, 190), 'BRAKELIGHT': (150, 22, 22), 'EXHAUST_TIP': (170, 170, 170),
    'HEADLIGHTGLASS': ((205, 222, 236), 0.35, 'glass'), 'BRAKELIGHTGLASS': ((210, 30, 30), 0.55, 'glass'), 'CLEARPLASTIC': ((205, 220, 232), 0.35, 'glass'),
    'WINDSHIELD': ((26, 40, 56), 0.62, 'glass'), 'WINDOWMASK': ((26, 40, 56), 0.62, 'glass'), 'DECAL': (None, 0.0, 'skip'),
}
HASH = {ug2geom.bhash(k): k for k in MAT}
EXTRA = ['MIRROR', 'LICENSEPLATE', 'WHEELBLUR', 'PLASTICHUBCAP', 'CALLIPER', 'CALIPERDECAL', 'USER_RIMS', 'DEFAULT', 'PEARL', 'WHITE', 'ROAD', 'TRAFFIC']
HASH.update({ug2geom.bhash(k): k for k in EXTRA})
# names not found in any game string; roles inferred from the parts using them (skirts only / light housings only)
HASH[0xa7366ae6] = 'CARSKIN'; HASH[0xf7fc7674] = 'HEADLIGHTREFLECTOR'
EXTRA_MAT = {'MIRROR': (44, 50, 60),    # nfsu2-int10-vis: was (190, 195, 200) = a blown-out flat white block with the paint pipeline's env + ambient; the game's MIRROR is an env-mapped dark glass (night)
              'LICENSEPLATE': (225, 225, 215), 'WHEELBLUR': (30, 30, 30), 'PLASTICHUBCAP': (60, 60, 64), 'CALLIPER': (170, 30, 30), 'CALIPERDECAL': (170, 30, 30),
             'USER_RIMS': (186, 190, 196), 'DEFAULT': (120, 120, 120), 'PEARL': (150, 150, 150), 'WHITE': (240, 240, 240)}

def mat_style(name, paint):
    """-> (rgb, alpha, kind)"""
    if name is None: return (130, 130, 130), 1.0, 'solid'
    m = MAT.get(name) or EXTRA_MAT.get(name)
    if m is None: return (130, 130, 130), 1.0, 'solid'
    if len(m) == 3 and isinstance(m[0], int): return m, 1.0, 'solid'
    rgb, a, kind = m
    if kind == 'paint': return paint, 1.0, 'paint'
    if kind == 'carbon': return (30, 30, 34), 1.0, 'solid'
    return rgb, a, kind

SKIP_PART = ('UNDER', 'ENGINE', 'AUDIO', 'DECAL', 'NEON')
def body_parts(parts, car, kit='KIT00'):
    """KIT00 + BASE parts, highest LOD only. Names are cut at 28 chars, so for truncated names (no _A.._D suffix) the first occurrence (= LOD A) is taken."""
    seen = set(); out = []
    for p in parts:
        n = p['name']; pre = car + '_' + kit + '_'
        ok = n.startswith(pre) or n in (car + '_BASE_A', car + '_BODY_A')
        if not ok or any(k in n for k in SKIP_PART): continue
        if 'WHEEL' in n or 'BRAKE_' in n and 'LIGHT' not in n: continue      # wheels/brake discs placed separately
        base = n
        if n[-2:] in ('_A', '_B', '_C', '_D'):
            if not n.endswith('_A'): continue
        else:
            if n in seen: continue
        seen.add(n); out.append(p)
    return out

def own_wheels(parts, car, kit='KIT00'):
    """car's own stock wheel/brake parts: -> dict(front_wheel, rear_wheel?, front_brake, rear_brake)"""
    NL = max((len(p['name']) for p in parts), default=0)          # part names are cut at NL chars in GEOMETRY.BIN (long car names lose the A / B suffix)
    def get(s):
        key = car + '_' + kit + '_' + s
        hit = next((p for p in parts if p['name'] == key), None)
        if hit is None and NL and len(key) > NL:               # nfsu2-allcars: truncated names -> the first part with the cut name is variant A
            hit = next((p for p in parts if p['name'] == key[:NL]), None)
        return hit
    front = get('FRONT_WHEEL_A')
    rear = get('REAR_WHEEL_A')
    if front is None:
        # Original traffic models use TIRE_FRONT, not the player KIT00 slot.
        front = next((p for p in parts if p['name'] == car + '_TIRE_FRONT_A'), None)
        rear = next((p for p in parts if p['name'] == car + '_TIRE_REAR_A'), None)
    return {'front_wheel': front, 'rear_wheel': rear or front, 'front_brake': get('FRONT_BRAKE_A'), 'rear_brake': get('REAR_BRAKE_A')}

def phys_record(install, car):
    with open(_ci_path(install, 'GLOBAL', 'GLOBALB.BUN'), 'rb') as fh:
        buf = fh.read()
    for r in globalb_dump.records(buf):
        if r[:0x20].split(b'\0')[0].decode('latin1') == car: return r
    raise NotApplicable('%s has no PHYS record (not a vehicle)' % car)

def wheel_mounts(rec):
    """4 wheels from the physics record at +0x120 + i*0x30: pos xyz, then (+0x10) radius, (+0x14) width?, key idx. -> list of dict(pos, radius, width, front, left)"""
    out = []
    for i in range(4):
        o = 0x120 + i * 0x30
        x, y, z = struct.unpack_from('<3f', rec, o); rad, wid = struct.unpack_from('<2f', rec, o + 0x10)
        out.append({'pos': (x, y, z), 'radius': rad, 'width': wid, 'front': i < 2, 'left': y > 0})
    return out

def wheel_flip(m):
    """True when the wheel / brake part of mount m is turned 180 deg about Z: the native frame faces -Y (right side), so the LEFT side turns."""
    return bool(m['left'])

def brake_shift(wheel, brake, gap=0.005):
    """HEURISTIC (carfix 2026-12-01): how far (m, native +Y = inward) the brake part must move so the disc / calliper sit behind the wheel's
    spokes. Native brakes reach ~3.5 cm OUTBOARD of the wheel's face plane (y -0.035..0.007; the game's own wheel / brake offset is not decoded),
    which put the disc in front of the rim once the wheels faced outward. -> max(0, deepest rim vertex inside the brake radius + gap - brake min y)."""
    if not wheel or not brake or not brake['verts']: return 0.0
    rb = max(math.hypot(v[0], v[2]) for v in brake['verts'])
    rim = set()
    for si, (cnt, texi, mati, start) in enumerate(wheel['subs']):
        if mat_of(wheel, si) in ('RUBBER', 'PLAINNOTHING', 'WHEELBLUR'): continue
        rim.update(wheel['idx'][start:start + cnt])
    depth = max((wheel["verts"][i][1] for i in rim if math.hypot(wheel["verts"][i][0], wheel["verts"][i][2]) < 0.8 * rb), default=0.0)     # spokes, not the barrel lip
    return max(0.0, depth + gap - min(v[1] for v in brake['verts']))

def brake_offset(wheel, brake):
    """native-Y shift of the brake part placed at the mount (= tyre centre): 0 = the game data as is, more only when the disc would reach the
    spokes (brake_shift is measured from the wheel's outer face, which lies wheel_centre outboard of the mount)."""
    return max(0.0, brake_shift(wheel, brake) - wheel_centre(wheel))

def wheel_centre(wheel):
    """native Y (inward from the outer face) of the wheel's middle: role 2 meshes are centred there, so the world's steer / spin pivot sits in the
    middle of the tyre instead of on its outer face (carfix). The car's FRONT stock wheel sets it for all four wheels and the tune rims."""
    if not wheel or not wheel['verts']: return 0.0
    ys = [v[1] for v in wheel['verts']]
    return 0.5 * (min(ys) + max(ys))

def shift_part(p, dy):
    """copy of part p moved by dy along its native Y."""
    if not dy: return p
    q = dict(p); q['verts'] = [(v[0], v[1] + dy) + tuple(v[2:]) for v in p['verts']]; return q

def xform_part(p, pos, flip, rad_scale=1.0):
    """instantiate part at pos; flip = rotate 180 deg about Z (left-hand side wheels, wheel_flip)."""
    vs = []
    for v in p['verts']:
        x, y, z = v[0] * rad_scale, v[1], v[2] * rad_scale
        nx, ny, nz = v[3], v[4], v[5]
        if flip: x, y, nx, ny = -x, -y, -nx, -ny
        vs.append((x + pos[0], y + pos[1], z + pos[2], nx, ny, nz) + tuple(v[6:]))
    q = dict(p); q['verts'] = vs; return q

def mat_of(p, sub_i):
    cnt, texi, mati, start = p['subs'][sub_i]
    h = p['mats'][mati] if mati < len(p['mats']) else None
    return HASH.get(h)

def build(install, car, paint=(200, 20, 30), wheel=None, wheel_hub_z='radius'):
    """-> list of (part, role) ; instantiated geometry in car space (x fwd, y left, z up)"""
    cd = _ci_path(install, 'CARS', car)
    with open(_ci_path(cd, 'GEOMETRY.BIN'), 'rb') as fh:
        parts = ug2geom.parse(fh.read())
    items = [(p, 'body') for p in body_parts(parts, car)]
    ow = own_wheels(parts, car); rec = phys_record(install, car); mounts = wheel_mounts(rec)
    if not items:
        raise NotApplicable('%s has no original body mesh' % car)
    wl = None
    if wheel:
        brand = wheel.split('_')[0]
        wl = {p['name']: p for p in ug2geom.parse(open(os.path.join(install, 'CARS', 'WHEELS', 'GEOMETRY_%s.BIN' % brand), 'rb').read())}
    for m in mounts:
        x, y, z = m['pos']; zc = m['radius'] if wheel_hub_z == 'radius' else z
        wp = (wl.get(wheel + '_A') if wl else None) or (ow['front_wheel'] if m['front'] else ow['rear_wheel'])
        if wp is None:
            raise NotApplicable('%s has no original wheel mesh' % car)
        flip = wheel_flip(m); pos = (x, y, zc)
        # carfix3: the physics mount is the TYRE CENTRE (10 cars: outer sidewall then sits within ~0-5 cm of the fender lip, like the reference
        # shots; "outer face on the mount" sank it 6-15 cm into the arch). The brake's native origin = the mount too (disc 0..3.5 cm outboard of
        # it = ~5-10 cm behind the spokes), pushed further in only where a deep hub would still cut it (brake_shift).
        wcw = wheel_centre(wp)
        items.append((xform_part(shift_part(wp, -wcw), pos, flip), 'wheel'))
        bp = ow['front_brake'] if m['front'] else ow['rear_brake']
        if bp: items.append((xform_part(shift_part(bp, brake_offset(wp, bp)), pos, flip), 'brake'))
    return items, mounts

def tri_list(items, paint):
    """-> list of (a,b,c world verts, normal, rgb, alpha, kind, matname)"""
    T = []
    for p, role in items:
        V = p['verts']
        for si, (cnt, texi, mati, start) in enumerate(p['subs']):
            name = mat_of(p, si)
            rgb, alpha, kind = mat_style(name, paint)
            if kind == 'skip': continue
            if role in ('wheel', 'brake') and name in ('PLAINNOTHING', 'WHEELBLUR'): continue      # flat motion-blur sprite quad on the wheel
            ix = p['idx']
            for t in range(start, start + cnt - 2, 3):
                a, b, c = ix[t], ix[t + 1], ix[t + 2]
                if a == b or b == c or a == c: continue
                T.append((V[a], V[b], V[c], rgb, alpha, kind, name))
    return T



def _ci_path(root, *names):
    for name in names:
        root = os.path.join(root, next((n for n in os.listdir(root) if n.lower() == name.lower()), name))
    return root


def classify(install, cars=None):
    """Original-data capabilities for every geometry folder; no name allowlist.

    PHYS presence separates vehicles from libraries. A BASE part in the part
    database separates player cars from traffic. Missing wheels stay explicit.
    """
    import paints, tuning, re
    with open(_ci_path(install, 'GLOBAL', 'GLOBALB.BUN'), 'rb') as fh:
        gb = fh.read()
    phys = {r[:32].split(b'\0')[0].decode('latin1') for r in globalb_dump.records(gb)}
    tune = tuning.car_type_ids(paints.PartDB(gb), phys) if phys and 0x34603 in paints._chunks(gb) else {}
    cd = _ci_path(install, 'CARS')
    names = {n.lower(): n for n in os.listdir(cd)
             if re.fullmatch(r'[A-Za-z0-9_]{1,16}', n) and os.path.isfile(_ci_path(cd, n, 'GEOMETRY.BIN'))}
    out = {}
    for cid in sorted(names) if cars is None else cars:
        car = cid.upper()
        has_phys, has_tune = car in phys, car in tune
        row = dict(vehicle_class='player' if has_tune else 'traffic' if has_phys else 'non_vehicle',
                   phys=has_phys, tuning=has_tune, wheels=[], not_buildable=None)
        if not has_phys:
            row['not_buildable'] = 'no PHYS record (not a vehicle)'
        else:
            with open(_ci_path(cd, names[cid], 'GEOMETRY.BIN'), 'rb') as fh:
                parts = ug2geom.parse(fh.read())
            wheels = own_wheels(parts, car)
            row['wheels'] = [wheels[k]['name'] for k in ('front_wheel', 'rear_wheel') if wheels[k] is not None]
            if len(row['wheels']) != 2:
                row['not_buildable'] = 'no original wheel mesh (no shared wheel substitution)'
            elif not body_parts(parts, car):
                row['not_buildable'] = 'no original body mesh'
        out[cid] = row
    return out
