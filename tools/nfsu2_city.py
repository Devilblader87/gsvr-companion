#!/usr/bin/env python3
"""NFSU2 open city (Bayview, region L4RA) planner: road graph, streaming tiles, traffic routes. Python 3 stdlib only (vendored into the GSVR companion).
BYOG: reads the player's OWN install, writes only derived data to --out.

  nfsu2_city.py plan  --game-root <install> [--region a] [--out city.gsc] [--tile 500] [--json plan.json]   build the GSC1 city index
  nfsu2_city.py check city.gsc [--json]                                                          validate + summary
  nfsu2_city.py sim   city.gsc [--cars 24] [--seconds 120]                                       reference traffic simulation (metrics)

What it derives (docs/city.md):
 * ROAD GRAPH: every event route of the region (ROUTESL4RA/Paths<ev>.bin, 61 files = the game's own road centre lines) is snapped (SNAP m) into ONE
   graph (A: ~2.8 k nodes, ~3 k edges, ~100 km of road, ~370 junctions). z = height of the drivable collision surface under the node.
 * TILES: the graph is cut by a square grid (TILE m). Every connected piece of a grid cell becomes a streaming tile. A tile is built into an ordinary
   GSN1 track pack by nfsu2_pack.build_track(route=<closed walk over the tile's edges>, origin=<city origin>) so all tiles share ONE coordinate frame
   (Unity metres, recentred on the city origin) and the loader only places packs, no per-tile offsets. The index carries each tile's box, adjacency and
   a size estimate so the loader can keep <= LOAD_MAX tiles resident (VRChat perf limit) and prefetch along the player's heading.
 * TRAFFIC: directed loop routes over the graph (right-hand traffic, lane offset), straight-through preference at junctions, deterministic (seed).
   NOTE: the game's own traffic spawn data is NOT decoded yet (docs/city.md "open"); the routes use the original road centre lines only.

── GSC1 layout ── little endian, same directory scheme as GSN1: header 32 B: char[4] "GSC1", i32 1, i32 kind 10, i32 N, i32 dirOffset 32, 3 x 0;
 directory N x {char[4] tag, i32 offset, i32 size, i32 count}; unknown tags are skipped.
 NAME  utf-8 "<region>\\n<info>"
 CITY  f32 16: [0..2] city origin NFS world (x, y, z) [3] tile size [4] margin [5] snap [6] lane offset [7] load radius [8] tiles [9] nodes [10] edges
       [11] routes [12] road km [13] LOAD_MAX [14..15] 0
 NODE  n x f32 4: x, y, z (Unity, recentred on the city origin), degree
 EDGE  m x i32 4: a, b, tile index (-1 none), length cm
 TILE  t x 40 B '<ii4f2f2i': i32 id (= tile index), i32 0, f32 box minx, minz, maxx, maxz (Unity, margin included),
       f32 road length m, f32 estimated pack KB, i32 neighbour count, i32 neighbour offset (into TNBR)
 TNBR  i32 neighbour tile indices
 TRFC  routes: i32 R, then per route i32 nodeCount, f32 length m, then nodeCount x f32 4 (x, y, z, heading rad: Unity, lane offset applied)
 SECT  s x f32 6: section id, minx, minz, maxx, maxz (Unity), tile count touching it
"""
import array, math, os, struct, sys, glob, json, random
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import trackdata, nfsu2_cache

VERSION = "nfsu2city-1"
SNAP = 8.0
TILE = 500.0
MARGIN = 80.0
LANE = 2.4            # lane centre offset from the road centre line (m), right-hand traffic
LOAD_MAX = 3          # tiles resident at once (current + 2 neighbours)
EST_BYTES_PER_INST = 13400  # fit on 4 real tile builds (2026-11-30, max_px 128, far 250 m): 378 inst 9.5 MB, 445 10.6, 604 13.6, 1016 17.9 -> ~4.6 MB + 13 KB per instance (+-10 %)
EST_BASE = 4600 * 1024      # atlas + sky + marker floor of one tile pack
TILE_MAX_KB = 13 * 1024     # a tile is split when its pack would exceed this (3 resident tiles ~ 40 MB of the 100 MB pack limit)
LOAD_RADIUS = 450.0


# ------------------------------------------------------------------ road graph
class Graph:
    """nodes [(x, y)] (NFS world, metres), adj {i: set(j)}; edges = sorted pairs. Built by snapping the route nodes of all events."""
    def __init__(self, snap=SNAP):
        self.snap = snap; self.nodes = []; self.grid = {}; self.adj = {}

    def node(self, p):
        s = self.snap; cx, cy = int(math.floor(p[0] / s)), int(math.floor(p[1] / s)); best = None
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for i in self.grid.get((cx + dx, cy + dy), ()):
                    d = math.hypot(self.nodes[i][0] - p[0], self.nodes[i][1] - p[1])
                    if d <= s and (best is None or d < best[0]): best = (d, i)
        if best: return best[1]
        self.nodes.append((p[0], p[1])); i = len(self.nodes) - 1
        self.grid.setdefault((cx, cy), []).append(i); self.adj[i] = set(); return i

    def add_polyline(self, pts):
        ids = [self.node(p) for p in pts]
        for a, b in zip(ids, ids[1:]):
            if a != b: self.adj[a].add(b); self.adj[b].add(a)

    def edges(self):
        return sorted((a, b) for a, s in self.adj.items() for b in s if a < b)

    def length(self, a, b):
        return math.hypot(self.nodes[a][0] - self.nodes[b][0], self.nodes[a][1] - self.nodes[b][1])


def load_graph(root, reg, snap=SNAP):
    """all ROUTESL4R<reg>/Paths*.bin -> Graph. Segments of one file are NOT joined to each other here (the snapping does it where they touch)."""
    g = Graph(snap)
    d = None
    for base in ('TRACKS', 'tracks', 'Tracks'):
        c = os.path.join(root, base, 'ROUTESL4R' + reg.upper())
        if os.path.isdir(c): d = c; break
    if d is None: raise RuntimeError("no ROUTESL4R%s folder under %s" % (reg.upper(), root))
    files = sorted(glob.glob(os.path.join(d, 'Paths*.bin')))
    for f in files:
        for seg in trackdata.path_segments_buf(open(f, 'rb').read()):
            if len(seg) >= 2: g.add_polyline(seg)
    prune_stubs(g)
    return g, len(files)


def prune_stubs(g, min_len=0.0):
    """drop isolated 2-node specks (< 3 nodes in their component and < 30 m)."""
    seen = set()
    for s in list(g.adj):
        if s in seen: continue
        comp = [s]; seen.add(s); i = 0
        while i < len(comp):
            for j in g.adj[comp[i]]:
                if j not in seen: seen.add(j); comp.append(j)
            i += 1
        L = sum(g.length(a, b) for a in comp for b in g.adj[a] if a < b)
        if len(comp) < 3 and L < 30.0:
            for a in comp:
                for b in list(g.adj[a]): g.adj[b].discard(a)
                g.adj[a] = set()


def components(adj, nodes_subset=None):
    """connected components (lists of node ids) of adj restricted to nodes_subset (None = all)."""
    allowed = set(adj) if nodes_subset is None else set(nodes_subset)
    seen = set(); out = []
    for s in sorted(allowed):
        if s in seen or not adj.get(s): continue
        comp = [s]; seen.add(s); i = 0
        while i < len(comp):
            for j in adj[comp[i]]:
                if j in allowed and j not in seen: seen.add(j); comp.append(j)
            i += 1
        out.append(comp)
    return out


def closed_walk(adj, edge_set, start=None):
    """closed node walk that traverses EVERY edge of edge_set (set of sorted pairs, one connected piece) at least once: depth-first, tree edges are
    walked there and back, cycle edges are walked to the visited node and back. Used as the 'lap' of a tile (build_track needs a closed polyline;
    a walk has no bogus closing chord). -> [node ids], first == last is NOT repeated (the lap closes implicitly)."""
    nb = {}
    for a, b in edge_set: nb.setdefault(a, []).append(b); nb.setdefault(b, []).append(a)
    if not nb: return []
    start = min(nb) if start is None else start
    used = set(); walk = [start]; visited = {start}
    stack = [(start, iter(sorted(nb[start])))]
    while stack:
        u, it = stack[-1]
        for v in it:
            e = (min(u, v), max(u, v))
            if e in used: continue
            used.add(e); walk.append(v)
            if v in visited: walk.append(u)              # cycle edge: touch v, come back
            else:
                visited.add(v); stack.append((v, iter(sorted(nb[v]))))
            break
        else:
            stack.pop()
            if stack: walk.append(stack[-1][0])
    if len(walk) > 1 and walk[-1] == walk[0]: walk.pop()
    return walk


# ------------------------------------------------------------------ ground height
class GroundIndex:
    """spatial hash of the drivable (non-wall) collision quads; z(x, y, prev) like nfsu2_pack.node_z but local."""
    def __init__(self, quads, cell=32.0):
        import nfsu2_pack as P
        self.P = P; self.cell = cell; self.g = {}
        for f, q in quads:
            if P.is_wall(q): continue
            xs = [p[0] for p in q]; ys = [p[1] for p in q]
            for cx in range(int(min(xs) // cell), int(max(xs) // cell) + 1):
                for cy in range(int(min(ys) // cell), int(max(ys) // cell) + 1): self.g.setdefault((cx, cy), []).append((f, q))

    def z(self, x, y, prev=None):
        c = self.cell; cand = self.g.get((int(x // c), int(y // c)), [])
        if not cand:
            for r in (1, 2):
                for dx in range(-r, r + 1):
                    for dy in range(-r, r + 1): cand = cand + self.g.get((int(x // c) + dx, int(y // c) + dy), [])
                if cand: break
        return self.P.node_z(cand, x, y, prev) if cand else (prev if prev is not None else 0.0)


def graph_z(g, ground):
    """z per node: BFS from the first node so each node is resolved against its neighbour's z (bridges / ramps / double-deck roads pick the quad
    closest to the neighbour, like build_track does along the lap)."""
    z = {}
    for comp in components(g.adj):
        s = comp[0]; z[s] = ground.z(g.nodes[s][0], g.nodes[s][1], None); q = [s]; i = 0
        while i < len(q):
            u = q[i]; i += 1
            for v in sorted(g.adj[u]):
                if v not in z: z[v] = ground.z(g.nodes[v][0], g.nodes[v][1], z[u]); q.append(v)
    return z


# ------------------------------------------------------------------ tiles
def conv(x, y, z):
    """NFS (x fwd, y left, z up) -> Unity (-y, z, x), same as nfsu2_pack.conv."""
    return (-y, z, x)


def plan_tiles(g, tile=TILE, margin=MARGIN, inst_counter=None, origin=(0.0, 0.0), max_kb=TILE_MAX_KB, min_cell=100.0):
    """-> list of tile dicts {id, cell (size, cx, cy), edges [(a, b)], nodes, bbox (NFS xy incl. margin), road_m, est_kb, inst, nbr [tile idx]}.
    Cells cut the graph by edge midpoint; each connected piece of a cell is its own tile (< 60 m of road: dropped). A piece whose size estimate
    exceeds max_kb (dense downtown: L4RA 500 m cells reach 2,600 objects = 20+ MB) is re-cut with half the cell size, down to min_cell.
    inst_counter(x0, y0, x1, y1) -> scenery instances in a box (size estimate EST_BASE + n * EST_BYTES_PER_INST, calibrated on real tile builds)."""
    tiles = []

    def cut(edges, size):
        cells = {}
        for a, b in edges:
            mx = (g.nodes[a][0] + g.nodes[b][0]) / 2 - origin[0]; my = (g.nodes[a][1] + g.nodes[b][1]) / 2 - origin[1]
            cells.setdefault((int(math.floor(mx / size)), int(math.floor(my / size))), []).append((a, b))
        for cell in sorted(cells):
            eset = cells[cell]; adj = {}
            for a, b in eset: adj.setdefault(a, set()).add(b); adj.setdefault(b, set()).add(a)
            for k, comp in enumerate(components(adj)):
                cs = set(comp); ed = [(a, b) for a, b in eset if a in cs]
                road = sum(g.length(a, b) for a, b in ed)
                if road < 60.0: continue
                xs = [g.nodes[n][0] for n in comp]; ys = [g.nodes[n][1] for n in comp]
                bb = (min(xs) - margin, min(ys) - margin, max(xs) + margin, max(ys) + margin)
                n_inst = inst_counter(*bb) if inst_counter else int(road * 1.2)
                est = EST_BASE + n_inst * EST_BYTES_PER_INST
                if est > max_kb * 1024 and size / 2 >= min_cell and len(ed) > 1:
                    cut(ed, size / 2); continue
                tiles.append({'id': len(tiles), 'cell': (int(size), cell[0], cell[1]), 'k': k, 'edges': ed, 'nodes': sorted(cs), 'bbox': bb,
                              'road_m': road, 'est_kb': int(est // 1024), 'inst': n_inst, 'nbr': []})
    cut(g.edges(), tile)
    # adjacency: tiles that share a graph node or whose boxes overlap (margins touch -> geometry would be needed for a seamless view)
    by_node = {}
    for i, t in enumerate(tiles):
        for n in t['nodes']: by_node.setdefault(n, set()).add(i)
        for a, b in t['edges']: by_node.setdefault(b, set()).add(i)
    for i, t in enumerate(tiles):
        s = set()
        for n in t['nodes']: s |= by_node.get(n, set())
        for j, u in enumerate(tiles):
            if j == i: continue
            if t['bbox'][0] < u['bbox'][2] - 2 * margin and u['bbox'][0] < t['bbox'][2] - 2 * margin and t['bbox'][1] < u['bbox'][3] - 2 * margin \
                    and u['bbox'][1] < t['bbox'][3] - 2 * margin: s.add(j)       # real overlap of the road boxes (not only of the margins)
        s.discard(i); t['nbr'] = sorted(s)
    return tiles


def tile_route(g, tile):
    """the closed walk (NFS world xy list) a tile pack is built from."""
    walk = closed_walk({n: g.adj[n] & set(tile['nodes']) for n in tile['nodes']}, set((min(a, b), max(a, b)) for a, b in tile['edges']))
    return [g.nodes[n] for n in walk]


def residency(tiles, i, heading=None, pos=None, load_max=LOAD_MAX):
    """which tiles stay loaded while the player is in tile i: i + the load_max-1 neighbours closest to the player (ahead first). Reference for the loader."""
    out = [i]
    cand = list(tiles[i]['nbr'])
    if pos is not None:
        def key(j):
            b = tiles[j]['bbox']; cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2; d = math.hypot(cx - pos[0], cy - pos[1])
            if heading is not None: d -= 120.0 * max(0.0, (cx - pos[0]) * math.sin(heading) / (d or 1) + (cy - pos[1]) * math.cos(heading) / (d or 1))
            return d
        cand.sort(key=key)
    return out + cand[:load_max - 1]


# ------------------------------------------------------------------ traffic
def direct_edges(g):
    """both directions of every edge -> {(a, b): True}"""
    return {(a, b) for a, s in g.adj.items() for b in s}


def bearing(g, a, b):
    return math.atan2(g.nodes[b][1] - g.nodes[a][1], g.nodes[b][0] - g.nodes[a][0])


def traffic_routes(g, count=24, min_len=900.0, max_len=4000.0, seed=2, min_edge=1):
    """deterministic directed loop routes. Walk from a random directed edge, at each junction take the exit with the smallest turn angle (random among
    exits within 25 degrees of the best, U-turn only at dead ends); stop when a directed edge repeats -> the repeated part is a loop. Loops shorter than
    min_len are extended by walking on; routes avoid starting on an edge that already has `cap` routes (spreads traffic over the city).
    -> [[node ids]] closed loops (last connects to first)."""
    rnd = random.Random(seed); de = sorted(direct_edges(g)); use = {e: 0 for e in de}
    # only the main connected piece(s): components of > 40 nodes
    big = set()
    for comp in components(g.adj):
        if len(comp) > 40: big |= set(comp)
    de = [e for e in de if e[0] in big and e[1] in big]
    routes = []; tries = 0
    while len(routes) < count and tries < count * 60 and de:
        tries += 1
        e0 = min(rnd.sample(de, min(12, len(de))), key=lambda e: use[e])          # prefer rarely used starts
        path = [e0[0], e0[1]]; first = {(e0[0], e0[1]): 0}; loop = None; length = 0.0
        while len(path) < 4000:
            a, b = path[-2], path[-1]; h0 = bearing(g, a, b)
            exits = [c for c in g.adj[b] if c != a] or [a]
            def turn(c):
                d = bearing(g, b, c) - h0
                return abs((d + math.pi) % (2 * math.pi) - math.pi)
            exits.sort(key=turn); best = turn(exits[0])
            pick = rnd.choice([c for c in exits if turn(c) <= best + math.radians(25)])
            e = (b, pick)
            length += g.length(b, pick)
            if e in first and length >= min_len:
                loop = path[first[e]:-1]; break
            first.setdefault(e, len(path) - 1)
            path.append(pick)
            if length > max_len * 3: break
        if not loop or len(loop) < 6: continue
        L = sum(g.length(loop[i], loop[(i + 1) % len(loop)]) for i in range(len(loop)))
        if L < min_len or L > max_len: continue
        if any(set(zip(loop, loop[1:] + loop[:1])) == set(zip(r, r[1:] + r[:1])) for r in routes): continue
        for i in range(len(loop)): use[(loop[i], loop[(i + 1) % len(loop)])] += 1
        routes.append(loop)
    return routes


def lane_polyline(g, zmap, loop, origin, lane=LANE):
    """loop node ids -> [(x, y, z, heading)] in Unity metres, shifted `lane` m to the RIGHT of the travel direction (right-hand traffic), recentred on origin.
    Corner points use the mitre of the two segment normals (clamped)."""
    pts = [(g.nodes[n][0], g.nodes[n][1], zmap.get(n, 0.0)) for n in loop]; n = len(pts); out = []
    for i in range(n):
        p0, p1, p2 = pts[i - 1], pts[i], pts[(i + 1) % n]
        d1 = (p1[0] - p0[0], p1[1] - p0[1]); d2 = (p2[0] - p1[0], p2[1] - p1[1])
        l1 = math.hypot(*d1) or 1.0; l2 = math.hypot(*d2) or 1.0
        n1 = (d1[1] / l1, -d1[0] / l1); n2 = (d2[1] / l2, -d2[0] / l2)       # right-hand normals in NFS (x fwd, y left): right = (dy, -dx)
        mx, my = n1[0] + n2[0], n1[1] + n2[1]; ml = math.hypot(mx, my)
        if ml < 0.35: mx, my, ml = n2[0], n2[1], 1.0       # near U-turn: just the outgoing side
        k = lane / max(ml / 2, 0.5)                          # mitre scale, clamped to <= 2x
        k = min(k, 2 * lane)
        x = p1[0] + mx / ml * k; y = p1[1] + my / ml * k
        h = math.atan2(d2[1], d2[0])
        u = conv(x - origin[0], y - origin[1], p1[2] - origin[2])
        du = conv(math.cos(h), math.sin(h), 0.0)
        out.append((u[0], u[1], u[2], math.atan2(du[0], du[2])))
    return out


# ------------------------------------------------------------------ pack
def plan_inputs(root, reg):
    """files the region plan reads -> [(label, path)] in a fixed order (cache key hashes their content).
    Same lookup order as load_graph / the STREAML loop / trackdata.section_table."""
    reg = reg.upper(); out = []
    for base in ('TRACKS', 'tracks', 'Tracks'):
        d = os.path.join(root, base, 'ROUTESL4R' + reg)
        if os.path.isdir(d):
            for f in sorted(glob.glob(os.path.join(d, 'Paths*.bin'))):
                out.append((base + '/ROUTESL4R' + reg + '/' + os.path.basename(f), f))
            break
    for base in ('TRACKS', 'tracks', 'Tracks'):
        p = os.path.join(root, base, 'STREAML4R%s.BUN' % reg)
        if os.path.exists(p):
            out.append((base + '/STREAML4R%s.BUN' % reg, p)); break
    p = os.path.join(root, 'TRACKS', 'L4R%s.BUN' % reg)          # trackdata.section_table opens exactly this path
    if os.path.exists(p):
        out.append(('TRACKS/L4R%s.BUN' % reg, p))
    return out


def build_plan(root, reg='A', tile=TILE, margin=MARGIN, routes=24, with_z=True, progress=None, cache=True):
    """-> dict with graph, tiles, routes, origin, z. root = the NFSU2 install.

    The plan is identical for every streaming tile of a region, so it is cached on disk (T6): the first
    converter process of an install computes it, every later tile process loads it (~2 s saved per tile).
    cache=False (or $NFSU2_NO_CACHE=1) forces the full recompute."""
    if cache and nfsu2_cache.enabled():
        k = nfsu2_cache.key('plan', {'region': reg.upper(), 'tile': tile, 'margin': margin, 'routes': routes, 'with_z': bool(with_z)},
                            plan_inputs(root, reg), version=nfsu2_cache.converter_version() + '/' + VERSION)
        return nfsu2_cache.cached('plan', k, lambda: _build_plan_uncached(root, reg, tile, margin, routes, with_z, progress))
    return _build_plan_uncached(root, reg, tile, margin, routes, with_z, progress)


def _build_plan_uncached(root, reg='A', tile=TILE, margin=MARGIN, routes=24, with_z=True, progress=None):
    """the full region analysis (road graph, ground z, scenery counter, traffic routes); the cache wraps this."""
    reg = reg.upper(); g, nfiles = load_graph(root, reg)
    if progress: progress('graph', 1, 1)
    xs = [p[0] for i, p in enumerate(g.nodes) if g.adj[i]]
    ys = [p[1] for i, p in enumerate(g.nodes) if g.adj[i]]
    origin_xy = (round((min(xs) + max(xs)) / 2), round((min(ys) + max(ys)) / 2))
    zmap = {}; inst_counter = None; sect = {}
    sb = None
    for base in ('TRACKS', 'tracks', 'Tracks'):
        p = os.path.join(root, base, 'STREAML4R%s.BUN' % reg)
        if os.path.exists(p): sb = p; break
    if sb and with_z:
        import scenery, nfsu2_pack as P
        buf = open(sb, 'rb').read()
        quads = [q for q in trackdata.collision_quads(buf)]
        quads = [(f, q) for f, q in quads if not (f & 0xFF and P.is_wall(q))]
        zmap = graph_z(g, GroundIndex(quads))
        secs = scenery.sections(buf)
        centres = [(((it['bb'][0] + it['bb'][3]) / 2), ((it['bb'][1] + it['bb'][4]) / 2)) for s in secs for it in s['insts'] if not it['flags'] & scenery.HIDDEN]
        cg = {}
        for cx, cy in centres: cg.setdefault((int(cx // 64), int(cy // 64)), 0); cg[(int(cx // 64), int(cy // 64))] += 1
        def inst_counter(x0, y0, x1, y1):
            return sum(v for (a, b), v in cg.items() if x0 - 64 <= a * 64 <= x1 and y0 - 64 <= b * 64 <= y1)
    if progress: progress('ground', 1, 1)
    try: sect = trackdata.section_table(root if os.path.isdir(os.path.join(root, 'TRACKS')) else root, reg)
    except (OSError, FileNotFoundError): sect = {}
    tiles = plan_tiles(g, tile, margin, inst_counter, origin_xy)
    org3 = (origin_xy[0], origin_xy[1], zmap.get(min(range(len(g.nodes)), key=lambda i: math.hypot(g.nodes[i][0] - origin_xy[0], g.nodes[i][1] - origin_xy[1])), 0.0))
    loops = traffic_routes(g, routes)
    return {'region': reg, 'graph': g, 'tiles': tiles, 'routes': loops, 'origin': org3, 'z': zmap, 'sections': sect, 'tile': tile, 'margin': margin, 'files': nfiles}


def encode(plan):
    g = plan['graph']; tiles = plan['tiles']; org = plan['origin']; zmap = plan['z']
    used = sorted(i for i in range(len(g.nodes)) if g.adj[i]); remap = {n: k for k, n in enumerate(used)}
    node = array.array('f')
    for n in used:
        u = conv(g.nodes[n][0] - org[0], g.nodes[n][1] - org[1], zmap.get(n, 0.0) - org[2]); node.extend((u[0], u[1], u[2], float(len(g.adj[n]))))
    tile_of = {}
    for ti, t in enumerate(tiles):
        for a, b in t['edges']: tile_of[(min(a, b), max(a, b))] = ti
    ed = array.array('i')
    for a, b in g.edges(): ed.extend((remap[a], remap[b], tile_of.get((a, b), -1), int(g.length(a, b) * 100)))
    tb = bytearray(); nb = array.array('i')
    for t in tiles:
        x0, y0, x1, y1 = t['bbox']; ua = conv(x0 - org[0], y0 - org[1], 0); ub = conv(x1 - org[0], y1 - org[1], 0)
        tb += struct.pack('<ii4f2f2i', t['id'], 0, min(ua[0], ub[0]), min(ua[2], ub[2]), max(ua[0], ub[0]), max(ua[2], ub[2]),
                          t['road_m'], float(t['est_kb']), len(t['nbr']), len(nb))
        nb.extend(t['nbr'])
    rb = bytearray(struct.pack('<i', len(plan['routes'])))
    for loop in plan['routes']:
        lp = lane_polyline(g, zmap, loop, org); L = sum(math.dist(lp[i][:3], lp[(i + 1) % len(lp)][:3]) for i in range(len(lp)))
        rb += struct.pack('<if', len(lp), L) + array.array('f', [v for p in lp for v in p]).tobytes()
    sb = bytearray()
    for sid, s in sorted(plan['sections'].items()):
        a = conv(s['bmin'][0] - org[0], s['bmin'][1] - org[1], 0); b = conv(s['bmax'][0] - org[0], s['bmax'][1] - org[1], 0)
        n = sum(1 for t in tiles if t['bbox'][0] < s['bmax'][0] and s['bmin'][0] < t['bbox'][2] and t['bbox'][1] < s['bmax'][1] and s['bmin'][1] < t['bbox'][3])
        sb += struct.pack('<6f', float(sid), min(a[0], b[0]), min(a[2], b[2]), max(a[0], b[0]), max(a[2], b[2]), float(n))
    road_km = sum(g.length(a, b) for a, b in g.edges()) / 1000.0
    city = [org[0], org[1], org[2], plan['tile'], plan['margin'], SNAP, LANE, LOAD_RADIUS, len(tiles), len(used), len(g.edges()), len(plan['routes']), road_km, LOAD_MAX, 0, 0]
    name = ("%s\n%s" % (plan['region'], VERSION)).encode()
    sec = [(b'NAME', name, len(name)), (b'CITY', array.array('f', city).tobytes(), 16), (b'NODE', node.tobytes(), len(used)),
           (b'EDGE', ed.tobytes(), len(ed) // 4), (b'TILE', bytes(tb), len(tiles)), (b'TNBR', nb.tobytes(), len(nb)), (b'TRFC', bytes(rb), len(plan['routes'])),
           (b'SECT', bytes(sb), len(sb) // 24)]
    n = len(sec); off = 32 + 16 * n
    head = struct.pack('<4s7i', b'GSC1', 1, 10, n, 32, 0, 0, 0); body = bytearray(); dr = bytearray()
    for tag, data, cnt in sec:
        dr += struct.pack('<4s3i', tag, off + len(body), len(data), cnt); body += data + b'\0' * ((-len(data)) % 4)
    return head + bytes(dr) + bytes(body)


def decode(b):
    """validate + parse a GSC1 -> dict (raises ValueError). Stdlib only; the companion validator and the tests use it."""
    if len(b) < 32 or b[:4] != b'GSC1': raise ValueError("not a GSC1 city index")
    ver, kind, n, doff = struct.unpack_from('<4i', b, 4)
    if ver != 1 or kind != 10 or not 1 <= n <= 32 or doff != 32 or doff + 16 * n > len(b): raise ValueError("bad GSC1 header")
    secs = {}
    for i in range(n):
        tag, o, s, c = struct.unpack_from('<4s3i', b, doff + 16 * i)
        if o % 4 or o < doff + 16 * n or s < 0 or o + s > len(b): raise ValueError("bad section %r" % tag)
        secs[tag.decode('latin1')] = (o, s, c)
    for t in ('NAME', 'CITY', 'NODE', 'EDGE', 'TILE', 'TNBR', 'TRFC'):
        if t not in secs: raise ValueError("section %s missing" % t)
    city = struct.unpack_from('<16f', b, secs['CITY'][0]); nn = int(city[9]); ne = int(city[10]); nt = int(city[8])
    for t, sz in (('NODE', nn * 16), ('EDGE', ne * 16), ('TILE', nt * 40), ('TNBR', secs['TNBR'][2] * 4)):
        if secs[t][1] != sz: raise ValueError("section %s size" % t)
    edges = struct.unpack_from('<%di' % (ne * 4), b, secs['EDGE'][0])
    for i in range(ne):
        a, bb, ti, ln = edges[4 * i:4 * i + 4]
        if not (0 <= a < nn and 0 <= bb < nn) or ti < -1 or ti >= nt or ln < 0: raise ValueError("edge %d out of range" % i)
    tn = struct.unpack_from('<%di' % secs['TNBR'][2], b, secs['TNBR'][0]) if secs['TNBR'][2] else ()
    if tn and (min(tn) < 0 or max(tn) >= nt): raise ValueError("neighbour index out of range")
    tiles = []
    for i in range(nt):
        t = struct.unpack_from('<ii4f2f2i', b, secs['TILE'][0] + 40 * i)
        if t[8] < 0 or t[9] < 0 or t[9] + t[8] > len(tn): raise ValueError("tile %d neighbour range" % i)
        tiles.append({'id': t[0], 'box': t[2:6], 'road_m': t[6], 'est_kb': int(t[7]), 'nbr': list(tn[t[9]:t[9] + t[8]])})
    o, s, c = secs['TRFC']; R = struct.unpack_from('<i', b, o)[0]; p = o + 4; routes = []
    if R != c: raise ValueError("route count")
    for _ in range(R):
        k, L = struct.unpack_from('<if', b, p); p += 8
        if k < 3 or p + 16 * k > o + s: raise ValueError("route size")
        routes.append({'n': k, 'len': L, 'pts': struct.unpack_from('<%df' % (4 * k), b, p)}); p += 16 * k
    if p != o + s: raise ValueError("TRFC trailing bytes")
    nodes = struct.unpack_from('<%df' % (nn * 4), b, secs['NODE'][0])
    return {'city': city, 'tiles': tiles, 'routes': routes, 'nodes': nodes, 'edges': edges, 'sections': secs['SECT'][2] if 'SECT' in secs else 0, 'size': len(b)}


# ------------------------------------------------------------------ reference traffic sim (mirrors GsvrNfsTraffic.cs)
class TrafficSim:
    """the reference traffic as the world runs it: cars on closed loop routes, every route one TimeTrack, car k of n at lap time (now + k / n * period).
    API: cars [{'r', 'k', 'n', 's' (m along the route), 'v' (m/s), 'v0' (route cruise)}], step(dt), pose(car) -> (x, y, z, heading), min_gap()."""

    def __init__(self, routes, cars=24, cruise=(11.0, 17.0), seed=3):
        rnd = random.Random(seed); self.t = 0.0; self.tracks = []; self.cars = []
        on = [0] * len(routes)
        for k in range(cars): on[k % len(routes)] += 1
        for ri, r in enumerate(routes):
            pts = [tuple(r['pts'][4 * i:4 * i + 4]) for i in range(r['n'])]
            self.tracks.append(TimeTrack(pts, rnd.uniform(*cruise)))
        slot = [0] * len(routes)
        for k in range(cars):
            ri = k % len(routes)
            self.cars.append({'r': ri, 'k': slot[ri], 'n': on[ri], 's': 0.0, 'v': 0.0, 'v0': self.tracks[ri].v0}); slot[ri] += 1
        self._place(0.0)

    def _time(self, c):
        T = self.tracks[c['r']]
        return self.t + c['k'] / c['n'] * T.period

    def _place(self, dt):
        for c in self.cars:
            T = self.tracks[c['r']]; s = T.dist_at(self._time(c))
            ds = (s - c['s']) % T.length if dt > 0 else 0.0
            c['v'] = ds / dt if dt > 0 else 0.0; c['s'] = s

    def step(self, dt):
        self.t += dt; self._place(dt)

    def pose(self, car):
        return self.tracks[car['r']].pose(self._time(car))

    def min_gap(self):
        m = 1e9
        for ri, T in enumerate(self.tracks):
            on = sorted(c['s'] for c in self.cars if c['r'] == ri)
            if len(on) > 1:
                for i in range(len(on)): m = min(m, (on[(i + 1) % len(on)] - on[i]) % T.length)
        return m


# ------------------------------------------------------------------ time-parametrised traffic (mirror of unity GsvrNfsTraffic.cs)
MIN_CORNER = 4.0
TURN_REF = 1.6


def corner_speed(v0, turn):
    v = v0 * (1.0 - turn / TURN_REF)
    return min(v0, max(MIN_CORNER, v))


def turn_angle(h0, h1):
    d = h1 - h0; tau = 2 * math.pi
    d -= tau * math.floor((d + math.pi) / tau)
    return abs(d)


class TimeTrack:
    """one closed route as the Udon script sees it: pts = [(x, y, z, heading)] (Unity metres, GSC1 TRFC), cumulative time per node (corner-limited speed),
    pose(t) at lap time t. Car k of n on a route is at lap time (now + k / n * period) mod period -> equal time headway, no sync, no collisions."""
    def __init__(self, pts, v0):
        self.pts = pts; self.v0 = v0; n = len(pts); self.tc = [0.0]; self.cum = [0.0]
        for i in range(n):
            a, b, c = pts[i], pts[(i + 1) % n], pts[(i + 2) % n]
            ln = math.dist(a[:3], b[:3])
            va = corner_speed(v0, turn_angle(a[3], b[3])); vb = corner_speed(v0, turn_angle(b[3], c[3]))
            self.tc.append(self.tc[-1] + ln / max(0.5, min(va, vb))); self.cum.append(self.cum[-1] + ln)
        self.period = self.tc[-1]; self.length = self.cum[-1]

    def seg(self, t):
        t = t - self.period * math.floor(t / self.period); i = 0
        while i < len(self.pts) - 1 and self.tc[i + 1] <= t: i += 1
        return i, t

    def pose(self, t):
        i, t = self.seg(t); n = len(self.pts); a, b = self.pts[i], self.pts[(i + 1) % n]
        t0, t1 = self.tc[i], self.tc[i + 1]; u = min(1.0, max(0.0, (t - t0) / (t1 - t0))) if t1 > t0 else 0.0
        dh = b[3] - a[3]; dh -= 2 * math.pi * math.floor((dh + math.pi) / (2 * math.pi))
        return (a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u, a[2] + (b[2] - a[2]) * u, a[3] + dh * u)

    def dist_at(self, t):
        i, t = self.seg(t); t0, t1 = self.tc[i], self.tc[i + 1]; u = (t - t0) / (t1 - t0) if t1 > t0 else 0.0
        return self.cum[i] + (self.cum[i + 1] - self.cum[i]) * u


def track_min_gap(track, cars, steps=240):
    """smallest arc-length gap (m) between consecutive cars of the route over one lap period (cars equally spaced in lap TIME)."""
    m = 1e9
    for s in range(steps):
        t = track.period * s / steps; d = sorted(track.dist_at(t + track.period * k / cars) for k in range(cars))
        for i in range(cars): m = min(m, (d[(i + 1) % cars] - d[i]) % track.length if cars > 1 else 1e9)
    return m


# ------------------------------------------------------------------ tile packs
TILE_FAR = 250.0      # far-ring radius of a tile pack (m); the event packs use 700 m, too heavy for a streamed section


def build_tile(root, plan, ti, out, max_px=128, catlas=False, wallclip=None):
    """build streaming tile `ti` of the plan into a GSN1 track pack at `out` (same loader as the event packs; TRAK[6..8] = the city origin, so the
    tile is placed at Unity (0, 0, 0)). Returns the pack stats."""
    import nfsu2_pack as P
    t = plan['tiles'][ti]; route = tile_route(plan['graph'], t)
    if P.REC is not None: P.REC.tile_plan(plan, ti)       # T2: tile edge indices + region plan hash
    # '<region>0000' is only build_track's pseudo spec (no race header / event route: the tile route is passed explicitly);
    # it is not a catalogue event (the event chunk starts at 4000). A 2-node cell-border spur is padded inside build_track.
    pk = P.build_track(root, plan['region'].lower() + '0000', max_px, plan['margin'], far=TILE_FAR, route=route, origin=plan['origin'], catlas=catlas, wallclip=wallclip)
    spec = 'nfsu2.tile.%s%d' % (plan['region'].lower(), ti)      # the identity the world asks for (GsvrNfsPack.LPackMatches compares the NAME line with the request spec)
    data = P.encode(pk, spec); P.decode(data)
    with open(out + '.part', 'wb') as fh: fh.write(data)
    os.replace(out + '.part', out)
    st = dict(pk['stats']); st.update(bytes=len(data), tile=ti, tile_id=t['id'], road_m=round(t['road_m']), est_kb=t['est_kb'])
    return st


# ------------------------------------------------------------------ whole-city sectors (nfsu2-city-fullload)
SECTOR_K = 4          # the whole city as K x K non-overlapping rectangles of the road bbox (K = 4: 16 sectors, the largest ~57 MB est < one 90 MB GSB1 box)
# grid-order index of the sector behind id n. Packs (MiB, grid order) 16.8 32.4 8.2 27.4 52.4 7.3 4.3 25.4 10.7 10.8 13.6 -> boxes of ids 0-3 / 4-7 / 8-10 = 84.2 / 77.9 / 47.2 MiB (limit 90)
SECTOR_ORDER = (4, 0, 8, 6, 1, 3, 9, 5, 7, 10, 2)
SECTOR_CHUNK = 125.0  # render chunk edge (m) inside a sector pack


def sector_rects_all(plan, k=SECTOR_K):
    """-> [(x0, y0, x1, y1)] NFS world rects of the k x k grid on the road bbox +- the tile margin, row-major (index = iy * k + ix)"""
    g = plan['graph']; xs = [p[0] for p in g.nodes]; ys = [p[1] for p in g.nodes]; m = plan['margin']
    X0, X1, Y0, Y1 = min(xs) - m, max(xs) + m, min(ys) - m, max(ys) + m; w = (X1 - X0) / k; h = (Y1 - Y0) / k
    return [(X0 + ix * w, Y0 + iy * h, X0 + (ix + 1) * w, Y0 + (iy + 1) * h) for iy in range(k) for ix in range(k)]


def sector_rects(plan, k=SECTOR_K):
    """the sectors that have road, in grid order (compact ids: nfsu2.sector.<r><n> = the n-th sector with road; 11 of 16 on the real Bayview data).
    An id >= the count is a valid EMPTY pack (so a fixed GSB1 box list of SECTOR_SLOTS ids never fails a box)."""
    g = plan['graph']; m = plan['margin']
    rects = [r for r in sector_rects_all(plan, k) if len(sector_route(g, r, m)) >= 3]
    if len(rects) == len(SECTOR_ORDER):                  # the real Bayview data: ids ordered so that 4 consecutive ids = one GSB1 box with >= 5 MiB headroom
        rects = [rects[i] for i in SECTOR_ORDER]
    return rects


class SegDist(object):
    """distance (xy) to a set of road segments, 256 m grid; > reach answers reach"""
    def __init__(self, segs, reach):
        self.reach = reach; self.grid = {}
        for s in segs:
            (ax, ay), (bx, by) = s
            for gx in range(int((min(ax, bx) - reach) // 256), int((max(ax, bx) + reach) // 256) + 1):
                for gy in range(int((min(ay, by) - reach) // 256), int((max(ay, by) + reach) // 256) + 1): self.grid.setdefault((gx, gy), []).append(s)

    def __call__(self, x, y):
        best = 1e18
        for (ax, ay), (bx, by) in self.grid.get((int(x // 256), int(y // 256)), ()):
            dx, dy = bx - ax, by - ay; L2 = dx * dx + dy * dy or 1e-9
            t = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / L2)); px, py = ax + dx * t - x, ay + dy * t - y
            d = px * px + py * py
            if d < best: best = d
        return math.sqrt(best) if best < 1e17 else 1e9


def sector_route(g, rect, margin):
    """road walks of the graph edges with a node within `margin` of the rect: one closed walk per connected piece, concatenated (NFS xy list)"""
    x0, y0, x1, y1 = rect
    ins = lambda n: x0 - margin <= g.nodes[n][0] <= x1 + margin and y0 - margin <= g.nodes[n][1] <= y1 + margin
    edges = {(min(a, b), max(a, b)) for a in g.adj for b in g.adj[a] if ins(a) or ins(b)}
    nb = {}
    for a, b in edges: nb.setdefault(a, set()).add(b); nb.setdefault(b, set()).add(a)
    seen = set(); out = []
    for n0 in sorted(nb):
        if n0 in seen: continue
        comp = {n0}; todo = [n0]
        while todo:
            u = todo.pop()
            for v in nb[u]:
                if v not in comp: comp.add(v); todo.append(v)
        seen |= comp
        walk = closed_walk({n: nb[n] & comp for n in comp}, {e for e in edges if e[0] in comp})
        out += [g.nodes[n] for n in walk]
    return out


SECTOR_SLOTS = 12     # ids the world asks for (3 GSB1 boxes of 4): ids >= len(sector_rects(plan)) answer a valid empty pack


def build_sector(root, plan, si, out, max_px=128):
    """build whole-city sector `si` (compact id, see sector_rects) into a GSN1 track pack at `out`: shared city atlas, the instances / collision quads whose
    centre lies in the sector rect (non-overlapping), world roles cut into SECTOR_CHUNK cells, deck-clipped walls. An id past the last sector -> a valid empty
    pack. Returns the pack stats."""
    import nfsu2_pack as P
    rects = sector_rects(plan); g = plan['graph']; m = plan['margin']
    if si >= SECTOR_SLOTS: raise ValueError('sector %d: the world asks for at most %d sectors' % (si, SECTOR_SLOTS))
    empty = si >= len(rects)
    rect = (1.0e7, 1.0e7, 1.0e7 + 1.0, 1.0e7 + 1.0) if empty else rects[si]
    route = sector_route(g, rects[0] if empty else rect, m)
    segs = [(g.nodes[a], g.nodes[b]) for a in g.adj for b in g.adj[a] if a < b and (rect[0] - TILE_FAR - 20 <= g.nodes[a][0] <= rect[2] + TILE_FAR + 20 and rect[1] - TILE_FAR - 20 <= g.nodes[a][1] <= rect[3] + TILE_FAR + 20
                                                                                  or rect[0] - TILE_FAR - 20 <= g.nodes[b][0] <= rect[2] + TILE_FAR + 20 and rect[1] - TILE_FAR - 20 <= g.nodes[b][1] <= rect[3] + TILE_FAR + 20)]
    sec = {'rect': rect, 'dist': SegDist(segs, TILE_FAR), 'chunk': SECTOR_CHUNK}
    pk = P.build_track(root, plan['region'].lower() + '0000', max_px, m, far=TILE_FAR, route=route, origin=plan['origin'], catlas=True, sector=sec, wallclip=True)
    spec = 'nfsu2.sector.%s%d' % (plan['region'].lower(), si)
    data = P.encode(pk, spec); P.decode(data)
    with open(out + '.part', 'wb') as fh: fh.write(data)
    os.replace(out + '.part', out)
    st = dict(pk['stats']); st.update(bytes=len(data), sector=si, rect=[round(v, 1) for v in rect], empty=empty)
    return st


# ------------------------------------------------------------------ cli
def summary(b):
    d = decode(b); c = d['city']
    return {'size': d['size'], 'tiles': int(c[8]), 'nodes': int(c[9]), 'edges': int(c[10]), 'routes': int(c[11]), 'road_km': round(c[12], 1),
            'tile_m': c[3], 'est_mb_max': round(max(t['est_kb'] for t in d['tiles']) / 1024, 1) if d['tiles'] else 0,
            'neighbours_max': max((len(t['nbr']) for t in d['tiles']), default=0), 'route_km': round(sum(r['len'] for r in d['routes']) / 1000, 1)}


def main(argv):
    import argparse
    if argv[:1] == ['--version']: print(VERSION); return 0
    if argv[:1] == ['check']:
        try: s = summary(open(argv[1], 'rb').read())
        except ValueError as e: print("INVALID:", e); return 1
        print(json.dumps(s)); return 0
    if argv[:1] == ['sim']:
        d = decode(open(argv[1], 'rb').read()); cars = int(argv[argv.index('--cars') + 1]) if '--cars' in argv else 24
        secs = float(argv[argv.index('--seconds') + 1]) if '--seconds' in argv else 120
        sim = TrafficSim(d['routes'], cars); mg = 1e9
        for _ in range(int(secs * 30)): sim.step(1 / 30); mg = min(mg, sim.min_gap())
        print(json.dumps({'cars': cars, 'min_gap_m': round(mg, 2), 'mean_speed': round(sum(c['v'] for c in sim.cars) / len(sim.cars), 2)})); return 0
    if argv[:1] == ['tile']:
        ap = argparse.ArgumentParser(); ap.add_argument('cmd'); ap.add_argument('--game-root', required=True); ap.add_argument('--region', default='a')
        ap.add_argument('--tile-index', type=int, required=True); ap.add_argument('--out', required=True); ap.add_argument('--max-px', type=int, default=128)
        a = ap.parse_args(argv)
        print(json.dumps(build_tile(a.game_root, build_plan(a.game_root, a.region), a.tile_index, a.out, a.max_px))); return 0
    if argv[:1] == ['plan']:
        ap = argparse.ArgumentParser(); ap.add_argument('cmd'); ap.add_argument('--game-root', required=True); ap.add_argument('--region', default='a')
        ap.add_argument('--out', default='city.gsc'); ap.add_argument('--tile', type=float, default=TILE); ap.add_argument('--routes', type=int, default=24)
        ap.add_argument('--json'); a = ap.parse_args(argv)
        plan = build_plan(a.game_root, a.region, a.tile, MARGIN, a.routes)
        data = encode(plan); decode(data)
        with open(a.out + '.part', 'wb') as fh: fh.write(data)
        os.replace(a.out + '.part', a.out)
        s = summary(data); print(json.dumps(s))
        if a.json:
            tl = [{'id': t['id'], 'cell': list(t['cell']), 'road_m': round(t['road_m']), 'inst': t['inst'], 'est_kb': t['est_kb'], 'nbr': t['nbr']} for t in plan['tiles']]
            json.dump({'summary': s, 'tiles': tl}, open(a.json, 'w'), indent=1)
        return 0
    print(__doc__); return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
