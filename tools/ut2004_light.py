"""UT2004 lighting bake for the GSVR converter (stdlib only, UE units / UE axes in, nothing of the game stored).
The shipped lightmaps are not read (format not documented in the probe); instead the converter lights the level itself from the level's own Light actors:
  point lights (LightBrightness / LightRadius x 25 uu / hue + saturation, linear falloff, N.L unless LightEffect = LE_NonIncidence), the Sunlight actor (directional),
  zone ambient; shadows = ray test against the BSP triangles (uniform grid, Moller-Trumbore).
Outputs: a BSP lightmap atlas (planar rect per face, UV1) and per-vertex colours for static meshes / terrain. Pack side: ut2004_pack.py (LMAP section, F_VCOL).
Constants K_* are tuning knobs (visual calibration in ClientSim)."""
import math

K_POINT = 1.6            # point light intensity scale (brightness / 255 x K)
K_SUN = 2.2
AMBIENT_MIN = 0.14       # never pitch black
LE_NONINCIDENCE = 13
LE_SUNLIGHT = 19
SUN_SHADOW_EPSILON_UU = 1.0  # fixed fallback bias; exact UnrealEd ray tolerance is not documented here
RANGE_UU = 25.0          # LightRadius -> uu


def _sub(a, b): return (a[0] - b[0], a[1] - b[1], a[2] - b[2])
def _dot(a, b): return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]
def _cross(a, b): return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])
def _norm(a):
    l = math.sqrt(_dot(a, a)) or 1.0
    return (a[0] / l, a[1] / l, a[2] / l)


def hsv_rgb(h, s, v):
    h = (h % 360.0) / 60.0; i = int(h); f = h - i
    p, q, t = v * (1 - s), v * (1 - s * f), v * (1 - s * (1 - f))
    return [(v, t, p), (q, v, p), (p, v, t), (p, q, v), (t, p, v), (v, p, q)][i % 6]


class Occluder:
    """triangle soup in a uniform grid; blocked(p, q) = does the open segment p-q hit a triangle"""
    def __init__(self, tris, cell=640.0):
        self.cell = cell
        self.tris = []
        self.grid = {}
        c = cell
        for (a, b, d) in tris:
            e1, e2 = _sub(b, a), _sub(d, a)
            ti = len(self.tris)
            self.tris.append((a[0], a[1], a[2], e1[0], e1[1], e1[2], e2[0], e2[1], e2[2]))
            lo = [min(a[k], b[k], d[k]) for k in range(3)]; hi = [max(a[k], b[k], d[k]) for k in range(3)]
            for ix in range(int(math.floor(lo[0] / c)), int(math.floor(hi[0] / c)) + 1):
                for iy in range(int(math.floor(lo[1] / c)), int(math.floor(hi[1] / c)) + 1):
                    for iz in range(int(math.floor(lo[2] / c)), int(math.floor(hi[2] / c)) + 1):
                        self.grid.setdefault((ix, iy, iz), []).append(ti)

    def blocked(self, p, q, epsilon_uu=None):
        """Optional endpoint tolerance in uu; default retains legacy point-light bias."""
        c = self.cell
        dx, dy, dz = q[0] - p[0], q[1] - p[1], q[2] - p[2]
        t_min, t_max = 0.002, 0.998
        if epsilon_uu is not None:
            length = math.sqrt(dx * dx + dy * dy + dz * dz)
            if length <= 2.0 * epsilon_uu:
                return False
            t_min = epsilon_uu / length
            t_max = 1.0 - t_min
        grid, tris = self.grid, self.tris
        ix, iy, iz = int(math.floor(p[0] / c)), int(math.floor(p[1] / c)), int(math.floor(p[2] / c))
        ex, ey, ez = int(math.floor(q[0] / c)), int(math.floor(q[1] / c)), int(math.floor(q[2] / c))
        sx = 1 if dx > 0 else -1; sy = 1 if dy > 0 else -1; sz = 1 if dz > 0 else -1
        INF = 1e30
        tdx = abs(c / dx) if dx else INF; tdy = abs(c / dy) if dy else INF; tdz = abs(c / dz) if dz else INF
        tx = ((ix + (1 if sx > 0 else 0)) * c - p[0]) / dx if dx else INF
        ty = ((iy + (1 if sy > 0 else 0)) * c - p[1]) / dy if dy else INF
        tz = ((iz + (1 if sz > 0 else 0)) * c - p[2]) / dz if dz else INF
        seen = set()
        for _ in range(4096):
            lst = grid.get((ix, iy, iz))
            if lst:
                for ti in lst:
                    if ti in seen:
                        continue
                    seen.add(ti)
                    ax, ay, az, e1x, e1y, e1z, e2x, e2y, e2z = tris[ti]
                    # Moller-Trumbore: origin p, direction d (t in 0..1 over the segment)
                    px, py, pz = dy * e2z - dz * e2y, dz * e2x - dx * e2z, dx * e2y - dy * e2x
                    det = e1x * px + e1y * py + e1z * pz
                    if -1e-9 < det < 1e-9:
                        continue
                    inv = 1.0 / det
                    tx0, ty0, tz0 = p[0] - ax, p[1] - ay, p[2] - az
                    u = (tx0 * px + ty0 * py + tz0 * pz) * inv
                    if u < 0.0 or u > 1.0:
                        continue
                    qx, qy, qz = ty0 * e1z - tz0 * e1y, tz0 * e1x - tx0 * e1z, tx0 * e1y - ty0 * e1x
                    v = (dx * qx + dy * qy + dz * qz) * inv
                    if v < 0.0 or u + v > 1.0:
                        continue
                    t = (e2x * qx + e2y * qy + e2z * qz) * inv
                    if t_min < t < t_max:
                        return True
            if ix == ex and iy == ey and iz == ez:
                return False
            if tx < ty and tx < tz:
                ix += sx; tx += tdx
            elif ty < tz:
                iy += sy; ty += tdy
            else:
                iz += sz; tz += tdz
        return False


def collect_lights(acts):
    """actors -> (point lights [dict(pos, rad, rgb, k, nonin)], sun dict(dir_to_light, rgb, k) or None)"""
    pts, sun = [], None
    for a in acts:
        c, d = a["cls"], a["d"]
        if not (c == "Light" or c.endswith("Light") or c == "Sunlight"):
            continue
        if d.get("bHidden") is True and c != "Sunlight":
            pass
        br = d.get("LightBrightness", 64.0)
        br = float(br) if isinstance(br, (int, float)) else 64.0
        if br <= 0:
            continue
        hue = float(d.get("LightHue", 0)) / 255.0 * 360.0
        sat = 1.0 - float(d.get("LightSaturation", 255)) / 255.0
        rgb = hsv_rgb(hue, sat, 1.0)
        eff = d.get("LightEffect")
        if c == "Sunlight" or eff == LE_SUNLIGHT:
            pitch, yaw = a["rot"][0] * math.tau / 65536.0, a["rot"][1] * math.tau / 65536.0
            fwd = (math.cos(yaw) * math.cos(pitch), math.sin(yaw) * math.cos(pitch), math.sin(pitch))
            sun = dict(to=(-fwd[0], -fwd[1], -fwd[2]), rgb=rgb, k=br / 255.0 * K_SUN)
            continue
        rad = d.get("LightRadius", 64.0)
        rad = float(rad) if isinstance(rad, (int, float)) else 64.0
        R = max(32.0, (rad + 1.0) * RANGE_UU)
        pts.append(dict(pos=tuple(a["loc"]), rad=R, rgb=rgb, k=br / 255.0 * K_POINT, nonin=(eff == LE_NONINCIDENCE)))
    return pts, sun


def zone_ambient(acts):
    """mean AmbientBrightness / hue of the normal zones -> rgb (AMBIENT_MIN floor)"""
    tot, n, hue, sat = 0.0, 0, 0.0, 0.0
    for a in acts:
        if a["cls"] in ("ZoneInfo",) or a["cls"].endswith("ZoneInfo") and a["cls"] != "SkyZoneInfo":
            d = a["d"]
            b = d.get("AmbientBrightness", 0)
            tot += float(b) if isinstance(b, (int, float)) else 0.0; n += 1
            hue += float(d.get("AmbientHue", 0) or 0); sat += float(d.get("AmbientSaturation", 0) or 0)
    if n == 0:
        return (AMBIENT_MIN,) * 3
    b = tot / n / 255.0
    c = hsv_rgb(hue / n / 255.0 * 360.0, 1.0 - sat / n / 255.0, 1.0)
    v = max(AMBIENT_MIN, b)
    return (c[0] * v, c[1] * v, c[2] * v)


class Lighter:
    def __init__(self, lights, sun, ambient, occ=None):
        self.lights, self.sun, self.amb, self.occ = lights, sun, ambient, occ

    def near(self, centre, radius):
        """point lights that can reach a sphere (centre, radius)"""
        out = []
        for L in self.lights:
            d = math.sqrt((L["pos"][0] - centre[0]) ** 2 + (L["pos"][1] - centre[1]) ** 2 + (L["pos"][2] - centre[2]) ** 2)
            if d < L["rad"] + radius:
                out.append(L)
        return out

    def at(self, p, n, cand, shadows=True, off=4.0):
        """light at point p (UE units), unit normal n (None = omni: no N.L, half weight) -> [r, g, b] (1.0 = texture unchanged)"""
        r, g, b = self.amb
        o = (p[0] + n[0] * off, p[1] + n[1] * off, p[2] + n[2] * off) if n else p
        occ = self.occ if shadows else None
        for L in cand:
            lp = L["pos"]
            dx, dy, dz = lp[0] - o[0], lp[1] - o[1], lp[2] - o[2]
            d2 = dx * dx + dy * dy + dz * dz
            R = L["rad"]
            if d2 >= R * R:
                continue
            d = math.sqrt(d2) or 1e-3
            att = 1.0 - d / R
            if n is None:
                w = 0.6
            elif L["nonin"]:
                w = 1.0 if (n[0] * dx + n[1] * dy + n[2] * dz) > -0.2 * d else 0.0
            else:
                w = (n[0] * dx + n[1] * dy + n[2] * dz) / d
            if w <= 0.0:
                continue
            e = L["k"] * att * w
            if e < 0.01:
                continue
            if occ is not None and occ.blocked(o, lp):
                continue
            c = L["rgb"]
            r += c[0] * e; g += c[1] * e; b += c[2] * e
        s = self.sun
        if s is not None:
            w = (n[0] * s["to"][0] + n[1] * s["to"][1] + n[2] * s["to"][2]) if n else 0.5
            if w > 0.0:
                far = (o[0] + s["to"][0] * 40000.0, o[1] + s["to"][1] * 40000.0, o[2] + s["to"][2] * 40000.0)
                if not (occ is not None and occ.blocked(o, far, epsilon_uu=SUN_SHADOW_EPSILON_UU)):
                    e = s["k"] * w
                    c = s["rgb"]
                    r += c[0] * e; g += c[1] * e; b += c[2] * e
        return [min(1.0, r), min(1.0, g), min(1.0, b)]


# ---------------------------------------------------------------- BSP lightmap atlas
def _basis(n):
    h = (0.0, 0.0, 1.0) if abs(n[2]) < 0.9 else (1.0, 0.0, 0.0)
    t = _norm(_cross(n, h))
    return t, _cross(n, t)


class Atlas:
    """shelf packer"""
    def __init__(self, w, h):
        self.w, self.h = w, h
        self.x = self.y = self.rowh = 0

    def put(self, w, h):
        if self.x + w > self.w:
            self.x = 0; self.y += self.rowh; self.rowh = 0
        if self.y + h > self.h:
            return None
        pos = (self.x, self.y)
        self.x += w; self.rowh = max(self.rowh, h)
        return pos


def plan_rects(faces, texel, maxdim=2048, max_rect=96):
    """per face: planar basis + rect size (texels, 1 texel border each side); returns (plans, atlas size) or None when the atlas overflows"""
    plans = []
    for f in faces:
        pl = f["plane"]
        n = _norm((pl[0], pl[1], pl[2]))
        t, bb = _basis(n)
        ss = [_dot(p, t) for p in f["pts"]]; tt = [_dot(p, bb) for p in f["pts"]]
        smin, tmin = min(ss), min(tt)
        ex, ey = max(ss) - smin, max(tt) - tmin
        tx = texel
        while math.ceil(ex / tx) + 2 > max_rect or math.ceil(ey / tx) + 2 > max_rect:
            tx *= 1.25
        plans.append(dict(n=n, t=t, b=bb, smin=smin, tmin=tmin, tx=tx, w=int(math.ceil(ex / tx)) + 2, h=int(math.ceil(ey / tx)) + 2, ss=ss, tt=tt))
    order = sorted(range(len(plans)), key=lambda i: -plans[i]["h"])
    for aw in (1024, 2048):
        for ah in (1024, 2048):
            if aw > maxdim or ah > maxdim:
                continue
            at = Atlas(aw, ah)
            ok = True
            for i in order:
                pos = at.put(plans[i]["w"], plans[i]["h"])
                if pos is None:
                    ok = False; break
                plans[i]["x"], plans[i]["y"] = pos
            if ok:
                return plans, (aw, ah)
    return None


def _inside(poly2, s, t, tol):
    """convex polygon (list of (s, t)), point inside with tolerance tol (uu, positive = grow)"""
    sign = 0
    n = len(poly2)
    for i in range(n):
        a, b = poly2[i], poly2[(i + 1) % n]
        ex, ey = b[0] - a[0], b[1] - a[1]
        l = math.sqrt(ex * ex + ey * ey)
        if l < 1e-6:
            continue
        cr = (ex * (t - a[1]) - ey * (s - a[0])) / l
        if sign == 0:
            if abs(cr) > 1e-9:
                sign = 1 if cr > 0 else -1
        elif sign * cr < -tol:
            return False
        if sign == 0:
            continue
    return True


def bake_atlas(faces, lighter, texel, progress=None):
    """faces (bsp_faces dicts) -> (width, height, rgba bytes row 0 = v 0, per face uv1 list aligned to f['pts'], stats) ; None when nothing fits"""
    texel_try = texel
    for _ in range(8):
        r = plan_rects(faces, texel_try)
        if r is not None:
            break
        texel_try *= 1.3
    else:
        return None
    plans, (aw, ah) = r
    img = bytearray(b"\x00\x00\x00\xff" * (aw * ah))
    uv1 = []
    lit = 0
    for fi, (f, P) in enumerate(zip(faces, plans)):
        if progress and fi % 100 == 0:
            progress(fi, len(faces))
        poly2 = list(zip(P["ss"], P["tt"]))
        cx = sum(p[0] for p in f["pts"]) / len(f["pts"]); cy = sum(p[1] for p in f["pts"]) / len(f["pts"]); cz = sum(p[2] for p in f["pts"]) / len(f["pts"])
        rad = max(math.sqrt((p[0] - cx) ** 2 + (p[1] - cy) ** 2 + (p[2] - cz) ** 2) for p in f["pts"])
        cand = lighter.near((cx, cy, cz), rad)
        # light front side only (one-sided planes): candidates in front of the plane
        w, h, tx = P["w"], P["h"], P["tx"]
        vals = [None] * (w * h)
        n, T, B = P["n"], P["t"], P["b"]
        d0 = _dot(n, f["pts"][0])
        # texel (i, j), centre at s = smin + (i - 0.5) tx
        for j in range(h):
            for i in range(w):
                s = P["smin"] + (i - 0.5) * tx; t = P["tmin"] + (j - 0.5) * tx
                if not _inside(poly2, s, t, 0.25 * tx):
                    continue
                pos = (T[0] * s + B[0] * t + n[0] * d0, T[1] * s + B[1] * t + n[1] * d0, T[2] * s + B[2] * t + n[2] * d0)
                vals[j * w + i] = lighter.at(pos, n, cand)
        # dilate into invalid texels (2 passes), then fall back to the polygon centre
        if all(v is None for v in vals):
            vals = [lighter.at((cx, cy, cz), n, cand)] * (w * h)
        for _ in range(3):
            nv = list(vals)
            for j in range(h):
                for i in range(w):
                    if vals[j * w + i] is not None:
                        continue
                    acc = None; cnt = 0
                    for dj in (-1, 0, 1):
                        for di in (-1, 0, 1):
                            jj, ii = j + dj, i + di
                            if 0 <= jj < h and 0 <= ii < w and vals[jj * w + ii] is not None:
                                v = vals[jj * w + ii]
                                acc = list(v) if acc is None else [acc[0] + v[0], acc[1] + v[1], acc[2] + v[2]]; cnt += 1
                    if cnt:
                        nv[j * w + i] = [acc[0] / cnt, acc[1] / cnt, acc[2] / cnt]
            vals = nv
        for j in range(h):
            for i in range(w):
                v = vals[j * w + i] or (0.0, 0.0, 0.0)
                o = ((P["y"] + j) * aw + P["x"] + i) * 4
                img[o] = int(min(1.0, v[0]) * 255 + 0.5); img[o + 1] = int(min(1.0, v[1]) * 255 + 0.5); img[o + 2] = int(min(1.0, v[2]) * 255 + 0.5)
        lit += 1
        uv1.append([((P["x"] + 1 + (s_ - P["smin"]) / tx) / aw, (P["y"] + 1 + (t_ - P["tmin"]) / tx) / ah) for (s_, t_) in poly2])
    return aw, ah, bytes(img), uv1, dict(texel=round(texel_try, 1), faces=lit, atlas=[aw, ah])


# ---------------------------------------------------------------- vertex-light density for long faces
def subdivide(mesh, max_edge, max_tris=4000):
    """mesh dict(v, n, uv, col, subs) in Unity metres: split triangles whose longest edge exceeds max_edge (midpoint split, attributes interpolated, normals renormalised) so the per-vertex
    light bake sees gradients across big flat faces (girders, pillars). The limit is raised until the mesh stays under max_tris triangles. -> new mesh dict (input untouched)."""
    ntri = sum(len(s) for s in mesh["subs"]) // 3
    if ntri == 0:
        return mesh

    def run(limit):
        v, n, uv = list(mesh["v"]), list(mesh["n"]), list(mesh["uv"])
        mid = {}

        def middle(a, b):
            k = (a, b) if a < b else (b, a)
            r = mid.get(k)
            if r is None:
                r = mid[k] = len(v)
                v.append(tuple((v[a][i] + v[b][i]) * 0.5 for i in range(3)))
                nn = tuple(n[a][i] + n[b][i] for i in range(3))
                l = math.sqrt(_dot(nn, nn)) or 1.0
                n.append((nn[0] / l, nn[1] / l, nn[2] / l))
                uv.append(((uv[a][0] + uv[b][0]) * 0.5, (uv[a][1] + uv[b][1]) * 0.5))
            return r

        def d2(a, b):
            return (v[a][0] - v[b][0]) ** 2 + (v[a][1] - v[b][1]) ** 2 + (v[a][2] - v[b][2]) ** 2
        lim2 = limit * limit
        subs = []
        total = 0
        for tris in mesh["subs"]:
            out = []
            stack = [tuple(tris[i:i + 3]) for i in range(0, len(tris), 3)]
            while stack:
                a, b, c = stack.pop()
                e = ((d2(a, b), 0), (d2(b, c), 1), (d2(c, a), 2))
                m = max(e)
                if m[0] <= lim2 or total > max_tris * 3:
                    out += [a, b, c]
                    continue
                if m[1] == 0:
                    x = middle(a, b); stack += [(a, x, c), (x, b, c)]
                elif m[1] == 1:
                    x = middle(b, c); stack += [(a, b, x), (a, x, c)]
                else:
                    x = middle(c, a); stack += [(a, b, x), (x, b, c)]
                total += 1
            subs.append(out)
        return dict(mesh, v=v, n=n, uv=uv, subs=subs), sum(len(s) for s in subs) // 3
    limit = max_edge
    for _ in range(6):
        out, nt = run(limit)
        if nt <= max_tris:
            return out
        limit *= 1.6
    return mesh
