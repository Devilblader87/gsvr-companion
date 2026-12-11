#!/usr/bin/env python3
"""NFSU2 FEng front-end reader: screen packages (.fng), language string tables and FNTF fonts. Static analysis only.
See docs/feng.md (field-by-field confidence). Verified 2026-12-02 on the owner's install (FrontB.lzc, GLOBALA.BUN, LANGUAGES/*.bin)
and against SPEED2.EXE (FUN_005554a0 package loader, FUN_00555140 ObjD tag parser, FUN_00534fc0 string tags, FUN_00541f60 track apply).

Containers: bChunk 0x30210 = u32 hash + JDLZ|HUFF compressed package, 0x30203 = uncompressed package (FrontB / GlobalB / InGame*.bun / GLOBALA),
0x30201 = font (2 x 256 B name buffers + 'FNTF'), 0x39000 = language string table (LANGUAGES/<Lang>.bin).
Package = 'FEn\\xe7' { PkHd, TypS, Res\\xcc{RsNm, RsRq}, Obj\\xcc{Butn, FOb\\xea{ObjD, Scrp*, MsgR?}*}, PkgR, Targ } (u32 tag, u32 size).
ObjD / Scrp / MsgR bodies = u16 tag + u16 size + payload.

CLI:
  nfsu2_feng.py list    <FrontB.lzc|.BUN>
  nfsu2_feng.py layout  <FrontB.lzc> <English.bin> <outdir> [screen.fng ...]     -> <screen>.json per package
  nfsu2_feng.py font    <bin with 0x30201> <texture bin> <outdir> [name]        -> <font>.png atlas + <font>.json metrics
  nfsu2_feng.py render  <FrontB.lzc> <English.bin> <out.png> <screen.fng> --tex <bin> [--tex <bin> ...] --font <font bin>:<tex bin> ...
"""
import json, math, os, struct, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bchunk import walk
import jdlz, huff

OBJ_TYPES = {1: 'image', 2: 'string', 5: 'group', 7: 'movie', 3: 'model', 4: 'list', 6: 'codelist', 8: 'effect', 9: 'colored_image', 10: 'anim_image', 11: 'simple_image', 12: 'multi_image'}
RES_TYPES = {0: 'untextured', 1: 'image', 2: 'font'}
# ObjData dword offsets (track 'To' = dword index into ObjData; exe FUN_00541f60: data + offset*4)
DATA_FIELDS = {0: ('color', 4, 'i'), 4: ('pivot', 3, 'f'), 7: ('position', 3, 'f'), 10: ('rotation', 4, 'f'), 14: ('size', 3, 'f'), 17: ('uv_tl', 2, 'f'), 19: ('uv_br', 2, 'f')}
SCREEN_W, SCREEN_H = 640, 480          # FEng screen space: origin at the centre, +y down (inferred from layouts)


def fehash(s):
    """FEng / bStringHash: h = h*33 + c, seed 0xFFFFFFFF. Script names use the UPPER-case form ('INIT' = 0x1744b3, exe FUN_005554a0)."""
    h = 0xFFFFFFFF
    for c in s.encode('latin1'): h = (h * 33 + c) & 0xFFFFFFFF
    return h


def tex_key(resource_name):
    """FEng image resource 'U2_Menu_Box.tga' -> TPK texture key = bStringHash('U2_MENU_BOX') (verified: 14/14 CareerCrib resources resolve)."""
    return fehash(resource_name.rsplit('.', 1)[0].upper())


def _unpack(body):
    m = body[:4]
    return jdlz.decode(body) if m == b'JDLZ' else huff.decode(body) if m == b'HUFF' else body


def packages(buf):
    """-> [(name, raw package bytes)] from a .BUN (or a JDLZ .lzc, decompressed first)."""
    if buf[:4] == b'JDLZ': buf = jdlz.decode(buf)
    out = []
    for _d, off, cid, size, _k in walk(buf):
        if cid == 0x30210: raw = _unpack(buf[off + 12:off + 8 + size])
        elif cid == 0x30203: raw = buf[off + 8:off + 8 + size]
        else: continue
        p = raw.find(b'PkHd')
        out.append((raw[p + 32:].split(b'\0')[0].decode('latin1'), raw))
    return out


def _chunks(b, p, e):
    if p < 0 or e > len(b) or p > e:
        raise ValueError('invalid FEng chunk range')
    while p < e:
        if e - p < 8:
            raise ValueError('truncated FEng chunk header')
        t = b[p:p + 4]; s, = struct.unpack_from('<I', b, p + 4)
        if s > e - p - 8:
            raise ValueError('truncated FEng chunk '+repr(t))
        yield t, p + 8, s
        p += 8 + s


def _tags(b, p, e):
    if p < 0 or e > len(b) or p > e:
        raise ValueError('invalid FEng tag range')
    while p < e:
        if e - p < 4:
            raise ValueError('truncated FEng tag header')
        t = b[p:p + 2].decode('latin1'); s, = struct.unpack_from('<H', b, p + 2)
        if s > e - p - 4:
            raise ValueError('truncated FEng tag '+t)
        yield t, b[p + 4:p + 4 + s]
        p += 4 + s


def _u32(d): return struct.unpack_from('<I', d)[0]


def parse_responses(d):
    """PC 54D1D0: Mi message, MC count, Ri opcode, Rs string/Ru uint, Rt extra.
    Keep response order (including branches); it is executable order, not a set.
    Unknown tags are retained for diagnostics, never interpreted as button links.
    """
    messages = []
    msg = response = None
    for tag, value in _tags(d, 0, len(d)):
        if tag in ('Mi', 'MC', 'Ri', 'Ru', 'Rt') and len(value) != 4:
            raise ValueError('invalid response '+tag)
        if tag == 'Mi':
            msg = dict(message=_u32(value), responses=[], unknown=[])
            messages.append(msg)
            response = None
        elif msg is None:
            raise ValueError('response tag before Mi')
        elif tag == 'MC':
            if 'count' in msg:
                raise ValueError('duplicate MC')
            msg['count'] = _u32(value)
        elif tag == 'Ri':
            response = dict(type=_u32(value), param=0, extra=0)
            msg['responses'].append(response)
        elif tag in ('Ru', 'Rs', 'Rt'):
            if response is None:
                raise ValueError('response parameter before Ri')
            if tag == 'Rs':
                if not value or value[-1] != 0:
                    raise ValueError('unterminated Rs')
                response['param'] = value.split(b'\0', 1)[0].decode('latin1')
            else:
                response['extra' if tag == 'Rt' else 'param'] = _u32(value)
        else:
            msg['unknown'].append(dict(tag=tag, hex=value.hex()))
    for msg in messages:
        if msg.get('count') != len(msg['responses']):
            raise ValueError('MC response count mismatch')
    return messages


def parse_targets(d):
    """Targ: Tc count, Mt = message hash followed by recipient object GUIDs."""
    targets, count = [], None
    for tag, value in _tags(d, 0, len(d)):
        if tag == 'Tc' and len(value) == 4 and count is None:
            count = _u32(value)
        elif tag == 'Mt' and len(value) >= 4 and len(value) % 4 == 0:
            words = list(struct.unpack('<%dI' % (len(value)//4), value))
            targets.append(dict(message=words[0], objects=words[1:]))
        else:
            raise ValueError('invalid Targ tag '+tag)
    if count != len(targets):
        raise ValueError('Tc target count mismatch')
    return targets


def parse_objdata(d):
    """'SA' payload: 17 dwords (68 B) for every object, 21 (84 B) for images (+ uv_tl, uv_br). colour = 4 x i32 in B,G,R,A order."""
    n = len(d) // 4; o = {}
    for off, (name, cnt, kind) in DATA_FIELDS.items():
        if off + cnt <= n: o[name] = list(struct.unpack_from('<%d%s' % (cnt, kind), d, off * 4))
    return o


def bgra_to_rgba(c): return [c[2], c[1], c[0], c[3]]


def parse_script(d):
    sc = {'tracks': [], 'events': []}; cur = None
    for t, v in _tags(d, 0, len(d)):
        if t == 'Sh':
            sc['hash'], sc['length'], sc['flags'], sc['track_count'] = struct.unpack_from('<4I', v)
            if sc['hash'] == 0x1744b3: sc['name'] = 'INIT'
        elif t == 'Sc': sc['chain'] = _u32(v)
        elif t == 'FI':
            if len(v) != 8:
                raise ValueError('invalid FI')
            length = int.from_bytes(v[4:7], 'little')
            if length & 0x800000: length -= 0x1000000
            offset = int.from_bytes(v[7:8], 'little', signed=True)
            cur = {'param_type': v[0], 'param_size': v[1], 'interp': v[2], 'action': v[3], 'length': length,
                   'offset': offset, 'field': DATA_FIELDS.get(offset, ('dword%d' % offset,))[0]}
            sc['tracks'].append(cur)
        elif t == 'To' and cur is not None:
            cur['offset'] = _u32(v); cur['field'] = DATA_FIELDS.get(cur['offset'], ('dword%d' % cur['offset'],))[0]
        elif t == 'Kd' and cur is not None:
            ps = cur['param_size']; kind = 'i' if cur['param_type'] == 6 else 'f'; cnt = ps // 4; keys = []
            for k in range(len(v) // (4 + ps)):
                tm, = struct.unpack_from('<i', v, k * (4 + ps))
                keys.append([tm, list(struct.unpack_from('<%d%s' % (cnt, kind), v, k * (4 + ps) + 4))])
            cur['base'] = keys[0][1] if keys else None
            cur['keys'] = keys[1:]                      # delta keys, relative to the base (inferred)
        elif t == 'EV':
            if len(v) % 12:
                raise ValueError('invalid EV')
            for k in range(len(v) // 12): sc['events'].append(list(struct.unpack_from('<3I', v, k * 12)))
    return sc


def track_value(tr, t=0):
    """value at time t: base + delta keys (linear for interp 1/3, step for 0). Inferred from data (fade-out = base + (0,0,0,-255))."""
    base = tr.get('base'); keys = tr.get('keys') or []
    if base is None: return None
    if not keys: return list(base)
    if t <= keys[0][0]: dl = keys[0][1]
    elif t >= keys[-1][0]: dl = keys[-1][1]
    else:
        for (t0, a), (t1, b) in zip(keys, keys[1:]):
            if t0 <= t <= t1:
                f = 0 if tr['interp'] == 0 or t1 == t0 else (t - t0) / (t1 - t0)
                dl = [x + (y - x) * f for x, y in zip(a, b)]; break
    return [bv + dv for bv, dv in zip(base, dl)]


def parse_package(raw):
    b = raw; pk = {'objects': [], 'resources': [], 'buttons': None, 'responses': [], 'targets': []}
    if not b:
        raise ValueError('empty FEng package')
    _t, p0, s0 = next(_chunks(b, 0, len(b)))
    if _t != b'FEn\xe7' or p0 + s0 != len(b):
        raise ValueError('invalid FEng root')
    names = b''
    for t, p, s in _chunks(b, p0, p0 + s0):
        if t == b'PkHd':
            pk['header'] = list(struct.unpack_from('<6I', b, p))
            strs = b[p + 24:p + s].split(b'\0'); pk['name'] = strs[0].decode('latin1'); pk['path'] = strs[1].decode('latin1')
        elif t == b'Res\xcc':
            for t2, p2, s2 in _chunks(b, p, p + s):
                if t2 == b'RsNm': names = b[p2:p2 + s2]
                elif t2 == b'RsRq':
                    n, = struct.unpack_from('<I', b, p2)
                    for i in range(n):
                        rid, noff, rtyp, _h, _u, _x = struct.unpack_from('<6I', b, p2 + 4 + i * 24)
                        nm = names[noff:].split(b'\0')[0].decode('latin1')
                        r = {'name': nm, 'type': RES_TYPES.get(rtyp, rtyp), 'id': rid}
                        if rtyp == 1: r['tex_key'] = tex_key(nm)
                        if rtyp == 2: r['font'] = nm.rsplit('.', 1)[0].lower()
                        pk['resources'].append(r)
        elif t == b'PkgR': pk['responses'].extend(parse_responses(b[p:p+s]))
        elif t == b'Targ': pk['targets'].extend(parse_targets(b[p:p+s]))
        elif t == b'Obj\xcc':
            for t2, p2, s2 in _chunks(b, p, p + s):
                if t2 == b'Butn': pk['buttons'] = _u32(b[p2:p2 + 4])
                elif t2 == b'FOb\xea': pk['objects'].append(_parse_obj(b, p2, p2 + s2, pk))
    return pk


def _parse_obj(b, p, e, pk):
    o = {'scripts': [], 'messages': 0, 'responses': []}
    for t, q, s in _chunks(b, p, e):
        d = b[q:q + s]
        if t == b'ObjD':
            for tg, v in _tags(d, 0, len(d)):
                if tg == 'Ot': o['type'] = OBJ_TYPES.get(_u32(v), _u32(v))
                elif tg == 'Oh': o['hash'] = _u32(v)
                elif tg == 'OP':
                    o['guid'], _h, o['flags'], ri = struct.unpack_from('<4I', v)
                    o['res'] = ri & 0xFFFF
                    if o['res'] < len(pk['resources']): o['resource'] = pk['resources'][o['res']]['name']
                elif tg == 'PA': o['parent'] = _u32(v)
                elif tg == 'SA': o['data'] = parse_objdata(v)
                elif tg == 'If': o['image_flags'] = _u32(v)
                elif tg == 'St': o['text'] = v.decode('utf-16le', 'replace').split('\0')[0]
                elif tg == 'Sj': o['justify'] = _u32(v)
                elif tg == 'Sl': o['leading'] = struct.unpack('<i', v)[0]
                elif tg == 'Sw': o['max_width'] = _u32(v)
                elif tg == 'SH': o['label_hash'] = _u32(v)
                elif tg == 'Sb': o['buffer_len'] = _u32(v)
        elif t == b'Scrp': o['scripts'].append(parse_script(d))
        elif t == b'MsgR':
            o['responses'].extend(parse_responses(d))
            o['messages'] = len(o['responses'])
    return o


def init_state(o):
    """ObjData after the INIT script is applied at t=0 (exe FUN_005554a0 applies every INIT track once at load)."""
    st = {k: list(v) for k, v in o.get('data', {}).items()}
    for sc in o['scripts']:
        if sc.get('hash') != 0x1744b3: continue
        for tr in sc['tracks']:
            v = track_value(tr, 0)
            if v is not None and tr.get('field') in st: st[tr['field']] = v
    return st


def _qrot(q, v):
    x, y, z, w = q; vx, vy, vz = v
    tx, ty, tz = 2 * (y * vz - z * vy), 2 * (z * vx - x * vz), 2 * (x * vy - y * vx)
    return [vx + w * tx + (y * tz - z * ty), vy + w * ty + (z * tx - x * tz), vz + w * tz + (x * ty - y * tx)]


def _signed_perm(m, eps=1e-3):
    """2x2 matrix (rows) -> True when every row/column has exactly one non-zero entry (axis-aligned: flips, 90-degree turns, scales)."""
    z = [[abs(v) < eps for v in row] for row in m]
    return (z[0][0] != z[0][1]) and (z[1][0] != z[1][1]) and (z[0][0] == z[1][1])


def _mul2(a, b):
    return [[a[0][0] * b[0][0] + a[0][1] * b[1][0], a[0][0] * b[0][1] + a[0][1] * b[1][1]],
            [a[1][0] * b[0][0] + a[1][1] * b[1][0], a[1][0] * b[0][1] + a[1][1] * b[1][1]]]


def rot2(q):
    """Quaternion -> 2D matrix (columns = images of the x and y axes; +y down, the same convention layout() uses for parents)."""
    ex, ey = _qrot(q, [1, 0, 0]), _qrot(q, [0, 1, 0])
    m = [[ex[0], ey[0]], [ex[1], ey[1]]]
    return [[(round(v) if abs(v - round(v)) < 1e-4 else v) for v in row] for row in m]    # exact quarter turns / mirrors


def frames(pk):
    """-> {guid: dict(pos=[x,y] centre in 640x480 screen px, chain=2x2 matrix applying to the object's own geometry, child=2x2 matrix for its children)}.
    Parent size is a scale for groups, a parent rotation turns the whole subtree (composed along the full ancestor chain, unlike layout()).
    chain/child stay None-free: callers test axis alignment with axis_aligned()."""
    objs = {o['guid']: o for o in pk['objects'] if 'guid' in o}
    st = {g: init_state(o) for g, o in objs.items()}
    out = {}

    def go(g, depth=0):
        if g in out: return out[g]
        o, s = objs[g], st[g]
        pos = s.get('position', [0, 0, 0]); par = o.get('parent')
        if par in objs and depth < 32:
            pf = go(par, depth + 1); cp, tp = pf['child'], pf['pos0']
        else:
            cp, tp = [[1.0, 0.0], [0.0, 1.0]], [0.0, 0.0]
        own = _mul2(cp, rot2(s.get('rotation', [0, 0, 0, 1])))
        size = s.get('size', [1, 1, 1])
        sc = [[size[0], 0.0], [0.0, size[1]]] if o.get('type') == 'group' else [[1.0, 0.0], [0.0, 1.0]]
        res = dict(pos0=[tp[0] + cp[0][0] * pos[0] + cp[0][1] * pos[1], tp[1] + cp[1][0] * pos[0] + cp[1][1] * pos[1]],
                   chain=own, child=_mul2(own, sc))
        res['pos'] = [res['pos0'][0] + SCREEN_W / 2, res['pos0'][1] + SCREEN_H / 2]
        out[g] = res
        return res

    for g in objs: go(g)
    return out


def layout(pk, strings=None):
    """-> screen JSON: one element per object with screen rect (640x480, origin top-left), RGBA colour, texture/font, text."""
    objs = {o['guid']: o for o in pk['objects'] if 'guid' in o}
    st = {g: init_state(o) for g, o in objs.items()}
    world = {}

    def wpos(g, depth=0):
        if g in world: return world[g]
        o = objs[g]; s = st[g]; pos = s.get('position', [0, 0, 0]); alpha = s.get('color', [255] * 4)[3] / 255.0
        par = o.get('parent')
        if par in objs and depth < 32:
            pp, prot, palpha, pscale = wpos(par, depth + 1)
            ps = st[par].get('size', [1, 1, 1]); prq = st[par].get('rotation', [0, 0, 0, 1])
            rel = _qrot(prq, [pos[0] * ps[0], pos[1] * ps[1], pos[2]])
            res = ([pp[0] + rel[0], pp[1] + rel[1], pp[2] + rel[2]], prq, palpha * alpha, pscale)
        else: res = (list(pos), [0, 0, 0, 1], alpha, 1.0)
        world[g] = res; return res

    els = []
    for o in pk['objects']:
        g = o.get('guid')
        if g is None: continue
        s = st[g]; (wx, wy, wz), _pr, galpha, _ = wpos(g); size = s.get('size', [1, 1, 1]); col = bgra_to_rgba(s.get('color', [255] * 4))
        par = o.get('parent')
        el = {'guid': g, 'hash': '%08x' % o.get('hash', 0), 'type': o.get('type'), 'parent': par, 'flags': '%08x' % o.get('flags', 0),
              'center': [round(wx + SCREEN_W / 2, 2), round(wy + SCREEN_H / 2, 2)], 'z': round(wz, 2),
              'rgba': [int(round(c)) for c in col], 'alpha_effective': round(max(0.0, min(1.0, galpha)), 3),     # own alpha x every parent's alpha (inferred)
              'rotation': [round(x, 4) for x in s.get('rotation', [0, 0, 0, 1])], 'scripts': [sc.get('name', '%08x' % sc.get('hash', 0)) for sc in o['scripts']],
              'hidden_offscreen': not (-64 <= wx + SCREEN_W / 2 <= SCREEN_W + 64 and -64 <= wy + SCREEN_H / 2 <= SCREEN_H + 64)}
        if o.get('type') == 'image':
            el['rect'] = [round(wx + SCREEN_W / 2 - size[0] / 2, 2), round(wy + SCREEN_H / 2 - size[1] / 2, 2), round(size[0], 2), round(size[1], 2)]
            el['texture'] = o.get('resource'); el['tex_key'] = '%08x' % tex_key(o['resource']) if o.get('resource') and o['res'] else None
            el['uv'] = [round(x, 4) for x in s.get('uv_tl', [0, 0]) + s.get('uv_br', [1, 1])]
        elif o.get('type') == 'string':
            el['font'] = (o.get('resource') or '').rsplit('.', 1)[0].lower(); el['scale'] = round(size[0], 3)
            el['text_default'] = o.get('text', ''); el['label_hash'] = '%08x' % o.get('label_hash', 0)
            el['text'] = strings.get(o.get('label_hash')) if strings and o.get('label_hash') in strings else o.get('text', '')
            el['justify'] = o.get('justify', 0); el['leading'] = o.get('leading', 0); el['max_width'] = o.get('max_width', 0)
        els.append(el)
    return {'name': pk.get('name'), 'path': pk.get('path'), 'screen': [SCREEN_W, SCREEN_H], 'resources': pk['resources'], 'elements': els}


# ───────────────────────── language string table (chunk 0x39000) ─────────────────────────
def string_table(buf, encoding='cp1252', errors='replace'):
    """-> {label hash: text}. Body: u32 ?, u32 count, u32 hash table offset, u32 strings offset (both from the body start); entries (u32 hash, u32 offset) sorted by hash."""
    for _d, off, cid, size, _k in walk(buf):
        if cid != 0x39000: continue
        bo = off + 8; _x, n, ho, so = struct.unpack_from('<4I', buf, bo); out = {}
        for i in range(n):
            h, o = struct.unpack_from('<II', buf, bo + ho + i * 8)
            s = bo + so + o; e = buf.index(b'\0', s); out[h] = buf[s:e].decode(encoding, errors)
        return out
    return {}


# ───────────────────────── fonts (chunk 0x30201, 'FNTF') ─────────────────────────
def fonts(buf):
    out = []
    for _d, off, cid, size, _k in walk(buf):
        if cid == 0x30201: out.append(parse_font(buf[off + 8:off + 8 + size]))
    return out


def parse_font(c):
    """chunk body: char name[256] ('conduitmditc_tt21i' + stale bytes), char texture file[256], then FNTF:
    +0 'FNTF', +4 u16 size, u16 version, +8 u16 ?, +0xA u16 glyph count, +0xC u16 ?, +0xE u16 ?, +0x12 u16 line height,
    +0x14 u32 glyph table offset, +0x18 u32 kern table offset (u32 count + 4-B entries), +0x24 u32 default char, +0x40/+0x44 f32 1/texture w, 1/texture h.
    glyph (16 B): u16 code, u8 w, u8 h, u16 u, u16 v, u8 ?, s8 x offset, s8 y offset (from the line top), u8 kern count, u16 kern index, u16 advance.
    kern entry: u16 next char, s8 adjust, u8 low byte of the first char."""
    name = c[:256].split(b'\0')[0].decode('latin1'); texfile = c[256:512].split(b'\0')[0].decode('latin1')
    f = c[512:]
    assert f[:4] == b'FNTF', 'not FNTF'
    _sz, ver, u8a, n, uc, ue, _u10, line_h, go, ko = struct.unpack_from('<HHHHHHHHII', f, 4)
    defc, = struct.unpack_from('<I', f, 0x24); itw, ith = struct.unpack_from('<ff', f, 0x40)
    tw, th = (int(round(1 / itw)) if itw else 0), (int(round(1 / ith)) if ith else 0)
    if go > len(f) or n > (len(f) - go) // 16 or ko > len(f) - 4:
        raise ValueError('unsupported/truncated font tables: ' + name)
    nk, = struct.unpack_from('<I', f, ko)
    if nk > (len(f) - ko - 4) // 4:
        raise ValueError('unsupported/truncated font kerning: ' + name)
    kern = [struct.unpack_from('<HbB', f, ko + 4 + i * 4) for i in range(nk)]
    glyphs = {}
    for i in range(n):
        code, w, h, u, v, _z, xo, yo, kc, ki, adv = struct.unpack_from('<HBBHHBbbBHH', f, go + i * 16)
        g = {'w': w, 'h': h, 'u': u, 'v': v, 'xoff': xo, 'yoff': yo, 'adv': adv}
        if kc: g['kern'] = {chr(kern[j][0]): kern[j][1] for j in range(ki, min(ki + kc, nk))}
        glyphs[code] = g
    return {'name': name, 'texture': name.upper(), 'tex_key': fehash(name.upper()), 'texture_file': texfile, 'version': ver, 'line_height': line_h,
            'header_u16': [u8a, uc, ue], 'default_char': defc, 'texture_size': [tw, th], 'glyphs': glyphs}


def text_quads(font, text, scale=1.0):
    """-> ([(x, y, w, h, u, v)], width) for a single line; pen starts at 0, y = 0 is the line top."""
    q = []; x = 0.0; prev = None
    for ch in text:
        g = font['glyphs'].get(ord(ch)) or font['glyphs'].get(font['default_char'])
        if g is None: continue
        if prev is not None: x += prev.get('kern', {}).get(ch, 0) * scale
        if g['w'] and g['h']: q.append((x + g['xoff'] * scale, g['yoff'] * scale, g['w'] * scale, g['h'] * scale, g['u'], g['v']))
        x += g['adv'] * scale; prev = g
    return q, x


# ───────────────────────── textures + preview render ─────────────────────────
def load_textures(paths):
    import tpk
    out = {}
    for p in paths:
        b = open(p, 'rb').read()
        if b[:4] == b'JDLZ': b = jdlz.decode(b)
        for t in tpk.read_raw_packs(b): out.setdefault(t['key'], t)
        try:
            for t in tpk.read_pack(b):
                if 'w' in t: out.setdefault(t['key'], t)
        except Exception: pass
    return out


def _rgba(t):
    import tpk
    if '_rgba' not in t: t['_rgba'] = tpk.to_rgba(t)
    return t['_rgba']


def render(lay, texs, fonts_by_name, strings_scale=1.0, W=SCREEN_W, H=SCREEN_H, bg=(16, 18, 24)):
    """Software preview of a layout (back to front by z, alpha blend, colour tint, nearest sampling). Rotations: only the 2D flip/90° part is used."""
    img = bytearray(bytes(bg) + b'\xff') * (W * H)

    def blit(x0, y0, w, h, tex, uv, rgba, rot=(0, 0, 0, 1)):
        if w <= 0 or h <= 0: return
        tw = th = 1; pix = None
        if tex is not None: tw, th = tex['w'], tex['h']; pix = _rgba(tex)
        fx = _qrot(rot, [1, 0, 0]); fy = _qrot(rot, [0, 1, 0])
        for py in range(max(0, int(y0)), min(H, int(math.ceil(y0 + h)))):
            for px in range(max(0, int(x0)), min(W, int(math.ceil(x0 + w)))):
                sx = (px + 0.5 - x0) / w - 0.5; sy = (py + 0.5 - y0) / h - 0.5
                lx = sx * fx[0] + sy * fx[1] + 0.5; ly = sx * fy[0] + sy * fy[1] + 0.5      # inverse of the 2D rotation
                if pix is not None:
                    u = uv[0] + (uv[2] - uv[0]) * lx; v = uv[1] + (uv[3] - uv[1]) * ly
                    ti = (min(th - 1, max(0, int(v * th))) * tw + min(tw - 1, max(0, int(u * tw)))) * 4
                    s = pix[ti:ti + 4]
                else: s = b'\xff\xff\xff\xff'
                a = s[3] * rgba[3] / 65025.0
                if a <= 0: continue
                i = (py * W + px) * 4
                for k in range(3): img[i + k] = int(img[i + k] * (1 - a) + s[k] * rgba[k] / 255.0 * a)

    for el in sorted(lay['elements'], key=lambda e: -e['z']):
        if el['hidden_offscreen'] or el['alpha_effective'] <= 0.01: continue
        rgba = el['rgba'][:3] + [int(255 * el['alpha_effective'])]
        if el['type'] == 'image' and el.get('texture'):
            tex = texs.get(int(el['tex_key'], 16)) if el.get('tex_key') else None
            if el.get('tex_key') and tex is None: continue
            x, y, w, h = el['rect']; blit(x, y, w, h, tex, el['uv'], rgba, el['rotation'])
        elif el['type'] == 'string' and el.get('text'):
            f = fonts_by_name.get(el['font'])
            if not f: continue
            tex = texs.get(f['tex_key']); sc = el['scale'] * strings_scale
            lines = el['text'].replace('\r', '').split('\n'); lh = f['line_height'] * sc + el['leading'] * sc
            y = el['center'][1] - (len(lines) * lh / 2 if el['justify'] & 4 else 0)
            for ln in lines:
                q, wid = text_quads(f, ln, sc)
                x = el['center'][0] - (wid / 2 if el['justify'] & 1 else wid if el['justify'] & 2 else 0)
                for gx, gy, gw, gh, u, v in q:
                    tw, th = f['texture_size']
                    blit(x + gx, y + gy, gw, gh, tex, (u / tw, v / th, (u + gw / sc) / tw, (v + gh / sc) / th), rgba)
                y += lh
    return img


def font_atlas_png(font, tex, path):
    import dxt
    dxt.write_png(path, _rgba(tex), tex['w'], tex['h'])


def _main(a):
    if a[0] == 'list':
        for name, raw in packages(open(a[1], 'rb').read()):
            pk = parse_package(raw); print('%-40s %4d objects %3d resources' % (name, len(pk['objects']), len(pk['resources'])))
    elif a[0] == 'layout':
        strings = string_table(open(a[2], 'rb').read()); os.makedirs(a[3], exist_ok=True); want = set(a[4:])
        for name, raw in packages(open(a[1], 'rb').read()):
            if want and name not in want: continue
            json.dump(layout(parse_package(raw), strings), open(os.path.join(a[3], name.replace('.fng', '.json')), 'w'), indent=1)
    elif a[0] == 'font':
        texs = load_textures([a[2]]); os.makedirs(a[3], exist_ok=True)
        for f in fonts(open(a[1], 'rb').read()):
            if len(a) > 4 and f['name'] != a[4]: continue
            t = texs.get(f['tex_key'])
            meta = dict(f); meta['glyphs'] = {chr(k): v for k, v in f['glyphs'].items()}
            json.dump(meta, open(os.path.join(a[3], f['name'] + '.json'), 'w'), indent=1, ensure_ascii=False)
            if t: font_atlas_png(f, t, os.path.join(a[3], f['name'] + '.png'))
            print(f['name'], len(f['glyphs']), 'glyphs, line', f['line_height'], 'tex', f['texture_size'], 'atlas' if t else 'NO TEXTURE')
    elif a[0] == 'render':
        import argparse, dxt
        ap = argparse.ArgumentParser(); ap.add_argument('front'); ap.add_argument('lang'); ap.add_argument('out'); ap.add_argument('screen')
        ap.add_argument('--tex', action='append', default=[]); ap.add_argument('--font', action='append', default=[])
        o = ap.parse_args(a[1:])
        strings = string_table(open(o.lang, 'rb').read())
        pk = dict(packages(open(o.front, 'rb').read()))[o.screen]
        lay = layout(parse_package(pk), strings)
        fb = {}; tp = list(o.tex)
        for spec in o.font:
            fp, tx = spec.split(':'); tp.append(tx)
            for f in fonts(open(fp, 'rb').read()): fb.setdefault(f['name'], f)
        texs = load_textures(tp)
        dxt.write_png(o.out, render(lay, texs, fb), SCREEN_W, SCREEN_H)
    else: print(__doc__)


if __name__ == '__main__':
    _main(sys.argv[1:] or ['help'])
