#!/usr/bin/env python3
"""Dump car handling records from GLOBAL/GLOBALB.BUN (decompressed GlobalB.lzc; the install ships both).
Chunk 0x00034600 = 8 B filler + 46 x 2192 B records (VERIFIED on real data 2026-11-29). Offsets (all f32 unless noted):
 +0x00 name[32], +0x20 name again, +0x40 'CARS\\<name>\\GEOMETRY.BIN' path, +0xC0 'NISSAN'-style make string
 +0x220 mass (tonnes), +0x224.. dims? (unverified), +0x280.. brake/steer params (unverified)
 gearbox block A @0x2C0: +0x08 final drive, +0x18 u32 gear count, +0x20 reverse (neg), +0x24 0, +0x28.. forward ratios (up to 6)
 (blocks @0x460 / 0x4A0 / 0x4E0 = upgrade gearboxes, same layout)
 +0x300 idle rpm, +0x304 redline rpm, +0x308 rev limiter rpm, +0x310 torque curve 9 x kNm (350Z peak .37 = real 363 Nm)
 tyre/suspension blocks around +0x120..+0x1D0 (per wheel: pos x,y,z, radius?, ...) unverified."""
import struct, sys, json, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bchunk import walk

def records(buf):
    for d, off, cid, size, k in walk(buf):
        if cid == 0x00034600:
            body = off + 16
            for r in range((size - 8) // 2192):
                yield buf[body + r * 2192: body + (r + 1) * 2192]

def parse(rec):
    f = lambda o: struct.unpack_from('<f', rec, o)[0]
    name = rec[:0x20].split(b'\0')[0].decode('latin1')
    def box(base):
        n = struct.unpack_from('<I', rec, base + 0x18)[0]
        rat = [f(base + 0x28 + 4 * i) for i in range(max(0, min(n, 8)))]
        return {'final_drive': round(f(base + 8), 3), 'gears': n, 'reverse': round(f(base + 0x20), 3), 'ratios': [round(x, 3) for x in rat]}
    return {'name': name, 'make': rec[0xC0:0xE0].split(b'\0')[0].decode('latin1'),
            'mass_kg': round(f(0x220) * 1000, 1),
            'idle_rpm': f(0x300), 'redline_rpm': f(0x304), 'limiter_rpm': f(0x308),
            'torque_nm_9pt': [round(x * 1000, 1) for x in struct.unpack_from('<9f', rec, 0x310)],
            'gearbox_stock': box(0x2C0), 'gearbox_upg': [box(0x460), box(0x4A0), box(0x4E0)]}

if __name__ == '__main__':
    buf = open(sys.argv[1], 'rb').read()
    out = [parse(r) for r in records(buf)]
    if len(sys.argv) > 2: json.dump(out, open(sys.argv[2], 'w'), indent=1)
    for c in out:
        g = c['gearbox_stock']
        print('%-12s %-9s mass %6.0f kg  peak %5.0f Nm  idle/red/lim %4.0f/%4.0f/%4.0f  %d-speed final %.2f  1st %.2f top %.2f' % (
            c['name'], c['make'], c['mass_kg'], max(c['torque_nm_9pt']), c['idle_rpm'], c['redline_rpm'], c['limiter_rpm'], g['gears'], g['final_drive'], g['ratios'][0] if g['ratios'] else 0, g['ratios'][-1] if g['ratios'] else 0))
