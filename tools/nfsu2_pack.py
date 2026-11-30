#!/usr/bin/env python3
"""NFSU2 -> GSN1 pack for the GSVR NFS world (VRChat), built from the player's OWN NFSU2 install. Python 3 stdlib only (the frozen companion has no
Pillow / pypy; pypy3 is faster). BYOG: nothing from the game is in any repo; the pack goes where --out says (the companion cache).
Vendored into the goldsrc repo as tools/nfsu2_pack.py with its readers (tools/nfsu2_sync.sh + tools/nfsu2_SOURCE.txt).

  nfsu2_pack.py build car 350z   --game-root <install> --out pack.gsn [--paint 200,20,30]
  nfsu2_pack.py build room crib01 --game-root <install> --out pack.gsn [--max-px 256]
  nfsu2_pack.py build track c4301 --game-root <install> --out pack.gsn [--max-px 256] [--margin 80]
  nfsu2_pack.py check pack.gsn [--json]      validate + summary (exit 1 on error)
  nfsu2_pack.py --version
Progress: '@plan' / '@progress <stage> <done> <total>' lines (same protocol as the companion's buildprog).

── GSN1 layout ── little endian, every section 4-byte aligned
 header 32 B: char[4] "GSN1", i32 version (1), i32 kind (1 car, 2 room, 3 track), i32 N sections, i32 dirOffset (32), i32 flags 0, i32 0, i32 0
 directory at dirOffset: N x {char[4] tag, i32 byteOffset, i32 byteSize, i32 count}; unknown tags are skipped by the loader.
 NAME  utf-8 "<spec>\n<display name>"                                   count = bytes
 MESH  M x 12 x 4 B: i0 firstVertex i1 vertexCount i2 firstIndex i3 indexCount i4 role i5 flags f6..f8 origin (Unity, metres) i9 tag i10 i11 = 0
       roles: 0 car body (opaque, vertex colour, paint where rect.x < 0), 1 car glass (vertex RGBA blended), 2 car wheel (hub-local, tag = wheel 0 FL 1 FR 2 RL 3 RR),
              3 world opaque (atlas + prelight vertex colour, alpha test), 4 turntable (room DISC01, same material as 3), 5 collision (no render: ground + walls)
       indices are relative to firstVertex (block copy into the mesh), vertices are mesh-local (origin added by the loader for roles 2/4).
 VPOS  V x f32 3 (Unity: x right, y up, z forward; NFS (x fwd, y left, z up) -> (-y, z, x), a reflection: triangle winding is reversed)
 VUV0  V x f32 2 (texture tiles; the shader takes frac())      VREC V x f32 4 atlas rect (x, y, w, h) of the vertex's texture, 0 = untextured, x = -1 = car paint
 VCOL  V x u8 4 RGBA (prelight / material colour; car glass alpha)   VNRM V x f32 3 (car only)     IDX  I x i32
 ATLS  i32 w, h, mips, then RGBA32 mip levels (row 0 = v 0 = the first image row; NFS uv are D3D style so no flip)   count = mips
 PHYS  car only, f32 x PHYS_COUNT (indices P_* below; values from GLOBALB.BUN chunk 0x34600, docs/formats.md)
 PATH  track only, nodes x f32 4: x, y, z (Unity, recentred), cumulative distance (m)       count = nodes
 TRAK  track only, f32 16: [0..2] start xyz [3] start yaw (rad, Unity: 0 = +z, + = right) [4] lap length [5] start line distance along PATH
       [6..8] recentre offset (NFS world x, y, z) [9] node count [10] quads used [11] objects used [12..15] 0
"""
import array, json, math, os, struct, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ug2geom, tpk, dxt, globalb_dump, carparts, trackdata          # noqa: E402

VERSION = "nfsu2pack-1"
PACK_REV = 1
MAX_PACK = 100 * 1024 * 1024
KIND_CAR, KIND_ROOM, KIND_TRACK = 1, 2, 3
ROLE_BODY, ROLE_GLASS, ROLE_WHEEL, ROLE_WORLD, ROLE_TURNTABLE, ROLE_COLLIDE = 0, 1, 2, 3, 4, 5
ROOMS = ("crib01", "carlot01", "showroom", "paintshop01", "partsshop01", "perfshop01", "audioshop01", "megaloshop01")
# PHYS indices (GsvrNfsWorld / GsvrNfsPack read them by these numbers)
P_VER, P_MASS, P_LEN, P_WID, P_HGT, P_IXX, P_IYY, P_IZZ, P_IDLE, P_RED, P_LIM = range(11)
P_TQ = 11            # 9 torque points (Nm)
P_TQRPM = 20         # 9 rpm values (evenly spaced idle..redline: HYPOTHESIS, docs/formats.md)
P_NGEAR, P_FINAL, P_REV, P_RATIO = 29, 30, 31, 32    # 6 forward ratios (0 padded)
P_WHEEL = 38         # 4 x (x, y, z, radius), car-local Unity, order FL FR RL RR, y = hub height above the ground plane
P_WWIDTH = 54        # 4 tyre widths
P_EBRAKE = 58        # 9 engine-braking torque points (Nm)
P_AERO, P_FREQF, P_FREQR, P_DRIVE, P_CGH = 67, 68, 69, 70, 71
PHYS_COUNT = 72
SKIP_TEX = ("GLOW", "FLARE")         # additive light sprites: drawn opaque they are squares -> left out (prototype)


def progress(stage, done, total):
    print("@progress %s %d %d" % (stage, done, total), flush=True)


def conv(x, y, z):
    """NFS (x fwd, y left, z up) -> Unity (x right, y up, z fwd)."""
    return (-y, z, x)


# ───────────────────────── geometry accumulator ─────────────────────────
class Geo:
    def __init__(self):
        self.pos = array.array('f'); self.uv = array.array('f'); self.rect = array.array('f'); self.col = bytearray(); self.nrm = array.array('f')
        self.idx = array.array('i'); self.meshes = []; self.has_nrm = False
        self._open = None

    def begin(self, role, origin=(0.0, 0.0, 0.0), tag=0, flags=0):
        self._open = [len(self.pos) // 3, 0, len(self.idx), 0, role, flags, origin, tag]

    def vert(self, p, uv=(0.0, 0.0), rect=(0.0, 0.0, 0.0, 0.0), rgba=(255, 255, 255, 255), n=(0.0, 1.0, 0.0)):
        self.pos.extend(p); self.uv.extend(uv); self.rect.extend(rect); self.col.extend(bytes(rgba)); self.nrm.extend(n)
        return len(self.pos) // 3 - 1 - self._open[0]

    def tri(self, a, b, c):
        self.idx.extend((a, b, c))

    def end(self):
        m = self._open; self._open = None
        m[1] = len(self.pos) // 3 - m[0]; m[3] = len(self.idx) - m[2]
        if m[3] > 0:
            self.meshes.append(m)
        else:          # drop the empty mesh's vertices
            del self.pos[m[0] * 3:]; del self.uv[m[0] * 2:]; del self.rect[m[0] * 4:]; del self.col[m[0] * 4:]; del self.nrm[m[0] * 3:]

    def nverts(self):
        return len(self.pos) // 3


# ───────────────────────── texture atlas ─────────────────────────
def downscale(rgba, w, h):
    """2x2 box filter (w, h >= 2 each, else 1-D)."""
    nw, nh = max(1, w // 2), max(1, h // 2)
    out = bytearray(nw * nh * 4)
    sx = 2 if w > 1 else 1; sy = 2 if h > 1 else 1
    for y in range(nh):
        r0 = (y * sy) * w * 4; r1 = (y * sy + sy - 1) * w * 4; o = y * nw * 4
        for x in range(nw):
            a = r0 + x * sx * 4; b = a + (sx - 1) * 4; c = r1 + x * sx * 4; d = c + (sx - 1) * 4
            for k in range(4):
                out[o + k] = (rgba[a + k] + rgba[b + k] + rgba[c + k] + rgba[d + k] + 2) >> 2
            o += 4
    return out, nw, nh


def pack_atlas(texs, max_px=256, gutter=4, mips=4, min_w=256):
    """texs: {key: (w, h, rgba)} -> (W, H, mip bytes list, {key: (x, y, w, h) normalised}). Shelf packing, wrapped gutter (tiling textures)."""
    items = []
    for k, (w, h, rgba) in texs.items():
        while w > max_px or h > max_px:
            rgba, w, h = downscale(rgba, w, h)
        items.append((k, w, h, rgba))
    items.sort(key=lambda t: (-t[2], -t[1], str(t[0])))
    W = min_w
    while True:
        x = y = shelf = 0; place = {}
        ok = True
        for k, w, h, _ in items:
            cw, chh = w + 2 * gutter, h + 2 * gutter
            if cw > W: ok = False; break
            if x + cw > W: y += shelf; x = 0; shelf = 0
            place[k] = (x + gutter, y + gutter); x += cw; shelf = max(shelf, chh)
        used = y + shelf
        if ok and used <= W: break
        W *= 2
        if W > 4096: raise RuntimeError("atlas does not fit 4096")
    H = W
    while H // 2 >= used and H > 8: H //= 2
    base = bytearray(W * H * 4)
    rects = {}
    for k, w, h, rgba in items:
        px, py = place[k]
        for yy in range(-gutter, h + gutter):
            sy = yy % h; row = (py + yy) * W
            src = bytes(rgba[sy * w * 4:(sy + 1) * w * 4])
            if gutter < w: seg = src[(w - gutter) * 4:] + src + src[:gutter * 4]
            else: seg = b''.join(src[(xx % w) * 4:(xx % w) * 4 + 4] for xx in range(-gutter, w + gutter))
            o = (row + px - gutter) * 4
            base[o:o + len(seg)] = seg
        rects[k] = (px / W, py / H, w / W, h / H)
    levels = [bytes(base)]; cur, cw, chh = base, W, H
    for _ in range(1, mips):
        cur, cw, chh = downscale(cur, cw, chh); levels.append(bytes(cur))
    return W, H, levels, rects


def tex_rgba(t, force_opaque):
    """tpk texture -> RGBA (DXT1 keeps its 1-bit alpha = cut-out; DXT3/5 alpha is a gloss mask in NFSU2 rooms/tracks -> opaque)."""
    rgba = bytearray(tpk.to_rgba(t))
    if force_opaque or t['fmt'] != 0x22:
        rgba[3::4] = b'\xff' * (len(rgba) // 4)
    return rgba


# ───────────────────────── car ─────────────────────────
def find_dir(root, *names):
    """case-insensitive path below root (installs copied from Windows keep their case, the Mac file system may not)."""
    cur = root
    for n in names:
        try:
            hit = next((e for e in os.listdir(cur) if e.lower() == n.lower()), None)
        except OSError:
            hit = None
        if hit is None: raise FileNotFoundError(os.path.join(cur, n))
        cur = os.path.join(cur, hit)
    return cur


def car_ids(root):
    """cars of the install = GLOBALB physics records whose CARS/<NAME>/GEOMETRY.BIN exists (lower-case ids)."""
    buf = open(find_dir(root, 'GLOBAL', 'GLOBALB.BUN'), 'rb').read()
    out = []
    for r in globalb_dump.records(buf):
        n = r[:0x20].split(b'\0')[0].decode('latin1')
        try:
            find_dir(root, 'CARS', n, 'GEOMETRY.BIN'); out.append(n.lower())
        except FileNotFoundError:
            pass
    return out


def phys_values(rec):
    d = globalb_dump.parse(rec)
    f = lambda o, n=1: struct.unpack_from('<%df' % n, rec, o)
    P = [0.0] * PHYS_COUNT
    P[P_VER] = 1; P[P_MASS] = d['mass_kg']
    P[P_LEN], P[P_WID], P[P_HGT] = f(0x224, 3)
    P[P_IXX], P[P_IYY], P[P_IZZ] = f(0x230)[0] * 1000, f(0x244)[0] * 1000, f(0x258)[0] * 1000
    P[P_IDLE], P[P_RED], P[P_LIM] = d['idle_rpm'], d['redline_rpm'], d['limiter_rpm']
    for i, v in enumerate(d['torque_nm_9pt']): P[P_TQ + i] = v
    for i in range(9): P[P_TQRPM + i] = d['idle_rpm'] + (d['redline_rpm'] - d['idle_rpm']) * i / 8.0
    g = d['gearbox_stock']; P[P_NGEAR] = min(6, g['gears']); P[P_FINAL] = g['final_drive']; P[P_REV] = abs(g['reverse'])
    for i, r in enumerate(g['ratios'][:6]): P[P_RATIO + i] = r
    mounts = carparts.wheel_mounts(rec)
    order = sorted(mounts, key=lambda m: (not m['front'], not m['left']))     # FL FR RL RR
    for i, m in enumerate(order):
        x, y, _z = m['pos']; u = conv(x, y, m['radius'])
        P[P_WHEEL + i * 4:P_WHEEL + i * 4 + 4] = [u[0], u[1], u[2], m['radius']]; P[P_WWIDTH + i] = m['width']
    for i, v in enumerate(f(0x3E0, 9)): P[P_EBRAKE + i] = v * 1000
    P[P_AERO] = f(0x270)[0]; P[P_FREQF] = f(0x1E0 + 12)[0]; P[P_FREQR] = f(0x200 + 12)[0]
    P[P_DRIVE] = -1.0; P[P_CGH] = -1.0          # drivetrain layout + CG height: not located in the record yet (world uses placeholders)
    return P, order


def build_car(root, cid, paint=(200, 20, 30)):
    car = cid.upper()
    items, _m = carparts.build(root, car, paint)
    rec = carparts.phys_record(root, car)
    P, order = phys_values(rec)
    g = Geo()
    body = [(p, r) for p, r in items if r in ('body', 'brake')]
    wheels = [p for p, r in items if r == 'wheel']
    # opaque + glass of the body
    for want_glass in (False, True):
        g.begin(ROLE_GLASS if want_glass else ROLE_BODY)
        for p, role in body:
            emit_car_part(g, p, role, paint, want_glass, (0.0, 0.0, 0.0))
        g.end()
    # wheels: hub-local (rebuild the part at the origin; carparts.build placed it at the mount)
    ow = carparts.own_wheels(ug2geom.parse(open(find_dir(root, 'CARS', car, 'GEOMETRY.BIN'), 'rb').read()), car)
    for i, m in enumerate(order):
        wp = ow['front_wheel'] if m['front'] else ow['rear_wheel']
        if wp is None: continue
        q = carparts.xform_part(wp, (0.0, 0.0, 0.0), not m['left'])
        x, y, _z = m['pos']; o = conv(x, y, m['radius'])
        g.begin(ROLE_WHEEL, o, i)
        emit_car_part(g, q, 'wheel', paint, False, (0.0, 0.0, 0.0))
        g.end()
    name = "%s %s" % (globalb_dump.parse(rec)['make'].title(), car)
    return {'kind': KIND_CAR, 'geo': g, 'phys': P, 'name': name, 'stats': {'tris': len(g.idx) // 3, 'wheels': len(order)}}


def emit_car_part(g, p, role, paint, want_glass, off):
    V = p['verts']; remap = {}
    for si, (cnt, texi, mati, start) in enumerate(p['subs']):
        name = carparts.mat_of(p, si)
        rgb, alpha, kind = carparts.mat_style(name, paint)
        if kind == 'skip': continue
        if role in ('wheel', 'brake') and name in ('PLAINNOTHING', 'WHEELBLUR'): continue
        if (kind == 'glass') != want_glass: continue
        ix = p['idx']; remap.clear()
        for t in range(start, start + cnt - 2, 3):
            a, b, c = ix[t], ix[t + 1], ix[t + 2]
            if a == b or b == c or a == c: continue
            out = []
            for k in (a, b, c):
                if k not in remap:
                    v = V[k]
                    rect = (-1.0, 0.0, 0.0, 0.0) if kind == 'paint' else (0.0, 0.0, 0.0, 0.0)
                    col = (255, 255, 255, 255) if kind == 'paint' else (rgb[0], rgb[1], rgb[2], int(alpha * 255))
                    remap[k] = g.vert(conv(v[0] + off[0], v[1] + off[1], v[2] + off[2]), (v[7], v[8]), rect, col, conv(v[3], v[4], v[5]))
                out.append(remap[k])
            g.tri(out[0], out[2], out[1])           # reflection -> reverse winding


# ───────────────────────── textured world geometry (rooms, tracks) ─────────────────────────
def emit_world_parts(g, parts, texrect, skip_keys, role, origin=(0.0, 0.0, 0.0), recentre=(0.0, 0.0, 0.0)):
    """parts in NFS world space; texrect {key: rect}; one mesh for all parts (role)."""
    g.begin(role, origin)
    for p in parts:
        V = p['verts']; remap = {}
        for cnt, texi, _mati, start in p['subs']:            # submesh +0x1C texture-slot index, +0x20 material index (docs/formats.md)
            key = p['slots'][texi] if texi < len(p['slots']) else None
            if key in skip_keys: continue
            rect = texrect.get(key, (0.0, 0.0, 0.0, 0.0))
            ix = p['idx']; remap.clear()
            for t in range(start, start + cnt - 2, 3):
                a, b, c = ix[t], ix[t + 1], ix[t + 2]
                if a == b or b == c or a == c: continue
                out = []
                for k in (a, b, c):
                    if k not in remap:
                        v = V[k]; col = v[6]
                        rgba = ((col >> 16) & 255, (col >> 8) & 255, col & 255, 255)
                        remap[k] = g.vert(conv(v[0] - recentre[0], v[1] - recentre[1], v[2] - recentre[2]), (v[7], v[8]), rect, rgba)
                    out.append(remap[k])
                g.tri(out[0], out[2], out[1])
    g.end()


def texture_set(packs, keys, max_px, stage):
    """-> ({key: (w, h, rgba)}, skip_keys) for the slot keys used; GLOW / FLARE / SHD_ textures are skipped (additive sprites / shadow blobs)."""
    by = {}
    for t in packs:
        if 'pix' in t and t['key'] in keys and t['key'] not in by: by[t['key']] = t
    out, skip = {}, set()
    for n, (k, t) in enumerate(sorted(by.items())):
        nm = t['name'].upper()
        if nm.startswith('SHD_') or any(w in nm for w in SKIP_TEX): skip.add(k); continue
        try:
            out[k] = (t['w'], t['h'], tex_rgba(t, False))
        except Exception:          # noqa: BLE001 - one undecodable texture must not stop the pack (drawn untextured)
            pass
        progress(stage, n + 1, len(by))
    return out, skip


def build_room(root, rid, max_px=256):
    fn = next((f for f in os.listdir(find_dir(root, 'FRONTEND', 'PLATFORMS')) if f.lower() == rid + '.bin'), None)
    if fn is None: raise FileNotFoundError(rid)
    b = open(os.path.join(find_dir(root, 'FRONTEND', 'PLATFORMS'), fn), 'rb').read()
    parts = [trackdata.world_part(p) for p in ug2geom.parse(b) if p['verts'] and p['idx']]
    packs = [t for t in tpk.read_raw_packs(b) if t['name'] not in ('XPOS', 'XNEG', 'YPOS', 'YNEG', 'ZPOS', 'ZNEG')]
    keys = set(s for p in parts for s in p['slots'])
    texs, skip = texture_set(packs, keys, max_px, 'textures')
    W, H, levels, rects = pack_atlas(texs, max_px)
    g = Geo()
    disc = [p for p in parts if p['name'] == 'DISC01']
    rest = [p for p in parts if not p['name'].startswith('DISC')]
    emit_world_parts(g, rest, rects, skip, ROLE_WORLD)
    emit_world_parts(g, disc, rects, skip, ROLE_TURNTABLE)
    return {'kind': KIND_ROOM, 'geo': g, 'atlas': (W, H, levels), 'name': os.path.splitext(fn)[0],
            'stats': {'tris': len(g.idx) // 3, 'textures': len(texs), 'atlas': '%dx%d' % (W, H)}}


# ───────────────────────── track ─────────────────────────
def point_in_quad(q, x, y):
    """q: 4 (x, y, z) points (may repeat: triangle). Even-odd test."""
    inside = False; n = len(q)
    for i in range(n):
        x1, y1 = q[i][0], q[i][1]; x2, y2 = q[i - 1][0], q[i - 1][1]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-9) + x1: inside = not inside
    return inside


def is_wall(q):
    zs = [p[2] for p in q]
    return max(abs(z) for z in zs) >= 126.0 or max(zs) - min(zs) > 1.0


def node_z(ground, x, y, prev):
    """height of the drivable surface under (x, y): the quad containing it whose z is closest to prev (None: highest)."""
    best = None
    for f, q in ground:
        xs = [p[0] for p in q]; ys = [p[1] for p in q]
        if not (min(xs) <= x <= max(xs) and min(ys) <= y <= max(ys)) or not point_in_quad(q, x, y): continue
        z = sum(p[2] for p in q) / 4
        if best is None or (abs(z - prev) < abs(best - prev) if prev is not None else z > best): best = z
    if best is None:     # outside every quad: nearest centre
        d = None
        for f, q in ground:
            cx = sum(p[0] for p in q) / 4; cy = sum(p[1] for p in q) / 4; dd = (cx - x) ** 2 + (cy - y) ** 2
            if d is None or dd < d: d = dd; best = sum(p[2] for p in q) / 4
    return best if best is not None else 0.0


def project_on_path(pts, cum, x, y):
    """closest point of the closed polyline (pts xy, cum distances) to (x, y) -> distance along it."""
    best = None; n = len(pts)
    for i in range(n):
        ax, ay = pts[i]; bx, by = pts[(i + 1) % n]; dx, dy = bx - ax, by - ay; L2 = dx * dx + dy * dy or 1e-9
        t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / L2)); px, py = ax + dx * t, ay + dy * t
        d = (px - x) ** 2 + (py - y) ** 2
        if best is None or d < best[0]: best = (d, cum[i] + t * math.sqrt(L2))
    return best[1]


def point_at(pts3, cum, total, s):
    s %= total; n = len(pts3)
    for i in range(n):
        a = cum[i]; b = cum[i + 1] if i + 1 < n else total
        if a <= s <= b:
            t = (s - a) / ((b - a) or 1e-9); p, q = pts3[i], pts3[(i + 1) % n]
            return tuple(p[k] + (q[k] - p[k]) * t for k in range(3)), math.atan2(q[0] - p[0], q[1] - p[1])
    return pts3[0], 0.0


def collision_tris(quads, ground_for_walls):
    """-> (ground tris, wall tris) in NFS space. Ground quads -> 2 tris (degenerate skipped); infinite walls (z +-127) are extruded over the height
    range of the drivable quads within 8 m (min - 1 .. max + 3 m); walls are emitted double sided."""
    ground, walls = [], []
    for f, q in quads:
        pts = []
        for p in q:
            if not pts or (abs(p[0] - pts[-1][0]) + abs(p[1] - pts[-1][1]) + abs(p[2] - pts[-1][2])) > 1e-4: pts.append(p)
        if len(pts) > 2 and pts[0] == pts[-1]: pts.pop()
        if not is_wall(q):
            for i in range(1, len(pts) - 1): ground.append((pts[0], pts[i], pts[i + 1]))
            continue
        if max(abs(p[2]) for p in q) >= 126.0:
            xy = []
            for p in q:
                if not any(abs(p[0] - a) + abs(p[1] - b) < 1e-3 for a, b in xy): xy.append((p[0], p[1]))
            if len(xy) < 2: continue
            mx, my = (xy[0][0] + xy[1][0]) / 2, (xy[0][1] + xy[1][1]) / 2
            zs = [z for gx, gy, z in ground_for_walls if (gx - mx) ** 2 + (gy - my) ** 2 < 64.0]
            if not zs: continue
            z0, z1 = min(zs) - 1.0, max(zs) + 3.0
            a, b = xy[0], xy[1]
            A, B, C, D = (a[0], a[1], z0), (b[0], b[1], z0), (b[0], b[1], z1), (a[0], a[1], z1)
        else:
            if len(pts) < 3: continue
            A, B, C = pts[0], pts[1], pts[2]; D = pts[3] if len(pts) > 3 else None
            walls.append((A, B, C)); walls.append((A, C, B))
            if D: walls.append((A, C, D)); walls.append((A, D, C))
            continue
        walls += [(A, B, C), (A, C, D), (A, C, B), (A, D, C)]
    return ground, walls


def build_track(root, spec, max_px=256, margin=80.0):
    reg, ev = spec[0].upper(), spec[1:]
    tdir = find_dir(root, 'TRACKS')
    pb = open(find_dir(root, 'TRACKS', 'ROUTESL4R' + reg, 'Paths%s.bin' % ev), 'rb').read()
    nodes = trackdata.path_order(trackdata.path_segments_buf(pb))
    if not nodes or len(nodes) < 4: raise RuntimeError("event %s: no path nodes" % spec)
    buf = open(find_dir(root, 'TRACKS', 'STREAML4R%s.BUN' % reg), 'rb').read()
    progress('parse', 0, 1)
    parts = ug2geom.parse(buf); progress('parse', 1, 1)
    xs = [a for a, b in nodes]; ys = [b for a, b in nodes]
    X0, X1, Y0, Y1 = min(xs) - margin, max(xs) + margin, min(ys) - margin, max(ys) + margin
    quads = [q for q in trackdata.collision_quads(buf) if any(X0 - 20 < p[0] < X1 + 20 and Y0 - 20 < p[1] < Y1 + 20 for p in q[1])]
    ground_q = [(f, q) for f, q in quads if not is_wall(q)]
    gpts = [(sum(p[0] for p in q) / 4, sum(p[1] for p in q) / 4, sum(p[2] for p in q) / 4) for f, q in ground_q]
    # path heights (continuity from the start graphic or the highest surface)
    sel = []
    for p in parts:
        if not p['verts'] or not p['idx']: continue
        w = trackdata.world_part(p); px = [v[0] for v in w['verts']]; py = [v[1] for v in w['verts']]; pz = [v[2] for v in w['verts']]
        if max(px) - min(px) > 3000 or max(py) - min(py) > 3000: continue
        if max(px) < X0 or min(px) > X1 or max(py) < Y0 or min(py) > Y1: continue
        w['zr'] = (min(pz), max(pz)); w['xy'] = (min(px), max(px), min(py), max(py)); sel.append(w)
    sf = next((w for w in sel if w['name'].upper() == ev + '_STARTFINGRAPHIC'), None)
    prev = sf['zr'][0] if sf else None
    pts3 = []
    for x, y in nodes:
        z = node_z(ground_q, x, y, prev); prev = z; pts3.append((x, y, z))
    cum = [0.0]
    for i in range(1, len(pts3)): cum.append(cum[-1] + math.hypot(pts3[i][0] - pts3[i - 1][0], pts3[i][1] - pts3[i - 1][1]))
    total = cum[-1] + math.hypot(pts3[0][0] - pts3[-1][0], pts3[0][1] - pts3[-1][1])
    s_line = project_on_path(nodes, cum, (sf['xy'][0] + sf['xy'][1]) / 2, (sf['xy'][2] + sf['xy'][3]) / 2) if sf else 0.0
    # roof slabs: flat objects over the path whose underside is > 3 m above every drivable quad under them (the open TRN_VL_TERRAIN02 layer)
    keep = []
    dropped = []
    for w in sel:
        x0, x1, y0, y1 = w['xy']; z0, z1 = w['zr']
        if z1 - z0 < 3.0:
            under = [gz for gx, gy, gz in gpts if x0 <= gx <= x1 and y0 <= gy <= y1]
            if under and z0 > max(under) + 3.0 and any(x0 <= x <= x1 and y0 <= y <= y1 for x, y in nodes):
                dropped.append(w['name']); continue
        keep.append(w)
    # recentre on the start line
    (sx, sy, sz), _h = point_at(pts3, cum, total, s_line)
    O = (sx, sy, sz)
    # textures: stream TPKs + LOC4DYNTEX (compressed) + InGameCommon / GLOBALB raw TPKs
    keys = set(s for w in keep for s in w['slots'])
    packs = tpk.read_raw_packs(buf)
    try: packs += tpk.read_pack(open(find_dir(root, 'TRACKS', 'LOC4DYNTEX.BIN'), 'rb').read())
    except (OSError, FileNotFoundError, ValueError): pass
    for f in (('GLOBAL', 'InGameCommon.bun'), ('GLOBAL', 'GLOBALB.BUN')):
        try: packs += tpk.read_raw_packs(open(find_dir(root, *f), 'rb').read())
        except (OSError, FileNotFoundError): pass
    texs, skip = texture_set(packs, keys, max_px, 'textures')
    progress('atlas', 0, 1)
    W, H, levels, rects = pack_atlas(texs, max_px)
    progress('atlas', 1, 1)
    g = Geo()
    emit_world_parts(g, keep, rects, skip, ROLE_WORLD, recentre=O)
    gt, wt = collision_tris(quads, gpts)
    g.begin(ROLE_COLLIDE)
    for tri_ in gt + wt:
        P = [conv(p[0] - O[0], p[1] - O[1], p[2] - O[2]) for p in tri_]
        # ground: face up in Unity (cross(b-a, c-a).y > 0 with Unity's clockwise front face -> normal = cross(c-a, b-a)) ; walls keep both orders
        a, b, c = P
        ny = (c[2] - a[2]) * (b[0] - a[0]) - (c[0] - a[0]) * (b[2] - a[2])
        ia = g.vert(a); ib = g.vert(b); ic = g.vert(c)
        if tri_ in wt or ny >= 0: g.tri(ia, ib, ic)
        else: g.tri(ia, ic, ib)
    g.end()
    path = array.array('f')
    for (x, y, z), c in zip(pts3, cum):
        u = conv(x - O[0], y - O[1], z - O[2]); path.extend((u[0], u[1], u[2], c))
    (bx, by, bz), hdg = point_at(pts3, cum, total, s_line - 8.0)
    st = conv(bx - O[0], by - O[1], bz - O[2])
    # heading in Unity: direction (dx_u, dz_u) = conv(dx, dy, 0) = (-dy, 0, dx) -> yaw = atan2(dx_u, dz_u)
    (p1, _), (p2, _) = point_at(pts3, cum, total, s_line - 9.0), point_at(pts3, cum, total, s_line - 7.0)
    du = conv(p2[0] - p1[0], p2[1] - p1[1], 0.0); yaw = math.atan2(du[0], du[2])
    trak = [st[0], st[1], st[2], yaw, total, s_line, O[0], O[1], O[2], float(len(pts3)), float(len(quads)), float(len(keep)), 0, 0, 0, 0]
    return {'kind': KIND_TRACK, 'geo': g, 'atlas': (W, H, levels), 'path': path, 'trak': trak, 'name': 'L4R%s event %s' % (reg, ev),
            'stats': {'tris': len(g.idx) // 3, 'render_tris': g.meshes[0][3] // 3 if g.meshes else 0, 'collide_tris': len(gt) + len(wt),
                      'ground_tris': len(gt), 'wall_tris': len(wt), 'textures': len(texs), 'atlas': '%dx%d' % (W, H), 'objects': len(keep),
                      'dropped_roof': dropped, 'nodes': len(pts3), 'lap_m': round(total, 1), 'start_line_m': round(s_line, 1),
                      'start_found': sf is not None}}


# ───────────────────────── GSN1 writer / reader ─────────────────────────
def encode(pk, spec):
    g = pk['geo']
    sec = []
    name = (spec + "\n" + pk.get('name', '')).encode('utf-8')
    sec.append((b'NAME', name, len(name)))
    mb = bytearray()
    for fv, vc, fi, ic, role, flags, org, tag in g.meshes:
        mb += struct.pack('<6i3fi2i', fv, vc, fi, ic, role, flags, org[0], org[1], org[2], tag, 0, 0)
    sec.append((b'MESH', bytes(mb), len(g.meshes)))
    V = g.nverts()
    sec.append((b'VPOS', g.pos.tobytes(), V)); sec.append((b'VUV0', g.uv.tobytes(), V)); sec.append((b'VREC', g.rect.tobytes(), V))
    sec.append((b'VCOL', bytes(g.col), V))
    if pk['kind'] == KIND_CAR: sec.append((b'VNRM', g.nrm.tobytes(), V))
    sec.append((b'IDX ', g.idx.tobytes(), len(g.idx)))
    if 'atlas' in pk:
        W, H, levels = pk['atlas']
        sec.append((b'ATLS', struct.pack('<3i', W, H, len(levels)) + b''.join(levels), len(levels)))
    if 'phys' in pk: sec.append((b'PHYS', array.array('f', pk['phys']).tobytes(), len(pk['phys'])))
    if 'path' in pk: sec.append((b'PATH', pk['path'].tobytes(), len(pk['path']) // 4))
    if 'trak' in pk: sec.append((b'TRAK', array.array('f', pk['trak']).tobytes(), 16))
    n = len(sec); off = 32 + 16 * n
    out = bytearray(struct.pack('<4s7i', b'GSN1', PACK_REV, pk['kind'], n, 32, 0, 0, 0))
    body = bytearray(); dirb = bytearray()
    for tag, data, cnt in sec:
        pad = (-len(data)) % 4
        dirb += struct.pack('<4s3i', tag, off + len(body), len(data), cnt)
        body += data + b'\0' * pad
    return bytes(out + dirb + body)


def decode(b):
    """-> {tag: (offset, size, count)} + header; raises on any inconsistency (also used by the companion's validator)."""
    if len(b) < 32 or b[:4] != b'GSN1': raise ValueError("not a GSN1 pack")
    if len(b) > MAX_PACK: raise ValueError("pack too large for VRChat")
    ver, kind, n, doff = struct.unpack_from('<4i', b, 4)
    if ver != PACK_REV or kind not in (1, 2, 3) or not 1 <= n <= 64 or doff != 32 or doff + 16 * n > len(b): raise ValueError("bad GSN1 header")
    secs = {}
    for i in range(n):
        tag, o, s, c = struct.unpack_from('<4s3i', b, doff + 16 * i)
        if o % 4 or o < doff + 16 * n or s < 0 or o + s > len(b): raise ValueError("bad section %r" % tag)
        secs[tag.decode('latin1')] = (o, s, c)
    for t in ('NAME', 'MESH', 'VPOS', 'VUV0', 'VREC', 'VCOL', 'IDX '):
        if t not in secs: raise ValueError("section %s missing" % t)
    V = secs['VPOS'][2]; I = secs['IDX '][2]; M = secs['MESH'][2]
    exp = {'VPOS': V * 12, 'VUV0': V * 8, 'VREC': V * 16, 'VCOL': V * 4, 'IDX ': I * 4, 'MESH': M * 48}
    if 'VNRM' in secs: exp['VNRM'] = V * 12
    for t, sz in exp.items():
        if secs[t][1] != sz or (t != 'IDX ' and t != 'MESH' and secs[t][2] != V): raise ValueError("section %s size" % t)
    for i in range(M):
        fv, vc, fi, ic, role = struct.unpack_from('<5i', b, secs['MESH'][0] + 48 * i)
        if fv < 0 or vc < 0 or fv + vc > V or fi < 0 or ic < 0 or fi + ic > I or ic % 3 or role not in range(6): raise ValueError("mesh %d out of range" % i)
        idx = struct.unpack_from('<%di' % ic, b, secs['IDX '][0] + 4 * fi)
        if idx and (min(idx) < 0 or max(idx) >= vc): raise ValueError("mesh %d index out of range" % i)
    if 'ATLS' in secs:
        o, s, c = secs['ATLS']; W, H, mips = struct.unpack_from('<3i', b, o)
        if not (8 <= W <= 4096 and 8 <= H <= 4096 and 1 <= mips <= 8) or 12 + sum((W >> l) * (H >> l) * 4 for l in range(mips)) != s: raise ValueError("atlas size")
    if kind == KIND_CAR and secs.get('PHYS', (0, 0, 0))[2] != PHYS_COUNT: raise ValueError("car without PHYS")
    if kind == KIND_TRACK:
        if 'PATH' not in secs or 'TRAK' not in secs or secs['PATH'][2] < 4 or secs['PATH'][1] != secs['PATH'][2] * 16: raise ValueError("track without PATH/TRAK")
    return {'kind': kind, 'sections': secs, 'vertices': V, 'indices': I, 'meshes': M, 'size': len(b)}


def summary(b):
    d = decode(b); s = d['sections']; out = dict(d); out['sections'] = {k: v[1] for k, v in s.items()}
    o, sz, _ = s['NAME']; out['name'] = b[o:o + sz].decode('utf-8')
    out['mesh_roles'] = [struct.unpack_from('<5i', b, s['MESH'][0] + 48 * i)[4] for i in range(d['meshes'])]
    if 'PHYS' in s: out['phys'] = list(struct.unpack_from('<%df' % PHYS_COUNT, b, s['PHYS'][0]))
    if 'TRAK' in s: out['trak'] = list(struct.unpack_from('<16f', b, s['TRAK'][0]))
    return out


SPEC_KINDS = {'car': KIND_CAR, 'room': KIND_ROOM, 'track': KIND_TRACK}


def valid_id(kind, ident):
    import re
    if kind == 'car': return re.match(r'^[a-z0-9_]{1,16}$', ident) is not None
    if kind == 'room': return ident in ROOMS
    if kind == 'track': return re.match(r'^[abcdfghr][0-9]{4}$', ident) is not None
    return False


def build(kind, ident, root, out, max_px=256, paint=(200, 20, 30), margin=80.0):
    if kind not in SPEC_KINDS or not valid_id(kind, ident): raise ValueError("bad pack spec %s.%s" % (kind, ident))
    print("@plan parse=1 textures=4 atlas=2 write=1", flush=True)
    t0 = time.time()
    if kind == 'car': pk = build_car(root, ident, paint)
    elif kind == 'room': pk = build_room(root, ident, max_px)
    else: pk = build_track(root, ident, max_px, margin)
    data = encode(pk, 'nfsu2.%s.%s' % (kind, ident))
    decode(data)
    tmp = out + '.part'
    with open(tmp, 'wb') as fh: fh.write(data)
    os.replace(tmp, out)
    progress('write', 1, 1)
    st = dict(pk['stats']); st.update(bytes=len(data), seconds=round(time.time() - t0, 2), name=pk['name'])
    print(json.dumps(st))
    return st


def main(argv):
    if argv[:1] == ['--version']:
        print("%s-r%d" % (VERSION, PACK_REV)); return 0
    if argv[:1] == ['check']:
        b = open(argv[1], 'rb').read()
        try: s = summary(b)
        except ValueError as e: print("INVALID:", e); return 1
        print(json.dumps(s if '--json' in argv else {k: s[k] for k in ('kind', 'name', 'vertices', 'indices', 'meshes', 'size')})); return 0
    if argv[:1] == ['build'] and len(argv) >= 3:
        import argparse
        ap = argparse.ArgumentParser(); ap.add_argument('cmd'); ap.add_argument('kind'); ap.add_argument('ident')
        ap.add_argument('--game-root', required=True); ap.add_argument('--out', required=True)
        ap.add_argument('--max-px', type=int, default=256); ap.add_argument('--paint', default='200,20,30'); ap.add_argument('--margin', type=float, default=80.0)
        a = ap.parse_args(argv)
        build(a.kind, a.ident.lower(), a.game_root, a.out, a.max_px, tuple(int(x) for x in a.paint.split(',')), a.margin)
        return 0
    print(__doc__); return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
