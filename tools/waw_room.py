"""CLRM: the props of the GSVR CoD load room (codwaw-loadroom, docs/load_room.md), built from the player's own install.

Owner decision (MC 2026-11-29): on a map change every player waits in a small WaW briefing room (wooden beams, sandbags, a lamp, a map
table) instead of the black head-locked loading cover. The room's furniture is ORIGINAL WaW geometry: static xmodels of mp_dome.ff (the
lobby map every install has: the bunker map table, Berlin sandbag walls, Peleliu crates, the German field radio, a lantern, the tin-hat
ceiling lamp, an ammo box). They travel in every NATION pack as one CLRM chunk; the world builds its own meshes + one texture from it
(GsvrCodLoadRoom: kept for the whole session, so a nation pack swap during a map change never removes the room). The placement of the
props is the world's (the room layout), the converter only delivers the models. Without CLRM (older companion) the world draws its own
simple stand-in geometry.

Layout (little endian, 4-aligned; PACK_REV unchanged: the chunk is additive, older worlds skip unknown GSX1 tags):
  int32 hdr[8]       version 1, props P, verts V, indices I, texW, texH, mips, nameBytes
  int32 prop[P*8]    vertFirst, vertCount, idxFirst, idxCount, nameOff, nameLen (into the name blob), 0, 0
  float propF[P*8]   mins xyz, maxs xyz (Unity m, model space: Unity axes of codwaw_pack.u_pos, the model's own origin), 0, 0
  float pos[V*3]     Unity m (model space)          float nrm[V*3]      unit normals         float uv[V*2]   atlas uv (0..1)
  int32 idx[I]       triangles, Unity front-face order, indices LOCAL to the prop (0 .. vertCount-1)
  bytes names        nameBytes (ASCII model names, padded to 4)
  bytes tex          RGBA32 mip chain (mips levels, level 0 first, each top row first like the GSM1 atlas: Texture2D.LoadRawTextureData)

Tiling: WaW props use repeating UVs (sandbags v -2..0, crates -1..5). An atlas cannot wrap, so each (texture, integer uv window) gets its
own block = the image repeated over the window (tiles x tiles), the uv mapped into the block; the tile size shrinks so a block stays
<= ROOM_BLOCK_PX. A surface over more than ROOM_MAX_TILES tiles per axis is clamped (none of ROOM_MODELS needs it).
"""
import math
import struct

ROOM_ZONE = "mp_dome"
# (model, role, largest tile px) - the role is informative only (the world places the props by model name, GsvrCodLoadRoom.PropIndex)
ROOM_MODELS = (
    ("static_seelow_bnkrtable", "map table", 256),
    ("static_berlin_sandbags_lego_mdl", "sandbag wall", 256),
    ("static_berlin_sandbags_lego_end", "sandbag wall end", 256),
    ("static_berlin_sandbag", "single sandbag", 256),
    ("static_peleliu_crate01", "crate", 256),
    ("static_peleliu_crate01_short", "short crate", 256),
    ("static_berlin_wood_ammobox_04", "ammo box", 256),
    ("static_berlin_ger_radio", "field radio", 128),
    ("static_berlin_radio_headset", "radio headset", 128),
    ("lantern_on", "lantern", 128),
    ("lights_tinhatlamp_off", "ceiling lamp", 128),
)
ROOM_TILE_PX = 256        # largest tile (one repeat of a texture)
ROOM_BLOCK_PX = 384       # largest block (tiles x tile) per axis
ROOM_MAX_TILES = 8
ROOM_MIPS = 4
CLRM_VERSION = 1


def tile_window(lo, hi):
    """integer uv window [a, b) that covers lo..hi (b - a >= 1), clamped to ROOM_MAX_TILES tiles"""
    a = math.floor(lo + 1e-4)
    b = math.ceil(hi - 1e-4)
    if b <= a:
        b = a + 1
    if b - a > ROOM_MAX_TILES:
        b = a + ROOM_MAX_TILES
    return a, b


def tile_image(w, h, rgba, nu, nv):
    """rgba (w x h, top row first) repeated nu x nv times -> (W, H, bytes)"""
    row = bytes(rgba)
    out = bytearray()
    for _ in range(nv):
        for y in range(h):
            line = row[4 * w * y:4 * w * (y + 1)]
            out += line * nu
    return w * nu, h * nv, bytes(out)


def tile_px(w, h, nu, nv, tile_max=ROOM_TILE_PX):
    """smallest power-of-two shrink factor so a tile <= tile_max and the block <= ROOM_BLOCK_PX"""
    f = 1
    while (max(w, h) // f > tile_max or (w // f) * nu > ROOM_BLOCK_PX or (h // f) * nv > ROOM_BLOCK_PX) and min(w, h) // f > 4:
        f *= 2
    return f


def build_props(walker, read_tex, model_from_zone, u_pos, u_dir, winding, pack_atlas, log=print):
    """-> CLRM dict {props: [{name, pos, nrm, st, keys, idx}], textures {key: (w, h, rgba)}} before the atlas (finish_clrm).
    read_tex(name, max_px) -> (w, h, rgba) or None. One broken model only costs its prop."""
    props, textures = [], {}
    for name, _role, tmax in ROOM_MODELS:
        try:
            m = model_from_zone(walker, name)
        except Exception as ex:      # noqa: BLE001
            log(f"load room: {name}: {type(ex).__name__}: {ex}")
            continue
        pos, nrm, st, keys, idx = [], [], [], [], []
        for s in m["lods"][0]["surfs"]:
            base = len(pos)
            pu = [u_pos(p) for p in s["pos"]]
            nu_ = [u_dir(n) for n in s["nrm"]]
            img = s["images"].get("TS_COLOR_MAP")
            key = None
            if s["uv"]:
                u0, u1 = tile_window(min(u for u, _ in s["uv"]), max(u for u, _ in s["uv"]))
                v0, v1 = tile_window(min(v for _, v in s["uv"]), max(v for _, v in s["uv"]))
            else:
                u0, u1, v0, v1 = 0, 1, 0, 1
            if img:
                key = f"{img.lower()}#{u1 - u0}x{v1 - v0}"
                if key not in textures:
                    t = read_tex(img, ROOM_TILE_PX * 4)
                    if t is None:
                        key = None
                    else:
                        w, h, rgba = t
                        f = tile_px(w, h, u1 - u0, v1 - v0, tmax)
                        if f > 1:
                            rgba, w, h = _shrink(rgba, w, h, f), w // f, h // f
                        textures[key] = tile_image(w, h, rgba, u1 - u0, v1 - v0)
            tris, _fl = winding(s["tris"], pu, nu_)
            for a, b, c in tris:
                idx.extend((base + a, base + b, base + c))
            pos += pu
            nrm += nu_
            for uu, vv in s["uv"]:
                keys.append(key)
                st.append((min(1.0, max(0.0, (uu - u0) / (u1 - u0))), min(1.0, max(0.0, (vv - v0) / (v1 - v0)))))
        if not pos or not idx:
            log(f"load room: {name}: no geometry")
            continue
        props.append({"name": name, "pos": pos, "nrm": nrm, "st": st, "keys": keys, "idx": idx})
    return {"props": props, "textures": textures}


def _shrink(rgba, w, h, f):
    """nearest-neighbour shrink by an integer factor (tile sizes only; the atlas mips do the filtering)"""
    out = bytearray()
    nw, nh = w // f, h // f
    b = bytes(rgba)
    for y in range(nh):
        sy = y * f
        for x in range(nw):
            o = 4 * (sy * w + x * f)
            out += b[o:o + 4]
    return bytes(out)


def finish_clrm(raw, pack_atlas):
    """build_props result -> the CLRM chunk object (atlas packed, uvs into the atlas, bounds)."""
    if not raw["props"]:
        return None
    aw, ah, data, rects = pack_atlas(raw["textures"], mips=ROOM_MIPS) if raw["textures"] else (8, 8, b"\xff" * sum((8 >> l) * (8 >> l) * 4 for l in range(ROOM_MIPS)), {})
    props = []
    for p in raw["props"]:
        uv = []
        for k, (s, t) in zip(p["keys"], p["st"]):
            if k is None:
                uv += [0.5 / aw, 0.5 / ah]
                continue
            x, y, ww, hh = rects[k]
            uv += [(x + s * ww) / aw, (y + t * hh) / ah]
        mins = tuple(min(v[i] for v in p["pos"]) for i in range(3))
        maxs = tuple(max(v[i] for v in p["pos"]) for i in range(3))
        props.append({"name": p["name"], "pos": [c for v in p["pos"] for c in v], "nrm": [c for v in p["nrm"] for c in v], "uv": uv,
                      "idx": list(p["idx"]), "mins": mins, "maxs": maxs})
    return {"version": CLRM_VERSION, "texW": aw, "texH": ah, "mips": ROOM_MIPS, "tex": data, "props": props}


def mip_bytes(w, h, mips):
    return sum(max(1, w >> l) * max(1, h >> l) * 4 for l in range(mips))


def enc_clrm(o, name=None):
    P = len(o["props"])
    V = sum(len(p["pos"]) // 3 for p in o["props"])
    I = sum(len(p["idx"]) for p in o["props"])
    blob = bytearray()
    ptab, pf = bytearray(), bytearray()
    pos, nrm, uv, idx = bytearray(), bytearray(), bytearray(), bytearray()
    v0 = i0 = 0
    for p in o["props"]:
        nv = len(p["pos"]) // 3
        if len(p["nrm"]) != 3 * nv or len(p["uv"]) != 2 * nv or any(not 0 <= k < nv for k in p["idx"]) or len(p["idx"]) % 3:
            raise ValueError(f"CLRM prop {p['name']} sizes")
        nb = p["name"].encode("ascii")
        ptab += struct.pack("<8i", v0, nv, i0, len(p["idx"]), len(blob), len(nb), 0, 0)
        blob += nb
        pf += struct.pack("<8f", *p["mins"], *p["maxs"], 0.0, 0.0)
        pos += struct.pack(f"<{3 * nv}f", *p["pos"])
        nrm += struct.pack(f"<{3 * nv}f", *p["nrm"])
        uv += struct.pack(f"<{2 * nv}f", *p["uv"])
        idx += struct.pack(f"<{len(p['idx'])}i", *p["idx"])
        v0 += nv
        i0 += len(p["idx"])
    blob += b"\0" * (-len(blob) % 4)
    if len(o["tex"]) != mip_bytes(o["texW"], o["texH"], o["mips"]):
        raise ValueError("CLRM texture size")
    hdr = struct.pack("<8i", o.get("version", CLRM_VERSION), P, V, I, o["texW"], o["texH"], o["mips"], len(blob))
    return hdr + bytes(ptab + pf + pos + nrm + uv + idx + blob) + bytes(o["tex"])


def dec_clrm(p, s=None):
    if len(p) < 32:
        raise ValueError("CLRM size")
    ver, P, V, I, tw, th, mips, nb = struct.unpack_from("<8i", p, 0)
    if ver != CLRM_VERSION or not 0 < P <= 64 or not 0 < V <= 200000 or not 0 < I <= 600000 or I % 3 or not 0 < tw <= 4096 \
            or not 0 < th <= 4096 or not 1 <= mips <= 13 or nb < 0 or nb % 4:
        raise ValueError("CLRM header")
    o = 32
    ptab = [struct.unpack_from("<8i", p, o + 32 * i) for i in range(P)]
    o += 32 * P
    pf = [struct.unpack_from("<8f", p, o + 32 * i) for i in range(P)]
    o += 32 * P
    pos = struct.unpack_from(f"<{3 * V}f", p, o); o += 12 * V
    nrm = struct.unpack_from(f"<{3 * V}f", p, o); o += 12 * V
    uv = struct.unpack_from(f"<{2 * V}f", p, o); o += 8 * V
    idx = struct.unpack_from(f"<{I}i", p, o); o += 4 * I
    blob = p[o:o + nb]; o += nb
    tb = mip_bytes(tw, th, mips)
    if o + tb != len(p):
        raise ValueError("CLRM size")
    props = []
    for (vf, vc, xf, xc, no, nl, _a, _b), f in zip(ptab, pf):
        if vf < 0 or vc <= 0 or vf + vc > V or xf < 0 or xc <= 0 or xf + xc > I or no < 0 or no + nl > nb:
            raise ValueError("CLRM prop range")
        ix = list(idx[xf:xf + xc])
        if any(not 0 <= k < vc for k in ix):
            raise ValueError("CLRM index range")
        props.append({"name": bytes(blob[no:no + nl]).decode("ascii"), "pos": list(pos[3 * vf:3 * (vf + vc)]),
                      "nrm": list(nrm[3 * vf:3 * (vf + vc)]), "uv": list(uv[2 * vf:2 * (vf + vc)]), "idx": ix,
                      "mins": tuple(f[0:3]), "maxs": tuple(f[3:6])})
    return {"version": ver, "texW": tw, "texH": th, "mips": mips, "tex": bytes(p[o:o + tb]), "props": props}
