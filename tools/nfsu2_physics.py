#!/usr/bin/env python3
"""Static, build-checked NFSU2 physics constant extraction (no game execution).

Only verified executable layouts are accepted. This is a research export, not
an installed companion endpoint or a complete handling profile. See
../docs/nfsu2_mode_physics.md. No game bytes are included in this module.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import struct

SUPPORTED_SHA256 = "f9dd86c054878ce6276beb07c1fd61874f7a1e4bf1f241b084c65b73e24168a7"
SHIFT_WINDOWS_VA = 0x7FBF60
MODE_TABLES = {'drift': 0x7FC2E4, 'streetx': 0x7FC33C, 'drag': 0x7FC394}
MODE_BANK_STRIDE = 0x144
# Numeric destination fields are deliberate: physical meanings remain partly unresolved.
ADJUSTMENT_FIELDS = ['add_27c', 'add_1c0', 'mul_264', 'mul_268', 'mul_160',
                     'mul_110', 'subtract_008', 'mul_0dc', 'mul_0fc',
                     'mul_0e0', 'mul_100']
SCALARS = {
    'handling.bank_threshold_low': (0x784554, 'ratio', '0x005a7750'),
    'handling.bank_threshold_high': (0x7850EC, 'ratio', '0x005a7750'),
    'drag.shift_reward_duration': (0x7A18CC, 's', '0x005a1400'),
    'drag.shift_reward_gain': (0x7A18D0, 'ratio', '0x005a1400'),
    'drag.shift_early_fraction': (0x7FBF5C, 'ratio', '0x00594f20'),
    'drag.shift_good_score': (0x784260, 'ratio', '0x00594f20'),
    'drag.shift_perfect_early_score': (0x7A1D3C, 'ratio', '0x00594f20'),
    'wheel_force_cap.default': (0x7A1970, 'native_scalar', '0x005a38e0'),
    'wheel_force_cap.streetx': (0x7A1974, 'native_scalar', '0x005a38e0'),
    'wheel_force_cap.track_flag_2000': (0x7A1978, 'native_scalar', '0x005a38e0'),
}


class ExtractionError(ValueError):
    """Unsupported executable or invalid/truncated source data."""


def pe_bytes_at_va(data, va, size):
    """Read file-backed PE32 bytes; never interpret an RVA as a file offset."""
    def unpack(fmt, offset):
        if offset < 0 or offset + struct.calcsize(fmt) > len(data):
            raise ExtractionError("truncated PE header")
        return struct.unpack_from(fmt, data, offset)

    if data[:2] != b'MZ' or size <= 0:
        raise ExtractionError("expected PE executable and positive read size")
    pe, = unpack('<I', 0x3c)
    if data[pe:pe + 4] != b'PE\0\0':
        raise ExtractionError("invalid PE signature")
    machine, count = unpack('<HH', pe + 4)
    optional_size, = unpack('<H', pe + 20)
    opt = pe + 24
    magic, = unpack('<H', opt)
    if machine != 0x14c or magic != 0x10b or optional_size < 96:
        raise ExtractionError("expected x86 PE32")
    base, = unpack('<I', opt + 28)
    sections = opt + optional_size
    if not 1 <= count <= 96 or sections + count * 40 > len(data):
        raise ExtractionError("invalid PE section table")
    matches = []
    for i in range(count):
        virtual_size, rva, raw_size, raw = unpack('<4I', sections + i * 40 + 8)
        delta = va - base - rva
        if 0 <= delta and delta + size <= min(virtual_size, raw_size):
            if raw + delta + size > len(data):
                raise ExtractionError("truncated PE section")
            matches.append(data[raw + delta:raw + delta + size])
    if len(matches) != 1:
        raise ExtractionError("address is not in exactly one file-backed section")
    return matches[0]


def read_shift_windows(data):
    """Layout decoder, independently testable with synthetic PE fixtures.

    Call extract() for untrusted installs: this helper does not identify builds.
    Rows are selector values, not race kinds; columns retain the engine's indices.
    """
    values = struct.unpack('<36f', pe_bytes_at_va(data, SHIFT_WINDOWS_VA, 144))
    rows = [list(values[i:i + 9]) for i in range(0, 36, 9)]
    for row in rows:
        if (any(not math.isfinite(x) for x in row)
                or any(row[i] != 0 for i in (0, 7, 8))
                or any(not 0 < row[i] < 10000 for i in range(1, 7))):
            raise ExtractionError("invalid shift window table")
    return rows


def read_parameters(data):
    """Decode the documented layout; extract() additionally checks build identity."""
    def floats(va, count):
        values = list(struct.unpack('<%df' % count, pe_bytes_at_va(data, va, count * 4)))
        if any(not math.isfinite(x) or abs(x) > 10000 for x in values):
            raise ExtractionError("invalid physics constants at 0x%x" % va)
        return values

    def entry(value, unit, va, consumer):
        return {'value': value, 'unit': unit, 'confidence': 'observed',
                'va': '0x%08x' % va, 'consumer': consumer}

    params = {'drag.shift_windows': entry(read_shift_windows(data), 'rpm',
                                          SHIFT_WINDOWS_VA, '0x00594f20')}
    params['drag.shift_windows']['axes'] = [
        'transmission_selector_0_to_3', 'engine_gear_index_0_to_8']
    for key, (va, unit, consumer) in SCALARS.items():
        params[key] = entry(floats(va, 1)[0], unit, va, consumer)
    params['drag.shift_window_multipliers'] = entry(
        floats(0x7A19E8, 3), 'ratio', 0x7A19E8, '0x005b5cc0')
    for mode, va in MODE_TABLES.items():
        banks = []
        for bank in range(3):
            values = floats(va + bank * MODE_BANK_STRIDE, 22)
            banks.append([values[:11], values[11:]])
        item = entry(banks, 'native_field_adjustments', va, '0x005a7530')
        item['axes'] = ['drive_split_bank_0_to_2', 'upgrade_endpoint_0_or_3',
                        'destination_field']
        item['fields'] = ADJUSTMENT_FIELDS.copy()
        item['bank_stride_bytes'] = MODE_BANK_STRIDE
        params[mode + '.adjustments'] = item
    params['drift.assist'] = entry(
        [floats(0x7FC2D0 + bank * MODE_BANK_STRIDE, 5) for bank in range(3)],
        'native_scalars', 0x7FC2D0, '0x005ac260')
    # These curves live in zero-filled memory; their float constants are x86
    # MOV immediates in static initializers, not file-backed data at the target VA.
    for key, va, target in (('drift.yaw_curve', 0x77E040, 0x86B5B0),
                            ('drift.yaw_curve_type2', 0x77DFB0, 0x86B5E8)):
        values = []
        for i in range(14):
            ins = pe_bytes_at_va(data, va + i * 10, 10)
            if ins[:2] != b'\xc7\x05' or struct.unpack_from('<I', ins, 2)[0] != target + i * 4:
                raise ExtractionError("invalid drift curve initializer")
            values += floats(va + i * 10 + 6, 1)
        if any(values[i] >= values[i + 2] for i in range(0, 12, 2)):
            raise ExtractionError("unordered drift curve")
        params[key] = entry(values, 'radians,value pairs', va, '0x005ac260 / 0x0040c840')
    params['drift.rear_curve'] = entry(floats(0x7FC0A4, 10), 'friction_limit_ratio',
                                      0x7FC0A4, '0x005ac260 / 0x0059d600')
    params['drift.rear_domain'] = entry([floats(0x7FC914, 1)[0], floats(0x7FC91C, 1)[0]],
                                       'origin,inverse_step', 0x7FC914, '0x005764d0')
    if params['drift.rear_domain']['value'][1] <= 0:
        raise ExtractionError("invalid rear curve domain")
    return params


def extract(data):
    """Return a JSON-compatible provenance manifest for the supported build."""
    digest = hashlib.sha256(data).hexdigest()
    if digest != SUPPORTED_SHA256:
        raise ExtractionError("unsupported SPEED2.EXE SHA-256: " + digest)
    return {
        'schema': 'nfsu2-mode-physics-research', 'version': 1,
        'source': {'file': 'SPEED2.EXE', 'sha256': digest},
        'parameters': read_parameters(data),
        'runtime_ready': False,
    }


# ── MPHY: the resolved per-mode section of a GSN1 car pack (additive: older worlds / loaders skip the tag; docs/nfsu2_mode_physics.md) ──
# f32 x MPHY_COUNT: [0] version [1] drive selector of the car (GLOBALB record +0x2d0: 0 = front, 0.5 = all wheel, 1 = rear wheel drive; -1 = unknown)
# [2] bank threshold low [3] bank threshold high [4] shift reward duration (s) [5] shift reward gain [6] good-shift score (early side, below it = this)
# [7] early perfect score [8] early window fraction [9] wheel-force cap default [10] cap Street X [11] cap speedway (track flag 0x2000) [12..15] 0
# then MPHY_MODES x 3 banks x 22 floats (2 endpoints x 11 native adjustment fields, ADJUSTMENT_FIELDS order), exactly the extractor's values.
MPHY_VERSION = 1
MPHY_HEAD = 16
MPHY_MODES = ('drift', 'streetx', 'drag')
MPHY_COUNT = MPHY_HEAD + len(MPHY_MODES) * 3 * 22  # v1 stays 214
MPHY_V2_COUNT = MPHY_COUNT + 15 + 28 + 12  # 269; v1 prefix unchanged except version
# v2 tail: 214..228 bank gains/weight/output; 229..242 normal yaw xy;
# 243..256 type2 yaw xy; 257 origin, 258 inverse step, 259..268 rear curve.
_MPHY_SCALARS = ('handling.bank_threshold_low', 'handling.bank_threshold_high', 'drag.shift_reward_duration', 'drag.shift_reward_gain',
                 'drag.shift_good_score', 'drag.shift_perfect_early_score', 'drag.shift_early_fraction',
                 'wheel_force_cap.default', 'wheel_force_cap.streetx', 'wheel_force_cap.track_flag_2000')


def mphy_values(exe_data, drive_selector=-1.0, version=1):
    """SPEED2.EXE bytes -> the MPHY float list for a car pack, or None when this is not the supported build (the pack then simply has no MPHY
    and the world keeps its shared handling). version=1 preserves the 214-float contract;
    version=2 appends the Drift curves (269 floats). Never substitutes defaults. Nothing of the game is stored but these numbers in the player's own pack."""
    if version not in (1, 2):
        raise ValueError("unsupported MPHY version")
    if hashlib.sha256(exe_data).hexdigest() != SUPPORTED_SHA256:
        return None
    try:
        params = read_parameters(exe_data)
    except ExtractionError:
        return None
    out = [float(version), float(drive_selector)] + [float(params[k]['value']) for k in _MPHY_SCALARS] + [0.0] * (MPHY_HEAD - 2 - len(_MPHY_SCALARS))
    for mode in MPHY_MODES:
        for bank in params[mode + '.adjustments']['value']:
            out += [float(x) for x in bank[0]] + [float(x) for x in bank[1]]
    assert len(out) == MPHY_COUNT
    if version == 2:
        for bank in params['drift.assist']['value']:
            out += bank
        out += params['drift.yaw_curve']['value'] + params['drift.yaw_curve_type2']['value']
        out += params['drift.rear_domain']['value'] + params['drift.rear_curve']['value']
        assert len(out) == MPHY_V2_COUNT
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('exe', type=Path)
    args = parser.parse_args()
    try:
        result = extract(args.exe.read_bytes())
    except (OSError, ExtractionError) as exc:
        parser.exit(1, str(exc) + '\n')
    print(json.dumps(result, indent=2, allow_nan=False))


if __name__ == '__main__':
    main()
