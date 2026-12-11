"""Evidenced GLOBALB brake fields -> the 26-float vehicle profile of a car pack (negotiated request token vphy=1).

Companion-line copy of the world13 decoder (tools/nfsu2_physics.py on the world line; docs/nfsu2_globalb_physics_evidence.md).
It lives in its OWN module (not vendored from nfsu2-decomp, the converter nfsu2_pack.py is untouched) and writes its
OWN section tag VPHY, because the MPHY tag of the companion line is the race-type v1 / v2 section (214 / 269 floats,
mphy=1 / mphy=2) and must stay byte-identical for the worlds that negotiated it. Plain packs and mphy=1 / mphy=2 packs
never contain VPHY; only a request line with vphy=1 gets `... + VPHY` (companion/nfsu2.py, cache key suffix -vp1).
The token is NOT a further mphy number: mphy=3..7 are taken by the native handling tables of the unreleased
nfs-native-* branches, and the brake profile is independent of the race-type tables (a world may ask for both).

Native layout v1 deliberately enables only brakes. The native tyre tables, linear-speed downforce and visual damage
cannot be represented by the 26-float profile. The brake adapter uses two executable gains (service 4, handbrake 10)
that are evidenced for ONE build only: profile_values() returns None for any other SPEED2.EXE (pack = plain pack).
"""
import hashlib
import math
import struct

RECORD_BYTES = 0x890
SCHEMA = 'nfsu2-globalb-native-v1'
ADAPTER = 'stock-brake-torque-to-force-v1'
# name: (row offset, count, type, unit, consumer, inclusive range)
NATIVE_FIELDS = {
    'cg': (0x110, 3, 'f32', 'm', '0x005B5CC0', (-10, 10)),
    'tyre_front': (0x1e0, 5, 'f32', 'native; see docs', '0x0059D510,0x005A8280,0x0059D600', (0, 30)),
    'tyre_rear': (0x200, 5, 'f32', 'native; see docs', '0x0059D510,0x005A8280,0x0059D600', (0, 30)),
    'mass': (0x220, 1, 'f32', 't', '0x005AC4F0', (0.1, 30)),
    'dimensions': (0x224, 3, 'f32', 'm', '0x005AC4F0', (0.1, 30)),
    'inertia': (0x230, 16, 'f32', 't m^2; homogeneous matrix', '0x0059B940', (-1000, 1000)),
    'body_scalar': (0x270, 1, 'f32', 'alternate yaw inertia multiplier; NOT drag', '0x0059B940', (0, 20)),
    'suspension_front': (0x280, 8, 'f32', 'mixed', '0x005A6FA0', (-1000, 1000)),
    'suspension_rear': (0x2a0, 8, 'f32', 'mixed', '0x005A6FA0', (-1000, 1000)),
    'drive_rear': (0x2d0, 1, 'f32', 'fraction', '0x005A49A0', (0, 1)),
    'rpm': (0x300, 3, 'f32', 'rpm', '0x005B5AB0', (100, 20000)),
    'engine_inertia': (0x30c, 1, 'f32', 't m^2', '0x005A6BD0', (0, 1)),
    'torque_primary': (0x310, 9, 'f32', 'kN m', '0x005A6D00', (-10, 10)),
    'torque_secondary': (0x334, 9, 'f32', 'kN m', '0x005A6E30', (-10, 10)),
    'engine_brake': (0x358, 3, 'f32', 'kN m', '0x005A6D00,0x005A71C0', (-10, 10)),
    'drag': (0x370, 1, 'f32', 't/m', '0x0059E620', (0, 0.02)),
    'downforce_front': (0x374, 1, 'f32', 'kN/(m/s); linear speed', '0x0059E620', (0, 10)),
    'downforce_rear': (0x378, 1, 'f32', 'kN/(m/s); linear speed', '0x0059E620', (0, 10)),
    'downforce_load_factor': (0x37c, 1, 'f32', 'native', '0x005AB990', (0, 10)),
    'steering_scalar': (0x380, 1, 'f32', 'native', '0x005A6FA0', (0, 30)),
    'brake_service': (0x384, 1, 'f32', 'kN m before executable gain', '0x005A8280,0x0059D400', (0, 20)),
    'brake_hand': (0x388, 1, 'f32', 'kN m before executable gain', '0x005A8280,0x0059D400', (0, 20)),
    'brake_rear': (0x38c, 1, 'f32', 'fraction', '0x005A4D80', (0, 1)),
    'rear_grip': (0x390, 2, 'f32', 'native', '0x005A4D80', (-100, 100)),
    'body_caps': (0x398, 3, 'f32', 'native; NOT damage', '0x005A49A0,0x0059C1E0', (0, 1000)),
    'junkman_scalars': (0x3c0, 8, 'f32', 'mixed; see docs', '0x005997E0', (-10, 10)),
    'junkman_engine_delta': (0x3e0, 9, 'f32', 'additive kN m', '0x005997E0', (-10, 10)),
    'junkman_ecu_delta': (0x404, 9, 'f32', 'additive kN m', '0x005997E0', (-10, 10)),
    'junkman_induction_delta': (0x428, 9, 'f32', 'additive kN m', '0x005997E0', (-10, 10)),
    'weight_endpoint': (0x450, 3, 'f32', 'mass multiplier, CG delta m, body scalar target', '0x005A6B50', (-30, 30)),
    'engine_torque_delta': (0x530, 9, 'f32', 'additive kN m', '0x005A6D00', (-10, 10)),
    'engine_brake_delta': (0x554, 3, 'f32', 'additive kN m', '0x005A6D00', (-10, 10)),
    'ecu_torque_delta': (0x5f0, 9, 'f32', 'additive kN m', '0x005A71C0', (-10, 10)),
    'ecu_brake_delta': (0x614, 3, 'f32', 'additive kN m', '0x005A71C0', (-10, 10)),
    'induction_target': (0x620, 9, 'f32', 'target kN m; not delta', '0x005A6E30', (-10, 10)),
    'tyre_front_target': (0x650, 5, 'f32', 'native target', '0x005A7360', (0, 30)),
    'tyre_rear_target': (0x670, 5, 'f32', 'native target', '0x005A7360', (0, 30)),
    'aero_delta': (0x6a0, 3, 'f32', 'front, rear, load-factor deltas', '0x005A74A0', (-10, 10)),
    'aero_extra_delta': (0x6b0, 3, 'f32', 'front, rear, load-factor deltas', '0x005A74A0', (-10, 10)),
    'brake_target': (0x6c0, 3, 'f32', 'service, hand, rear-share targets', '0x005A7140', (0, 20)),
    'steering_target': (0x6cc, 1, 'f32', 'native target', '0x005A6FA0', (0, 30)),
    'suspension_front_target': (0x6d0, 8, 'f32', 'mixed targets', '0x005A6FA0', (-1000, 1000)),
    'suspension_rear_target': (0x6f0, 8, 'f32', 'mixed targets', '0x005A6FA0', (-1000, 1000)),
    'suspension_geometry_delta': (0x710, 3, 'f32', 'CG lowering, front/rear wheel deltas m', '0x005A6FA0', (-10, 10)),
}
for i in range(4):
    NATIVE_FIELDS['wheel%d_position' % i] = (0x120 + i * 0x30, 3, 'f32', 'm', '0x005B5CC0', (-20, 20))
    NATIVE_FIELDS['wheel%d_size' % i] = (0x130 + i * 0x30, 2, 'f32', 'radius/width m', '0x005A8280,0x0059DBB0', (0.01, 3))
    NATIVE_FIELDS['wheel%d_index' % i] = (0x138 + i * 0x30, 1, 'u32', 'index', '0x005A4D80', (0, 3))
for i, offset in enumerate((0x2c0, 0x460, 0x4a0, 0x4e0)):
    # Split the u32 gear count from the float fields; never reinterpret it as f32.
    for suffix, delta, count, typ, limits in (
        ('controls', 0, 6, 'f32', (-1000, 1000)),
        ('count', 0x18, 1, 'u32', (1, 6)),
        ('clutch_rate', 0x1c, 1, 'f32', (0, 100)),
        ('ratios', 0x20, 8, 'f32', (-20, 20)),
    ):
        NATIVE_FIELDS['gearbox%d_%s' % (i, suffix)] = (offset + delta, count, typ, 'native', '0x005A6BD0', limits)
for i, offset in enumerate((0x560, 0x5a0, 0x5e0), 1):
    NATIVE_FIELDS['ecu%d_rpm_delta' % i] = (offset, 3, 'f32', 'additive rpm', '0x005A71C0', (-20000, 20000))


def native_layout():
    """Metadata only; contains no car values or executable tables."""
    return {
        'schema': SCHEMA, 'record_bytes': RECORD_BYTES,
        'source': 'docs/globalb_physics.md; SPEED2 NA 1.2; verified 2026-12-10',
        'executable_sha256': 'f9dd86c054878ce6276beb07c1fd61874f7a1e4bf1f241b084c65b73e24168a7',
        'scope': 'stock profile, ordinary non-Drag full-pedal brake actuator approximation',
        'adapter': ADAPTER,
        'native_fields': {name: {'offset': off, 'count': count, 'type': typ,
                               'unit': unit, 'readers': readers.split(',')}
                          for name, (off, count, typ, unit, readers, _) in NATIVE_FIELDS.items()},
        'mphy_groups': ['brakes'],
        'external_tables': {
            'tyre_load_curves': {'pointer_table_va': '0x007FC7D4', 'count': 7,
                                 'descriptor': 'u32 count; f32 min,max,index_scale; u32 samples_va',
                                 'consumer': '0x0059D510', 'sampler': '0x005764D0'},
        },
        'unmapped': {
            'tyres': 'Load-dependent tables in SPEED2.EXE, not 13 row samples.',
            'aero': 'Native downforce is linear in speed; MPHY requires speed squared.',
            'damage': 'No evidenced row fields for MPHY power-loss damage; see collision/visual-damage trace.',
        },
    }


def validate_layout(layout):
    if not isinstance(layout, dict) or layout.get('schema') != SCHEMA:
        raise ValueError('unsupported native physics schema')
    if layout.get('record_bytes') != RECORD_BYTES or not isinstance(layout.get('source'), str) or not layout['source'].strip():
        raise ValueError('require full record size and provenance')
    if layout.get('adapter') != ADAPTER or layout.get('mphy_groups') != ['brakes']:
        raise ValueError('unsupported native-to-MPHY adapter/groups')
    fields = layout.get('native_fields')
    if not isinstance(fields, dict) or fields.keys() != NATIVE_FIELDS.keys():
        raise ValueError('native field set does not match schema')
    for name, (off, count, typ, _, _, _) in NATIVE_FIELDS.items():
        spec = fields[name]
        if (not isinstance(spec, dict) or type(spec.get('offset')) is not int or
                type(spec.get('count')) is not int or
                (spec['offset'], spec['count'], spec.get('type')) != (off, count, typ)):
            raise ValueError('incorrect native offset/count/type: ' + name)
    return layout


def decode_native(record, layout):
    validate_layout(layout)
    if len(record) != RECORD_BYTES:
        raise ValueError('require one complete 2192-byte car record')
    out = {}
    for name, (off, count, typ, _, _, bounds) in NATIVE_FIELDS.items():
        values = list(struct.unpack_from('<%d%s' % (count, 'f' if typ == 'f32' else 'I'), record, off))
        if any(not math.isfinite(x) or not bounds[0] <= x <= bounds[1] for x in values):
            raise ValueError('nonfinite/out-of-range native field: ' + name)
        out[name] = values if count > 1 else values[0]
    for i in range(4):
        if out['wheel%d_index' % i] != i:
            raise ValueError('wheel index/order mismatch')
    if not out['rpm'][0] < out['rpm'][1] <= out['rpm'][2]:
        raise ValueError('invalid RPM ordering')
    for name in ('tyre_front', 'tyre_rear', 'tyre_front_target', 'tyre_rear_target'):
        if min(out[name]) <= 0:
            raise ValueError('invalid tyre parameters: ' + name)
    if not 0 <= out['brake_target'][2] <= 1:
        raise ValueError('invalid upgraded rear brake share')
    for i in range(4):
        ratios = out['gearbox%d_ratios' % i]
        count = out['gearbox%d_count' % i]
        if ratios[0] >= 0 or ratios[1] != 0 or any(x <= 0 for x in ratios[2:2 + count]) or any(ratios[2 + count:]):
            raise ValueError('invalid gearbox ratios/count')
    out['torque_stock_composed'] = [a + b for a, b in zip(out['torque_primary'], out['torque_secondary'])]
    return out


# Same 26-float wire contract as half-life common/vehicle_physics/profile.py.
FIELDS = {'mu': (2, 1), 'brake_n': (3, 1), 'brake_front': (4, 1),
          'handbrake_n': (5, 1), 'drag_kg_m': (6, 1), 'downforce_kg_m': (7, 1),
          'damage_threshold_m_s': (8, 1), 'damage_per_m_s': (9, 1),
          'damage_min_power': (10, 1), 'restitution': (11, 1),
          'wall_friction': (12, 1), 'grip': (13, 13)}
GROUPS = [(1, ('mu', 'grip')), (2, ('brake_n', 'brake_front', 'handbrake_n')),
          (4, ('drag_kg_m', 'downforce_kg_m')),
          (8, ('damage_threshold_m_s', 'damage_per_m_s', 'damage_min_power', 'restitution', 'wall_friction'))]


def validate(p):
    if len(p) != 26 or p[0] != 1 or not all(math.isfinite(x) and abs(x) <= 1000000 for x in p):
        raise ValueError('MPHY: invalid version, length or nonfinite value')
    flags = int(p[1])
    if flags != p[1] or not 0 <= flags <= 15:
        raise ValueError('MPHY: unknown flags')
    if flags & 1 and not (0 < p[2] <= 5 and p[13] == 0 and max(p[13:]) > 0):
        raise ValueError('MPHY: invalid tyre coefficient/curve')
    for bit, start, bounds in (
        (1, 13, [(0, 1)] * 13),
        (2, 3, [(0, 200000), (0, 1), (0, 200000)]),
        (4, 6, [(0, 20), (0, 100)]),
        (8, 8, [(0, 100), (0, 1), (0, 1), (0, 1), (0, 2)]),
    ):
        if flags & bit and any(not lo <= x <= hi for x, (lo, hi) in zip(p[start:], bounds)):
            raise ValueError('MPHY: field out of range')
    return p


def decode(record, layout):
    """Companion-compatible entry point; native schema or legacy direct field map.

    Brake output is nominal full-pedal torque/radius, before tyre limits and
    native ABS/lock logic. This is a portable approximation, not native parity.
    """
    if layout.get('schema') == SCHEMA:
        d = decode_native(record, layout)
        radii = [d['wheel%d_size' % i][0] for i in range(4)]
        rear = d['brake_rear']
        # TuneWheelParams doubles axle share for each wheel. Resolve tyre
        # torques applies service gain 4 and handbrake gain 10 (SPEED2 globals).
        front_n = 8000 * d['brake_service'] * (1 - rear) * sum(1 / r for r in radii[:2])
        rear_n = 8000 * d['brake_service'] * rear * sum(1 / r for r in radii[2:])
        total = front_n + rear_n
        # Ordinary non-Drag full handbrake: rear input 1 gains +0.5 at 5A4D80.
        hand_n = 15000 * d['brake_hand'] * sum(1 / r for r in radii[2:])
        p = [1., 2., 0., total, front_n / total if total else 1 - rear, hand_n] + [0.] * 20
        return validate(p)
    if 'schema' in layout:
        raise ValueError('unsupported physics layout schema')
    if len(record) != RECORD_BYTES or layout.get('record_bytes') != RECORD_BYTES or not layout.get('source'):
        raise ValueError('require full GLOBALB record and layout provenance')
    fields = layout['fields']
    if not isinstance(fields, dict) or set(fields) - set(FIELDS):
        raise ValueError('unknown layout field')
    p = [1., 0.] + [0.] * 24
    for name, spec in fields.items():
        dest, count = FIELDS[name]
        off, scale = spec['offset'], spec.get('scale', 1.)
        if (type(off) is not int or off < 0 or off % 4 or off + 4 * count > len(record) or
                spec.get('count', count) != count or not isinstance(scale, (int, float)) or not math.isfinite(scale)):
            raise ValueError('invalid field offset/count/scale')
        p[dest:dest + count] = [x * scale for x in struct.unpack_from('<%df' % count, record, off)]
    for bit, names in GROUPS:
        present = [name in fields for name in names]
        if any(present) and not all(present):
            raise ValueError('incomplete handling group')
        if all(present):
            p[1] += bit
    return validate(p)


EXECUTABLE_SHA256 = 'f9dd86c054878ce6276beb07c1fd61874f7a1e4bf1f241b084c65b73e24168a7'      # SPEED2 NA 1.2: the only build the adapter gains are evidenced for
PROFILE_COUNT = 26


def profile_values(record, exe_data):
    """one GLOBALB car record + the player's SPEED2.EXE bytes -> the 26 floats (version 1, flags 2 = brakes), or None when
    the executable is not the evidenced build or the record fails the native checks (never a default, never a guess)."""
    if exe_data is None or hashlib.sha256(exe_data).hexdigest() != EXECUTABLE_SHA256:
        return None
    try:
        return [float(x) for x in decode(record, native_layout())]
    except (ValueError, struct.error, KeyError, ZeroDivisionError):
        return None


TAG = b'VPHY'


def add_profile(b, vals):
    """a plain GSN1 car pack + the VPHY section (directory entry after PHYS, data appended, every other byte of the
    sections unchanged). vals None / not a car / VPHY already there = the pack unchanged."""
    if not vals or len(b) < 32 or b[:4] != b'GSN1':
        return b
    validate(vals)
    ver, kind, n, doff = struct.unpack_from('<4i', b, 4)
    ents = [list(struct.unpack_from('<4s3i', b, doff + 16 * i)) for i in range(n)]
    if kind != 1 or n >= 64 or any(e[0] == TAG for e in ents) or not any(e[0] == b'PHYS' for e in ents):
        return b
    data = struct.pack('<%df' % len(vals), *vals)
    at = next(i + 1 for i, e in enumerate(ents) if e[0] == b'PHYS')
    old_end = max(e[1] + e[2] + (-e[2]) % 4 for e in ents)
    for e in ents:
        e[1] += 16
    ents.insert(at, [TAG, old_end + 16, len(data), len(vals)])
    head = bytearray(b[:32])
    struct.pack_into('<i', head, 12, n + 1)
    return bytes(head) + b''.join(struct.pack('<4s3i', *e) for e in ents) + b[doff + 16 * n:old_end] + data


def read_profile(b):
    """-> the validated 26 floats of a pack's VPHY section, or None"""
    ver, kind, n, doff = struct.unpack_from('<4i', b, 4)
    for i in range(n):
        tag, o, sz, c = struct.unpack_from('<4s3i', b, doff + 16 * i)
        if tag == TAG:
            if c != PROFILE_COUNT or sz != 4 * c:
                raise ValueError('VPHY size')
            return validate(list(struct.unpack_from('<%df' % c, b, o)))
    return None
