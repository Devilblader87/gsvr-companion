"""DXT1 / DXT5 texture compression for the Unity game packs (pack format v2: TEXI word 4 = texture format).

TEXI fmt: 0 = RGBA32 (v1, every old pack), 1 = DXT1 (opaque), 2 = DXT5 (alpha). Raw data is exactly what Texture2D.LoadRawTextureData wants:
mip levels one after the other, rows bottom-up (the converter's RGBA32 chain is already bottom-up, so the block rows keep that order),
each level ceil(w/4) x ceil(h/4) blocks of 8 (DXT1) / 16 (DXT5) bytes.

Vectorised numpy bounding-box encoder (inset box + diagonal choice, 4-colour mode only). Quality is below a squish-style cluster fit but about
4x to 8x smaller than RGBA32 and fast enough for 2048 px textures (about 0.3 s per level). If the optional `etcpak` module is installed it is used instead.
"""
from buildcheckpoint import checkpoint
import struct
import os
from concurrent.futures import ThreadPoolExecutor

DXT_WORKERS = min(4, os.cpu_count() or 1)

FMT_RGBA32, FMT_DXT1, FMT_DXT5 = 0, 1, 2
BLOCK_BYTES = {FMT_DXT1: 8, FMT_DXT5: 16}
MIN_COMPRESS = 16            # smaller textures stay RGBA32 (icons, 1x1 colour textures)
POINT_KEEP = 256             # point-filtered textures up to this edge stay RGBA32 (pixel art must not be smeared by DXT)


def level_bytes(w, h, fmt):
    if fmt == FMT_RGBA32:
        return w * h * 4
    if fmt == 3:                                  # RGBAHalf (VAT data textures, 8 B per texel)
        return w * h * 8
    return max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * BLOCK_BYTES[fmt]


def tex_bytes(w, h, mips, fmt=FMT_RGBA32):
    """byte size of a mip chain in format fmt (fmt 0 = the v1 RGBA32 size)."""
    t = 0
    for _ in range(mips):
        checkpoint()
        t += level_bytes(w, h, fmt)
        w, h = max(1, w // 2), max(1, h // 2)
    return t


def choose_format(w, h, has_alpha, point_filter, lightmap=False):
    """-> TEXI fmt for a texture (0 keeps RGBA32)."""
    if lightmap or w % 4 or h % 4 or max(w, h) < MIN_COMPRESS:
        return FMT_RGBA32
    if point_filter and max(w, h) <= POINT_KEEP:
        return FMT_RGBA32
    return FMT_DXT5 if has_alpha else FMT_DXT1


def _blocks(np, rgba, w, h):
    """(h*w*4 bytes) -> (N, 16, 4) uint8 blocks, edge-padded to multiples of 4."""
    a = np.frombuffer(rgba, dtype=np.uint8).reshape(h, w, 4)
    ph, pw = (-h) % 4, (-w) % 4
    if ph or pw:
        a = np.pad(a, ((0, ph), (0, pw), (0, 0)), mode="edge")
    bh, bw = a.shape[0] // 4, a.shape[1] // 4
    return a.reshape(bh, 4, bw, 4, 4).transpose(0, 2, 1, 3, 4).reshape(bh * bw, 16, 4)


def _enc565(np, rgb):
    r = (rgb[..., 0].astype(np.uint16) * 31 + 127) // 255
    g = (rgb[..., 1].astype(np.uint16) * 63 + 127) // 255
    b = (rgb[..., 2].astype(np.uint16) * 31 + 127) // 255
    return (r << 11) | (g << 5) | b


def _dec565(np, c):
    r = (c >> 11) & 31
    g = (c >> 5) & 63
    b = c & 31
    return np.stack([(r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2)], axis=-1).astype(np.float32)


def _color_blocks(np, blk):
    """(N,16,4) -> (N,) uint64 of 8-byte colour blocks (c0 u16, c1 u16, 16 x 2 bit indices u32), 4-colour mode."""
    rgb = blk[..., :3].astype(np.float32)
    mn, mx = rgb.min(axis=1), rgb.max(axis=1)
    inset = (mx - mn) / 16.0
    mn, mx = mn + inset, mx - inset
    mean = rgb.mean(axis=1, keepdims=True)
    d = rgb - mean
    cx = (d[..., 0] * d[..., 2]).sum(axis=1)
    cy = (d[..., 1] * d[..., 2]).sum(axis=1)
    sx, sy = cx < 0, cy < 0
    lo, hi = mn.copy(), mx.copy()
    lo[sx, 0], hi[sx, 0] = mx[sx, 0], mn[sx, 0]
    lo[sy, 1], hi[sy, 1] = mx[sy, 1], mn[sy, 1]
    c0 = _enc565(np, np.clip(hi, 0, 255).astype(np.uint8))
    c1 = _enc565(np, np.clip(lo, 0, 255).astype(np.uint8))
    same = c0 == c1
    swap = c0 < c1
    c0, c1 = np.where(swap, c1, c0), np.where(swap, c0, c1)
    p0, p1 = _dec565(np, c0), _dec565(np, c1)
    pal = np.stack([p0, p1, (2 * p0 + p1) / 3.0, (p0 + 2 * p1) / 3.0], axis=1)      # (N,4,3)
    dist = ((rgb[:, :, None, :] - pal[:, None, :, :]) ** 2).sum(axis=3)              # (N,16,4)
    idx = dist.argmin(axis=2).astype(np.uint32)
    idx[same] = 0
    shifts = (np.arange(16, dtype=np.uint32) * 2)[None, :]
    bits = (idx << shifts).sum(axis=1).astype(np.uint64)
    return c0.astype(np.uint64) | (c1.astype(np.uint64) << np.uint64(16)) | (bits << np.uint64(32))


def _alpha_blocks(np, blk):
    """(N,16,4) -> (N,2) uint64 halves of the 8-byte DXT5 alpha block (a0 > a1: 8 interpolated values)."""
    a = blk[..., 3].astype(np.float32)
    a0, a1 = a.max(axis=1), a.min(axis=1)
    k = np.arange(8, dtype=np.float32)[None, :]
    tab = np.where(k < 2, np.where(k == 0, a0[:, None], a1[:, None]), ((8 - k) * a0[:, None] + (k - 1) * a1[:, None]) / 7.0)   # k=2..7
    idx = np.abs(a[:, :, None] - tab[:, None, :]).argmin(axis=2).astype(np.uint64)
    flat = np.equal(a0, a1)
    idx[flat] = 0
    shifts = (np.arange(16, dtype=np.uint64) * np.uint64(3))[None, :]
    bits = (idx << shifts).sum(axis=1).astype(np.uint64)                              # 48 bits
    lo = a0.astype(np.uint64) | (a1.astype(np.uint64) << np.uint64(8)) | (bits << np.uint64(16))
    return lo


def encode_level(rgba, w, h, fmt):
    """one RGBA32 level (bottom-up rows) -> DXT bytes."""
    import numpy as np
    blk = _blocks(np, rgba, w, h)
    step = 32768

    def encode(part):
        col = _color_blocks(np, part).astype("<u8")
        if fmt == FMT_DXT5:
            al = _alpha_blocks(np, part).astype("<u8")
            return np.stack([al, col], axis=1).tobytes()
        return col.tobytes()

    out = []
    if blk.shape[0] <= step or DXT_WORKERS <= 1:
        for start in range(0, blk.shape[0], step):
            checkpoint()
            out.append(encode(blk[start:start + step]))
    else:
        # Bounded batches keep the scheduler checkpoint on the owning thread.
        # NumPy releases the GIL; workers never acquire extra converter slots.
        with ThreadPoolExecutor(max_workers=DXT_WORKERS, thread_name_prefix="unity-dxt") as pool:
            for start in range(0, blk.shape[0], step * DXT_WORKERS):
                checkpoint()
                futures = [pool.submit(encode, blk[s:s + step])
                           for s in range(start, min(start + step * DXT_WORKERS, blk.shape[0]), step)]
                for future in futures:
                    checkpoint()
                    out.append(future.result())
    return b"".join(out)


def encode_chain(data, w, h, mips, fmt):
    """RGBA32 mip chain bytes -> the same chain in fmt."""
    if fmt == FMT_RGBA32:
        return bytes(data)
    out, off = [], 0
    for _ in range(mips):
        checkpoint()
        n = w * h * 4
        out.append(encode_level(bytes(data[off:off + n]), w, h, fmt))
        off += n
        w, h = max(1, w // 2), max(1, h // 2)
    return b"".join(out)


def decode_level(data, w, h, fmt):
    """DXT level -> RGBA32 bytes (reference decoder for tests; bottom-up like the input)."""
    import numpy as np
    bs = BLOCK_BYTES[fmt]
    bw, bh = max(1, (w + 3) // 4), max(1, (h + 3) // 4)
    n = bw * bh
    raw = np.frombuffer(data, dtype=np.uint8, count=n * bs).reshape(n, bs)
    colb = raw[:, bs - 8:]
    c0 = colb[:, 0].astype(np.uint16) | (colb[:, 1].astype(np.uint16) << 8)
    c1 = colb[:, 2].astype(np.uint16) | (colb[:, 3].astype(np.uint16) << 8)
    bits = colb[:, 4:8].copy().view("<u4").reshape(n)
    p0, p1 = _dec565(np, c0), _dec565(np, c1)
    pal = np.stack([p0, p1, np.floor((2 * p0 + p1) / 3.0), np.floor((p0 + 2 * p1) / 3.0)], axis=1)
    idx = (bits[:, None] >> (np.arange(16, dtype=np.uint32) * 2)[None, :]) & 3
    rgb = np.take_along_axis(pal, idx[:, :, None].astype(np.int64).repeat(3, axis=2), axis=1)
    if fmt == FMT_DXT5:
        a0, a1 = raw[:, 0].astype(np.float32), raw[:, 1].astype(np.float32)
        ab = raw[:, 2:8].copy()
        ab8 = np.zeros((n, 8), dtype=np.uint8)
        ab8[:, :6] = ab
        abits = ab8.view("<u8").reshape(n)
        k = np.arange(8, dtype=np.float32)[None, :]
        tab = np.where(k < 2, np.where(k == 0, a0[:, None], a1[:, None]), np.floor(((8 - k) * a0[:, None] + (k - 1) * a1[:, None]) / 7.0))
        ai = ((abits[:, None] >> (np.arange(16, dtype=np.uint64) * np.uint64(3))[None, :]) & np.uint64(7)).astype(np.int64)
        alpha = np.take_along_axis(tab, ai, axis=1)
    else:
        alpha = np.full((n, 16), 255, dtype=np.float32)
    px = np.concatenate([rgb, alpha[:, :, None]], axis=2).astype(np.uint8)
    img = px.reshape(bh, bw, 4, 4, 4).transpose(0, 2, 1, 3, 4).reshape(bh * 4, bw * 4, 4)
    return img[:h, :w].tobytes()
