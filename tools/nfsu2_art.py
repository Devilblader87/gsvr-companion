#!/usr/bin/env python3
"""NFSU2 (PC) garage art converter, stdlib only.  Reads the player's OWN install (read only), never writes into it, nothing of the game is in git.

  nfsu2_art.py build title --game-root <install> --out art.bin     the title / key art (the woman + the cars + the logo) -> GSNA image pack
  nfsu2_art.py list --game-root <install>                          the art ids this install can build
  nfsu2_art.py check art.bin                                       validate a pack (exit 1 on a problem)
  nfsu2_art.py png art.bin out.png                                 dump level 0 as PNG (preview only)

Source (verified 2026-12-01 on the retail PC install): GLOBAL/GlobalB.lzc (JDLZ) -> texture pack -> "PC_LOAD", 1024 x 1024 BGRA (the PC loading
screen / key art; the picture is squeezed horizontally into the square, the world shows it 4:3).

GSNA pack (little endian): header 32 B = char[4] "GSNA", u32 version 1, u32 kind 1 (image), u32 width, u32 height, u32 mip levels, u32 file size,
u32 crc32 of the data; data = RGBA32 mip chain, level 0 first (row 0 = the image top), every level w/2 x h/2 (box filter) down to 1 x 1 or `mips`.
Udon: ONE Texture2D(w, h, RGBA32, mips > 1) + LoadRawTextureData(bytes after the header) + Apply(false, true).  Flip: Unity textures start at the bottom row,
the world's quad maps v = 1 - row (the builder / GsvrNfsPoster handle it; the pack keeps the image top first like the other GSN1 atlases).
"""
import array, os, struct, sys, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

MAGIC = b"GSNA"
HEADER = 32
ART = {"title": ("GLOBAL", "GlobalB.lzc", "PC_LOAD"),       # id -> (folder, file, texture name)
       "ui": ("GLOBAL", "GlobalB.lzc", None),               # the menu skin atlas (UI_ATLAS below)
       "ui2": ("GLOBAL", "GlobalB.lzc", None)}              # nfsu2-tabui: front-end kit + ORIGINAL font + screen layouts (GSNU, build_ui2 below)
MAX_PX = 2048

# "ui" = the front-end menu pieces of the same GlobalB.lzc, packed into one 512 x 256 RGBA atlas (alpha kept, no mips: the cells must not bleed into each other).
# (texture name, x, y) of the cell's top-left, rows top-down; the cell size is the texture's own. MUST match GsvrNfsGarageLayout.Ui* (the world's _Rect values; test_nfsu2_art pins it).
#   UI_CHYRONSHORT_MID  64x64  the title-chyron body: near-black panel, olive-green rule at the top and the bottom  -> board panel body + rules
#   UI_CHYRONSHORT_END  128x128 the chyron's left cap (outline, chamfer)                                             -> (reserved: title tabs)
#   UI_CHYRONSHORT_TAIL 16x64  the chyron's right cap                                                                -> (reserved)
#   UI_PC_GENERIC_BUTTON 256x32 the PC button: black pill with a light outline                                       -> (reserved: button frames)
#   UI_PC_GENERIC_BUTTON_GL 256x32 the white highlight glow (tinted yellow by the world)                             -> the highlight halo of the primary button
#   nfsu2-tabui: the original menu pieces the tab board wears (all measured from the install, nothing drawn by us):
#   tab icons (128x64, the original menu's icon tiles): MODE_ICON_CIRCUIT (TRACK), PERFORMANCE_ICON_TUNE_S (TUNING), MAIN_ICON_CAREER (CAREER, FrontB), SHOP_ICON_PERFORMANCE (SHOP),
#   AUDIO_ICON_COMPONENTS (MUSIC, FrontB), MAIN_ICON_OPTIONS (SETTINGS, FrontB); U2_ICON_HIGHLIGHT (128x64) = the selected-tile frame; U2_HIGHLIGHT_BOX 8x8 / _CORNER 16x16 = list selection.
UI_ATLAS_W, UI_ATLAS_H = 512, 512
UI_ATLAS = (("UI_CHYRONSHORT_MID", 0, 0), ("UI_CHYRONSHORT_END", 64, 0), ("UI_CHYRONSHORT_TAIL", 192, 0),
            ("UI_PC_GENERIC_BUTTON", 0, 128), ("UI_PC_GENERIC_BUTTON_GL", 0, 160),
            ("MODE_ICON_CIRCUIT", 0, 256), ("PERFORMANCE_ICON_TUNE_S", 128, 256), ("MAIN_ICON_CAREER", 256, 256), ("SHOP_ICON_PERFORMANCE", 384, 256),
            ("AUDIO_ICON_COMPONENTS", 0, 320), ("MAIN_ICON_OPTIONS", 128, 320), ("U2_ICON_HIGHLIGHT", 256, 320),
            ("U2_HIGHLIGHT_BOX", 384, 320), ("U2_HIGHLIGHT_CORNER", 400, 320))
UI_SRC_FRONTB = ("MAIN_ICON_CAREER", "AUDIO_ICON_COMPONENTS", "MAIN_ICON_OPTIONS")      # these cells come from FRONTEND/FrontB.lzc, the rest from GLOBAL/GlobalB.lzc


# ---- "ui2" (GSNU pack, nfsu2-tabui): the original front-end kit of the garage-type screens + the menu font ConduitMdITC_TT21i (docs/feng.md in nfsu2-decomp) ----
# 34 frame / icon textures (resource names as the .fng files spell them; keys = FEng bStringHash(UPPER(name))) + the 256 x 256 font atlas at (0, 0) of ONE 512 x 512 RGBA atlas.
# MUST match GsvrNfsGlyph.Cell* (the world's cell indices; test_nfsu2_art + nfstabsim pin the order).
UI2_CELLS = ("U2_Menu_Box", "U2_Menu_Box_White", "U2_Menu_Box_Black", "U2_Menu_RoundedCorner", "U2_Menu_Corner_white", "U2_Menu_Text_Corner", "U2_Menu_Text_Corner_White",
             "U2_Menu_Box_Layer1", "U2_Menu_Box_White_layer1", "U2_Menu_RoundedCorner_layer1", "U2_Menu_Text_Corner_layer1", "U2_Menu_Text_Corner_White_layer1",
             "U2_Scroller_Corner", "U2_Scroller_Tab", "U2_SliderBar_Tab", "U2_SliderBar_Tab_layer1", "U2_temp_sliderBG", "U2_temp_slider_fill_corner",
             "U2_Menu_Arrow", "U2_Menu_Arrow_White", "U2_Menu_Arrow_layer1", "U2_Menu_Arrow_highlight", "U2_Highlight_box", "U2_Highlight_Corner",
             "White_16x16_box", "White16x16_pure_white", "U2_Menu_logo", "U2_CarSelect_icon_backing", "U2_Icon_Highlight", "U2_Icon_Highlight_Car_Select",
             "U2_OL_LockIcon", "U2_mini_icon", "U2_mini_icon_backing", "U2_mini_icon_highlight")
UI2_FONT = "conduitmditc_tt21i"
UI2_SCREENS = ("UI_CareerCrib", "UI_ChooseCustomizeCategory", "UI_ChoosePerformanceCategory", "UI_ChoosePerformancePackage", "UI_GenericParts_Browser", "UI_CareerWorldMap",
               "UI_QRTrackSelect", "UI_QRTrackOptions", "UI_Options", "UI_OptionsMain", "UI_CareerCarLot", "UI_BuyPerformanceParts", "UI_ChoosePaintCategory",
               "UI_ChooseRimBrand", "UI_Rims_Browser", "UI_ChooseUniquePart", "UI_ChooseSpinner")      # the 17 garage-type screens (docs/feng.md)
UI2_MAGIC = b"GSNU"
UI2_HEADER = 44
UI2_TITLE_SCREENS = ("UI_QRTrackSelect", "UI_ChoosePerformanceCategory", "UI_CareerCrib", "UI_ChooseCustomizeCategory", "EA_TRAX_Jukebox", "UI_Options")   # title of tab i = the lime header string of that screen (order = GsvrNfsTabs.Tab*)
UI2_AW = UI2_AH = 512
UI2_FONT_W = 256
UI2_PAD = 2


class ArtError(ValueError):
    pass


def ci_path(root, *names):
    p = root
    for n in names:
        if not os.path.isdir(p):
            return None
        hit = [f for f in os.listdir(p) if f.lower() == n.lower()]
        if not hit:
            return None
        p = os.path.join(p, hit[0])
    return p


def mip_down(rgba, w, h):
    """2 x 2 box filter of an RGBA32 image (bytes) -> (bytes, w2, h2)"""
    w2, h2 = max(1, w // 2), max(1, h // 2)
    if w == 1 or h == 1:
        return bytes(rgba[:w2 * h2 * 4]) if w * h >= w2 * h2 else bytes(rgba), w2, h2
    out = bytearray(w2 * h2 * 4)
    row = w * 4
    for y in range(h2):
        r0 = rgba[(2 * y) * row:(2 * y + 1) * row]
        r1 = rgba[(2 * y + 1) * row:(2 * y + 2) * row]
        for c in range(4):
            out[y * w2 * 4 + c:(y + 1) * w2 * 4:4] = bytes(
                (a + b + d + e + 2) >> 2 for a, b, d, e in zip(r0[c::8], r0[c + 4::8], r1[c::8], r1[c + 4::8]))
    return bytes(out), w2, h2


def encode_pack(rgba, w, h, mips=0):
    """RGBA32 level 0 -> GSNA bytes (mips = 0: the full chain)."""
    if w < 1 or h < 1 or w > MAX_PX or h > MAX_PX or len(rgba) != w * h * 4:
        raise ArtError("bad image size")
    levels = [bytes(rgba)]
    cw, ch = w, h
    while (mips == 0 or len(levels) < mips) and (cw > 1 or ch > 1):
        nxt, cw, ch = mip_down(levels[-1], cw, ch)
        levels.append(nxt)
    data = b"".join(levels)
    return MAGIC + struct.pack("<7I", 1, 1, w, h, len(levels), HEADER + len(data), zlib.crc32(data) & 0xFFFFFFFF) + data


def decode_pack(b, check_crc=True):
    """GSNA bytes -> (w, h, mips, level0 RGBA bytes); ArtError on any problem (header, size, crc, data bounds)"""
    if len(b) < HEADER or b[:4] != MAGIC:
        raise ArtError("not a GSNA pack")
    ver, kind, w, h, mips, size, crc = struct.unpack_from("<7I", b, 4)
    if ver != 1 or kind != 1:
        raise ArtError("unsupported GSNA version / kind")
    if not (1 <= w <= MAX_PX and 1 <= h <= MAX_PX) or not 1 <= mips <= 12 or size != len(b):
        raise ArtError("bad GSNA header")
    need, cw, ch = 0, w, h
    for _ in range(mips):
        need += cw * ch * 4
        cw, ch = max(1, cw // 2), max(1, ch // 2)
    if HEADER + need != len(b):
        raise ArtError("GSNA data size does not match the mip chain")
    if check_crc and zlib.crc32(b[HEADER:]) & 0xFFFFFFFF != crc:
        raise ArtError("GSNA crc mismatch")
    return w, h, mips, bytes(b[HEADER:HEADER + w * h * 4])


def validate_header(path):
    """companion check (companion/nfsu2.py validate_pack) -> file size"""
    with open(path, "rb") as fh:
        b = fh.read()
    if b[:4] == UI2_MAGIC:
        decode_ui2(b)
        return len(b)
    decode_pack(b)
    return len(b)


def find_source(root, art_id):
    if art_id not in ART:
        raise ArtError("unknown art id '%s' (%s)" % (art_id, ", ".join(sorted(ART))))
    folder, name, tex = ART[art_id]
    p = ci_path(root, folder, name)
    if not p:
        raise ArtError("%s/%s not in this install" % (folder, name))
    return p, tex


def arts_in(root):
    return [i for i in ART if ci_path(root, ART[i][0], ART[i][1])]


def read_textures(path, names):
    """the named textures (first of each name) of a (possibly JDLZ compressed) texture pack file -> {name: (rgba bytes, w, h)}; ArtError when one is missing"""
    import jdlz, tpk
    with open(path, "rb") as fh:
        buf = fh.read()
    if buf[:4] == b"JDLZ":
        buf = jdlz.decode(buf)
    got = {}
    for fn in (tpk.read_pack, tpk.read_raw_packs):
        try:
            texs = fn(buf)
        except Exception:
            texs = []
        for t in texs:
            n = t.get("name")
            if n in names and n not in got and t.get("pix"):
                got[n] = (bytes(tpk.to_rgba(t)), t["w"], t["h"])
        if all(n in got for n in names):
            break
    for n in names:
        if n not in got:
            raise ArtError("texture %s not found in %s" % (n, os.path.basename(path)))
    return got


def read_texture(path, tex_name):
    """one named texture -> (rgba bytes, w, h)"""
    return read_textures(path, [tex_name])[tex_name]


def compose_atlas(cells, aw=UI_ATLAS_W, ah=UI_ATLAS_H):
    """[(rgba, w, h, x, y)] -> one aw x ah RGBA32 image (transparent black elsewhere); ArtError when a cell leaves the atlas or two overlap"""
    out = bytearray(aw * ah * 4)
    used = bytearray(aw * ah)
    for rgba, w, h, x, y in cells:
        if x < 0 or y < 0 or x + w > aw or y + h > ah or len(rgba) != w * h * 4:
            raise ArtError("atlas cell does not fit")
        for r in range(h):
            if any(used[(y + r) * aw + x:(y + r) * aw + x + w]):
                raise ArtError("atlas cells overlap")
            used[(y + r) * aw + x:(y + r) * aw + x + w] = b"\x01" * w
            out[((y + r) * aw + x) * 4:((y + r) * aw + x + w) * 4] = rgba[r * w * 4:(r + 1) * w * 4]
    return bytes(out)


def force_opaque(rgba):
    """the key art has no transparency; a DXT / BGRA alpha of 0 would punch holes in the poster"""
    out = bytearray(rgba)
    out[3::4] = b"\xff" * (len(out) // 4)
    return bytes(out)


def pack_cells(sizes, aw=UI2_AW, ah=UI2_AH, x0=UI2_FONT_W, pad=UI2_PAD):
    """shelf-pack [(w, h)] into the atlas right of / below the font block (font = (0, 0, 256, 256)); -> [(x, y)] in input order; ArtError when it does not fit"""
    order = sorted(range(len(sizes)), key=lambda i: (-sizes[i][1], -sizes[i][0], i))
    pos = [None] * len(sizes)
    # regions: right column (x0..aw, 0..ah) first, then the strip below the font (0..x0, font h..ah)
    regions = [(x0, 0, aw, ah), (0, UI2_FONT_W, x0, ah)]
    ri, x, y, rowh = 0, regions[0][0], regions[0][1], 0
    for i in order:
        w, h = sizes[i]
        while True:
            rx0, ry0, rx1, ry1 = regions[ri]
            if x + w > rx1:
                x, y, rowh = rx0, y + rowh + pad, 0
            if y + h > ry1:
                ri += 1
                if ri >= len(regions):
                    raise ArtError("ui2 cells do not fit the atlas")
                x, y, rowh = regions[ri][0], regions[ri][1], 0
                continue
            break
        pos[i] = (x, y)
        x += w + pad
        rowh = max(rowh, h)
    return pos


def build_ui2(root, out):
    """GSNU pack from the install (read only): atlas RGBA 512 x 512 + glyph / kerning / cell tables + the layout JSON of the mirrored screens.
    header 44 B: 'GSNU', u32 version 1, aw, ah, nGlyph, nKern, nCell, lineHeight, titlesLen, jsonLen, crc32(everything after the header); then
    atlas (aw*ah*4, row 0 = image top) | glyphs nGlyph x 16 B (u16 code, u16 u, u16 v, u8 w, u8 h, s8 xoff, s8 yoff, u16 advance, u16 kernIndex, u8 kernCount, u8 0) |
    kern nKern x 4 B (u16 next code, s8 adjust, u8 0) | cells nCell x 8 B (u16 x, y, w, h; order = UI2_CELLS) | titles (utf-8, one line per tab, UI2_TITLE_SCREENS) | layout JSON (utf-8)."""
    import json, nfsu2_feng as F
    gb = ci_path(root, "GLOBAL", "GlobalB.lzc")
    ga = ci_path(root, "GLOBAL", "GLOBALA.BUN")
    fb = ci_path(root, "FRONTEND", "FrontB.lzc")
    lang = ci_path(root, "LANGUAGES", "English.bin")
    for p, n in ((gb, "GLOBAL/GlobalB.lzc"), (ga, "GLOBAL/GLOBALA.BUN"), (fb, "FRONTEND/FrontB.lzc"), (lang, "LANGUAGES/English.bin")):
        if not p:
            raise ArtError("%s not in this install" % n)
    texs = F.load_textures([gb, fb, ga])
    with open(ga, "rb") as fh:
        gbuf = fh.read()
    font = None
    for f in F.fonts(gbuf):
        if f["name"] == UI2_FONT:
            font = f
    if font is None or font["tex_key"] not in texs:
        raise ArtError("font %s not in GLOBALA.BUN" % UI2_FONT)
    ft = texs[font["tex_key"]]
    if (ft["w"], ft["h"]) != (UI2_FONT_W, UI2_FONT_W) or font["texture_size"] != [UI2_FONT_W, UI2_FONT_W]:
        raise ArtError("unexpected font atlas size")
    cells = []
    for n in UI2_CELLS:
        t = texs.get(F.tex_key(n + ".tga"))
        if t is None:
            raise ArtError("texture %s not in this install" % n)
        cells.append((bytes(F._rgba(t)), t["w"], t["h"]))
    pos = pack_cells([(w, h) for _p, w, h in cells])
    atlas_cells = [(F._rgba(ft) and bytes(F._rgba(ft)), UI2_FONT_W, UI2_FONT_W, 0, 0)] + [(c[0], c[1], c[2], pos[i][0], pos[i][1]) for i, c in enumerate(cells)]
    atlas = compose_atlas(atlas_cells, UI2_AW, UI2_AH)
    glyphs, kern = [], []
    for code in sorted(font["glyphs"]):
        g = font["glyphs"][code]
        ks = sorted(g.get("kern", {}).items())
        glyphs.append(struct.pack("<HHHBBbbHHBB", code, g["u"], g["v"], g["w"], g["h"], g["xoff"], g["yoff"], g["adv"], len(kern), len(ks), 0))
        for ch, adj in ks:
            kern.append(struct.pack("<HbB", ord(ch), adj, 0))
    cellt = b"".join(struct.pack("<4H", pos[i][0], pos[i][1], c[1], c[2]) for i, c in enumerate(cells))
    strings = F.string_table(open(lang, "rb").read())
    pk = dict(F.packages(open(fb, "rb").read()))
    scr = {}
    titles = []
    for s in UI2_TITLE_SCREENS:
        raw = pk.get(s + ".fng")
        best = None
        if raw is not None:
            for e in F.layout(F.parse_package(raw), strings)["elements"]:
                if e["type"] == "string" and e["rgba"][:3] == [202, 244, 138] and e.get("text") and e["text"] != "Option title" and not e["hidden_offscreen"]:
                    if best is None or e["center"][1] < best["center"][1]:
                        best = e
        titles.append((best["text"].strip().replace("\n", " ") if best else ""))
    tb = "\n".join(titles).encode("utf-8")
    for s in UI2_SCREENS:
        raw = pk.get(s + ".fng")
        if raw is None:
            continue
        lay = F.layout(F.parse_package(raw), strings)
        els = []
        for e in lay["elements"]:
            if e.get("hidden_offscreen") or e["alpha_effective"] <= 0 or e["type"] not in ("image", "string"):
                continue
            d = {"t": e["type"][0], "z": e["z"], "rgba": e["rgba"][:3] + [int(round(255 * e["alpha_effective"]))]}
            if e["type"] == "image":
                d.update(rect=[round(v, 1) for v in e["rect"]], tex=(e.get("texture") or "").rsplit(".", 1)[0], uv=e["uv"])
            else:
                d.update(at=e["center"], scale=e["scale"], text=e.get("text", ""), j=e["justify"], font=e["font"])
            els.append(d)
        scr[s] = els
    js = json.dumps({"v": 1, "screen": [640, 480], "cells": list(UI2_CELLS), "font": UI2_FONT, "lime": [202, 244, 138], "screens": scr}, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    body = atlas + b"".join(glyphs) + b"".join(kern) + cellt + tb + js
    head = UI2_MAGIC + struct.pack("<10I", 1, UI2_AW, UI2_AH, len(glyphs), len(kern), len(cells), font["line_height"], len(tb), len(js), zlib.crc32(body) & 0xFFFFFFFF)
    tmp = out + ".part"
    with open(tmp, "wb") as fh:
        fh.write(head + body)
    os.replace(tmp, out)
    return len(head) + len(body), UI2_AW, UI2_AH


def decode_ui2(b, check_crc=True):
    """GSNU bytes -> dict(atlas RGBA, glyphs {code: tuple}, kern [(next, adj)], cells [(x, y, w, h)], line, json); ArtError on any problem (independent check)"""
    import json
    if len(b) < UI2_HEADER or b[:4] != UI2_MAGIC:
        raise ArtError("not a GSNU pack")
    ver, aw, ah, ng, nk, nc, line, tl, jl, crc = struct.unpack_from("<10I", b, 4)
    if ver != 1 or not (1 <= aw <= MAX_PX and 1 <= ah <= MAX_PX) or ng > 4096 or nk > 65535 or nc > 255:
        raise ArtError("bad GSNU header")
    if UI2_HEADER + aw * ah * 4 + ng * 16 + nk * 4 + nc * 8 + tl + jl != len(b):
        raise ArtError("GSNU sizes do not add up")
    if check_crc and zlib.crc32(b[UI2_HEADER:]) & 0xFFFFFFFF != crc:
        raise ArtError("GSNU crc mismatch")
    p = UI2_HEADER
    atlas = bytes(b[p:p + aw * ah * 4]); p += aw * ah * 4
    glyphs = {}
    for i in range(ng):
        code, u, v, w, h, xo, yo, adv, ki, kc, _z = struct.unpack_from("<HHHBBbbHHBB", b, p + i * 16)
        if u + w > aw or v + h > ah or ki + kc > nk:
            raise ArtError("GSNU glyph out of bounds")
        glyphs[code] = (u, v, w, h, xo, yo, adv, ki, kc)
    p += ng * 16
    kern = [struct.unpack_from("<Hb", b, p + i * 4) for i in range(nk)]; p += nk * 4
    cells = [struct.unpack_from("<4H", b, p + i * 8) for i in range(nc)]; p += nc * 8
    for x, y, w, h in cells:
        if x + w > aw or y + h > ah:
            raise ArtError("GSNU cell out of bounds")
    titles = b[p:p + tl].decode("utf-8").split("\n"); p += tl
    return {"w": aw, "h": ah, "atlas": atlas, "glyphs": glyphs, "kern": kern, "cells": cells, "line": line, "titles": titles, "json": json.loads(b[p:p + jl].decode("utf-8"))}


def build(art_id, root, out):
    if art_id == "ui2":
        find_source(root, art_id)
        return build_ui2(root, out)
    path, tex = find_source(root, art_id)
    if art_id == "ui":
        got = read_textures(path, [n for n, _x, _y in UI_ATLAS if n not in UI_SRC_FRONTB])
        fb = ci_path(root, "FRONTEND", "FrontB.lzc")
        if not fb:
            raise ArtError("FRONTEND/FrontB.lzc not in this install")
        got.update(read_textures(fb, list(UI_SRC_FRONTB)))
        rgba = compose_atlas([got[n] + (x, y) for n, x, y in UI_ATLAS])
        w, h = UI_ATLAS_W, UI_ATLAS_H
        pack = encode_pack(rgba, w, h, mips=1)
    else:
        rgba, w, h = read_texture(path, tex)
        pack = encode_pack(force_opaque(rgba), w, h)
    tmp = out + ".part"
    with open(tmp, "wb") as fh:
        fh.write(pack)
    os.replace(tmp, out)
    return len(pack), w, h


def write_png(path, rgba, w, h):
    raw = b"".join(b"\0" + rgba[y * w * 4:(y + 1) * w * 4] for y in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    with open(path, "wb") as fh:
        fh.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def main(argv):
    a = list(argv)

    def opt(name, default=None):
        if name in a:
            i = a.index(name)
            v = a[i + 1] if i + 1 < len(a) else default
            del a[i:i + 2]
            return v
        return default
    try:
        root = opt("--game-root")
        out = opt("--out")
        if not a or a[0] in ("-h", "--help"):
            print(__doc__)
            return 0
        cmd = a[0]
        if cmd == "build" and len(a) >= 2 and root and out:
            size, w, h = build(a[1], root, out)
            print("nfsu2_art: %s %dx%d -> %s (%d bytes)" % (a[1], w, h, out, size))
            return 0
        if cmd == "list" and root:
            print("\n".join(arts_in(root)))
            return 0
        if cmd == "check" and len(a) >= 2:
            print("ok", validate_header(a[1]))
            return 0
        if cmd == "png" and len(a) >= 3:
            with open(a[1], "rb") as fh:
                w, h, _m, px = decode_pack(fh.read())
            write_png(a[2], px, w, h)
            return 0
        print("usage: nfsu2_art.py build <id> --game-root <install> --out <file> | list --game-root <install> | check <file> | png <file> <out.png>", file=sys.stderr)
        return 2
    except ArtError as e:
        print("nfsu2_art: " + str(e), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
