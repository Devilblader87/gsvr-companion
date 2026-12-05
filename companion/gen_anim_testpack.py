#!/usr/bin/env python3
"""Writes a small synthetic animated test pack (no game data): the 3-bone skin test pack (gen_skin_testpack.py) plus ANIM + ANOW + PART + PBRS.
Usage: python3 gen_anim_testpack.py <out.bytes>
  owner 0 = Animator "Ctl" on the skinned node (link "" = the node itself): states Idle (no clip) -> Wave (clip 0, loop) -> Settle (clip 1) -> Idle;
            Idle -> Wave on bool "go" (default true), Wave -> Settle on trigger "stop", Settle -> Idle on exit time 1.0
  clip 0 "wave": rotation tracks on the bones knee (path Rig/hip/knee) + foot (euler, path Rig/hip/knee/foot), position track on the owner node (path "")
  clip 1 "settle": a one-key scale track on knee
  PART 0 "sparks": looping point emitter with colour + size over lifetime, burst PBRS 0 at t = 0 (5..10 particles)
Consumers: tools/usharp_offline/animrules.cs (logic over the real section bytes), unity/Assets/GoldSrcVR/Editor/GsvrAnimCheck.cs (Unity batchmode)."""
import struct
import sys

import test_unitygame as t
import unitygame as ug

CLIP_WAVE, CLIP_SETTLE = 0, 1
ROT_KEYS = [(0.0, (0.0, 0.0, 0.0, 1.0)), (1.0, (0.0, 0.70710678, 0.0, 0.70710678)), (2.0, (0.0, 1.0, 0.0, 0.0))]   # 0 -> 90 -> 180 degrees about Y


def build(nodes_name="skinned"):
    case = t.TestSkinSection("test_skin_export_roundtrip")
    case.setUp()
    try:
        case.add_skin_rig(bone_order=(142, 141, 143))
        data, rep = ug.export_scene(case.dir, "level0")
    finally:
        case.doCleanups()
    s = ug.validate_pack(data)
    names = s["STRS"][0].decode("utf-8").split("\n")

    def namer(x):
        x = x or ""
        if x not in names:
            names.append(x)
        return names.index(x)

    nmat = s["MATS"][1]
    anim = dict(
        clips=[
            dict(name="wave", sample_rate=30.0, start=0.0, stop=2.0, flags=2, tracks=[
                dict(path="Rig/hip/knee", channel=ug.ANIM_CH_ROT, keys=ROT_KEYS),
                dict(path="Rig/hip/knee/foot", channel=ug.ANIM_CH_EULER, keys=[(0.0, (0.0, 0.0, 0.0)), (2.0, (0.0, 0.0, 90.0))]),
                dict(path="", channel=ug.ANIM_CH_POS, keys=[(0.0, (0.0, 0.0, 0.0)), (1.0, (0.0, 1.0, 0.0)), (2.0, (0.0, 0.0, 0.0))]),
                dict(path="Missing/Node", channel=ug.ANIM_CH_POS, keys=[(0.0, (0.0, 0.0, 0.0)), (1.0, (1.0, 0.0, 0.0))]),
            ]),
            dict(name="settle", sample_rate=30.0, start=0.0, stop=1.0, flags=0, tracks=[
                dict(path="Rig/hip/knee", channel=ug.ANIM_CH_SCALE, keys=[(0.0, (1.5, 1.5, 1.5))]),
            ]),
        ],
        controllers=[dict(
            name="Ctl", layer=0, default_state=0,
            params=[dict(name="go", type=4, default=1.0), dict(name="stop", type=9, default=0.0)],
            states=[dict(name="Idle", motion=-1, flags=0, speed=1.0), dict(name="Wave", motion=CLIP_WAVE, flags=1, speed=1.0),
                    dict(name="Settle", motion=CLIP_SETTLE, flags=0, speed=1.0)],
            transitions=[
                dict(from_state=0, to_state=1, flags=0, duration=0.0, exit_time=0.0, conditions=[dict(param="go", mode=1, threshold=0.0)]),
                dict(from_state=1, to_state=2, flags=0, duration=0.1, exit_time=0.0, conditions=[dict(param="stop", mode=1, threshold=0.0)]),
                dict(from_state=2, to_state=0, flags=1, duration=0.0, exit_time=1.0, conditions=[]),
            ])],
    )
    particles = [dict(
        name="Fx/Sparks", flags=ug.PART_F_LOOP | ug.PART_F_PLAY | ug.PART_F_EMISSION | ug.PART_F_SHAPE | ug.PART_F_COLOR | ug.PART_F_SIZE, duration=2.0,
        simulation_speed=1.0, life_state=3, life_scalar=1.5, life_min=0.5, speed_state=0, speed_scalar=2.0, size_state=0, size_scalar=0.1,
        gravity_state=0, gravity_scalar=0.2, max_particles=100, start_color_min=(1, 1, 1, 1), start_color_max=(1, 0.5, 0, 1),
        emission_enabled=1, rate_state=0, rate_scalar=20.0, burst_count=1, shape_enabled=1, shape_type=4, shape_angle=25.0, shape_radius=0.2,
        shape_thickness=1.0, shape_arc=360.0, render_mode=0, material=0 if nmat else -1,
        colors=[(0.0, (1, 1, 0, 1)), (1.0, (1, 0, 0, 0))], sizes=[(0.0, 1.0), (1.0, 0.0)], pos=(0, 1, 0))]
    secs = []
    for tag, (data_b, cnt) in s.items():
        if tag == "STRS":
            continue
        secs.append((tag, data_b, cnt))
    ab, ac = ug.anim_section(anim, namer)
    owners = [dict(kind=0, source=0, prefab=-1, path=nodes_name, controller=0, clip=-1, flags=ug.ANOW_F_ENABLED | ug.ANOW_F_PLAY | ug.ANOW_F_ACTIVE,
                   speed=1.0, pos=(0, 0, 0), quat=(0, 0, 0, 1), scale=(1, 1, 1))]
    links = [(0, 0, "")]
    ob, oc = ug.anow_section(owners, links, namer)
    pb, pc = ug.particle_section(particles, namer)
    bb, bc = ug.pbrs_section([(0, 0.0, 5, 10, 1, 0.0, 1.0)])
    secs += [("ANIM", ab, ac), ("PART", pb, pc), ("ANOW", ob, oc), ("PBRS", bb, bc)]
    # keep STRS where the directory had it (after INDX in the exporter): rebuild the list in the original tag order, new tags last
    order = list(s.keys())
    out = []
    strs = ("STRS", "\n".join(names).encode("utf-8"), len(names))
    for tag in order:
        out.append(strs if tag == "STRS" else next(x for x in secs if x[0] == tag))
    out += [x for x in secs if x[0] not in order]
    return ug.write_pack(out), names


def main(out):
    data, names = build()
    s = ug.validate_pack(data)
    for tag in ("ANIM", "PART", "ANOW", "PBRS", "SKIN"):
        assert tag in s, "no %s section" % tag
    open(out, "wb").write(data)
    print("wrote %s: %d bytes, clips=%d keys=%d particles=%d owners=%d bursts=%d" % (out, len(data), struct.unpack_from("<i", s["ANIM"][0], 8)[0], s["ANIM"][1],
                                                                                    s["PART"][1], s["ANOW"][1], s["PBRS"][1]))


if __name__ == "__main__":
    main(sys.argv[1])
