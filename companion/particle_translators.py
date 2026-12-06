"""particle_translators - data-driven particles: UE2 emitters (UT2004 xEffects) and Unity ParticleSystem records -> PART particle dicts + PEFX effect templates.

Pack side (unitygame.py): PART records with PART_F_TEMPLATE + the PEFX effect table (name, first record, emitter count, pool size). The world side (GsvrUnityParticles.SpawnFx) pools and
replays them. Everything returns (value, unsupported[]) so the converter report can count what was not translated.

  ue2_emitter(props, uu=0.02)        one UE2 ParticleEmitter default-properties dict -> (particle dict, blend, texture ref, unsupported)
                                     props: flat ("LifetimeRange.Min", "ColorScale[1].Color.R") or nested ({"LifetimeRange": {"Min": ..}}) UnrealScript names
  add_effect(pb, name, emitters, pool=0)   emitters = [(particle dict, bursts)] -> effect index; marks the records PART_F_TEMPLATE (no PLAY) and registers the bursts
  templatize(pb, first, count, name, pool=0)  turn already exported scene ParticleSystems (Unity converter path) into a template effect
UE2 -> pack units: metres (UU 0.02), Unity axes are applied by the caller (the emitter record carries only its offset), colours 0..1.
"""
import math

PART_F_LOOP, PART_F_PLAY, PART_F_EMISSION, PART_F_SHAPE, PART_F_COLOR, PART_F_SIZE, PART_F_UV, PART_F_TEMPLATE = 1, 4, 8, 16, 32, 64, 128, 256
SHAPE_SPHERE, SHAPE_CONE = 0, 4
BLEND_ALPHA, BLEND_ADD, BLEND_MODULATE, BLEND_OPAQUE = "alpha", "additive", "modulate", "opaque"
# UE2 EParticleDrawStyle -> pack blend family (the caller maps (texture, blend) to a pack material of the transparent / additive class)
DRAWSTYLE = {"PTDS_Regular": BLEND_OPAQUE, "PTDS_AlphaBlend": BLEND_ALPHA, "PTDS_Modulated": BLEND_MODULATE, "PTDS_Translucent": BLEND_ADD,
             "PTDS_AlphaModulate_MightNotFogCorrectly": BLEND_MODULATE, "PTDS_Darken": BLEND_MODULATE, "PTDS_Brighten": BLEND_ADD}


def _get(p, key, default=None):
    """flat key first, then the nested dict path"""
    if key in p:
        return p[key]
    cur = p
    for part in key.replace("]", "").replace("[", ".").split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        elif isinstance(cur, (list, tuple)) and part.isdigit() and int(part) < len(cur):
            cur = cur[int(part)]
        else:
            return default
    return cur


def _f(p, key, default=0.0):
    v = _get(p, key, default)
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def _b(p, key, default=False):
    v = _get(p, key, default)
    if isinstance(v, str):
        return v.lower() in ("true", "1")
    return bool(v)


def _range(p, key, default=(0.0, 0.0)):
    """UE2 range 'Min' / 'Max' -> (lo, hi)"""
    lo, hi = _f(p, key + ".Min", default[0]), _f(p, key + ".Max", default[1])
    return (min(lo, hi), max(lo, hi))


def _color(p, key):
    c = _get(p, key)
    if not isinstance(c, dict):
        return (1.0, 1.0, 1.0, 1.0)
    return tuple(min(1.0, max(0.0, float(c.get(k, 255 if k != "A" else 255)) / 255.0)) for k in ("R", "G", "B", "A"))


def _keys(p, base, n_max=16):
    """indexed UE array 'Name[i].RelativeTime' ... -> list of dicts"""
    out = []
    arr = _get(p, base)
    if isinstance(arr, (list, tuple)):
        return [x for x in arr if isinstance(x, dict)]
    for i in range(n_max):
        if not any(k.startswith("%s[%d]" % (base, i)) for k in p):
            break
        out.append({k.split("].", 1)[1] if "]." in k else "": v for k, v in p.items() if k.startswith("%s[%d]." % (base, i))})
    return out


def _mm(lo, hi):
    """pack MinMax triple (state, scalar, min): 0 constant, 3 two constants"""
    return (0, hi, hi) if abs(hi - lo) < 1e-9 else (3, hi, lo)


def ue2_emitter(props, uu=0.02):
    un = []
    life = _range(props, "LifetimeRange", (1.0, 1.0))
    life = (max(life[0], 0.01), max(life[1], 0.01))
    # size: UE2 StartSizeRange.X is the sprite size in UU (full width)
    sx = _range(props, "StartSizeRange.X", (10.0, 10.0))
    size = (sx[0] * uu, sx[1] * uu)
    # velocity: per-axis ranges (UE x forward). speed = magnitude range, cone angle from the lateral spread.
    vx, vy, vz = (_range(props, "StartVelocityRange." + a) for a in "XYZ")
    fwd = max(abs(vx[0]), abs(vx[1]))
    lat = max(abs(vy[0]), abs(vy[1]), abs(vz[0]), abs(vz[1]))
    spd_hi = math.sqrt(fwd * fwd + lat * lat) * uu
    spd_lo = math.sqrt(min(abs(vx[0]), abs(vx[1])) ** 2) * uu if vx[0] * vx[1] > 0 else 0.0
    if lat > 0 and fwd < 1e-6:
        shape, angle = SHAPE_SPHERE, 0.0
    elif lat > 0:
        shape, angle = SHAPE_CONE, min(80.0, math.degrees(math.atan2(lat, fwd)))
    else:
        shape, angle = SHAPE_CONE, 0.0
    rate = _f(props, "ParticlesPerSecond", 0.0)
    maxp = int(_f(props, "MaxParticles", 0))
    resp = _b(props, "RespawnDeadParticles", True)
    initial = _f(props, "InitialParticlesPerSecond", 0.0) if _b(props, "AutomaticInitialSpawning", True) else 0.0
    accel_z = _f(props, "Acceleration.Z", 0.0)
    grav = -accel_z * uu / 9.81
    if abs(_f(props, "Acceleration.X", 0.0)) > 1e-6 or abs(_f(props, "Acceleration.Y", 0.0)) > 1e-6:
        un.append("lateral_acceleration")
    # colour over lifetime: ColorScale keys (0..255) x FadeIn / FadeOut on alpha
    cs = _keys(props, "ColorScale") if _b(props, "UseColorScale", False) else []
    fade_in, fade_out = _f(props, "FadeInEndTime", 0.0), _f(props, "FadeOutStartTime", 0.0)
    base = [(float(k.get("RelativeTime", 0.0)), _color(k, "Color")) for k in cs] or [(0.0, (1, 1, 1, 1)), (1.0, (1, 1, 1, 1))]
    life_avg = max(1e-3, (life[0] + life[1]) / 2.0)
    times = sorted({0.0, 1.0} | {t for t, _ in base} | ({min(1.0, fade_in / life_avg)} if fade_in > 0 else set()) | ({max(0.0, fade_out / life_avg)} if 0 < fade_out < life_avg else set()))

    def col_at(t):
        lo = max([k for k in base if k[0] <= t] or [base[0]], key=lambda k: k[0])
        hi = min([k for k in base if k[0] >= t] or [base[-1]], key=lambda k: k[0])
        f = 0.0 if hi[0] == lo[0] else (t - lo[0]) / (hi[0] - lo[0])
        c = [lo[1][i] + (hi[1][i] - lo[1][i]) * f for i in range(4)]
        a = 1.0
        if fade_in > 0 and t * life_avg < fade_in:
            a *= (t * life_avg) / fade_in
        if 0 < fade_out < life_avg and t * life_avg > fade_out:
            a *= max(0.0, (life_avg - t * life_avg) / (life_avg - fade_out))
        c[3] *= a
        return tuple(c)
    use_color = bool(cs) or fade_in > 0 or 0 < fade_out < life_avg
    colors = [(t, col_at(t)) for t in times] if use_color else []
    # size over lifetime: SizeScale keys (RelativeTime, RelativeSize); relative to the start size
    ss = _keys(props, "SizeScale") if _b(props, "UseSizeScale", False) else []
    sizes = [(float(k.get("RelativeTime", 0.0)), float(k.get("RelativeSize", 1.0))) for k in ss]
    if _b(props, "UseRegularSizeScale", False):
        un.append("regular_size_scale")
    if _f(props, "SpinsPerSecondRange.X.Max", 0.0) or _f(props, "SpinsPerSecondRange.X.Min", 0.0):
        un.append("spin_over_lifetime")
    # flipbook
    tu, tv = max(1, int(_f(props, "TextureUSubdivisions", 1))), max(1, int(_f(props, "TextureVSubdivisions", 1)))
    uv = tu * tv > 1
    start_frame = (_f(props, "SubdivisionStart", 0.0), _f(props, "SubdivisionStart", 0.0))
    rand_sub = _b(props, "UseRandomSubdivision", False)
    sub_scale = _b(props, "UseSubdivisionScale", False)
    drawstyle = str(_get(props, "DrawStyle", "PTDS_Regular"))
    blend = DRAWSTYLE.get(drawstyle, BLEND_ALPHA)
    if drawstyle not in DRAWSTYLE:
        un.append("drawstyle:" + drawstyle)
    if blend == BLEND_MODULATE:
        un.append("modulate_blend_as_alpha")
        blend = BLEND_ALPHA
    for k in ("BeamEndPoints", "MeshSpawning", "ParticlesPerSecond.Dynamic", "UseCollision"):
        if _get(props, k):
            un.append(k)
    life_state = _mm(*life)
    size_state = _mm(*size)
    spin = _range(props, "StartSpinRange.X", (0.0, 0.0))
    rot_state = _mm(spin[0] * 2 * math.pi, spin[1] * 2 * math.pi)
    fl = PART_F_EMISSION | PART_F_SHAPE | PART_F_TEMPLATE | (PART_F_LOOP if resp and rate > 0 else 0) | (PART_F_COLOR if colors else 0) | (PART_F_SIZE if sizes else 0) | (PART_F_UV if uv else 0)
    bursts = []
    if initial > 0:
        n = max(1, int(round(min(initial * life_avg, maxp if maxp else 1e9))))
        bursts.append((0.0, n, n, 1, 0.0, 1.0))
    rec = dict(name=str(_get(props, "Name", "")), flags=fl, duration=max(life[1], 0.1) if (resp and rate > 0) else max(life[1], 0.1), simulation_speed=1.0,
               life_state=life_state[0], life_scalar=life_state[1], life_min=life_state[2],
               speed_state=_mm(spd_lo, spd_hi)[0], speed_scalar=_mm(spd_lo, spd_hi)[1], speed_min=_mm(spd_lo, spd_hi)[2],
               size_state=size_state[0], size_scalar=size_state[1], size_min=size_state[2],
               rot_state=rot_state[0], rot_scalar=rot_state[1], rot_min=rot_state[2],
               gravity_state=0, gravity_scalar=grav, gravity_min=grav, max_particles=maxp,
               start_color_min=(1, 1, 1, 1), start_color_max=(1, 1, 1, 1), emission_enabled=1, rate_state=0, rate_scalar=rate, rate_min=rate,
               burst_count=len(bursts), shape_enabled=1, shape_type=shape, shape_angle=angle, shape_radius=0.01, shape_thickness=1.0, shape_arc=360.0,
               shape_scale=(1, 1, 1), align=0, render_mode=1 if str(_get(props, "UseDirectionAs", "")) in ("PTDU_Up", "PTDU_Right") else 0, material=-1,
               uv_enabled=1 if uv else 0, uv_mode=0, uv_tiles_x=tu, uv_tiles_y=tv, uv_animation=0, uv_fps=30.0, uv_cycles=1.0, uv_row_mode=0, uv_row_index=0,
               uv_frame_state=0, uv_frame_scalar=1.0 if sub_scale else 0.0, uv_frame_min=0.0,
               uv_start_state=3 if rand_sub else 0, uv_start_scalar=float(tu * tv - 1) if rand_sub else start_frame[0], uv_start_min=0.0 if rand_sub else start_frame[0],
               colors=colors, sizes=sizes,
               pos=(_f(props, "StartLocationOffset.Y") * uu, _f(props, "StartLocationOffset.Z") * uu, _f(props, "StartLocationOffset.X") * uu), quat=(0, 0, 0, 1), scale=(1, 1, 1))
    rec["_bursts"] = bursts
    return rec, blend, _get(props, "Texture"), un


def add_effect(pb, name, emitters, pool=0):
    """emitters = [particle dict] (each may carry '_bursts' [(time, min, max, cycles, interval, prob)]); returns the effect index in pb.effects"""
    first = len(pb.particles)
    for rec in emitters:
        rec = dict(rec)
        bursts = rec.pop("_bursts", [])
        rec["flags"] = (int(rec.get("flags", 0)) | PART_F_TEMPLATE) & ~PART_F_PLAY
        rec["burst_count"] = len(bursts)
        for b in bursts:
            pb.bursts.append((len(pb.particles),) + tuple(b))
        pb.particles.append(rec)
    pb.effects.append((name, first, len(emitters), int(pool)))
    return len(pb.effects) - 1


def templatize(pb, first, count, name, pool=0):
    """scene ParticleSystems already in pb.particles[first:first+count] (Unity converter path) -> one template effect (they stop being placed systems)"""
    if count < 1 or first < 0 or first + count > len(pb.particles):
        raise ValueError("templatize: bad particle range")
    for i in range(first, first + count):
        pb.particles[i]["flags"] = (int(pb.particles[i].get("flags", 0)) | PART_F_TEMPLATE) & ~PART_F_PLAY
    pb.effects.append((name, first, count, int(pool)))
    return len(pb.effects) - 1
