#!/usr/bin/env python3
"""GTA Vice City -> GSN1 packs (NFSU2 pack format) for the GSVR GTA VC world (VRChat), built from the player's OWN install. Python 3 stdlib only.
BYOG: nothing from the game is in any repo; the pack goes where --out says (the companion cache). Readers: tools/gta_rw (RenderWare DFF / TXD / COL, IDE / IPL).

  gtavc_pack.py build city a      --game-root <install> --out city.json    tile index (JSON, format gtavc-city-tiles)
  gtavc_pack.py build tile a17    --game-root <install> --out tile.gsn     streaming tile 17 of the plan (GSN1 kind 3, shared city frame)
  gtavc_pack.py build car infernus --game-root <install> --out car.gsn     car pack (GSN1 kind 1: body / glass / 4 hub-local wheels + PHYS)
  gtavc_pack.py build wanted a --game-root <install> --out wanted.json    private SCM gameplay registrations
  gtavc_pack.py build car2 infernus --game-root <install> --out car2.gsn   paint / damage / lights / PCM audio
  gtavc_pack.py build ped2 player --game-root <install> --out tommy.json  skinned mesh + eight VAT clips
  gtavc_pack.py check pack.gsn                                              validate + summary
  gtavc_pack.py --version
Progress: '@plan' / '@progress <stage> <done> <total>' lines (companion buildprog protocol).

Layout: the GSN1 layout of tools/nfsu2_pack.py (header, NAME / MESH / VPOS / VUV0 / VREC / VCOL / IDX / ATLS / VFLG / PATH / TRAK / PHYS ...), unchanged.
Frame: Unity = (gta x, gta z, gta y) = x east, y up, z north, metres. That mapping is a reflection: every triangle's winding is reversed. City frame = GTA world
coordinates (not recentred), the same for every tile.
Tiles: CELL metres square cells of the GTA x / y plane, only non-empty cells get an id (a<N>, N counted in row-major order, bottom row first); instances belong to
the cell of their centre. Roles: 3 world (atlas + prelight colour, VFLG class 1 cut-out for textures with alpha), 5 collision (the models' COL faces).
Cars: GTA car forward = +y -> Unity +z; the car frame has its origin on the ground between the wheels' contact plane. Wheel meshes (role 2) are stored INSIDE OUT
like the NFSU2 car packs (nfsu2pack-6 carfix); GTAV = JSON of the common/vehicle-spec (handling row, IDE row) for the world (additive tag).
"""
import array, hashlib, json, math, os, re, struct, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from gta_rw import col as rwcol, dff as rwdff, img as rwimg, text as rwtext, txd as rwtxd, vehicle as rwveh      # noqa: E402
import dxt                                                                                                    # noqa: E402
from gta_rw import ambient, hud, effects as rwfx, night as rwnight
import gtavc_car
from gta_rw import world_formats as rwfmt                                                                       # noqa: E402

VERSION = "gtavcpack-9"
EXTERIOR_AREAS = (0, 13)             # AREA_MAIN_MAP, AREA_EVERYWHERE (not an interior)
CELL = 200.0                        # tile edge in metres
MAX_VERTS = 60000                   # per MESH record
ATLAS_MAX = 2048
TEX_PX = (256, 128, 64, 32)
LOD_TEX_PX = (128, 64, 32, 16)      # the LOD group has its own small atlas (<= LOD_ATLAS_MAX per side)
LOD_ATLAS_MAX = 512
T3_RENDER_VERTS = 8000              # tile3: render chunks of <= 8k vertices
T3_COLL_VERTS = 2000                # tile3: small collision chunks (cheap MeshCollider cooking)
T3_ATLAS = 1024                     # tile3: sub-atlases of <= 1024 x 1024
T3_MAX_ATLASES = 16                 # tile3: the world reads ATB0 .. ATBF
T3_AREA = 600000                    # texel area (cap 128 + gutters) after which a sub-atlas group is closed
CITYLOD_TEX_PX = (64, 32, 16)       # citylod: ONE shared atlas for the LOD groups of the whole city (<= 2048 per side)
ROLE_FAR = 9                        # XMS2 role of the NFSU2 packs: far ring opaque (nfsu2pack-3)              # texture size cap, tried in this order until the atlas fits
GUTTER = 4
MIPS = 4
KIND_CAR, KIND_TILE = 1, 3
ROLE_BODY, ROLE_GLASS, ROLE_WHEEL, ROLE_WORLD, ROLE_COLLIDE = 0, 1, 2, 3, 5
PHYS_COUNT = 72
PAINT_KEY = (60, 255, 0)            # the game's primary body colour key (replaced by the paint)
DEBUG = bool(os.environ.get("GTAVC_DEBUG"))


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def progress(stage, done, total):
    print("@progress %s %d %d" % (stage, done, total), flush=True)


# ---------------------------------------------------------------------------------------------------------------- install access
class Install:
    def __init__(self, root):
        self.root = root
        self._dirs = {}
        self.img = None
        self.names = {}

    def path(self, *parts):
        p = self.root
        for part in parts:
            for seg in part.replace("\\", "/").split("/"):
                if not seg:
                    continue
                q = os.path.join(p, seg)
                if not os.path.exists(q):
                    ls = self._dirs.get(p)
                    if ls is None:
                        try:
                            ls = self._dirs[p] = {n.lower(): n for n in os.listdir(p)}
                        except OSError:
                            ls = self._dirs[p] = {}
                    q = os.path.join(p, ls.get(seg.lower(), seg))
                p = q
        return p

    def read(self, *parts):
        with open(self.path(*parts), "rb") as fh:
            return fh.read()

    def text(self, *parts):
        return self.read(*parts).decode("latin-1")

    def open_img(self):
        if self.img is None:
            self.img = rwimg.Archive(self.path("models", "gta3.img"), directory=self.path("models", "gta3.dir"), audit=True)
            for e in self.img.entries:
                self.names[e.name.lower()] = e          # last duplicate wins (the engine reads the last one)
        return self.img

    def entry(self, name):
        self.open_img()
        e = self.names.get(name.lower())
        return None if e is None else self.img.read(e)


def stat_key(inst, rels):
    h = hashlib.sha1()
    for rel in rels:
        try:
            st = os.stat(inst.path(rel))
            h.update(("%s\0%d\0%d\n" % (rel, st.st_size, int(st.st_mtime))).encode())
        except OSError:
            h.update(rel.encode())
    return h.hexdigest()[:16]


# ---------------------------------------------------------------------------------------------------------------- math
def quat_matrix(q):
    """rotation matrix (row-major 3x3, column vectors) of the IPL quaternion; the file stores the conjugate (inverse rotation)"""
    x, y, z, w = q
    n = math.sqrt(x * x + y * y + z * z + w * w) or 1.0
    x, y, z, w = -x / n, -y / n, -z / n, w / n
    return ((1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)),
            (2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)),
            (2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)))


def frame_world(frames, i):
    """RW frame chain -> (3x3 rows right/up/at as columns? returned as function applying to a point) ; matrices compose parent after child"""
    chain = []
    while i is not None and i >= 0:
        chain.append(frames[i])
        i = frames[i]["parent"]
        if len(chain) > 64:
            break
    def apply(p):
        x, y, z = p
        for f in chain:                               # child first, then its parent ...
            r, t = f["rotation"], f["position"]
            x, y, z = (x * r[0] + y * r[3] + z * r[6] + t[0], x * r[1] + y * r[4] + z * r[7] + t[1], x * r[2] + y * r[5] + z * r[8] + t[2])
        return (x, y, z)
    return apply


# ---------------------------------------------------------------------------------------------------------------- models / textures
class Model:
    __slots__ = ("name", "verts", "uvs", "cols", "tris", "mats", "nv", "nt", "flags")

    def __init__(self, name):
        self.name, self.verts, self.uvs, self.cols, self.tris, self.mats, self.flags = name, [], [], [], [], [], 0


def frame_names(scene):
    """Rockstar frame-name plugin; atomic order is NOT detail-level order."""
    return {i: bytes(c.data).split(b"\0", 1)[0].decode("latin-1")
            for i, ext in enumerate(scene["chunk"].one(14).all(3))
            for c in ext.children if c.kind == 0x253F2FE}


def flatten(name, data, rendered_only=True, skip_dam=False, frames_filter=None, raw=False, world=False, repair_uv=False):
    """DFF bytes -> Model: every rendered atomic merged in model space (GTA axes), materials -> mats [(tex, (r,g,b,a))], tris (a, b, c, mat)"""
    scenes = rwdff.parse(data, padded=True, repair_uv=world or repair_uv)
    m = Model(name)
    for scene in scenes:
        frames, geoms = scene["frames"], scene["geometries"]
        names = frame_names(scene)
        for at in scene["atomics"]:
            node = names.get(at["frame"], "").lower()
            if (world or skip_dam) and re.search(r"(?:_dam(?:aged)?|_dmg)(?:_|$)", node):
                continue
            if world and re.search(r"_l[1-9]$", node):
                continue
            if rendered_only and not (at["flags"] & 4):
                continue
            if frames_filter is not None and not frames_filter(at["frame"]):
                continue
            g = geoms[at["geometry"]]
            if g.get("native") or not g["morphs"]:
                continue
            to_root = (lambda p: p) if raw else frame_world(frames, at["frame"])
            base = len(m.verts)
            mvert = g["morphs"][0]["vertices"]
            uv0 = g["uvs"][0] if g["uvs"] else None
            colors = g["colors"] if g["colors"] else None
            mats = g["materials"]
            moff = len(m.mats)
            for ma in mats:
                tx = ma.get("texture")
                m.mats.append(((tx["name"].lower() if tx and tx.get("name") else ""), tuple(ma["color"])))
            for i, v in enumerate(mvert):
                m.verts.append(to_root(v))
                m.uvs.append(uv0[i] if uv0 else (0.0, 0.0))
                m.cols.append(colors[i] if colors else (255, 255, 255, 255))
            for t in g["triangles"]:
                a, b, c, mi = t[0], t[1], t[2], t[3]
                if a >= len(mvert) or b >= len(mvert) or c >= len(mvert) or mi >= len(mats):
                    continue
                m.tris.append((base + a, base + b, base + c, moff + mi))
    m.nv, m.nt = len(m.verts), len(m.tris)
    return m


class Tex:
    __slots__ = ("w", "h", "rgba", "alpha")


def downscale(rgba, w, h, tw, th):
    """box-filter an RGBA image (bytes) to tw x th (powers of two, tw <= w)"""
    while w > tw or h > th:
        nw, nh = max(1, w // 2) if w > tw else w, max(1, h // 2) if h > th else h
        out = bytearray(nw * nh * 4)
        sx, sy = w // nw, h // nh
        for y in range(nh):
            rows = [rgba[((y * sy + j) * w) * 4:((y * sy + j + 1) * w) * 4] for j in range(sy)]
            orow = bytearray(nw * 4)
            for c in range(4):
                planes = [r[c::4] for r in rows]
                cols = []
                for p in planes:
                    for i in range(sx):
                        cols.append(p[i::sx])
                n = len(cols)
                orow[c::4] = bytes(sum(t) // n for t in zip(*cols))
            out[y * nw * 4:(y + 1) * nw * 4] = orow
        rgba, w, h = bytes(out), nw, nh
    return rgba, w, h


def halve(rgba, w, h):
    return downscale(rgba, w, h, max(1, w // 2), max(1, h // 2))


class TxdCache:
    def __init__(self, inst):
        self.inst = inst
        self.d = {}
        self.parents = getattr(inst, "txd_parents", {})
        self.recovery = {}
        self.repairs = {}

    def _load(self, key):
        tx = {}
        for data in texture_layers(self.inst, key):
            try:
                for t in rwtxd.parse(data, padded=True):
                    tx[t["name"].lower()] = t
            except Exception as e:                       # noqa: BLE001
                if DEBUG:
                    log("txd %s: %s" % (key, e))
        return tx

    def get(self, txd_name):
        """Resolve explicit parents child-first, then the global generic dictionary."""
        key = txd_name.lower()
        if key not in self.d:
            chain, seen, current = [], set(), key
            while current:
                if current in seen:
                    raise ValueError("cyclic TXD parents: " + " -> ".join(chain + [current]))
                seen.add(current)
                chain.append(current)
                current = self.parents.get(current)
            if "generic" not in seen:
                chain.append("generic")
            tx = {}
            for parent in reversed(chain):
                tx.update(self.d[parent] if parent in self.d else self._load(parent))
                self.d[parent] = dict(tx)
            self.d[key] = tx
        return self.d[key]

    def resolve(self, txd_name, texture):
        """Declared names, scoped stock repairs, then unambiguous recovery."""
        txd_name, texture = txd_name.lower(), texture.lower()
        tx = self.get(txd_name)
        if texture in tx:
            return tx[texture]
        repair = TEXTURE_REPAIRS.get((txd_name, texture))
        if repair:
            source, replacement, reason = repair
            result = self.get(source).get(replacement)
            if result is not None:
                self.repairs[(txd_name, texture)] = dict(source=source, texture=replacement, reason=reason)
                tx[texture] = result
                return result
        if not hasattr(self.inst, "texture_sources"):
            self.inst.open_img()
            keys = {n[:-4] for n in self.inst.names if n.endswith(".txd")}
            for directory in (self.inst.path("models"), self.inst.path("models", "generic")):
                if os.path.isdir(directory):
                    keys.update(n[:-4].lower() for n in os.listdir(directory) if n.lower().endswith(".txd"))
            sources = {}
            self.inst.texture_index_errors = []
            for key in sorted(keys):
                try:
                    index = {}
                    for data in texture_layers(self.inst, key):
                        index.update(rwtxd.texture_index(data, padded=True))
                except ValueError as exc:
                    # Optional recovery must not fail on an unrelated platform/UI TXD.
                    self.inst.texture_index_errors.append((key, str(exc)))
                    continue
                for name, digest in index.items():
                    sources.setdefault(name, {}).setdefault(digest, []).append(key)
            self.inst.texture_sources = sources
        candidates = self.inst.texture_sources.get(texture, {})
        if texture in self.recovery:
            return self.recovery[texture]
        if not candidates:
            self.recovery[texture] = None
            return None
        if len(candidates) == 1:
            source = next(iter(candidates.values()))[0]
            result = self.get(source).get(texture)
        else:
            # Native headers can differ in sampler/compression while pixels agree.
            # Accept only pixel-identical images (or identical solid swatches).
            textures = [TxdCache._load(self, sources[0]).get(texture) for sources in candidates.values()]
            identities = [texture_identity(t) if t else None for t in textures]
            result = textures[0] if identities[0] is not None and len(set(identities)) == 1 else None
        self.recovery[texture] = result
        if result is not None:
            tx[texture] = result
        return result


def texture_layers(inst, key):
    """Merge archive and loose dictionaries by texture, not by dictionary name.

    The stock loose generic.txd omits whitesand_256 present in gta3.img.
    Loose names still override archive names, with models/ taking precedence.
    """
    data = inst.entry(key + ".txd")
    if data is not None:
        yield data
    for rel in ("models/generic/" + key + ".txd", "models/" + key + ".txd"):
        if os.path.isfile(inst.path(rel)):
            yield inst.read(rel)


# Narrow repairs for dangling stock material references. These are NOT invented
# TXD parent relationships or a fuzzy/global name fallback. Exact declared names
# always win, including modded replacements. See docs/gtavc_conversion_audit.md.
# Substitutions are explicitly distinguished from same-name disambiguation.
TEXTURE_REPAIRS = {
    ("metal", "bluemetal"): ("boathouse", "bluemetal", "opaque same-name variant; crate variant is cutout"),
    ("metal", "alumox64"): ("lhrooft", "alumox64", "same-name opaque world variant"),
    ("signs", "roadsign01_128"): ("ap_build2", "roadsign01_128", "same-name 128px variant; airporterminal is 64px"),
    ("generic", "white64"): ("dynsigns", "white64", "opaque white swatch; vehicle variants have alpha"),
    ("drycleaners", "dryclean_washer_gen"): ("drycleaners", "bow_dryclean_washer_gen", "local renamed washer texture"),
    ("lhmachine1m", "was_scrpyd_baler_stepfront"): ("lhmachine1m", "was_scrpyd_step", "substitution: missing step front, local step surface"),
    ("lhmachine1mn", "was_scrpyd_baler_stepfront"): ("lhmachine1mn", "was_scrpyd_step", "substitution: missing step front, local step surface"),
    ("lh_taxi", "wirefence"): ("fencehaiti", "awirex2", "substitution: missing wire mesh, nearby Haiti fence"),
    ("dynnewstnd", "glass1"): ("wglass", "carshowwin2", "substitution: missing glass, world window texture"),
    ("od_bighotpool", "beachwalkway"): ("od_lighthouse", "walkway2_256", "substitution: missing walkway, Ocean Drive walkway"),
}
for _dictionary in ("ap_seaplanprop", "buoy", "lh_taxi", "lhcabby"):
    TEXTURE_REPAIRS[(_dictionary, "black64")] = (
        "dyntraffic", "black64", "opaque same-name variant; hotel/postbox variants have alpha")


def texture_identity(texture):
    mip = texture["mips"][0]
    rgba = bytes(mip["rgba"])
    if rgba and rgba == rgba[:4] * (len(rgba) // 4):
        return ("solid", rgba[:4])
    return (mip["width"], mip["height"], hashlib.sha256(rgba).digest())


def tex_pixels(t, cap):
    """texture dict of rwtxd.parse -> (rgba bytes, w, h, has_alpha) reduced to <= cap px (power of two sides)"""
    m = t["mips"][0]
    w, h, rgba = m["width"], m["height"], bytes(m["rgba"])
    if w & (w - 1) or h & (h - 1):                           # non power of two: nearest resample to the next lower power of two
        nw, nh = 1 << (w.bit_length() - 1), 1 << (h.bit_length() - 1)
        out = bytearray(nw * nh * 4)
        for y in range(nh):
            sy = y * h // nh
            for x in range(nw):
                sx = x * w // nw
                out[(y * nw + x) * 4:(y * nw + x) * 4 + 4] = rgba[(sy * w + sx) * 4:(sy * w + sx) * 4 + 4]
        rgba, w, h = bytes(out), nw, nh
    tw, th = min(w, cap), min(h, cap)
    if (tw, th) != (w, h):
        rgba, w, h = downscale(rgba, w, h, tw, th)
    a = rgba[3::4]
    alpha = any(v < 255 for v in a)        # retain even sparse cutout details
    return rgba, w, h, alpha


class Atlas:
    """shelf-packed RGBA atlas with wrap gutters; rect(key) -> (x, y, w, h) normalised"""

    def __init__(self):
        self.items = {}         # key -> (rgba, w, h, alpha)
        self.rects = {}
        self.size = (0, 0)

    def add(self, key, px):
        self.items[key] = px

    def pack(self, max_side=None):
        max_side = max_side or ATLAS_MAX
        items = sorted(self.items.items(), key=lambda kv: (-kv[1][2], -kv[1][1], kv[0]))
        width = 256
        total = sum((w + 2 * GUTTER) * (h + 2 * GUTTER) for _k, (_p, w, h, _a) in items) or 1
        while width * width < total * 1.25 and width < max_side:
            width *= 2
        while True:
            x = y = row_h = 0
            pos, ok = {}, True
            for k, (_p, w, h, _a) in items:
                bw, bh = w + 2 * GUTTER, h + 2 * GUTTER
                if x + bw > width:
                    x, y, row_h = 0, y + row_h, 0
                pos[k] = (x + GUTTER, y + GUTTER)
                x += bw
                row_h = max(row_h, bh)
            height = 1
            while height < y + row_h:
                height *= 2
            if height <= width or width >= max_side:
                break
            width *= 2
        if height > max_side:
            return False
        self.size, self.pos = (width, max(height, 64)), pos
        return True

    def build(self):
        W, H = self.size
        buf = bytearray(W * H * 4)
        for i in range(0, len(buf), 4):
            buf[i:i + 4] = b"\x80\x80\x80\xff"
        for k, (rgba, w, h, _a) in self.items.items():
            ox, oy = self.pos[k]
            for yy in range(-GUTTER, h + GUTTER):
                row = rgba[(yy % h) * w * 4:((yy % h) + 1) * w * 4]
                seg = b"".join(row[((xx % w) * 4):((xx % w) * 4) + 4] for xx in range(-GUTTER, w + GUTTER)) if w < GUTTER else row[(w - GUTTER) * 4:] + row + row[:GUTTER * 4]
                o = ((oy + yy) * W + ox - GUTTER) * 4
                buf[o:o + len(seg)] = seg
            self.rects[k] = (ox / W, oy / H, w / W, h / H)
        levels, w, h, cur = [bytes(buf)], W, H, bytes(buf)
        for _ in range(MIPS - 1):
            cur, w, h = halve(cur, w, h)
            levels.append(cur)
        return levels


# ---------------------------------------------------------------------------------------------------------------- GSN1 writer
class Pack:
    def __init__(self, kind, name):
        self.kind, self.name = kind, name
        self.vpos, self.vuv, self.vrec, self.vcol, self.vflg, self.vnrm = array.array("f"), array.array("f"), array.array("f"), bytearray(), bytearray(), array.array("f")
        self.idx = array.array("i")
        self.mesh = []
        self.sections = []
        self.nverts = 0

    def add_mesh(self, role, verts, uvs, recs, cols, flgs, tris, origin=(0.0, 0.0, 0.0), tag=0, normals=None, xsec=None, aidx=0, max_verts=None):
        """verts [(x,y,z)] Unity, uvs [(u,v)], recs [(x,y,w,h)], cols [(r,g,b,a)], flgs [class], tris [(a,b,c)] local indices (already in output winding)"""
        for lo in range(0, max(1, len(tris)), 1 << 30):
            pass
        # split into records of <= MAX_VERTS vertices (triangles are not shared across records)
        remap, chunk_t, chunk_v = {}, [], []
        def flush():
            if not chunk_t:
                return
            fv, fi = self.nverts, len(self.idx)
            for j in chunk_v:
                self.vpos.extend(verts[j]); self.vuv.extend(uvs[j]); self.vrec.extend(recs[j]); self.vcol.extend(cols[j]); self.vflg.extend((flgs[j], 0, 0, 0))
                if normals is not None:
                    self.vnrm.extend(normals[j])
            for t in chunk_t:
                self.idx.extend(t)
            self.mesh.append((fv, len(chunk_v), fi, len(chunk_t) * 3, role, 0, origin, tag, xsec, aidx))
            self.nverts += len(chunk_v)
        for a, b, c in tris:
            if len(chunk_v) + 3 > (max_verts or MAX_VERTS):
                flush()
                remap, chunk_t, chunk_v = {}, [], []
            t = []
            for v in (a, b, c):
                n = remap.get(v)
                if n is None:
                    n = remap[v] = len(chunk_v)
                    chunk_v.append(v)
                t.append(n)
            chunk_t.append(tuple(t))
        flush()

    def section(self, tag, payload, count):
        self.sections.append((tag, payload, count))

    def to_bytes(self):
        rec = lambda m: struct.pack("<6i3f3i", m[0], m[1], m[2], m[3], m[4], m[5], m[6][0], m[6][1], m[6][2], m[7], m[9], 0)       # noqa: E731
        mesh = b"".join(rec(m) for m in self.mesh if m[8] is None)
        xmesh = {}
        for m in self.mesh:
            if m[8] is not None:
                xmesh.setdefault(m[8], []).append(rec(m))
        secs = [(b"NAME", self.name.encode("utf-8"), len(self.name.encode("utf-8"))),
                (b"MESH", mesh, sum(1 for m in self.mesh if m[8] is None)),
                (b"VPOS", self.vpos.tobytes(), self.nverts), (b"VUV0", self.vuv.tobytes(), self.nverts), (b"VREC", self.vrec.tobytes(), self.nverts),
                (b"VCOL", bytes(self.vcol), self.nverts), (b"IDX ", self.idx.tobytes(), len(self.idx)), (b"VFLG", bytes(self.vflg), self.nverts)]
        if len(self.vnrm):
            secs.append((b"VNRM", self.vnrm.tobytes(), self.nverts))
        secs += [(tag, b"".join(rs), len(rs)) for tag, rs in xmesh.items()]
        secs += self.sections
        n = len(secs)
        off = 32 + 16 * n
        directory, body = [], []
        for tag, payload, count in secs:
            pad = (-len(payload)) % 4
            directory.append(struct.pack("<4s3i", tag, off, len(payload), count))
            body.append(payload + b"\0" * pad)
            off += len(payload) + pad
        head = struct.pack("<4s7i", b"GSN1", 1, self.kind, n, 32, 0, 0, 0)
        return head + b"".join(directory) + b"".join(body)


def atlas_section(levels, W, H):
    out = struct.pack("<3i", W, H, len(levels)) + b"".join(levels)
    return out


# ---------------------------------------------------------------------------------------------------------------- world scene
class Scene:
    """IDE object definitions + exterior instances + collision of the install (everything read from data/, models/)"""

    def __init__(self, inst):
        self.inst = inst
        dat = rwfmt.dat(inst.text("data", "gta_vc.dat"))
        if os.path.isfile(inst.path("data", "default.dat")):
            dat = rwfmt.dat(inst.text("data", "default.dat")) + dat
        inst.txd_parents = {}
        self.hour = 12
        self.excluded_interiors = 0
        self.everywhere_instances = 0
        self.defs, self.instances, self.cols = {}, [], {}
        self.effects = []
        for d in dat:
            cmd, path = d["command"], d["path"]
            if cmd == "IDE":
                try:
                    ide = rwtext.ide(inst.text(path))
                except Exception as e:                       # noqa: BLE001
                    raise ValueError("ide %s: %s" % (path, e)) from e
                self.effects.extend(rwfx.ide(ide["sections"].get("2dfx", [])))
                for child, parent in ide["sections"].get("txdp", []):
                    inst.txd_parents[child.lower()] = parent.lower()
                for o in ide["objects"]:
                    self.defs[o["id"]] = o
            elif cmd == "COLFILE":
                self._col(inst.read(path))
        for d in dat:
            if d["command"] == "IPL":
                try:
                    ipl = rwtext.ipl(inst.text(d["path"]))
                except Exception as e:                       # noqa: BLE001
                    raise ValueError("ipl %s: %s" % (d["path"], e)) from e
                src = os.path.splitext(os.path.basename(d["path"]))[0].lower()
                for i in ipl["instances"]:
                    if i["interior"] in EXTERIOR_AREAS:
                        self.instances.append(dict(i, src=src))
                        self.everywhere_instances += i["interior"] == 13
                    else:
                        self.excluded_interiors += 1
                cp = inst.path(os.path.dirname(d["path"]), src + ".col")
                if os.path.isfile(cp):
                    self._col(open(cp, "rb").read())
        inst.open_img()
        for n, e in inst.names.items():
            if n.endswith(".col"):
                try:
                    self._col(inst.img.read(e))
                except Exception as ex:                      # noqa: BLE001
                    if DEBUG:
                        log("col %s: %s" % (n, ex))

    def _col(self, data):
        try:
            for m in rwcol.parse(data, padded=True):
                self.cols.setdefault(m["name"].lower(), m)
        except Exception as e:                               # noqa: BLE001
            if DEBUG:
                log("col: %s" % e)

    def lod_def(self, i):
        """definition of a LOD instance (model name starting with 'lod') or None"""
        d = self.defs.get(i["id"])
        return d if i.get("interior", 0) in EXTERIOR_AREAS and d is not None and d["model"].lower().startswith("lod") and self.active_definition(d) else None

    def lod_cells(self):
        """{cell: [instance index]} of the LOD instances, in the cells of the tile plan (v1 tile ids stay: a LOD-only cell has no tile)"""
        if getattr(self, "_lodc", None) is None:
            cells, _o, _ids = tile_plan(self)
            out = {}
            for k, i in enumerate(self.instances):
                if self.lod_def(i) is None:
                    continue
                x, y, _z = i["position"]
                c = (int(math.floor(x / CELL)), int(math.floor(y / CELL)))
                if c in cells:
                    out.setdefault(c, []).append(k)
            self._lodc = out
        return self._lodc

    def renderable(self, i):
        if i.get("interior", 0) not in EXTERIOR_AREAS:
            return None
        d = self.defs.get(i["id"])
        if d is None:
            return None
        name = d["model"].lower()
        if name.startswith(("lod", "islandlod")):
            return None
        return d if self.active_definition(d) else None

    def active_definition(self, d):
        return "hours" not in d or rwfmt.active_hour(d["hours"], getattr(self, "hour", 12))


def tile_plan(scene):
    """{cell (cx, cy): [instance index]} of the instances with a renderable definition, and the ordered tile ids"""
    cells = {}
    for k, i in enumerate(scene.instances):
        if scene.renderable(i) is None:
            continue
        x, y, _z = i["position"]
        cells.setdefault((int(math.floor(x / CELL)), int(math.floor(y / CELL))), []).append(k)
    order = sorted(cells, key=lambda c: (c[1], c[0]))
    ids = {c: "a%d" % n for n, c in enumerate(order)}
    return cells, order, ids


# ---------------------------------------------------------------------------------------------------------------- tiles
def inst_transform(i):
    r = quat_matrix(i["rotation"])
    s = i.get("scale") or (1.0, 1.0, 1.0)
    p = i["position"]
    def f(v):
        x, y, z = v[0] * s[0], v[1] * s[1], v[2] * s[2]
        return (r[0][0] * x + r[0][1] * y + r[0][2] * z + p[0], r[1][0] * x + r[1][1] * y + r[1][2] * z + p[1], r[2][0] * x + r[2][1] * y + r[2][2] * z + p[2])
    return f


def collect_items(inst, scene, idxs, ctx, lod=False):
    """instance indices -> [(instance, definition, Model)] (models flattened once per batch ctx)"""
    models = ctx.setdefault("models", {})
    items = []
    for n, k in enumerate(idxs):
        i = scene.instances[k]
        d = scene.lod_def(i) if lod else scene.renderable(i)
        mname = d["model"].lower()
        if mname not in models:
            data = inst.entry(mname + ".dff")
            try:
                models[mname] = flatten(mname, data, world=True) if data else None
            except Exception as e:                        # noqa: BLE001
                log("dff %s: %s" % (mname, e)); models[mname] = None
        if models[mname] is not None:
            items.append((i, d, models[mname]))
        if n % 20 == 0:
            progress("models", n, len(idxs))
    return items


def make_atlas(items, txds, caps, max_side=None):
    used = {}
    for i, d, m in items:
        tx = txds.get(d["txd"])
        for tname, _c in m.mats:
            if tname:
                used[(d["txd"].lower(), tname)] = txds.resolve(d["txd"], tname)
    atlas = Atlas()
    for cap in caps:
        atlas = Atlas()
        for (tn, name), t in used.items():
            if t is not None:
                atlas.add((tn, name), tex_pixels(t, cap))
        if not atlas.items or atlas.pack(max_side=max_side or (LOD_ATLAS_MAX if caps is LOD_TEX_PX else ATLAS_MAX)):
            break
    return atlas, (atlas.build() if atlas.items else None)


def draw_dist(items):
    ds = [max(d.get("distances") or [0.0]) for _i, d, _m in items]
    return int(max(ds)) if ds else 0


def spatial_sort(items):
    """instances sorted by a 40 m grid cell (row-major) then x: chunks of consecutive instances are spatially compact"""
    return sorted(items, key=lambda it: (int(it[0]["position"][1] // 40), int(it[0]["position"][0] // 40), it[0]["position"][0]))


def scheduled_meshes(pk, items, scene, atlas, levels, schedules, role, tag, aidx=0, xsec=None, stats=None):
    """Keep timed renderers separable; ordinary meshes retain the existing wire format."""
    groups = {}
    for item in items:
        groups.setdefault(tuple(item[1].get("hours", ())), []).append(item)
    vertices, triangles, collision = [], 0, 0
    for hours, group in groups.items():
        V, U, R, C, F, T, CV, CT = emit_items(group, scene, atlas, levels, stats is not None, stats)
        first = sum(m[8] == xsec for m in pk.mesh)
        pk.add_mesh(role, V, U, R, C, F, T, tag=tag, aidx=aidx, xsec=xsec, max_verts=T3_RENDER_VERTS)
        count = sum(m[8] == xsec for m in pk.mesh) - first
        if hours and count:
            schedules.append({"section": (xsec or b"MESH").decode(), "first": first, "records": count, "hours": list(hours)})
        if CT:
            pk.add_mesh(ROLE_COLLIDE, CV, [(0., 0.)]*len(CV), [(0., 0., 0., 0.)]*len(CV),
                        [(128, 128, 128, 255)]*len(CV), [0]*len(CV), CT, aidx=aidx, max_verts=T3_COLL_VERTS)
        vertices += V; triangles += len(T); collision += len(CT)
    return vertices, triangles, collision


def write_schedules(pk, schedules):
    payload = json.dumps({"version": 1, "groups": schedules}, separators=(",", ":")).encode()
    pk.section(b"GTNT", payload, len(payload))


def t3_groups(items, txds, budget):
    """the sub-atlas groups of a tile3: spatially sorted items, a group is closed when its new texel area (textures capped at 128 + gutters) would pass `budget`"""
    groups, cur, area = [], [], 0
    seen = set()
    for it in items:
        i, d, m = it
        new = 0
        tx = txds.get(d["txd"])
        for tname, _c in m.mats:
            key = (d["txd"].lower(), tname)
            t = tx.get(tname) if tname else None
            if t is not None and key not in seen:
                w, h = t["mips"][0]["width"], t["mips"][0]["height"]
                new += (min(w, 128) + 2 * GUTTER) * (min(h, 128) + 2 * GUTTER)
        if cur and area + new > budget:
            groups.append(cur); cur, area, seen = [], 0, set()
            new = sum((min(t["mips"][0]["width"], 128) + 2 * GUTTER) * (min(t["mips"][0]["height"], 128) + 2 * GUTTER) for tname, _c in m.mats if tname and (t := txds.get(d["txd"]).get(tname)) is not None)
        for tname, _c in m.mats:
            seen.add((d["txd"].lower(), tname))
        cur.append(it)
        area += new
    if cur:
        groups.append(cur)
    return groups


def t3_atlas_groups(items, txds):
    """<= T3_MAX_ATLASES groups. The world reads the sub-atlases ATB0 .. ATBF (one hex digit): a texture-heavy tile (a120: 23 groups at the normal budget) wrote
    ATB10.. as a second, third ... 'ATB1' and the pack was rejected ('duplicate GSN1 section'). Such a tile gets a larger area budget per group until it fits
    in 16; make_atlas then steps the textures of an over-full group down its size ladder. Tiles with <= 16 groups keep their grouping (and their bytes)."""
    budget = T3_AREA
    groups = t3_groups(items, txds, budget)
    while len(groups) > T3_MAX_ATLASES:
        budget = budget * 9 // 8
        groups = t3_groups(items, txds, budget)
    return groups


def build_tile3(inst, scene, ident, out, ctx, cells, ids, cell, items):
    """gtavc.tile3.<id>: the v2 content (HD + LOD group + GTAD) with the build split into cheap stages: render records <= T3_RENDER_VERTS vertices,
    collision records <= T3_COLL_VERTS vertices (spatially sorted), and the HD textures in sub-atlases of <= 1024 x 1024 (section ATB<n>, record field i10 = sub-atlas n,
    every atlas keeps its full mip chain: the world may upload level by level)."""
    txds = ctx.setdefault("txds", TxdCache(inst))
    items = spatial_sort(items)
    groups = t3_atlas_groups(items, txds)
    pk = Pack(KIND_TILE, "gtavc.tile3.%s\nVice City tile %s" % (ident, ident))
    cstats = {"col": 0, "fallback": 0}
    atl_info, tris, hd_dist, ctris = [], 0, draw_dist(items), 0
    allv, schedules = [], []
    for gi, g in enumerate(groups):
        atlas, levels = make_atlas(g, txds, (128, 64, 32, 16), T3_ATLAS)
        V, nt, nc = scheduled_meshes(pk, g, scene, atlas, levels, schedules, ROLE_WORLD, hd_dist, aidx=gi, stats=cstats)
        tris += nt; ctris += nc; allv += V
        if levels:
            W, H = atlas.size
            if gi >= T3_MAX_ATLASES:
                raise SystemExit("tile %s: more than %d sub-atlases" % (ident, T3_MAX_ATLASES))
            sec = ("ATB%X" % gi).encode()
            pk.section(sec, atlas_section(dxt_levels(levels, W, H), W, H), len(levels))
            atl_info.append({"index": gi, "section": sec.decode(), "w": W, "h": H, "mips": len(levels)})
    if not tris:
        raise SystemExit("tile %s has no geometry" % ident)
    check_collision(ident, tris, ctris, len(items), cstats)
    cb = json.dumps(dict(cstats, instances=len(items), triangles=ctris), separators=(",", ":")).encode()
    pk.section(b"CSTA", cb, len(cb))
    gtad = {"v": 2, "capabilities": ["tile3"], "hd": {"dist": hd_dist, "tris": tris, "instances": len(items)}, "lod": None,
            "chunks": {"render_max_verts": T3_RENDER_VERTS, "coll_max_verts": T3_COLL_VERTS, "atlas_field": "MESH i10"}, "atlases": atl_info}
    lods = scene.lod_cells().get(cell, [])
    litems = collect_items(inst, scene, lods, ctx, lod=True) if lods else []
    if litems:
        latlas, llevels = make_atlas(litems, txds, LOD_TEX_PX)
        ld = draw_dist(litems)
        LV, nt, _nc = scheduled_meshes(pk, litems, scene, latlas, llevels, schedules, ROLE_FAR, ld, xsec=b"XMS2")
        if nt:
            if llevels:
                W, H = latlas.size
                pk.section(b"ATLL", atlas_section(dxt_levels(llevels, W, H), W, H), len(llevels))
            gtad["lod"] = {"dist": ld, "tris": nt, "instances": len(litems), "atlas": list(latlas.size) if llevels else None, "role": ROLE_FAR, "section": "XMS2", "atlas_section": "ATLL"}
    write_schedules(pk, schedules)
    gb = json.dumps(gtad, separators=(",", ":")).encode()
    pk.section(b"GTAD", gb, len(gb))
    xs = [v[0] for v in allv]; zs = [v[2] for v in allv]; ys = [v[1] for v in allv]
    cx, cz = (min(xs) + max(xs)) / 2, (min(zs) + max(zs)) / 2
    gy = sum(ys) / len(ys)
    path = [(cx - 40, gy, cz, 0.0), (cx - 13, gy, cz, 27.0), (cx + 13, gy, cz, 53.0), (cx + 40, gy, cz, 80.0)]
    pk.section(b"PATH", struct.pack("<16f", *[c for p in path for c in p]), len(path))
    pk.section(b"TRAK", struct.pack("<16f", *[cx, gy + 1.0, cz, 0.0, 160.0, 0.0, 0.0, 0.0, 0.0, 4.0, float(tris), float(len(items)), 0.0, 0.0, 0.0, 0.0]), 16)
    data = pk.to_bytes()
    with open(out, "wb") as fh:
        fh.write(data)
    return dict(size=len(data), tris=tris, coll=ctris, atlases=len(atl_info), render_records=sum(1 for m in pk.mesh if m[4] == ROLE_WORLD), coll_records=sum(1 for m in pk.mesh if m[4] == ROLE_COLLIDE),
                max_render_verts=max((m[1] for m in pk.mesh if m[4] == ROLE_WORLD), default=0), max_coll_verts=max((m[1] for m in pk.mesh if m[4] == ROLE_COLLIDE), default=0), instances=len(items))


def build_tile(inst, scene, ident, out, ctx=None, v2=False, v3=False):
    cells, order, ids = tile_plan(scene)
    inv = {v: k for k, v in ids.items()}
    if ident not in inv:
        raise SystemExit("unknown tile %s (plan has %d tiles)" % (ident, len(ids)))
    cell = inv[ident]
    ctx = ctx if ctx is not None else {}
    txds = ctx.setdefault("txds", TxdCache(inst))
    if len(txds.d) > 120:
        txds.d.clear()                                   # bound the memory of a long batch
    items = collect_items(inst, scene, cells[cell], ctx)
    if v3:
        return build_tile3(inst, scene, ident, out, ctx, cells, ids, cell, items)
    atlas, levels = make_atlas(items, txds, TEX_PX)
    progress("atlas", 1, 1)
    lod = None
    if v2:
        lods = scene.lod_cells().get(cell, [])
        litems = collect_items(inst, scene, lods, ctx, lod=True) if lods else []
        if litems:
            latlas, llevels = make_atlas(litems, txds, LOD_TEX_PX)
            lod = (litems, latlas, llevels)
    return build_tile_flat(inst, scene, ident, out, cells, ids, cell, items, atlas, levels, ctx.get("models"), lod, v2)


def build_citylod(inst, scene, out, ctx=None):
    """gtavc.citylod.a: the LOD groups of ALL tiles in ONE GSN1 pack. One shared DXT5 atlas (ATLB), one MESH record group per tile (record tag = the tile number,
    GTAD lists tile id -> first record / record count / draw distance / bounds / tris) so the world can hide a tile's LOD when its HD tile is loaded."""
    ctx = ctx if ctx is not None else {}
    cells, order, ids = tile_plan(scene)
    lc = scene.lod_cells()
    txds = ctx.setdefault("txds", TxdCache(inst))
    per = {}
    allitems = []
    for n, c in enumerate(order):
        if c in lc:
            it = collect_items(inst, scene, lc[c], ctx, lod=True)
            if it:
                per[c] = it
                allitems += it
        if len(txds.d) > 120:
            pass
    atlas, levels = make_atlas(allitems, txds, CITYLOD_TEX_PX, ATLAS_MAX)
    pk = Pack(KIND_TILE, "gtavc.citylod.a\nVice City LOD groups of all tiles")
    tiles = []
    tris = 0
    schedules = []
    for c in order:
        if c not in per:
            continue
        first = len(pk.mesh)
        num = int(ids[c][1:])
        dist = draw_dist(per[c])
        _v, nt, _nc = scheduled_meshes(pk, per[c], scene, atlas, levels, schedules, ROLE_WORLD, num)
        if not nt:
            continue
        tris += nt
        tiles.append({"id": ids[c], "n": num, "first": first, "records": len(pk.mesh) - first, "dist": dist, "tris": nt, "instances": len(per[c]),
                      "bounds": [c[0] * CELL, c[1] * CELL, (c[0] + 1) * CELL, (c[1] + 1) * CELL]})
    if not tiles:
        raise SystemExit("no LOD geometry")
    if levels:
        W, H = atlas.size
        pk.section(b"ATLB", atlas_section(dxt_levels(levels, W, H), W, H), len(levels))
    gb = json.dumps({"v": 1, "citylod": 1, "cell": CELL, "tris": tris, "tiles": tiles, "atlas": list(atlas.size) if levels else None}, separators=(",", ":")).encode()
    pk.section(b"GTAD", gb, len(gb))
    pk.section(b"PATH", struct.pack("<16f", *([0.0] * 16)), 4)
    pk.section(b"TRAK", struct.pack("<16f", *([0.0] * 16)), 16)
    write_schedules(pk, schedules)
    data = pk.to_bytes()
    with open(out, "wb") as fh:
        fh.write(data)
    return dict(size=len(data), tris=tris, tiles=len(tiles), atlas=atlas.size if levels else None, textures=len(atlas.items))


def emit_items(items, scene, atlas, levels, want_col, stats=None):
    V, U, R, C, F, T = [], [], [], [], [], []
    CV, CT = [], []
    stats = stats if stats is not None else {"col": 0, "fallback": 0}
    for i, d, m in items:
        f = inst_transform(i)
        wv = [f(v) for v in m.verts]
        reflected_scale = math.prod(i.get("scale") or (1, 1, 1)) < 0
        tinfo = []
        for tname, color in m.mats:
            key = (d["txd"].lower(), tname)
            r = atlas.rects.get(key) if levels else None
            alpha = bool(r) and atlas.items[key][3]
            tinfo.append((r, alpha, color))
        vmap = {}
        for a, b, c, mi in m.tris:
            r, alpha, color = tinfo[mi]
            alpha = alpha or any(m.cols[v][3] < 255 for v in (a, b, c))
            idx = []
            for v in ((a, b, c) if reflected_scale else (a, c, b)):  # axis swap plus instance scale parity
                key = (v, mi)
                n = vmap.get(key)
                if n is None:
                    n = vmap[key] = len(V)
                    gx, gy, gz = wv[v]
                    V.append((gx, gz, gy))
                    U.append(m.uvs[v])
                    pc = m.cols[v]
                    if r is None:
                        R.append((0.0, 0.0, 0.0, 0.0))
                        C.append((pc[0] * color[0] // 255, pc[1] * color[1] // 255, pc[2] * color[2] // 255, pc[3] * color[3] // 255))
                    else:
                        R.append(r)
                        C.append((pc[0] * color[0] // 255, pc[1] * color[1] // 255, pc[2] * color[2] // 255, pc[3] * color[3] // 255))
                    F.append(1 if alpha or color[3] < 255 else 0)
                idx.append(n)
            T.append(tuple(idx))
            if alpha or color[3] < 255:
                # Cutout cards (foliage/fences/signs) must remain visible from either side.
                T.append((idx[0], idx[2], idx[1]))
        if want_col:
            cm = scene.cols.get(d["model"].lower())
            if cm is not None:
                cvm, ctm = col_shapes(cm)
                kind = "col" if ctm else "noncolliding"
            else:                                             # no COL at all: the render mesh is the collision (never walk through geometry)
                cvm, ctm, kind = m.verts, [(a, b, c) for a, b, c, _mi in m.tris], "render"
            cv = [f(v) for v in cvm]
            base = len(CV)
            for v in cv:
                CV.append((v[0], v[2], v[1]))
            for a, b, c in ctm:
                if a < len(cv) and b < len(cv) and c < len(cv):
                    CT.append((base + a, base + b, base + c) if reflected_scale else (base + a, base + c, base + b))
            key = "fallback" if kind == "render" else kind
            stats[key] = stats.get(key, 0) + 1
    return V, U, R, C, F, T, CV, CT


def _outward(verts, tri, centre):
    """triangle (indices) wound counter-clockwise seen from outside (GTA right-handed axes) given the shape centre"""
    a, b, c = (verts[i] for i in tri)
    ux, uy, uz, vx, vy, vz = b[0] - a[0], b[1] - a[1], b[2] - a[2], c[0] - a[0], c[1] - a[1], c[2] - a[2]
    n = (uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx)
    d = (a[0] - centre[0], a[1] - centre[1], a[2] - centre[2])
    return tri if n[0] * d[0] + n[1] * d[1] + n[2] * d[2] >= 0 else (tri[0], tri[2], tri[1])


def col_shapes(cm):
    """COL model -> (vertices, triangles) in model space: the mesh faces + every box (12 triangles) + every sphere (octahedron, 8 triangles, circumscribing
    the sphere so nothing walks through it). Vice City buildings, trees and poles are boxes / spheres, only roads and ground are face meshes."""
    V = [tuple(v) for v in cm["vertices"]]
    T = [(f[0], f[1], f[2]) for f in cm["faces"] if f[0] < len(V) and f[1] < len(V) and f[2] < len(V)]
    for bx in cm["boxes"]:
        x0, y0, z0, x1, y1, z1 = bx[:6]
        base = len(V)
        V += [(x1 if i & 1 else x0, y1 if i & 2 else y0, z1 if i & 4 else z0) for i in range(8)]
        c = ((x0 + x1) / 2, (y0 + y1) / 2, (z0 + z1) / 2)
        for q in ((0, 1, 3, 2), (4, 5, 7, 6), (0, 1, 5, 4), (2, 3, 7, 6), (0, 2, 6, 4), (1, 3, 7, 5)):
            T.append(_outward(V, tuple(base + i for i in (q[0], q[1], q[2])), c))
            T.append(_outward(V, tuple(base + i for i in (q[0], q[2], q[3])), c))
    for sp in cm["spheres"]:
        if cm.get("version") == "COLL":
            r, cx, cy, cz = sp[0], sp[1], sp[2], sp[3]
        else:
            cx, cy, cz, r = sp[0], sp[1], sp[2], sp[3]
        r *= math.sqrt(3.0)                                         # octahedron circumscribing the sphere (inradius = r / sqrt(3))
        base = len(V)
        V += [(cx + r, cy, cz), (cx - r, cy, cz), (cx, cy + r, cz), (cx, cy - r, cz), (cx, cy, cz + r), (cx, cy, cz - r)]
        c = (cx, cy, cz)
        for t in ((0, 2, 4), (2, 1, 4), (1, 3, 4), (3, 0, 4), (2, 0, 5), (1, 2, 5), (3, 1, 5), (0, 3, 5)):
            T.append(_outward(V, tuple(base + i for i in t), c))
    return V, T


def dxt_levels(levels, W, H):
    cache = {}
    return [dxt.encode_dxt5(lv, max(1, W >> i), max(1, H >> i), cache) for i, lv in enumerate(levels)]      # nfsu2pack-10: DXT5 atlas, 4x smaller


def check_collision(ident, render_tris, coll_tris, instances, stats):
    """Every instance needs an explicit COL (possibly empty) or a fallback."""
    covered = stats["col"] + stats["fallback"] + stats.get("noncolliding", 0)
    if covered != instances or (stats["col"] + stats["fallback"] > 0 and not coll_tris):
        raise SystemExit("collision coverage failed for tile %s: %d of %d instances" % (ident, covered, instances))


def build_tile_flat(inst, scene, ident, out, cells, ids, cell, items, atlas, levels, models, lod=None, v2=False):
    pk = Pack(KIND_TILE, "gtavc.tile%s.%s\nVice City tile %s" % ("2" if v2 else "", ident, ident))
    cstats = {"col": 0, "fallback": 0}
    V, U, R, C, F, T, CV, CT = emit_items(items, scene, atlas, levels, True, cstats)
    if not T:
        raise SystemExit("tile %s has no geometry" % ident)
    hd_dist = draw_dist(items)
    pk.add_mesh(ROLE_WORLD, V, U, R, C, F, T, tag=hd_dist if v2 else 0)
    if CT:
        z4 = [(0.0, 0.0)] * len(CV)
        pk.add_mesh(ROLE_COLLIDE, CV, z4, [(0.0, 0.0, 0.0, 0.0)] * len(CV), [(128, 128, 128, 255)] * len(CV), [0] * len(CV), CT)
    if levels:
        W, H = atlas.size
        pk.section(b"ATLB", atlas_section(dxt_levels(levels, W, H), W, H), len(levels))
        progress("atlas-dxt5", 1, 1)
    check_collision(ident, len(T), len(CT), len(items), cstats)
    collision_manifest = dict(cstats, instances=len(items), triangles=len(CT))
    cb = json.dumps(collision_manifest, separators=(",", ":")).encode()
    pk.section(b"CSTA", cb, len(cb))
    info = dict(coll_models=cstats["col"], coll_fallback=cstats["fallback"], tris=len(T), coll=len(CT), verts=len(V), atlas=atlas.size if levels else None, textures=len(atlas.items), instances=len(items), hd_dist=hd_dist)
    if v2:
        gtad = {"v": 1, "hd": {"dist": hd_dist, "tris": len(T), "instances": len(items)}, "lod": None}
        if lod:
            litems, latlas, llevels = lod
            LV, LU, LR, LC, LF, LT, _a, _b = emit_items(litems, scene, latlas, llevels, False)
            ld = draw_dist(litems)
            if LT:
                pk.add_mesh(ROLE_FAR, LV, LU, LR, LC, LF, LT, tag=ld, xsec=b"XMS2")
                if llevels:
                    W, H = latlas.size
                    pk.section(b"ATLL", atlas_section(dxt_levels(llevels, W, H), W, H), len(llevels))
                gtad["lod"] = {"dist": ld, "tris": len(LT), "instances": len(litems), "atlas": list(latlas.size) if llevels else None, "role": ROLE_FAR, "section": "XMS2", "atlas_section": "ATLL"}
                info.update(lod_tris=len(LT), lod_verts=len(LV), lod_atlas=latlas.size if llevels else None, lod_dist=ld, lod_instances=len(litems))
        gb = json.dumps(gtad, separators=(",", ":")).encode()
        pk.section(b"GTAD", gb, len(gb))
    allv = V
    xs = [v[0] for v in allv]; zs = [v[2] for v in allv]; ys = [v[1] for v in allv]
    cx, cz = (min(xs) + max(xs)) / 2, (min(zs) + max(zs)) / 2
    gy = sum(ys) / len(ys)
    path = [(cx - 40, gy, cz, 0.0), (cx - 13, gy, cz, 27.0), (cx + 13, gy, cz, 53.0), (cx + 40, gy, cz, 80.0)]
    pk.section(b"PATH", struct.pack("<16f", *[c for p in path for c in p]), len(path))
    trak = [cx, gy + 1.0, cz, 0.0, 160.0, 0.0, 0.0, 0.0, 0.0, 4.0, float(len(T)), float(len(items)), 0.0, 0.0, 0.0, 0.0]
    pk.section(b"TRAK", struct.pack("<16f", *trak), 16)
    data = pk.to_bytes()
    with open(out, "wb") as fh:
        fh.write(data)
    info["size"] = len(data)
    return info


# ---------------------------------------------------------------------------------------------------------------- city index
TIMECYC_FIELDS = ("amb", "amb_obj", "amb_bl", "amb_obj_bl", "dir", "sky_top", "sky_bot", "sun_core", "sun_corona")
TIMECYC_SCALARS = ("sun_sz", "spr_sz", "spr_bright", "shadow", "light_shadow", "pole_shadow", "far_clip", "fog_start", "light_on_ground")
TIMECYC_COLOURS = ("low_clouds", "top_clouds", "bottom_clouds", "blur")


TIMECYC_HOUR = 18                       # the hour of `timecyc` in the city index (the world's sunset look); the geometry hour (scene.hour, noon) is independent


def timecyc_sunny(inst):
    """all 24 sunny rows as struct-of-arrays (the world can follow the clock): sky_top / sky_bot / amb / dir / water_rgba / low,top,bottom clouds / far_clip / fog_start"""
    rows = [timecyc(inst, h, 0) for h in range(24)]
    if any(r is None for r in rows):
        return None
    out = {"hours": list(range(24)), "weather": "sunny"}
    for k in ("sky_top", "sky_bot", "amb", "dir", "water_rgba", "low_clouds", "top_clouds", "bottom_clouds", "sun_core", "sun_corona", "far_clip", "fog_start"):
        out[k] = [r[k] for r in rows]
    return out


def timecyc(inst, hour=18, weather=0):
    """data/timecyc.dat -> the row of `hour` (0..23) of weather block `weather` (0 sunny, 1 cloudy, 2 rainy, 3 foggy, ...), colours 0..255, as a dict"""
    rows = []
    for ln in inst.text("data", "timecyc.dat").splitlines():
        t = ln.split("//", 1)[0].strip()
        if t:
            try:
                rows.append([float(x) for x in t.split()])
            except ValueError:
                pass
    if len(rows) < 24 * (weather + 1):
        return None
    v = rows[weather * 24 + hour]
    if len(v) < 52:
        return None
    o, d = 0, {"hour": hour, "weather": ["sunny", "cloudy", "rainy", "foggy", "extra sunny", "hurricane", "extra colours"][min(weather, 6)]}
    for k in TIMECYC_FIELDS:
        d[k] = [int(x) for x in v[o:o + 3]]; o += 3
    for k in TIMECYC_SCALARS[:3]:
        d[k] = v[o]; o += 1
    for k in TIMECYC_SCALARS[3:6]:
        d[k] = v[o]; o += 1
    for k in TIMECYC_SCALARS[6:]:
        d[k] = v[o]; o += 1
    for k in TIMECYC_COLOURS:
        d[k] = [int(x) for x in v[o:o + 3]]; o += 3
    d["water_rgba"] = [int(x) for x in v[o:o + 4]]
    return d


def water_info(inst):
    """data/water.dat + WATERPRO.DAT -> sea level / rectangles (gta x, y) and the 64 x 64 visible-water grid (a string of 0 / 1, row-major)"""
    out = {"level": 0.0, "rects": []}
    try:
        for w in rwfmt.water(inst.text("data", "water.dat")):
            out["rects"].append({"level": w["height"], "min": list(w["minimum"]), "max": list(w["maximum"])})
        if out["rects"]:
            out["level"] = out["rects"][0]["level"]
    except Exception as e:                               # noqa: BLE001
        log("water.dat: %s" % e)
    try:
        wp = rwfmt.waterpro(inst.read("data", "waterpro.dat"))
        vis = wp["visible"]
        out["grid"] = {"w": 64, "h": 64, "visible": "".join("1" if x else "0" for x in vis), "heights": list(wp["heights"]), "note": "WATERPRO.DAT visible grid, 64 x 64 cells over the water.dat rectangle"}
    except Exception as e:                               # noqa: BLE001
        log("waterpro.dat: %s" % e)
    return out


def script_player_start(data):
    """Recognise VC CREATE_PLAYER 0 with three float literals and a global result.

    main.sc shipped with VC is a debug script, not the compiled main.scm.
    Refuse unknown encodings instead of silently choosing a map-object centroid.
    """
    pattern = re.compile(b"\x53\x00\x04\x00\x06(.{4})\x06(.{4})\x06(.{4})\x02(.{2})", re.DOTALL)
    for match in pattern.finditer(data):
        xyz = tuple(struct.unpack("<f", match.group(k))[0] for k in (1, 2, 3))
        if all(math.isfinite(v) and abs(v) < 4000 for v in xyz):
            return xyz, match.start()
    raise ValueError("main.scm: no supported literal CREATE_PLAYER start")


def vertical_hit(x, y, a, b, c):
    """Height of a triangle at an XY point, including its boundary."""
    den = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
    if abs(den) < 1e-10:
        return None
    u = ((b[1] - c[1]) * (x - c[0]) + (c[0] - b[0]) * (y - c[1])) / den
    v = ((c[1] - a[1]) * (x - c[0]) + (a[0] - c[0]) * (y - c[1])) / den
    if min(u, v, 1 - u - v) < -1e-7:
        return None
    return u * a[2] + v * b[2] + (1 - u - v) * c[2]


def cylinder_intersects_triangle(x, y, low, high, radius, triangle):
    """Clip to the body's height, then intersect the projected polygon and disk."""
    polygon = list(triangle)
    for height, sign in ((low, 1), (high, -1)):
        clipped = []
        for a, b in zip(polygon, polygon[1:] + polygon[:1]):
            inside_a, inside_b = sign * (a[2] - height) >= 0, sign * (b[2] - height) >= 0
            if inside_a:
                clipped.append(a)
            if inside_a != inside_b:
                t = (height - a[2]) / (b[2] - a[2])
                clipped.append(tuple(a[k] + t * (b[k] - a[k]) for k in range(3)))
        polygon = clipped
        if not polygon:
            return False
    signs = []
    for a, b in zip(polygon, polygon[1:] + polygon[:1]):
        dx, dy = b[0] - a[0], b[1] - a[1]
        denom = dx * dx + dy * dy
        t = min(1, max(0, ((x-a[0])*dx + (y-a[1])*dy) / denom)) if denom else 0
        if (x-a[0]-t*dx)**2 + (y-a[1]-t*dy)**2 <= radius**2:
            return True
        cross = dx*(y-a[1]) - dy*(x-a[0])
        if abs(cross) > 1e-10:
            signs.append(cross > 0)
    return len(polygon) >= 3 and bool(signs) and (all(signs) or not any(signs))


def validate_spawn_triangles(start, triangles, radius=0.4):
    """Require supported ground and open sky over the player's footprint.

    Check centre plus eight points on a 0.4m radius; do not raycast from the
    sky onto an arbitrary roof. The SCM height bounds the permitted ground.
    """
    x, y, z = start
    ground = []
    for dx, dy in [(0, 0)] + [(radius * math.cos(k * math.pi / 4), radius * math.sin(k * math.pi / 4)) for k in range(8)]:
        hits = [h for a, b, c in triangles if (h := vertical_hit(x + dx, y + dy, a, b, c)) is not None]
        below = [h for h in hits if z - 2.5 <= h <= z + 0.25]
        if not below:
            raise ValueError("player start has no nearby collision ground")
        floor = max(below)
        if any(h > floor + 0.3 for h in hits):
            raise ValueError("player start is covered by collision geometry")
        ground.append(floor)
    if max(ground) - min(ground) > 0.4:
        raise ValueError("player start ground is too steep")
    feet = max(ground) + 0.1
    if any(cylinder_intersects_triangle(x, y, feet, feet + 1.8, radius, tri) for tri in triangles):
        raise ValueError("player start body intersects collision geometry")
    return feet


def validated_spawn(inst, scene):
    start, offset = script_player_start(inst.read("data", "main.scm"))
    x, y, z = start
    triangles = []
    for i in scene.instances:
        d = scene.renderable(i)
        if d is None:
            continue
        cm = scene.cols.get(d["model"].lower())
        if cm is None:
            name = d["model"].lower()
            data = inst.entry(name + ".dff")
            if data is None:
                raise ValueError("cannot validate spawn: missing collision and model " + name)
            model = flatten(name, data, world=True)
            v, t = model.verts, [tri[:3] for tri in model.tris]
        else:
            v, t = col_shapes(cm)
        f = inst_transform(i)
        v = [f(p) for p in v]
        if not v or not (min(p[0] for p in v) - 0.4 <= x <= max(p[0] for p in v) + 0.4 and
                         min(p[1] for p in v) - 0.4 <= y <= max(p[1] for p in v) + 0.4):
            continue
        triangles.extend(tuple(v[k] for k in tri) for tri in t)
    height = validate_spawn_triangles(start, triangles)
    return {"x": x, "y": height, "z": y, "source": "main.scm CREATE_PLAYER",
            "scm_offset": offset, "source_gta": list(start), "collision_validated": True}


def write_gsn(kind, sections, out):
    """a plain GSN1 container (header + directory + 4-aligned sections) for packs without meshes"""
    n = len(sections)
    off = 32 + 16 * n
    directory, body = [], []
    for tag, payload, count in sections:
        pad = (-len(payload)) % 4
        directory.append(struct.pack("<4s3i", tag, off, len(payload), count))
        body.append(payload + b"\0" * pad)
        off += len(payload) + pad
    data = struct.pack("<4s7i", b"GSN1", 1, kind, n, 32, 0, 0, 0) + b"".join(directory) + b"".join(body)
    with open(out, "wb") as fh:
        fh.write(data)
    return len(data)


KIND_PATHS2 = 7


def build_paths2(inst, out):
    """gtavc.paths2.a: the ambient road graph (gtavc.paths.a) as binary arrays the world reads with array copies (GSN1 kind 7, little endian):
    NODP int16 x 3 per node (0.1 m steps, Unity x y z), NODA 8 bytes per node (kind, speed_class, flags, width in 0.1 m, spawn rate in 0.01, 3 x 0),
    LNKS uint16 x 2 per link (start, end), LNKA 4 bytes per link (lanes, speed in 0.1 m/s, 2 x 0), GTPH JSON header with the counts and scales."""
    d = ambient.paths(inst)
    nodes, links = d["nodes"], d["links"]
    if len(nodes) > 65535 or not nodes or not links:
        raise SystemExit("paths2: %d nodes / %d links not representable" % (len(nodes), len(links)))
    pos = array.array("h")
    for nd in nodes:
        for v in nd["position"]:
            q = int(round(v * 10.0))
            if not -32768 <= q <= 32767:
                raise SystemExit("paths2: coordinate %.1f out of the int16 range" % v)
            pos.append(q)
    noda = bytearray()
    for nd in nodes:
        noda += bytes((nd["kind"] & 255, nd["speed_class"] & 255, nd["flags"] & 255, min(255, int(round(nd["width"] * 10))), min(255, int(round(nd["spawn_rate"] * 100))), 0, 0, 0))
    lnks = array.array("H")
    lnka = bytearray()
    for lk in links:
        lnks.extend((lk["start"], lk["end"]))
        lnka += bytes((lk["lanes"] & 255, min(255, int(round(lk["speed"] * 10))), 0, 0))
    hdr = {"format": "gtavc-paths2", "version": 1, "nodes": len(nodes), "links": len(links), "frame": d.get("frame", "unity-metres"),
           "scale": {"pos": 10, "width": 10, "spawn": 100, "speed": 10}, "sources": d.get("sources"), "speed_source": d.get("speed_source"),
           "layout": {"NODP": "int16 x,y,z per node", "NODA": "u8 x8 per node: kind, speed_class, flags, width, spawn, 0, 0, 0", "LNKS": "uint16 start,end per link", "LNKA": "u8 x4 per link: lanes, speed, 0, 0"}}
    hb = json.dumps(hdr, separators=(",", ":")).encode()
    nm = b"gtavc.paths2.a\nVice City ambient road graph (binary)"
    size = write_gsn(KIND_PATHS2, [(b"NAME", nm, len(nm)), (b"GTPH", hb, len(hb)), (b"NODP", pos.tobytes(), len(nodes)), (b"NODA", bytes(noda), len(nodes)),
                                   (b"LNKS", lnks.tobytes(), len(links)), (b"LNKA", bytes(lnka), len(links))], out)
    return dict(size=size, nodes=len(nodes), links=len(links))


KIND_WATER = 8
WATER_TEXTURE = "waterclear256"        # the sea texture of the game (identical pixels in nbt_mnsnwtr / gfwater / washmallnew .txd); see docs/gtavc_companion.md
WATER_LAND_CULL = 0.9                  # WATERPRO water cells whose radar footprint is >= 90 % land get no polygon (rects_vis); the raw grids stay as in the file
WATER_DICTS = ("nbt_mnsnwtr", "gfwater", "washmallnew")
WATER_EXTENT = 4096.0                  # WATERPRO grids: 4096 m square, x from -2448, z from -2048 (fitted against the radar: precision / recall 1.00, tools/test_gtavc_water.py; found by the audit round 2)
WATER_X0, WATER_Z0 = -2448.0, -2048.0
WATER_TIMES = ((0, 0), (0, 3), (0, 6), (0, 9), (0, 12), (0, 15), (0, 18), (0, 21), (1, 12), (2, 12), (3, 12))      # (weather, hour): sunny every 3 h + cloudy / rainy / foggy noon


def orient_water_grid(vals, n):
    """WATERPRO grid (file order) -> list indexed [zi * n + xi]: xi east, zi north, 1 = water, 0 = no water (value 128).
    File order is x-major: x index = i // n, z index = i % n; the grid starts at x = -2448, z = -2048 (fitted against the radar)."""
    out = [0] * (n * n)
    for i, v in enumerate(vals):
        xi, zi = i // n, i % n
        out[zi * n + xi] = 0 if v == 128 else 1
    return out


def merge_rects(flags, n, cell, origin, origin_z=None):
    """water cells -> axis aligned rectangles (greedy: horizontal runs per row, equal runs of consecutive rows merged) in metres [minx, minz, maxx, maxz]"""
    rects, open_runs = [], {}
    for zi in range(n + 1):
        runs = set()
        if zi < n:
            xi = 0
            while xi < n:
                if flags[zi * n + xi]:
                    x1 = xi
                    while x1 + 1 < n and flags[zi * n + x1 + 1]:
                        x1 += 1
                    runs.add((xi, x1))
                    xi = x1 + 1
                else:
                    xi += 1
        for run in list(open_runs):
            if run not in runs:
                z0 = open_runs.pop(run)
                oz = origin if origin_z is None else origin_z
                rects.append([origin + run[0] * cell, oz + z0 * cell, origin + (run[1] + 1) * cell, oz + zi * cell])
        for run in runs:
            open_runs.setdefault(run, zi)
    return [[int(v) for v in r] for r in rects]


def radar_land_fraction(inst, n):
    """land fraction (0..1) of every cell of an n x n grid over [-2048, 2048) from the radar tiles (pure python; blue ocean = water, everything else land),
    indexed [zi * n + xi] (x east, z north); None when the radar is not in the install"""
    inst.open_img()
    size = 1024
    land = bytearray(size * size)
    for k in range(64):
        data = inst.entry("radar%02d.txd" % k)
        if data is None:
            return None
        m = rwtxd.parse(data, padded=True)[0]["mips"][0]
        if m["width"] != 128 or m["height"] != 128:
            return None
        rgba = bytes(m["rgba"])
        ox, oy = k % 8 * 128, k // 8 * 128
        for y in range(128):
            row = rgba[y * 512:(y + 1) * 512]
            land[(oy + y) * size + ox:(oy + y) * size + ox + 128] = bytes(0 if (row[i + 2] > row[i] + 35 and row[i + 2] > row[i + 1] + 20) else 1 for i in range(0, 512, 4))
    out = [0.0] * (n * n)
    s = WATER_EXTENT / n
    for zi in range(n):
        for xi in range(n):
            x0, y0 = WATER_X0 + xi * s, WATER_Z0 + zi * s
            px0, px1 = max(0, int((x0 + 2000) / 4000 * size)), min(size, int((x0 + s + 2000) / 4000 * size))
            py0, py1 = max(0, int((2000 - (y0 + s)) / 4000 * size)), min(size, int((2000 - y0) / 4000 * size))
            if px1 > px0 and py1 > py0:
                tot = sum(sum(land[y * size + px0:y * size + px1]) for y in range(py0, py1))
                out[zi * n + xi] = tot / float((px1 - px0) * (py1 - py0))
    return out


def water_texture(inst):
    """the sea texture as (rgba, w, h): the one pixel-identical image of every dictionary that carries it"""
    inst.open_img()
    found = []
    for pass_ in (WATER_DICTS, None):                      # the known dictionaries first (fast); a full scan only when they do not carry it
        for n, e in inst.names.items():
            if n.endswith(".txd") and (pass_ is None or n[:-4] in pass_):
                try:
                    for t in rwtxd.parse(inst.img.read(e), padded=True):
                        if t["name"].lower() == WATER_TEXTURE:
                            found.append((n, t))
                except Exception:                          # noqa: BLE001
                    pass
        if found:
            break
    if not found:
        raise SystemExit("water texture %s not found" % WATER_TEXTURE)
    ids = {texture_identity(t) for _n, t in found}
    if len(ids) != 1:
        raise SystemExit("water texture %s differs between dictionaries" % WATER_TEXTURE)
    m = found[0][1]["mips"][0]
    return bytes(m["rgba"]), m["width"], m["height"], [n for n, _t in found]


def build_water(inst, out):
    """gtavc.water.a (GSN1 kind 8): the original sea. WTEX = waterclear256 as a DXT5 mip chain (w, h, mips header like ATLB), WVIS 64 x 64 and WPHY 128 x 128 bytes
    (1 = water, index [z * n + x], x east, z north, origin -2048, cells 64 / 32 m), GTWT JSON: sea level, merged rectangles (Unity x / z metres), colours by time of day."""
    wp = rwfmt.waterpro(inst.read("data", "waterpro.dat"))
    levels_z = list(wp["heights"])
    vis = orient_water_grid(wp["visible"], 64)
    land = radar_land_fraction(inst, 64)
    vis_poly = [f if not (land is not None and land[i] >= WATER_LAND_CULL) else 0 for i, f in enumerate(vis)]       # no water polygon under pure land (radar)
    culled = sum(1 for a, b in zip(vis, vis_poly) if a != b)
    phy = orient_water_grid(wp["physical"], 128)
    rgba, w, h, sources = water_texture(inst)
    chain, lw, lh, cur = [], w, h, rgba
    while lw >= 4 and lh >= 4:
        chain.append(dxt.encode_dxt5(cur, lw, lh))
        cur, lw, lh = halve(cur, lw, lh)
    tex = struct.pack("<3i", w, h, len(chain)) + b"".join(chain)
    colours = []
    for wi, hr in WATER_TIMES:
        row = timecyc(inst, hr, wi)
        if row:
            colours.append({"weather": row["weather"], "hour": hr, "rgba": row["water_rgba"], "sky_bot": row["sky_bot"], "fog_start": row["fog_start"], "far_clip": row["far_clip"]})
    water = water_info(inst)
    hdr = {"format": "gtavc-water", "version": 1, "level": levels_z[0] if levels_z else water["level"], "levels": levels_z,
           "extent": {"min_x": WATER_X0, "max_x": WATER_X0 + WATER_EXTENT, "min_z": WATER_Z0, "max_z": WATER_Z0 + WATER_EXTENT},
           "rects_big": water["rects"], "rects_vis": merge_rects(vis_poly, 64, WATER_EXTENT / 64, WATER_X0, WATER_Z0), "culled_under_land": culled, "land_cull_fraction": WATER_LAND_CULL,
           "grids": {"WVIS": {"n": 64, "cell": WATER_EXTENT / 64}, "WPHY": {"n": 128, "cell": WATER_EXTENT / 128}, "index": "z * n + x (x east, z north), origin x -2448, z -2048", "value": "1 water, 0 none"},
           "texture": {"name": WATER_TEXTURE, "section": "WTEX", "format": "DXT5 chain", "size": [w, h], "mips": len(chain), "sources": sources[:4],
                       "uv_metres_assumed": 8.0, "note": "tiling sea texture, uv_metres_assumed = metres per repeat (assumption, tune in the world)"},
           "times": colours, "coverage_note": "rects_vis = WATERPRO water cells minus cells >= 90 % radar land; a 0 cell is 'no water drawn here' (inland); 1 cells include coast cells that lie under low land - terrain hides them"}
    hb = json.dumps(hdr, separators=(",", ":")).encode()
    nm = b"gtavc.water.a\nVice City original water"
    size = write_gsn(KIND_WATER, [(b"NAME", nm, len(nm)), (b"GTWT", hb, len(hb)), (b"WTEX", tex, len(chain)), (b"WVIS", bytes(vis), 64 * 64), (b"WPHY", bytes(phy), 128 * 128)], out)
    return dict(size=size, rects=len(hdr["rects_vis"]), texture=[w, h], mips=len(chain), colours=len(colours))


def build_city2(inst, scene, out):
    """gtavc.city2.a: the city index with flat arrays and rounded numbers (far fewer JSON tokens for Udon: no per-tile dict): ids / b (4 ints per tile) /
    nb + nbo (flat neighbour tile numbers + offsets) / est (kB) / inst, timecyc + water as in city.a (water grid as a string)."""
    tmp = out + ".v1"
    build_city(inst, scene, tmp)
    with open(tmp, encoding="utf-8") as fh:
        d = json.load(fh)
    os.remove(tmp)
    tiles = d["tiles"]
    nb, nbo = [], [0]
    for t in tiles:
        nb += [int(x[1:]) for x in t["neighbours"]]
        nbo.append(len(nb))
    doc = {"format": "gtavc-city2", "version": 1, "converter": VERSION, "cell": d["cell"], "n": len(tiles),
           "ids": [int(t["id"][1:]) for t in tiles],                     # tile number N = id "aN"
           "b": [int(round(v)) for t in tiles for v in t["bounds"]],      # minx, minz, maxx, maxz per tile (metres, ints)
           "nb": nb, "nbo": nbo, "est": [int(t["estimate_bytes"]) // 1024 for t in tiles], "inst": [t["instances"] for t in tiles],
           "bounds": [int(round(v)) for v in d["bounds"]], "spawn": d["spawn"], "capabilities": d["capabilities"], "night_spec": d["night_spec"],
           "hud_spec": "gtavc.hud.a", "radar_spec": "gtavc.radar.a",
           "timecyc": d["timecyc"], "timecyc_sunny": d.get("timecyc_sunny"), "water": d["water"], "frame": d["frame"]}
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, separators=(",", ":"))
    return dict(size=os.path.getsize(out), tiles=len(tiles))


def build_city(inst, scene, out):
    cells, order, ids = tile_plan(scene)
    models = {}
    tiles = []
    for c in order:
        verts = tris = 0
        for k in cells[c]:
            d = scene.renderable(scene.instances[k])
            n = d["model"].lower()
            st = models.get(n)
            if st is None:
                data = inst.entry(n + ".dff")
                try:
                    m = flatten(n, data, world=True) if data else None
                    st = models[n] = (m.nv, m.nt) if m else (0, 0)
                except Exception:                             # noqa: BLE001
                    st = models[n] = (0, 0)
            verts += st[0]; tris += st[1]
        nb = [ids[(c[0] + dx, c[1] + dy)] for dy in (-1, 0, 1) for dx in (-1, 0, 1) if (dx or dy) and (c[0] + dx, c[1] + dy) in ids]
        est = int(verts * 52 + tris * 12 + 900000)
        tiles.append({"id": ids[c], "cell": [c[0], c[1]], "bounds": [c[0] * CELL, c[1] * CELL, (c[0] + 1) * CELL, (c[1] + 1) * CELL], "neighbours": nb,
                      "estimate_bytes": min(est, 32 * 1024 * 1024), "instances": len(cells[c]), "verts": verts, "tris": tris})
    cx0 = min(t["bounds"][0] for t in tiles); cz0 = min(t["bounds"][1] for t in tiles)
    cx1 = max(t["bounds"][2] for t in tiles); cz1 = max(t["bounds"][3] for t in tiles)
    spawn = validated_spawn(inst, scene)
    sx, sy = spawn["x"], spawn["z"]
    spawn["tile"] = ids.get((math.floor(sx / CELL), math.floor(sy / CELL)))
    doc = {"format": "gtavc-city-tiles", "version": 1, "converter": VERSION, "frame": "unity = (gta x, gta z, gta y), metres, city frame = gta world coordinates",
           "cell": CELL, "bounds": [cx0, cz0, cx1, cz1], "tiles": tiles, "spawn": spawn,
           "tile_spec": "gtavc.tile.<id>", "tile2_spec": "gtavc.tile2.<id>", "tile3_spec": "gtavc.tile3.<id>", "car_spec": "gtavc.car.<name>", "car2_spec": "gtavc.car2.<name>", "night_spec": "gtavc.night.a", "hud_spec": "gtavc.hud.a", "radar_spec": "gtavc.radar.a",
           "capabilities": {"night": True, "timed_meshes": True, "car2": True, "tile3": True, "tile2": True, "lod": True, "timecyc": True, "water": True, "hud": True, "radar": True, "paths2": True, "city2": True, "water": True},
           "timecyc": timecyc(inst, TIMECYC_HOUR, 0), "timecyc_sunny": timecyc_sunny(inst), "water": water_info(inst)}
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, separators=(",", ":"))
    return dict(size=os.path.getsize(out), tiles=len(tiles))


# ---------------------------------------------------------------------------------------------------------------- cars
def vertex_normals(V, T):
    n = [[0.0, 0.0, 0.0] for _ in V]
    for a, b, c in T:
        ax, ay, az = V[a]; bx, by, bz = V[b]; cx, cy, cz = V[c]
        ux, uy, uz, vx, vy, vz = bx - ax, by - ay, bz - az, cx - ax, cy - ay, cz - az
        nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
        for i in (a, b, c):
            n[i][0] += nx; n[i][1] += ny; n[i][2] += nz
    out = []
    for x, y, z in n:
        l = math.sqrt(x * x + y * y + z * z) or 1.0
        out.append((x / l, y / l, z / l))
    return out


def build_car(inst, name, out, paint=(200, 20, 30)):
    ides = rwveh.vehicles(inst.text("data", "default.ide"))
    name = {"phoenix": "pheonix"}.get(name, name)          # the game's own spelling
    row = ides.get(name)
    if row is None:
        raise SystemExit("unknown car %s (not a gta vc automobile; see index car.*)" % name)
    hmap = rwveh.handling(inst.text("data", "handling.cfg"))
    h = hmap.get(row["handling"].upper())
    if h is None:
        raise SystemExit("no handling row %s" % row["handling"])
    data = inst.entry(name + ".dff")
    if data is None:
        raise SystemExit("no model %s.dff" % name)
    scene = rwdff.parse(data, padded=True)[0]
    spec = rwveh.decode(row, h, data, padded=True)
    nodes = spec["nodes"]
    names = {n["index"]: n["name"] for n in nodes}
    # body / glass: every rendered atomic except wheels, damage variants and lod frames
    def keep(fi):
        nm = names.get(fi, "").lower()
        return not (nm.startswith("wheel") or nm.endswith("_dam") or nm.endswith("_vlo") or "_dam" in nm or nm.startswith("lodel") or nm in ("chassis_vlo",))
    body = flatten(name, data, frames_filter=keep)
    # wheel positions (GTA car frame -> Unity car frame (x, z, y)), hub = dummy frame position in the root frame
    wheel_pos = {}
    for n in nodes:
        if n["role"] == "wheel":
            wheel_pos[n["name"]] = n["position_m"]          # basis() already = [x, z, y]
    order = ("wheel_lf_dummy", "wheel_rf_dummy", "wheel_lb_dummy", "wheel_rb_dummy")
    hubs = [wheel_pos.get(k) for k in order]
    if any(p is None for p in hubs):
        mids = sorted(wheel_pos.values(), key=lambda p: (-p[2], p[0]))
        if len(mids) >= 4:
            hubs = [mids[0], mids[1], mids[-2], mids[-1]]
        else:
            raise SystemExit("car %s has no 4 wheel dummies" % name)
    # wheel model: models/generic/wheels.dff, mesh chosen by the IDE wheel model id
    wdata = open(inst.path("models", "generic", "wheels.dff"), "rb").read()
    wm = flatten("wheels", wdata, rendered_only=False)
    wtx = TxdCache(inst).get("wheels")
    if not wtx:
        try:
            wtx = {t["name"].lower(): t for t in rwtxd.parse(open(inst.path("models", "generic", "wheels.txd"), "rb").read(), padded=True)}
        except Exception:                                      # noqa: BLE001
            wtx = {}
    # choose the wheel mesh: the geometry list of the wheels.dff, wheel_model is an index into it
    wscene = rwdff.parse(wdata, padded=True)[0]
    wsel = row["wheel_model"] if 0 <= row["wheel_model"] < len(wscene["geometries"]) else 0
    wfl = flatten("wheel", wdata, rendered_only=False, frames_filter=None)
    # keep only the selected geometry's triangles
    gsel = [a for a in wscene["atomics"] if a["geometry"] == wsel] or wscene["atomics"][:1]
    wfr = {a["frame"] for a in gsel}
    wm = flatten("wheel", wdata, rendered_only=False, frames_filter=lambda fi: fi in wfr, raw=True)
    wscale = row["wheel_scale"] or 1.0
    txd = TxdCache(inst).get(name)
    used = {t for t, _c in body.mats if t}
    wused = {t for t, _c in wm.mats if t}
    for cap in (256, 128, 64):
        atlas = Atlas()
        for t in used:
            if t in txd:
                atlas.add(t, tex_pixels(txd[t], cap))
        for t in wused:
            if t in wtx:
                atlas.add("w:" + t, tex_pixels(wtx[t], 64))
        if not atlas.items or atlas.pack():
            break
    levels = atlas.build() if atlas.items else None
    xs, ys, zs = [v[0] for v in wm.verts], [v[1] for v in wm.verts], [v[2] for v in wm.verts]
    # RW wheels face along +x or -x with the rim axis = x; radius = half of the y / z extent
    rad = max((max(ys) - min(ys)), (max(zs) - min(zs))) / 2 * wscale if wm.verts else 0.33
    wwid = (max(xs) - min(xs)) * wscale if wm.verts else 0.2
    # car frame: origin on the ground plane below the wheels' hub centre
    ground = min(p[1] for p in hubs) - rad
    pk = Pack(KIND_CAR, "gtavc.car.%s\n%s" % (name, row["game_name"]))
    # body vertices
    def emit(model, role, trans, flip, textures, tex_atlas, glass_ok=True, tag=0, hub=None):
        V, U, R, C, F, T = [], [], [], [], [], []
        gl = ([], [], [], [], [], [])
        for key in (False, True):
            pass
        return V
    bodyset = {False: ([], [], [], [], [], []), True: ([], [], [], [], [], [])}   # False body, True glass
    tinfo = []
    for tname, color in body.mats:
        r = atlas.rects.get(tname) if levels and tname else None
        is_paint = tuple(color[:3]) == PAINT_KEY
        tinfo.append((r, is_paint, color))
    vmap = {}
    for a, b, c, mi in body.tris:
        r, is_paint, color = tinfo[mi]
        tname = body.mats[mi][0]
        glass = ("glass" in tname) or ("window" in tname) or color[3] < 255
        V, U, R, C, F, T = bodyset[glass]
        idx = []
        for v in (a, c, b):
            key = (v, mi)
            n = vmap.get(key)
            if n is None:
                n = vmap[key] = (glass, len(V))
                gx, gy, gz = body.verts[v]
                V.append((gx, gz - ground, gy))
                U.append(body.uvs[v])
                if is_paint:
                    R.append((-1.0, 0.0, 0.0, 0.0)); C.append((paint[0], paint[1], paint[2], 255)); F.append(1)
                elif r is None:
                    R.append((0.0, 0.0, 0.0, 0.0)); C.append((color[0], color[1], color[2], color[3])); F.append(5 if glass else 0)
                else:
                    R.append(r); C.append((255, 255, 255, color[3] if glass else 255)); F.append(5 if glass else (7 if False else 0))
            idx.append(n[1])
        T.append(tuple(idx))
    V, U, R, C, F, T = bodyset[False]
    pk.add_mesh(ROLE_BODY, V, U, R, C, F, T, normals=vertex_normals(V, T))
    V, U, R, C, F, T = bodyset[True]
    if T:
        pk.add_mesh(ROLE_GLASS, V, U, R, C, F, T, normals=vertex_normals(V, T))
    # wheels: hub-local meshes at the mount; left wheels are mirrored; stored inside out
    wr = {}
    for t, _c in wm.mats:
        pass
    for wi, hub in enumerate(hubs):
        left = wi in (0, 2)
        V, U, R, C, F, T = [], [], [], [], [], []
        vmap = {}
        for a, b, c, mi in wm.tris:
            tname, color = wm.mats[mi]
            idx = []
            for v in (a, b, c):                                  # inside-out: the unreversed order of the (already reflected) mapping
                n = vmap.get((v, mi))
                if n is None:
                    n = vmap[(v, mi)] = len(V)
                    gx, gy, gz = wm.verts[v]
                    sx = -1.0 if left else 1.0                  # rim axis mirrored for the left side
                    V.append((gx * wscale * sx, gz * wscale, gy * wscale))
                    U.append(wm.uvs[v])
                    wr_ = atlas.rects.get("w:" + tname) if levels and tname else None
                    if wr_ is None:
                        R.append((0.0, 0.0, 0.0, 0.0)); C.append((color[0], color[1], color[2], 255))
                    else:
                        R.append(wr_); C.append((255, 255, 255, 255))
                    F.append(6)
                idx.append(n)
            T.append(tuple(idx) if not left else (idx[0], idx[2], idx[1]))
        pk.add_mesh(ROLE_WHEEL, V, U, R, C, F, T, origin=(hub[0], hub[1] - ground, hub[2]), tag=wi, normals=vertex_normals(V, T))
    if levels:
        W, H = atlas.size
        pk.section(b"CATL", atlas_section(levels, W, H), len(levels))
    phys = car_phys(h, row, hubs, ground, rad, wwid)
    pk.section(b"PHYS", struct.pack("<%df" % PHYS_COUNT, *phys), PHYS_COUNT)
    js = json.dumps({"schema": "common/vehicle-spec", "id": name, "name": row["game_name"], "handling": h, "ide": {k: v for k, v in row.items()},
                     "wheels_unity": [[p[0], p[1] - ground, p[2]] for p in hubs], "tyre_radius": rad, "tyre_width": wwid}, separators=(",", ":")).encode()
    pk.section(b"GTAV", js, len(js))
    data = pk.to_bytes()
    with open(out, "wb") as fh:
        fh.write(data)
    return dict(size=len(data), tris=len(body.tris), verts=len(body.verts), mass=h["mass_kg"], radius=rad)


def car_phys(h, row, hubs, ground, rad, wwid):
    """72 floats (tools/nfsu2_pack.py P_*): the GTA handling row mapped onto the NFSU2 physics record"""
    P = [0.0] * PHYS_COUNT
    m, L, W, Hh = h["mass_kg"], h["length_m"], h["width_m"], h["height_m"]
    P[0], P[1], P[2], P[3], P[4] = 1.0, m, L, W, Hh
    P[5], P[6], P[7] = m / 12 * (W * W + Hh * Hh), m / 12 * (L * L + W * W), m / 12 * (L * L + Hh * Hh)
    idle, red = 900.0, 6500.0
    P[8], P[9], P[10] = idle, red, red * 1.04
    gears = max(1, min(6, int(h["gears"])))
    vmax = max(5.0, h["max_speed_kmh"] / 3.6)
    final = 3.4
    w_red = red * 2 * math.pi / 60.0
    top = w_red * rad / (vmax * final)
    first = top * (3.3 if gears > 1 else 1.0)
    ratios = [first * (top / first) ** (i / (gears - 1)) if gears > 1 else top for i in range(gears)]
    acc = max(1.0, h["engine_acceleration_mps2"])
    tpeak = acc * m * rad / (ratios[0] * final * 0.85)
    shape = (0.62, 0.75, 0.88, 0.97, 1.0, 0.98, 0.92, 0.84, 0.74)
    for i, s in enumerate(shape):
        P[11 + i] = tpeak * s
        P[20 + i] = idle + (red - idle) * i / 8.0
    P[29], P[30], P[31] = float(gears), final, -ratios[0] * 0.9
    for i, r in enumerate(ratios):
        P[32 + i] = r
    for i, hb in enumerate(hubs):
        P[38 + i * 4: 38 + i * 4 + 4] = [hb[0], hb[2], hb[1] - ground, rad] if False else [hb[0], hb[1] - ground, hb[2], rad]
        P[54 + i] = wwid
    for i in range(9):
        P[58 + i] = tpeak * 0.12 * (0.4 + 0.6 * i / 8.0)
    cd = 0.5 * 1.2 * 0.36 * W * Hh * 0.85
    P[67] = cd
    P[68] = P[69] = 1.4 + 0.4 * min(2.0, max(0.5, h["suspension_force"]))
    P[70] = {"F": 0.0, "R": 1.0, "4": 2.0}.get(str(h["drive"]).upper(), -1.0)
    P[71] = (h["com_z_m"] + (Hh * 0.5)) if False else max(0.2, Hh * 0.25 + h["com_z_m"])
    return P


# ---------------------------------------------------------------------------------------------------------------- check / main
def check(path):
    d = open(path, "rb").read()
    if d[:1] == b"{":
        j = json.loads(d.decode("utf-8"))
        if j.get("format") == "gtavc-ped-vat":
            from gta_rw.ped_vat import validate
            validate(j)
            return "%s: %d vertices, %d VAT clips" % (j["spec"], j["vertex_count"], len(j["clips"]))
        if j.get("format") == "gtavc-wanted":
            return "wanted data v%d, %d generators" % (j["version"], len(j["car_generators"]))
        return "%s version %s" % (j["format"], j.get("version")) if "tiles" not in j else "city index %d tiles" % len(j["tiles"])
    if d[:4] != b"GSN1":
        raise SystemExit("not GSN1")
    ver, kind, n, off = struct.unpack_from("<4i", d, 4)
    if kind in (9, 10):
        hud.validate(d)
    tags = {}
    for i in range(n):
        tag, o, s, c = struct.unpack_from("<4s3i", d, 32 + 16 * i)
        if o + s > len(d) or o % 4:
            raise SystemExit("bad section " + tag.decode())
        tags[tag.decode().strip()] = (o, s, c)
    if "GTC2" in tags:
        gtavc_car.validate(d)
    return "GSN1 kind %d, %d sections: %s, %d bytes" % (kind, n, ", ".join("%s:%d" % (k, v[2]) for k, v in tags.items()), len(d))


def build_sidejobs(inst, out):
    """gtavc.sidejobs.a: the side-job data (schema gtavc-side-jobs-1, docs/gtavc_side_jobs.md) from main.scm + american.gxt of the player's install"""
    from gta_rw import side_jobs
    result = side_jobs.extract(inst.read("data", "main.scm"), inst.read("TEXT", "american.gxt"))
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, separators=(",", ":"))
    return dict(size=os.path.getsize(out), jobs=len(result["jobs"]), rampages=len(result["rampages"]), stunts=len(result["stunts"]))


def build_sidejobs2(inst, out):
    """gtavc.sidejobs.b: structured side-job rules (schema gtavc-side-jobs-2, docs/gtavc/sidejobs_golden.md) from main.scm + american.gxt + navig.zon of the
    player's install. A separate document: gtavc.sidejobs.a (build_sidejobs) is not touched and keeps its bytes and its cache key."""
    from gta_rw import side_jobs_v2
    result = side_jobs_v2.extract_v2(inst.read("data", "main.scm"), inst.read("TEXT", "american.gxt"), inst.read("data", "navig.zon").decode("latin1"))
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, separators=(",", ":"))
    return dict(size=os.path.getsize(out), schema=result["schema"], pending=len(result["pending"]))


def build_loot(inst, kind, ident, out):
    import gtavc_loot_pack
    return gtavc_loot_pack.build(sys.modules[__name__], inst, kind, ident, out)


def batch(argv):
    """batch --game-root R --list FILE: lines 'kind<TAB>ident<TAB>out'. ONE process: the IMG / IDE / IPL indexes are read once, textures and models are shared
    between the items. Prints '@done <ident> <size>' / '@fail <ident> <message>' per item and exits 0 (a failed item does not stop the others)."""
    opts = {argv[i]: argv[i + 1] for i in range(0, len(argv) - 1, 2) if argv[i].startswith("--")}
    inst = Install(opts["--game-root"])
    with open(opts["--list"], encoding="utf-8") as fh:
        items = [ln.rstrip("\r\n").split("\t") for ln in fh if ln.strip()]
    scene = None
    ctx = {}
    for n, (kind, ident, out) in enumerate(items):
        result_id = "%s.%s" % (kind, ident)               # universal: kinds that share the ident "a" must not satisfy each other
        try:
            if kind in ("night", "nighttile"):
                scene = scene or Scene(inst)
                r = rwnight.write(inst, scene, kind, ident, out)
            elif kind == "radioinfo":
                if ident != "a":
                    raise RuntimeError("radioinfo requires ident a")
                from gta_rw.radio import build
                r = build(inst, out)
            elif kind in ("hud", "radar"):
                r = hud.build(inst, kind, ident, out, write_gsn)
            elif kind == "sidejobs":
                r = build_sidejobs2(inst, out) if ident == "b" else build_sidejobs(inst, out)
            elif kind == "wanted":
                from gta_rw.wanted import build
                r = build(inst, out)
            elif kind in ("weapons", "pickups"):
                r = build_loot(inst, kind, ident, out)
            elif kind in ("paths", "pop", "ped", "ped2"):
                r = ambient.write(inst, kind, ident, out)
            elif kind == "paths2":
                r = build_paths2(inst, out)
            elif kind == "water":
                r = build_water(inst, out)
            elif kind == "car2":
                r = gtavc_car.build(inst, ident, out)
            elif kind == "car":
                r = build_car(inst, ident, out)
            else:
                scene = scene or Scene(inst)
                r = build_city(inst, scene, out) if kind == "city" else build_city2(inst, scene, out) if kind == "city2" else build_citylod(inst, scene, out, ctx) if kind == "citylod" else build_tile(inst, scene, ident, out, ctx, v2=(kind == "tile2"), v3=(kind == "tile3"))
            print("@done %s %d" % (result_id, r["size"]), flush=True)
        except SystemExit as e:
            print("@fail %s %s" % (result_id, e), flush=True)
        except Exception as e:                           # noqa: BLE001
            print("@fail %s %s: %s" % (result_id, type(e).__name__, e), flush=True)
        progress("batch", n + 1, len(items))
    return 0


def main(argv):
    if "--version" in argv:
        print(VERSION)
        return 0
    if len(argv) >= 2 and argv[0] == "check":
        print(check(argv[1]))
        return 0
    if argv and argv[0] == "batch":
        return batch(argv[1:])
    if len(argv) < 3 or argv[0] != "build":
        print(__doc__)
        return 2
    kind, ident = argv[1], argv[2].lower()
    opts = {argv[i]: argv[i + 1] for i in range(3, len(argv) - 1, 2) if argv[i].startswith("--")}
    root, out = opts.get("--game-root"), opts.get("--out")
    if not root or not out:
        print("needs --game-root and --out")
        return 2
    inst = Install(root)
    t0 = time.time()
    if kind in ("night", "nighttile"):
        r = rwnight.write(inst, Scene(inst), kind, ident, out)
    elif kind == "radioinfo":
        if ident != "a":
            raise SystemExit("radioinfo requires ident a")
        from gta_rw.radio import build
        r = build(inst, out)
    elif kind in ("hud", "radar"):
        r = hud.build(inst, kind, ident, out, write_gsn)
    elif kind == "sidejobs":
        r = build_sidejobs2(inst, out) if ident == "b" else build_sidejobs(inst, out)
    elif kind == "wanted":
        from gta_rw.wanted import build
        r = build(inst, out)
    elif kind in ("weapons", "pickups"):
        r = build_loot(inst, kind, ident, out)
    elif kind in ("paths", "pop", "ped", "ped2"):
        r = ambient.write(inst, kind, ident, out)
    elif kind == "paths2":
        r = build_paths2(inst, out)
    elif kind == "water":
        r = build_water(inst, out)
    elif kind == "car2":
        r = gtavc_car.build(inst, ident, out)
    elif kind == "car":
        r = build_car(inst, ident, out)
    else:
        print("@plan scene 1")
        scene = Scene(inst)
        if kind == "city":
            r = build_city(inst, scene, out)
        elif kind == "city2":
            r = build_city2(inst, scene, out)
        elif kind == "citylod":
            r = build_citylod(inst, scene, out)
        elif kind in ("tile", "tile2", "tile3"):
            r = build_tile(inst, scene, ident, out, v2=(kind == "tile2"), v3=(kind == "tile3"))
        else:
            print("unknown kind", kind)
            return 2
    r["seconds"] = round(time.time() - t0, 2)
    print(json.dumps(r))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
