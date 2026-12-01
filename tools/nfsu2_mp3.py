#!/usr/bin/env python3
"""MPEG-1 Layer III decoder core, stdlib only (pure CPython, no numpy), written for the NFSU2 EALayer3 music (tools/nfsu2_music.py).

The decoder works on single granules: the caller hands it the granule side info + a bit position in a byte buffer where that granule's
main data (part2 scale factors + Huffman data, channel 0 then channel 1) starts.  EALayer3 granules are self contained (no bit reservoir),
standard MP3 frames are handled by `decode_mp3()` (test path: it resolves the bit reservoir into the same per-granule calls).

Supported: MPEG-1 (32 / 44.1 / 48 kHz), mono + stereo, M/S joint stereo, long / start / short / stop blocks, mixed blocks.
Not supported (raises Mp3Error): intensity stereo, MPEG-2/2.5 LSF granules.

Output = per channel 576 samples per granule as int16 values with the vgmstream (mpg123 float -> PCM16) conversion: trunc(x * 32767), clamped.

Speed: precomputed tables, Huffman via 2-level flat lookup lists on a "32 bit word at every byte" array, requantisation per scale factor band
with signed |x|^(4/3) table, IMDCT as 18 dot products (symmetry) per non-zero subband, generated straight-line 32 point DCT, polyphase window
over a whole granule at once (16 shifted map() streams), zero subbands skipped.
"""
import math, operator, struct

try:
    import nfsu2_mp3tab as TAB
except ImportError:                                         # pragma: no cover (package style import)
    from . import nfsu2_mp3tab as TAB

M32 = 0xFFFFFFFF
_mul = operator.mul
_add = operator.add


class Mp3Error(ValueError):
    pass


# ---------------------------------------------------------------------------------------------------------------- Huffman
def huff_codes(table_id):
    """standard (code, length, x, y) list of a big-value table (from the canonical-order data in nfsu2_mp3tab)"""
    k = TAB.HUFF_TABLE_IDS.index(table_id)
    p = sum(TAB.HUFF_SIZES[:k])
    n = TAB.HUFF_SIZES[k]
    acc, out = 0, []
    for ln, sym in zip(TAB.HUFF_LENS[p:p + n], TAB.HUFF_SYMS[p:p + n]):
        out.append((acc >> (32 - ln), ln, sym >> 4, sym & 15))
        acc += 1 << (32 - ln)
    if acc != 1 << 32:
        raise Mp3Error("huffman table %d is not a complete prefix code" % table_id)
    return out


def quad_codes(t):
    return [(TAB.QUAD_CODES[t][i], TAB.QUAD_BITS[t][i], i) for i in range(16)]


def make_lut(codes, k1=10):
    """codes = [(code, len, value)] -> (lut, k1, subs): lut[peek k1 bits] = value << 5 | len, or ~j for subs[j] = (sublut, k2);
    sublut[peek k2 bits after the first k1] = value << 5 | total len"""
    maxlen = max(c[1] for c in codes)
    k1 = min(k1, maxlen)
    lut = [None] * (1 << k1)
    groups = {}
    for code, ln, val in codes:
        if ln <= k1:
            base = code << (k1 - ln)
            for i in range(1 << (k1 - ln)):
                lut[base + i] = val << 5 | ln
        else:
            groups.setdefault(code >> (ln - k1), []).append((code, ln, val))
    subs = []
    for prefix, grp in sorted(groups.items()):
        k2 = max(g[1] for g in grp) - k1
        sub = [None] * (1 << k2)
        for code, ln, val in grp:
            rest = ln - k1
            base = (code & ((1 << rest) - 1)) << (k2 - rest)
            for i in range(1 << (k2 - rest)):
                sub[base + i] = val << 5 | ln
        lut[prefix] = ~len(subs)
        subs.append((sub, k2))
    if None in lut or any(None in s for s, _k in subs):
        raise Mp3Error("incomplete huffman lookup")
    return lut, k1, subs


_BIG = {}
for _tid in TAB.HUFF_TABLE_IDS:
    _BIG[_tid] = make_lut([(c, l, x << 4 | y) for c, l, x, y in huff_codes(_tid)])
_TABLES = []                                                # table_select -> (lut, k1, subs, linbits) or None
for _sel in range(32):
    _k, _lin = TAB.TABLE_SELECT[_sel]
    _TABLES.append(None if _k == 0 else _BIG[TAB.HUFF_TABLE_IDS[_k - 1]] + (_lin,))
_QUAD = [make_lut(quad_codes(t), 6) for t in (0, 1)]


def words(buf):
    """W[i] = big endian 32 bit word starting at byte i (buffer padded with 4 zero bytes): peek(p, n) = ((W[p>>3] << (p&7)) & M32) >> (32-n)"""
    b = bytes(buf) + b"\0\0\0\0\0\0\0"
    n = len(b) - 7
    w = [0] * n
    for k in range(4):
        cnt = (len(b) - k) // 4
        w[k::4] = struct.unpack(">%dI" % cnt, b[k:k + 4 * cnt])[:len(range(k, n, 4))]
    return w


def getbits(W, p, n):
    if n == 0:
        return 0
    if n <= 25:
        return ((W[p >> 3] << (p & 7)) & M32) >> (32 - n)
    return (getbits(W, p, 16) << (n - 16)) | getbits(W, p + 16, n - 16)


# ---------------------------------------------------------------------------------------------------------------- side info
class GranuleSide(object):
    __slots__ = ("part23", "big_values", "global_gain", "sf_compress", "window_switching", "block_type", "mixed", "table_select",
                 "subblock_gain", "region0", "region1", "preflag", "sf_scale", "count1_table")


def parse_side_channel(W, p):
    """MPEG-1 granule/channel side info (59 bits incl. part2_3_length) at bit p -> (GranuleSide, p + 59)"""
    g = GranuleSide()
    g.part23 = getbits(W, p, 12)
    g.big_values = getbits(W, p + 12, 9)
    g.global_gain = getbits(W, p + 21, 8)
    g.sf_compress = getbits(W, p + 29, 4)
    g.window_switching = getbits(W, p + 33, 1)
    q = p + 34
    if g.window_switching:
        g.block_type = getbits(W, q, 2)
        g.mixed = getbits(W, q + 2, 1)
        g.table_select = (getbits(W, q + 3, 5), getbits(W, q + 8, 5), 0)
        g.subblock_gain = (getbits(W, q + 13, 3), getbits(W, q + 16, 3), getbits(W, q + 19, 3))
        g.region0 = 8 if (g.block_type == 2 and not g.mixed) else 7
        g.region1 = 20 - g.region0
        if g.block_type == 0:
            raise Mp3Error("window switching with block type 0 (corrupt side info)")
    else:
        g.block_type = 0
        g.mixed = 0
        g.table_select = (getbits(W, q, 5), getbits(W, q + 5, 5), getbits(W, q + 10, 5))
        g.subblock_gain = (0, 0, 0)
        g.region0 = getbits(W, q + 15, 4)
        g.region1 = getbits(W, q + 19, 3)
    q += 22
    g.preflag = getbits(W, q, 1)
    g.sf_scale = getbits(W, q + 1, 1)
    g.count1_table = getbits(W, q + 2, 1)
    if g.big_values > 288:
        raise Mp3Error("big_values %d > 288" % g.big_values)
    return g, q + 3


# ---------------------------------------------------------------------------------------------------------------- DSP tables
_P43 = [float(i) ** (4.0 / 3.0) for i in range(8207)]
T43 = _P43 + [-_P43[i] for i in range(8206, 0, -1)]         # T43[v] for -8206 <= v <= 8206 (negative index wraps to the mirrored half)
_P2_OFF = 512
P2 = [2.0 ** ((e - _P2_OFF) / 4.0) for e in range(_P2_OFF + 64)]   # P2[e + 512] = 2^(e/4)

_CS = []
_CA = []
for _c in (-0.6, -0.535, -0.33, -0.185, -0.095, -0.041, -0.0142, -0.0037):
    _sq = math.sqrt(1.0 + _c * _c)
    _CS.append(1.0 / _sq)
    _CA.append(_c / _sq)


def _windows():
    w = [[0.0] * 36 for _ in range(4)]
    for i in range(36):
        w[0][i] = math.sin(math.pi / 36 * (i + 0.5))
    for i in range(18):
        w[1][i] = w[0][i]
    for i in range(18, 24):
        w[1][i] = 1.0
    for i in range(24, 30):
        w[1][i] = math.sin(math.pi / 12 * (i - 18 + 0.5))
    for i in range(6, 12):
        w[3][i] = math.sin(math.pi / 12 * (i - 6 + 0.5))
    for i in range(12, 18):
        w[3][i] = 1.0
    for i in range(18, 36):
        w[3][i] = w[0][i]
    for i in range(12):
        w[2][i] = math.sin(math.pi / 12 * (i + 0.5))
    return w


WIN = _windows()
# long IMDCT rows (window applied afterwards): y[i] = sum_k X[k] cos(pi/72 (2i + 19)(2k + 1)); y[17-i] = -y[i] (i < 9), y[53-i] = y[i] (18 <= i < 27)
COS36 = [[math.cos(math.pi / 72 * (2 * i + 19) * (2 * k + 1)) for k in range(18)] for i in list(range(9)) + list(range(18, 27))]
COS12 = [[math.cos(math.pi / 24 * (2 * i + 7) * (2 * k + 1)) for k in range(6)] for i in range(12)]


def imdct_long_ref(x, bt):
    """direct-formula 36 point IMDCT * window (test oracle)"""
    return [WIN[bt][i] * sum(x[k] * math.cos(math.pi / 72 * (2 * i + 19) * (2 * k + 1)) for k in range(18)) for i in range(36)]


def imdct_short_ref(x):
    """three 12 point IMDCTs (inputs interleaved x[3k + w]) windowed + overlapped into 36 outputs (test oracle)"""
    out = [0.0] * 36
    for w in range(3):
        for i in range(12):
            out[6 + 6 * w + i] += WIN[2][i] * sum(x[3 * k + w] * math.cos(math.pi / 24 * (2 * i + 7) * (2 * k + 1)) for k in range(6))
    return out


def imdct_long(x, bt):
    win = WIN[bt]
    a = [sum(map(_mul, row, x)) for row in COS36]          # y[0..8], y[18..26]
    y = a[:9] + [-v for v in a[8::-1]] + a[9:] + a[17:8:-1]
    return list(map(_mul, win, y))


def imdct_short(x):
    out = [0.0] * 36
    w2 = WIN[2]
    for w in range(3):
        xs = x[w::3]
        o = 6 + 6 * w
        for i in range(12):
            out[o + i] += w2[i] * sum(map(_mul, COS12[i], xs))
    return out


# ---------------------------------------------------------------------------------------------------------------- 32 point DCT
def _gen_dct32():
    """straight-line code for Y[m] = sum_k x[k] cos((2k + 1) m pi / 64), m = 0..31 (recursive even/odd split)"""
    lines = []
    cnt = [0]

    def tmp():
        cnt[0] += 1
        return "t%d" % cnt[0]

    def dct(xs):
        n = len(xs)
        if n == 1:
            return [xs[0]]
        if n == 2:
            a, b = tmp(), tmp()
            lines.append("%s = %s + %s" % (a, xs[0], xs[1]))
            lines.append("%s = (%s - %s) * %r" % (b, xs[0], xs[1], math.cos(math.pi / 4)))
            return [a, b]
        h = n // 2
        ev, od = [], []
        for i in range(h):
            e, o = tmp(), tmp()
            lines.append("%s = %s + %s" % (e, xs[i], xs[n - 1 - i]))
            lines.append("%s = (%s - %s) * %r" % (o, xs[i], xs[n - 1 - i], 0.5 / math.cos((2 * i + 1) * math.pi / (2 * n))))
            ev.append(e)
            od.append(o)
        E = dct(ev)
        O = dct(od)
        # C[2m] = E[m]; C[2m+1] = O[m] + O[m+1] (with O[h] = 0) for the unnormalised DCT-II (Lee): odd part halves accounted by 0.5 above
        out = [None] * n
        for m in range(h):
            out[2 * m] = E[m]
            if m + 1 < h:
                t = tmp()
                lines.append("%s = %s + %s" % (t, O[m], O[m + 1]))
                out[2 * m + 1] = t
            else:
                out[2 * m + 1] = O[m]
        return out
    names = ["x%d" % i for i in range(32)]
    res = dct(names)
    # Lee's recursion yields 2 * C_odd parts scaled; fix the scale per output by comparing with the direct sum at generation time
    src = "def dct32(x):\n    %s = x\n    %s\n    return [%s]\n" % (", ".join(names), "\n    ".join(lines), ", ".join(res))
    ns = {}
    exec(compile(src, "<dct32>", "exec"), ns)
    f = ns["dct32"]
    return f, src


dct32_raw, _DCT_SRC = _gen_dct32()


def dct32_ref(x):
    return [sum(x[k] * math.cos((2 * k + 1) * m * math.pi / 64) for k in range(32)) for m in range(32)]


def _dct_scale():
    sc = []
    for m in range(32):
        e = [0.0] * 32
        e[0] = 1.0
        # use a vector with all-ones response to find the per-output scale; any non-degenerate vector works
        x = [math.sin(0.37 * k + 0.11) + 0.5 for k in range(32)]
        a = dct32_raw(x)[m]
        b = dct32_ref(x)[m]
        sc.append(b / a)
    return sc


_DSC = _dct_scale()


def _check_dct():
    import random
    rnd = random.Random(5)
    for _ in range(3):
        x = [rnd.uniform(-1, 1) for _ in range(32)]
        a = [v * s for v, s in zip(dct32_raw(x), _DSC)]
        b = dct32_ref(x)
        if max(abs(p - q) for p, q in zip(a, b)) > 1e-9:
            raise Mp3Error("dct32 self check failed")


_check_dct()


def dct32(x):
    return list(map(_mul, dct32_raw(x), _DSC))


# ---------------------------------------------------------------------------------------------------------------- synthesis window
def _synth_window(scale):
    D = [0.0] * 512
    for i in range(257):
        v = TAB.ENWINDOW[i] / 65536.0
        D[i] = v
        if i:
            D[512 - i] = v if i % 64 == 0 else -v
    D = [d * scale for d in D]
    # out_t[j] = sum_i DA[i][j] * A_{t-2i}[j] + DB[i][j] * B_{t-2i-1}[j]
    DA = [[D[64 * i + j] for j in range(32)] for i in range(8)]
    DB = [[D[64 * i + 32 + j] for j in range(32)] for i in range(8)]
    return D, DA, DB


SYNTH_D, _DA, _DB = _synth_window(32767.0)
_DA18 = [d * 18 for d in _DA]                               # tiled over the 18 slots of a granule (flat 576)
_DB18 = [d * 18 for d in _DB]


def synth_ref(slots, state):
    """ISO reference polyphase synthesis (V FIFO + U + W): slots = list of 32-vectors; state = 1024 list (V FIFO); returns samples (x32767)"""
    out = []
    N = [[math.cos((16 + i) * (2 * k + 1) * math.pi / 64) for k in range(32)] for i in range(64)]
    for S in slots:
        state[64:] = state[:-64]
        state[:64] = [sum(N[i][k] * S[k] for k in range(32)) for i in range(64)]
        U = [0.0] * 512
        for i in range(8):
            for j in range(32):
                U[i * 64 + j] = state[i * 128 + j]
                U[i * 64 + 32 + j] = state[i * 128 + 96 + j]
        Wv = [U[i] * SYNTH_D[i] for i in range(512)]
        out.extend(sum(Wv[j + 32 * i] for i in range(16)) for j in range(32))
    return out


# ---------------------------------------------------------------------------------------------------------------- tables per rate
class RateTables(object):
    def __init__(self, rate):
        if rate not in (32000, 44100, 48000):
            raise Mp3Error("sample rate %d: only MPEG-1 (32/44.1/48 kHz) is supported" % rate)
        bl = TAB.BAND_LONG[rate]
        bs = TAB.BAND_SHORT[rate]
        self.long = [0]
        for w in bl:
            self.long.append(self.long[-1] + w)             # 23 boundaries, last = 576
        self.short = [0]
        for w in bs:
            self.short.append(self.short[-1] + w)           # 14 boundaries, last = 192
        self.long_pairs = [b >> 1 for b in self.long]
        # short block reorder: bitstream order (sfb, window, line) -> IMDCT order (subband, line % 6, window)
        self.reorder = {}
        for mixed in (0, 1):
            first = 3 if mixed else 0
            start = 36 if mixed else 0
            perm = list(range(576))
            src = start
            for sfb in range(first, 13):
                a, b = self.short[sfb], self.short[sfb + 1]
                wd = b - a
                for w in range(3):
                    for n in range(wd):
                        f = a + n
                        perm[(f // 6) * 18 + (f % 6) * 3 + w] = src
                        src += 1
            self.reorder[mixed] = perm


_RATE = {}


def rate_tables(rate):
    t = _RATE.get(rate)
    if t is None:
        t = _RATE[rate] = RateTables(rate)
    return t


# ---------------------------------------------------------------------------------------------------------------- decoder
class Layer3Decoder(object):
    def __init__(self, rate, channels):
        if channels not in (1, 2):
            raise Mp3Error("%d channels" % channels)
        self.rt = rate_tables(rate)
        self.rate = rate
        self.channels = channels
        self.prev_sf = [[0] * 22 for _ in range(channels)]     # granule 0 long scale factors (scfsi reuse)
        self.overlap = [[[0.0] * 18 for _ in range(32)] for _ in range(channels)]
        self.ov_active = [0] * channels                     # subbands with a non-zero overlap tail
        self.hist_a = [[0.0] * 480 for _ in range(channels)]   # last 15 A / B slot vectors (flat, oldest first)
        self.hist_b = [[0.0] * 480 for _ in range(channels)]
        self.zero18 = [0.0] * 18

    # ------------------------------------------------------------------ part 2 (scale factors)
    def _scalefactors(self, W, p, g, ch, gr, scfsi):
        slen1, slen2 = TAB.SLEN[g.sf_compress]
        if g.block_type == 2:
            sl = None
            ss = []                                         # [sfb][w] for short sfbs
            if g.mixed:
                sl = [0] * 22
                for sfb in range(8):
                    sl[sfb] = getbits(W, p, slen1)
                    p += slen1
                rng = range(3, 12)
                ss = [[0, 0, 0] for _ in range(3)]
            else:
                rng = range(12)
            for sfb in rng:
                n = slen1 if sfb < 6 else slen2
                if n:
                    ss.append([getbits(W, p, n), getbits(W, p + n, n), getbits(W, p + 2 * n, n)])
                    p += 3 * n
                else:
                    ss.append([0, 0, 0])
            ss.append([0, 0, 0])                            # sfb 12: no scale factor
            return p, sl, ss
        sl = [0] * 22
        prev = self.prev_sf[ch]
        groups = ((0, 6, slen1), (6, 11, slen1), (11, 16, slen2), (16, 21, slen2))
        for gi, (a, b, n) in enumerate(groups):
            if gr == 1 and (scfsi >> (3 - gi)) & 1:
                sl[a:b] = prev[a:b]
            elif n:
                for sfb in range(a, b):
                    sl[sfb] = getbits(W, p, n)
                    p += n
        if gr == 0:
            self.prev_sf[ch] = sl
        return p, sl, None

    # ------------------------------------------------------------------ Huffman data
    def _huffman(self, W, p, end, g):
        vals = []
        app = vals.append
        bv2 = g.big_values * 2
        if g.window_switching:
            r1 = 36
            r2 = 576
        else:
            lp = self.rt.long
            r1 = lp[min(g.region0 + 1, 22)]
            r2 = lp[min(g.region0 + g.region1 + 2, 22)]
        bounds = (min(r1, bv2), min(r2, bv2), bv2)
        n = 0
        for reg in range(3):
            stop = bounds[reg]
            if stop <= n:
                continue
            tab = _TABLES[g.table_select[reg]]
            if tab is None:
                vals.extend([0] * (stop - n))
                n = stop
                continue
            lut, k1, subs, lin = tab
            sh = 32 - k1
            while n < stop:
                e = lut[((W[p >> 3] << (p & 7)) & M32) >> sh]
                if e < 0:
                    sub, k2 = subs[~e]
                    q = p + k1
                    e = sub[((W[q >> 3] << (q & 7)) & M32) >> (32 - k2)]
                p += e & 31
                x = e >> 9
                y = (e >> 5) & 15
                if x:
                    if x == 15 and lin:
                        x += ((W[p >> 3] << (p & 7)) & M32) >> (32 - lin)
                        p += lin
                    if (W[p >> 3] >> (31 - (p & 7))) & 1:
                        x = -x
                    p += 1
                if y:
                    if y == 15 and lin:
                        y += ((W[p >> 3] << (p & 7)) & M32) >> (32 - lin)
                        p += lin
                    if (W[p >> 3] >> (31 - (p & 7))) & 1:
                        y = -y
                    p += 1
                app(x)
                app(y)
                n += 2
        # count1 region
        lut, k1, _subs = _QUAD[g.count1_table]
        sh = 32 - k1
        while n + 4 <= 576 and p < end:
            e = lut[((W[p >> 3] << (p & 7)) & M32) >> sh]
            p += e & 31
            v = e >> 5
            q4 = []
            for bit in (8, 4, 2, 1):
                if v & bit:
                    if (W[p >> 3] >> (31 - (p & 7))) & 1:
                        q4.append(-1)
                    else:
                        q4.append(1)
                    p += 1
                else:
                    q4.append(0)
            if p > end:                                     # the last quadruple ran over part2_3_length: drop it
                break
            vals.extend(q4)
            n += 4
        nz = n
        while nz and not vals[nz - 1]:
            nz -= 1
        return vals, nz

    # ------------------------------------------------------------------ requantisation
    def _requant(self, vals, nz, g, sl, ss):
        xr = [0.0] * 576
        shift = 2 if g.sf_scale else 1                      # 2^(-0.5 * (1 + scale) * sf) = 2^((-2 * shift * sf) / 4)
        base = g.global_gain - 210 + _P2_OFF
        T = T43
        if g.block_type != 2:
            lp = self.rt.long
            pre = TAB.PRETAB if g.preflag else None
            for sfb in range(22):
                a = lp[sfb]
                if a >= nz:
                    break
                b = lp[sfb + 1]
                if b > nz:
                    b = nz
                s = sl[sfb] if sfb < 21 else 0
                if pre:
                    s += pre[sfb]
                f = P2[base - 2 * shift * s]
                xr[a:b] = [T[v] * f for v in vals[a:b]]
            return xr
        sp = self.rt.short
        sbg = g.subblock_gain
        pos = 0
        first = 0
        if g.mixed:
            lp = self.rt.long
            pre = TAB.PRETAB if g.preflag else None
            for sfb in range(8):
                a, b = lp[sfb], lp[sfb + 1]
                s = sl[sfb] + (pre[sfb] if pre else 0)
                f = P2[base - 2 * shift * s]
                hi = min(b, nz)
                if a < hi:
                    xr[a:hi] = [T[v] * f for v in vals[a:hi]]
            pos = 36
            first = 3
        for sfb in range(first, 13):
            wd = sp[sfb + 1] - sp[sfb]
            sfw = ss[sfb]
            for w in range(3):
                if pos >= nz:
                    return xr
                b = min(pos + wd, nz)
                f = P2[base - 8 * sbg[w] - 2 * shift * sfw[w]]
                xr[pos:b] = [T[v] * f for v in vals[pos:b]]
                pos += wd
        return xr

    # ------------------------------------------------------------------ one granule
    def decode_granule(self, W, p, mode_ext, sides, gr, scfsi):
        """W = words() of the buffer, p = bit position of channel 0's main data; sides = [GranuleSide] per channel;
        returns [list of 576 int16 per channel]"""
        nch = self.channels
        xrs = []
        nzs = []
        for ch in range(nch):
            g = sides[ch]
            end = p + g.part23
            q, sl, ss = self._scalefactors(W, p, g, ch, gr, scfsi[ch] if scfsi else 0)
            vals, nz = self._huffman(W, q, end, g)
            xrs.append(self._requant(vals, nz, g, sl, ss))
            nzs.append(nz)
            p = end
        if nch == 2 and mode_ext:
            if mode_ext & 1:
                raise Mp3Error("intensity stereo is not supported")
            if mode_ext & 2:
                n = max(nzs)
                if n:
                    r = 0.70710678118654752440
                    L, R = xrs
                    m = L[:n]
                    s = R[:n]
                    L[:n] = [(a + b) * r for a, b in zip(m, s)]
                    R[:n] = [(a - b) * r for a, b in zip(m, s)]
                    nzs = [n, n]
        out = []
        for ch in range(nch):
            out.append(self._hybrid_synth(ch, xrs[ch], nzs[ch], sides[ch]))
        return out

    def _hybrid_synth(self, ch, xr, nz, g):
        bt = g.block_type
        rt = self.rt
        if bt == 2:
            xr = [xr[i] for i in rt.reorder[g.mixed]]
            if g.mixed:
                nz = 576 if nz > 36 else nz
            else:
                nz = min(576, ((nz + 17) // 18) * 18) if nz <= 36 else 576
            if g.mixed and nz:
                self._antialias(xr, 2)
        elif nz:
            self._antialias(xr, min(32, (nz + 17) // 18 + 1))
        if not nz:
            act = 0
        elif bt == 2:
            act = 32                                        # reordered short lines: zero subbands are skipped by the any() test below
        else:
            act = min(32, (nz + 17) // 18 + 1)              # + the subband the alias butterflies can spill into
        ov = self.overlap[ch]
        oa = self.ov_active[ch]
        z18 = self.zero18
        sbs = []
        new_oa = 0
        nsb = max(act, oa)
        for sb in range(nsb):
            x = xr[18 * sb:18 * sb + 18]
            if sb < act and any(x):
                if bt == 2 and not (g.mixed and sb < 2):
                    y = imdct_short(x)
                else:
                    y = imdct_long(x, 0 if (g.mixed and sb < 2) else bt)
                o = list(map(_add, y[:18], ov[sb]))
                ov[sb] = y[18:]
                new_oa = sb + 1
            else:
                o = ov[sb]
                ov[sb] = z18
            if sb & 1:
                o = o[:]
                o[1::2] = [-v for v in o[1::2]]
            sbs.append(o)
        # subbands past nsb have zero overlap and zero input
        self.ov_active[ch] = new_oa
        return self._synth(ch, sbs)

    @staticmethod
    def _antialias(xr, nsb):
        cs, ca = _CS, _CA
        for sb in range(1, nsb):
            k = 18 * sb
            for i in range(8):
                lo = xr[k - 1 - i]
                hi = xr[k + i]
                if lo or hi:
                    xr[k - 1 - i] = lo * cs[i] - hi * ca[i]
                    xr[k + i] = hi * cs[i] + lo * ca[i]

    def _synth(self, ch, sbs):
        """sbs = per active subband its 18 time samples -> 576 output samples (int16 values, truncated like vgmstream)"""
        n = len(sbs)
        ha = self.hist_a[ch]
        hb = self.hist_b[ch]
        A = ha[:]
        B = hb[:]
        if n:
            pad = [0.0] * (32 - n)
            for slot in zip(*sbs):
                Y = dct32(list(slot) + pad)
                nY = [-v for v in Y]
                A += Y[16:32]
                A.append(0.0)
                A += nY[31:16:-1]
                B += nY[16:0:-1]
                B += nY[0:16]
        else:
            A += [0.0] * 576
            B += [0.0] * 576
        # out[t*32 + j] = sum_i DA[i][j] A_{t-2i}[j] + DB[i][j] B_{t-2i-1}[j]; A flat: slot s at offset 480 + 32 s
        da, db = _DA18, _DB18
        acc = map(_mul, da[0], A[480:1056])
        for i in range(1, 8):
            o = 480 - 64 * i
            acc = map(_add, acc, map(_mul, da[i], A[o:o + 576]))
        for i in range(8):
            o = 448 - 64 * i
            acc = map(_add, acc, map(_mul, db[i], B[o:o + 576]))
        out = list(map(int, acc))
        self.hist_a[ch] = A[576:]
        self.hist_b[ch] = B[576:]
        if max(out) > 32767 or min(out) < -32768:
            out = [32767 if v > 32767 else (-32768 if v < -32768 else v) for v in out]
        return out


# ---------------------------------------------------------------------------------------------------------------- plain MP3 (test path)
_BITRATES = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
_RATES1 = (44100, 48000, 32000)


def decode_mp3(data):
    """standard MPEG-1 Layer III file (bit reservoir resolved) -> (rate, channels, [per channel list of int16]); test path only"""
    pos = 0
    if data[:3] == b"ID3":
        sz = (data[6] & 127) << 21 | (data[7] & 127) << 14 | (data[8] & 127) << 7 | (data[9] & 127)
        pos = 10 + sz
    res = bytearray()
    dec = None
    outs = None
    while pos + 4 <= len(data):
        h = int.from_bytes(data[pos:pos + 4], "big")
        if (h >> 21) & 0x7FF != 0x7FF:
            pos += 1
            continue
        ver = (h >> 19) & 3
        layer = (h >> 17) & 3
        if ver != 3 or layer != 1:
            raise Mp3Error("not MPEG-1 Layer III")
        prot = not ((h >> 16) & 1)
        bri = (h >> 12) & 15
        sri = (h >> 10) & 3
        pad = (h >> 9) & 1
        mode = (h >> 6) & 3
        mext = (h >> 4) & 3
        if bri in (0, 15) or sri == 3:
            raise Mp3Error("free format / bad header")
        rate = _RATES1[sri]
        flen = 144000 * _BITRATES[bri] // rate + pad
        nch = 1 if mode == 3 else 2
        if dec is None:
            dec = Layer3Decoder(rate, nch)
            outs = [[] for _ in range(nch)]
        hp = pos + 4 + (2 if prot else 0)
        sil = 17 if nch == 1 else 32
        side = data[hp:hp + sil]
        Ws = words(side)
        mdb = getbits(Ws, 0, 9)
        q = 9 + (5 if nch == 1 else 3)
        scfsi = []
        for c in range(nch):
            scfsi.append(getbits(Ws, q, 4))
            q += 4
        grs = []
        for gr in range(2):
            ss = []
            for c in range(nch):
                g, q = parse_side_channel(Ws, q)
                ss.append(g)
            grs.append(ss)
        main = data[hp + sil:pos + flen]
        if mdb > len(res):
            res += main                                     # cannot decode this frame (stream start): skip it, output silence
            for c in range(nch):
                outs[c].extend([0] * 1152)
            pos += flen
            continue
        buf = bytes(res[len(res) - mdb:]) + bytes(main)
        W = words(buf)
        bp = 0
        for gr in range(2):
            o = dec.decode_granule(W, bp, mext if mode == 1 else 0, grs[gr], gr, scfsi)
            for c in range(nch):
                outs[c].extend(o[c])
            bp += sum(g.part23 for g in grs[gr])
        res += main
        if len(res) > 4096:
            del res[:len(res) - 4096]
        pos += flen
    return (dec.rate if dec else 0), (dec.channels if dec else 0), outs
