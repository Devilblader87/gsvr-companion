#!/usr/bin/env python3
"""NFSU2 car textures + light materials for the car pack (carlook pass, docs/carlook.md). Stdlib only (vendored into the GSVR companion converter).

How the game textures a car (verified 2026-11-30 on the owner's install, SENTRA / 350Z):
 * Every car part lists its texture SLOTS (0x134012, bStringHash names) and each submesh picks one (submesh +0x1C). Slots resolve against
   CARS/<CAR>/TEXTURES.BIN (car TPK), CARS/TEXTURES.BIN (shared) and GLOBAL/GLOBALB.BUN (raw TPKs: CHROME, CARBOTTOM, REAR_DEFROSTER, DRIVER ...).
 * Some slots are NAMES THE GAME REPLACES AT RUNTIME (none of them is in any TPK):
     - the body skin: CARSKIN submeshes use an unnamed slot (0x3c84d757; skirts 0xa7366ae6), DULLPLASTIC trim / grille / door insides use
       '<CAR>_SKIN1' (exe format string '%s_SKIN1'). Both are the run-time composited skin (paint + vinyls + <CAR>_DOORLINE overlay); their uv
       lie in the 512 x 512 DOORLINE layout (body side / roof / hood / bumper unwrap). DOORLINE = BGRA, rgb = detail art (grille mesh, door handle,
       fuel cap, B-pillar black), alpha 59 everywhere else (= no detail) and 255 on the details; <CAR>_DOORLINE_MASK = the panel gap lines (grey,
       anti-aliased) + 128 on the detail areas (where vinyls stop). Here: overlay RGBA = detail rgb with coverage (a - 59) / 196, panel lines
       as black with up to 0.55 coverage; the world shader blends it over the paint (vinyls are not composited).
     - lights: HEADLIGHT_LEFT / _RIGHT -> <CAR>_<KIT>_HEADLIGHT_OFF, HEADLIGHT_GLASS_* -> <CAR>_<KIT>_HEADLIGHT_GLASS_OFF, BRAKELIGHT_* ->
       <CAR>_<KIT>_BRAKELIGHT_OFF, BRAKELIGHT_GLASS_* -> <CAR>_<KIT>_BRAKELIGHT_GLASS_OFF, BRAKELIGHT_CENTRE -> <CAR>_CENTRE_BRAKELIGHT_OFF
       (the bStringHash of all of these matches the TPK keys; the _ON variants are not in the car TPK - the lit look is the shader's).
     - WINDOW_FRONT / _LEFT_FRONT ... (glass tint decals) and DRIVER (the driver sprite): not used.
 * DECAL submeshes (material DECAL) carry <CAR>_BADGING (DXT3, alpha = the badge shape): maker logo, model script, trunk badges.
 * Wheels: the car's own KIT00 wheel uses <CAR>_TIRE (rim face + tread + sidewall lettering); brakes BRAKE_STYLE00 / <CAR>_MISC.

Light materials (GLOBALB chunk 0x135200, 186 x 160 B: id @+0x0C, name @+0x14, 27 f32 @+0x34). Field roles INFERRED from the value patterns
(not traced in the exe; docs/carlook.md table): f0-2 x f3 = diffuse colour scale at grazing (DiffuseMin), f4-6 x f7 = at facing (Min + Range):
CHROME / HEADLIGHTREFLECTOR have 0 diffuse, PEARL1 shifts blue (grazing) -> red (facing); f8 = metallic flake / specular level (METPAINT* ~1,
REGPAINT* ~0.05, PEARL* ~0.07); f9 = specular power; f18 = envmap power, f19 = envmap min, f23 = envmap range (CHROME 1.14 / 1.08, RUBBER 0 / 0,
MOLDINGS 0.33 / 0, metallic paint 0.37 / 0.11, gloss paint 0.39 / 0.62); f20-22 / f24-26 = envmap colour (min / max)."""
import struct
import tpk, vinyls
from bchunk import walk
from ug2geom import bhash

SKIN = 'SKIN'                       # pseudo key of the composited body skin (DOORLINE overlay)
DOORLINE_BASE = 59                  # fallback only (cartex rev 10 measures the per-car base: skin_base)
LINE_MAX = 0.55                     # coverage of a full panel line (black)
LIGHTS = {'HEADLIGHT_LEFT': '%s_%s_HEADLIGHT_OFF', 'HEADLIGHT_RIGHT': '%s_%s_HEADLIGHT_OFF',
          'HEADLIGHT_GLASS_LEFT': '%s_%s_HEADLIGHT_GLASS_OFF', 'HEADLIGHT_GLASS_RIGHT': '%s_%s_HEADLIGHT_GLASS_OFF',
          'BRAKELIGHT_LEFT': '%s_%s_BRAKELIGHT_OFF', 'BRAKELIGHT_RIGHT': '%s_%s_BRAKELIGHT_OFF',
          'BRAKELIGHT_GLASS_LEFT': '%s_%s_BRAKELIGHT_GLASS_OFF', 'BRAKELIGHT_GLASS_RIGHT': '%s_%s_BRAKELIGHT_GLASS_OFF',
          'BRAKELIGHT_CENTRE': '%s_CENTRE_BRAKELIGHT_OFF'}
LIGHT_HASH = {bhash(k): v for k, v in LIGHTS.items()}
UNUSED = {bhash(n) for n in ('WINDOW_FRONT', 'WINDOW_REAR', 'WINDOW_LEFT_FRONT', 'WINDOW_RIGHT_FRONT', 'WINDOW_LEFT_REAR', 'WINDOW_RIGHT_REAR',
                             'DRIVER', 'REAR_DEFROSTER')}
MAT_FLOATS = 27


def _safe(fn, buf):
    try: return fn(buf)
    except Exception:          # noqa: BLE001 - an unreadable pack only costs its textures (drawn untextured)
        return []


class CarTextures:
    """Texture lookup for one car. sources: list of TPK texture lists (tpk.read_pack / read_raw_packs dicts), earlier lists win."""

    def __init__(self, car, sources, kit='KIT00'):
        self.car, self.kit = car.upper(), kit
        self.by = {}
        for src in sources:
            for t in src:
                if 'pix' in t and t.get('name') is not None and t['key'] not in self.by: self.by[t['key']] = t
        self.skin_slots = {bhash(self.car + '_SKIN1'), bhash(self.car + '_SKIN1B')}
        self.vinyl = None                 # nfsu2pack-13: (vinyls.VinylPack, style parts, colours) set by build_car

    @classmethod
    def load(cls, root, car, find_dir, globalb=None):
        car = car.upper(); src = []
        for path in (('CARS', car, 'TEXTURES.BIN'), ('CARS', 'TEXTURES.BIN')):
            try: src.append(_safe(tpk.read_pack, open(find_dir(root, *path), 'rb').read()))
            except (OSError, FileNotFoundError): pass
        if globalb is None:
            try: globalb = open(find_dir(root, 'GLOBAL', 'GLOBALB.BUN'), 'rb').read()
            except (OSError, FileNotFoundError): globalb = b''
        if globalb: src.append(_safe(tpk.read_raw_packs, globalb))
        return cls(car, src)

    def named(self, name):
        return self.by.get(bhash(name))

    def key_for(self, slot, mat):
        """texture key of a submesh (slot hash, material name) -> TPK key, SKIN, or None (untextured)."""
        if mat == 'CARSKIN' or slot in self.skin_slots: return SKIN if (self.named(self.car + '_DOORLINE') or self.vinyl) else None
        if slot in UNUSED: return None
        if slot in LIGHT_HASH:
            fmt = LIGHT_HASH[slot]
            n = fmt % ((self.car, self.kit) if fmt.count('%s') == 2 else (self.car,))
            t = self.named(n)
            return t['key'] if t else None
        return slot if slot in self.by else None

    def cutout(self, key):
        """True when the texture's alpha is punch-through (TextureInfo AlphaUsageType 1): the shader clips at 0.5."""
        t = self.by.get(key)
        return bool(t and t.get('alpha_usage') == 1)

    def rgba(self, key):
        """-> (w, h, RGBA bytearray). Opaque textures (AlphaUsageType 0) get alpha 255; SKIN = the DOORLINE overlay."""
        if key == SKIN: return self.skin()
        t = self.by[key]
        px = bytearray(tpk.to_rgba(t))
        if t.get('alpha_usage', 0) == 0 and t.get('alpha_blend', 0) == 0: px[3::4] = b'\xff' * (len(px) // 4)
        return t['w'], t['h'], px

    def skin(self):
        """Composited skin overlay in the DOORLINE layout: DOORLINE detail art / panel lines over the selected vinyl (paint is the
        vertex colour behind this overlay). Without DOORLINE the vinyl is baked into a transparent 512 x 512 layer."""
        d = self.named(self.car + '_DOORLINE')
        if d is not None:
            w, h = d['w'], d['h']
            px = bytearray(tpk.to_rgba(d))
            m = self.named(self.car + '_DOORLINE_MASK')
            mp = tpk.to_rgba(m) if m and m['w'] == w and m['h'] == h else None
            px = skin_overlay(px, mp)
        else:
            w = h = vinyls.SKIN_PX
            px = bytearray(w * h * 4)
            mp = None
        if self.vinyl is not None:
            pack, parts, colours = self.vinyl
            v = vinyls.bake(pack, parts, colours, w, h, stop=mp[0::4] if mp else None)
            px = vinyls.composite(v, px)          # vinyl, then DOORLINE details / panel lines on top (the game's order)
        return w, h, px


def skin_base(px):
    """cartex rev 10 (cartex pass 2026-12-02): the DOORLINE alpha where there is no detail differs per car (53 on 350Z / Golf / Mazda3, 54 RX8 / TT,
    55 Focus / RX7 / Skyline, 59 Civic / Hummer / Sentra, 0 Peugeot) - NOT the constant 59 - and IS300's DOORLINE is fully opaque (alpha 255 everywhere,
    AlphaUsageType 0: the alpha carries no coverage). -> the modal alpha (0..255)."""
    cnt = [0] * 256
    for a in px[3::4]: cnt[a] += 1
    return max(range(256), key=lambda a: cnt[a])


def skin_overlay(px, mask=None, base=None):
    """DOORLINE RGBA (+ optional MASK RGBA of the same size) -> overlay RGBA in place (pure; tests/test_carlook.py). base None = skin_base(px).
    Alpha-carrying DOORLINE (base < 128): coverage = (a - base) / (255 - base). Opaque DOORLINE (base >= 128, IS300): the art is on black, so the coverage
    comes from the colour (max channel x 255 / 24, clamped) - the old fixed 59 made the whole IS300 body 100 % 'detail' = black."""
    n = len(px) // 4
    if base is None: base = skin_base(px)
    opaque = base >= 128
    span = max(1, 255 - base)
    for i in range(n):
        a = px[i * 4 + 3]
        if opaque: cov = min(255, max(px[i * 4], px[i * 4 + 1], px[i * 4 + 2]) * 255 // 24)
        else: cov = (a - base) * 255 // span if a > base else 0
        if cov < 8 and mask is not None:
            mv = mask[i * 4]
            if 0 < mv < 100:          # 128 = detail area of the vinyl mask, not a line
                lc = int(min(LINE_MAX, mv / 64.0 * LINE_MAX) * 255)
                if lc > cov: px[i * 4:i * 4 + 4] = bytes((0, 0, 0, lc)); continue
        px[i * 4 + 3] = cov
    return px


def materials(buf):
    """{name: 27 floats} of the GLOBALB light materials (0x135200)."""
    out = {}
    for d, off, cid, size, k in walk(buf):
        if cid == 0x135200 and size >= 0x34 + MAT_FLOATS * 4:
            r = buf[off + 8:off + 8 + size]
            n = r[0x14:0x34].split(b'\0')[0].decode('latin1')
            if n and n not in out: out[n] = struct.unpack_from('<%df' % MAT_FLOATS, r, 0x34)
    return out


def env_bytes(f):
    """light material floats -> (env min, env range) as bytes x 100 (0..2.55; VFLG [2] / [3]); None -> (0, 0) = the shader's class default."""
    if not f: return 0, 0
    return (max(1, min(255, int(round(f[19] * 100)))), max(0, min(255, int(round(f[23] * 100)))))


def paint_params(f):
    """light material floats of a paint -> 12 f32 for PNTM: [0..2] grazing colour scale, [3..5] facing colour scale (both luminance-normalised,
    0..2: hue shift only - METPAINTGRAY's near-zero diffuse would otherwise turn a grey car black), [6] env min, [7] env range, [8] env power,
    [9] flake / metallic level, [10] specular power, [11] 0. None -> neutral gloss."""
    if not f: return [1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.39, 0.6, 0.4, 0.05, 3.0, 0.0]

    def norm(r, g, b, s):
        r, g, b = r * s, g * s, b * s
        lum = 0.3 * r + 0.59 * g + 0.11 * b
        if lum < 0.02: return [1.0, 1.0, 1.0]           # (near) black diffuse = a pure reflection material: keep the paint colour
        return [max(0.0, min(2.0, c / lum)) for c in (r, g, b)]
    gz = norm(f[0], f[1], f[2], f[3]); fc = norm(f[4], f[5], f[6], f[7])
    cl = lambda x, lo, hi: max(lo, min(hi, x))
    return gz + fc + [cl(f[19], 0.0, 2.0), cl(f[23], 0.0, 2.0), cl(f[18], 0.05, 4.0), cl(f[8], 0.0, 2.0), cl(f[9], 0.5, 8.0), 0.0]
