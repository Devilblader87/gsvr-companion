#!/usr/bin/env python3
"""Shared texture atlas planner + renderer (stdlib only, game independent).

One atlas for MANY geometry packs: the layout is a pure function of (texture key, w, h) so every pack that is built later (a city tile, a track,
a GTA map tile) derives the SAME rectangles without decoding a single pixel, and the atlas pack is built once from the same layout.
The geometry packs then carry no atlas of their own (a tile pack of the NFSU2 open city lost ~3 MB of atlas each and the 128 px cap).

    plan  = plan_atlas({key: (w, h)}, gutter, max_w, max_h)   -> Plan(W, H, place, sizes, rects, ident)
    rects = plan.rects                                         -> {key: (x, y, w, h)} normalised, the VREC the geometry pack writes
    W, H, levels = render_atlas(plan, {key: (w0, h0, rgba)}, mips, downscale)   (once, in the atlas pack)

Same shelf packer, same wrapped gutter and the same rect formula as nfsu2_pack.pack_atlas (that function is NOT touched: the per-pack
atlases of events / old tiles stay byte for byte). `ident` = 8 bytes over the whole layout: both packs carry it (section CAID) so a loader
or a test can prove that a geometry pack and an atlas pack belong together. Nothing here knows a game.
"""
import hashlib
import struct


class AtlasFull(RuntimeError):
    pass


class Plan:
    """W, H (px); place {key: (x, y)} texture origin inside its gutter; sizes {key: (w, h)} final px; rects {key: (x, y, w, h)} normalised."""

    def __init__(self, W, H, place, sizes, gutter):
        self.W, self.H, self.place, self.sizes, self.gutter = W, H, place, sizes, gutter
        self.rects = {k: (place[k][0] / W, place[k][1] / H, sizes[k][0] / W, sizes[k][1] / H) for k in place}
        h = hashlib.sha1(struct.pack('<4i', W, H, gutter, len(place)))
        for k in sorted(place, key=str):
            h.update(('%s|%d|%d|%d|%d\n' % (k, place[k][0], place[k][1], sizes[k][0], sizes[k][1])).encode())
        self.ident = h.digest()[:8]


def fit_size(w, h, limit):
    """halve (w, h) until both are <= limit (the same rule as pack_atlas' downscale loop; never below 1)."""
    while w > limit or h > limit:
        w, h = max(1, w // 2), max(1, h // 2)
    return w, h


def plan_atlas(sizes, gutter=8, max_w=8192, max_h=8192, min_w=256, row_step=256):
    """Shelf packing of {key: (w, h)} (already the final px sizes). Items sorted by (-h, -w, str(key)); the atlas side doubles from min_w until
    everything fits AND the used height <= the width (like pack_atlas); H = the used height rounded up to row_step, then the empty rows are
    cut (mips stay whole). AtlasFull when W > max_w or H > max_h."""
    items = sorted(((k, w, h) for k, (w, h) in sizes.items()), key=lambda t: (-t[2], -t[1], str(t[0])))
    W = min_w
    while True:
        x = y = shelf = 0
        place, ok = {}, True
        for k, w, h in items:
            cw, ch = w + 2 * gutter, h + 2 * gutter
            if cw > W: ok = False; break
            if x + cw > W: y += shelf; x = 0; shelf = 0
            place[k] = (x + gutter, y + gutter); x += cw; shelf = max(shelf, ch)
        used = y + shelf
        if ok and used <= W: break
        W *= 2
        if W > max_w: raise AtlasFull("atlas does not fit %d" % max_w)
    H = max(row_step, (used + row_step - 1) // row_step * row_step)
    if H > max_h: raise AtlasFull("atlas %dx%d over %d rows" % (W, H, max_h))
    return Plan(W, H, place, {k: (w, h) for k, w, h in items}, gutter)


def render_atlas(plan, texs, mips, downscale, fill=(128, 128, 128, 255)):
    """-> (W, H, [RGBA level bytes]). texs {key: (w, h, rgba)} at ANY size: shrunk with `downscale(rgba, w, h) -> (rgba, w2, h2)` (2x2 box) to the
    planned size; a key without a texture (decode failed) is filled with `fill`. The gutter repeats the texture (wrap) so tiling surfaces
    do not bleed; mip levels are box filtered from the whole atlas."""
    W, H, g = plan.W, plan.H, plan.gutter
    base = bytearray(W * H * 4)
    for k, (px, py) in plan.place.items():
        w, h = plan.sizes[k]
        t = texs.get(k)
        if t is None:
            rgba = bytes(fill) * (w * h)
        else:
            tw, th, rgba = t
            while tw > w or th > h:
                rgba, tw, th = downscale(rgba, tw, th)
            if (tw, th) != (w, h): rgba = bytes(fill) * (w * h)       # a size the plan did not expect: never a shifted image
        for yy in range(-g, h + g):
            sy = yy % h
            src = bytes(rgba[sy * w * 4:(sy + 1) * w * 4])
            if g < w: seg = src[(w - g) * 4:] + src + src[:g * 4]
            else: seg = b''.join(src[(xx % w) * 4:(xx % w) * 4 + 4] for xx in range(-g, w + g))
            o = ((py + yy) * W + px - g) * 4
            base[o:o + len(seg)] = seg
    levels = [base]; cur, cw, ch = base, W, H                      # level 0 is the bytearray itself (a bytes() copy of an 8192 px atlas is 250 MB)
    for _ in range(1, mips):
        cur, cw, ch = downscale(cur, cw, ch); levels.append(bytes(cur))
    return W, H, levels


def caid_section(plan):
    """the 16 byte CAID payload both packs carry: layout id (8 B) + W + H"""
    return plan.ident + struct.pack('<2i', plan.W, plan.H)
