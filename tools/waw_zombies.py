#!/usr/bin/env python3
"""Nazi Zombies (WaW SP zombie maps: nazi_zombie_asylum = Verrückt, nazi_zombie_sumpf = Shi No Numa) -> the zombie sections of a GSV3
map pack (tools/waw_mappack.py calls plan() / sections() when the fastfile is a zombie map). BYOG: everything comes from the player's own
fastfiles at build time (the map zone, its <map>_patch.ff, common.ff); nothing of the game is in this repo.

Sections (docs/map_pack.md "Zombie maps"):
  CZOM  text rules + layout, one record per line, fields separated by TAB (vectors = 3 numbers separated by spaces, Unity metres):
          czom  <version> <map>                                     first line
          var   <zombie_var> <value>                                level.zombie_vars after set_zombie_var (mp/zombiemode.csv overrides, div)
          weapon <name> <cost> <ammo cost> <mp code> <box 0/1> <grenade 0/1> <limit> <damage> <min damage> <max dmg range in>
                 <min dmg range in> <melee> <fire ms> <clip> <max ammo> <shots> <class> <reload ms> <19 location multipliers ,>
          start <pistol> <grenade>                                   level.laststandpistol (the start pistol, a cost-0 weapon row) + the
                                                                    round_start stielhandgranate
          perk  <specialty> <cost>                                  _zombiemode_perks.gsc vending_trigger_think costs
          powerup <name>                                            include_powerup list of the map script
          spawn <xyz> <fwd x z> <script_noteworthy>                 initial_spawn_points structs (player starts, Verrückt: north / south)
          spawner <i> <xyz> <targetname> <flags> <script_string>    zombie spawners (flags: 1 zombie_spawner_init, 2 targeted by a blocker
                                                                    (locked until it opens), 4 riser, 8 later_round_spawners)
          zone  <i> <name> <min xyz> <max xyz> <spawner group>      info_volume of manage_zone (their target = a spawner group)
          window <i> <xyz> <fwd x z> <chunk pieces ,> <clip piece> <rebuild xyz> <radius m> <height m> <noteworthy> <string>
          door  <i> <cost> <flag> <noteworthy> <min xyz> <max xyz> <pieces ,> <spawner groups ,>   zombie_door (trigger box)
          dpiece <piece> <kind 0 move / 1 rotate / 2 slide_apart> <vector xyz m | angles p y r> <seconds>
          debris <i> <cost> <flag> <noteworthy> <min xyz> <max xyz> <junk pieces ,> <clip pieces ,> <spawner groups ,>
          dmove <piece> <dest xyz> <seconds>                        debris junk with script_linkto -> the struct it moves to
          wall  <i> <weapon> <min xyz> <max xyz> <model piece>      weapon_upgrade (wall buy)
          chest <i> <cost> <start 0/1> <min xyz> <max xyz> <lid piece> <base piece> <weapon spawn xyz> <rubble piece> <noteworthy>
          perkm <i> <specialty> <min xyz> <max xyz> <machine piece>
          power <min xyz> <max xyz> <switch piece>                  use_master_switch
          volume <name> <min xyz> <max xyz>                         playable_area (power-up drops)
          rig   <clip slot> <clip index> <xanim name>               which CZRG clip plays which slot
          rigbone <name> <index>                                    j_head / j_neck / j_spine4 / j_mainroot in the CZRG skeleton (shot traces)
          (codwaw-zmaps, maps with hellhound rounds only = _zombiemode.gsc calls maps\_zombiemode_dogs::init: Shi No Numa)
          dogs  <first lo hi> <next lo hi> <switch early late> <health ,> <cap> <waits ,> <wait default> <alive per player>
                <start wait s> <near far dz m>                       dog_round_tracker / dog_round_spawning / dog_health_increase /
                                                                    waiting_for_next_dog_spawn / dog_spawn_sumpf_logic (dog_rules)
          dogspawn <i> <xyz> <lightning xyz>                        zombie_spawner_dog_init actors + their target struct (dog_spawn_fx)
          dogfog <0 dog round / 1 after> <start m> <halfway m> <r g b> <seconds>   <map>_fx.csc dog_start / dog_stop SetVolFog
  CZBM  movable pieces (window chunks, door / debris parts, the box, perk machines, wall weapon models, the power switch):
          int32 hdr[8]  version 1, pieces P, verts V, indices I, collision verts CV, collision indices CI, 0, 0
          P x (int32[9] kind (0 brush model, 1 xmodel, 2 clip box), firstVert, vertCount, firstIndex, indexCount, firstColVert,
               colVertCount, firstColIndex, colIndexCount + float[9] origin xyz (Unity m), local bounds min xyz, max xyz)  = 72 B
          V x float[11] pos xyz (piece local, Unity m), uv0, uv1 (lightmap), atlas rect xywh  (the world vertex layout)
          I x int32 (relative to the piece's first vertex, Unity winding)
          CV x float[3], CI x int32 (relative): collision = the render triangles, or the cmodel box for a clip brush
  CZRG  the zombie (char_ger_honorgd_body*_1 + zombie heads, maps/_zombiemode.gsc init_anims clips) as a GPU-skinned rig like CSK1:
          int32 hdr[16] version 1, bones B, clips C, verts V, indices I, texels T, texW 1024, variants M, 0 ...
          B x (int32 parent + float[8] bind quat xyzw, pos xyz, 0)       Unity axes (WaW x fwd -> +Z, z up -> +Y), metres, feet at 0
          C x (int32[4] frames, texelFirst, flags (bit0 loop), 0 + float[4] fps, seconds, root speed m/s, 0)
          M x int32[4] firstVert, vertCount, firstIndex, indexCount       (body + head variant)
          V x (float[8] pos xyz, nrm xyz, atlas uv; int32 bones (4 x 8 bit); float[4] weights)
          I x int32 (relative to the variant's first vertex), then T x float[4] bone texture (frame f, bone b: texelFirst +
          2 (f B + b) = world quat, + 1 = world pos), pose = waw_pose.pose of the xanim (15 fps)
  CZNV  zombie navigation over the DNAV pathnodes (same node / link order as DNAV):
          int32 hdr[8]  version 1, nodes N, links L, windows W, 0 ...
          int32 revFirst[N], revCount[N], revFrom[L], revLink[L]     reverse links: node m is reached from revFrom over DNAV link revLink
          int32 linkBlock[L]  the blocker whose closed state cuts the link (window w = w, door d = 64 + d, debris b = 128 + b, -1 none):
                              links whose segment crosses the blocker's pieces (_zombiemode_blockers DisconnectPaths / ConnectPaths)
          int32 wgoal[W]      the node nearest to each exterior_goal (zombie_goto_entrance SetGoalPos), wnext W x N int32: the next
                              node toward that goal (Dijkstra over the open links, -1 = unreachable / the goal)
Stdlib only.
"""
import math
import os
import re
import struct

import waw_map as wm

VERSION = 1
INCH = 0.0254
RIG_FPS = 15
TEXW = 1024
# init_anims (maps/_zombiemode.gsc): the clips the world plays, by slot (GsvrCodZombies.Clip*)
RIG_CLIPS = ("ai_zombie_walk_v1", "ai_zombie_walk_v2", "ai_zombie_walk_fast_v1", "ai_zombie_run_v2", "ai_zombie_sprint_v1",
             "ai_zombie_sprint_v2", "ai_zombie_attack_v1", "ai_zombie_attack_forward_v1", "ai_zombie_walk_attack_v1",
             "ai_zombie_run_attack_v1", "ai_zombie_death_v1", "ai_zombie_death_v2", "ai_zombie_window_attack_arm_l_out",
             "ai_zombie_window_attack_arm_r_out", "ai_zombie_traverse_ground_v1_walk", "ai_zombie_idle_v1", "ai_zombie_traverse_v1",
             "ai_zombie_door_tear_v1")
# the zombie body clips of the Nazi Zombies pack (CZAN = the CXAN layout, tools/codwaw_pack.py run_zombies / waw_body.build): (pack name,
# xanim, layer 0). Order = role id (GsvrCodZombies.ZC* constants): APPEND ONLY. Names follow the game's anim arrays: _zombiemode.gsc
# init_anims (level._zombie_walk_melees / run_melees / deaths / window_reach / board tear / rise), _zombiemode_spawner.gsc set_run_anim
# (walk v1-v4 / run v1-v4 / sprint v1-v2 by the round's run percentage), zombie_gib_on_damage (legless = the crawler set: shot_leg_*
# _2_crawl, crawl / crawl_sprint, attack_crawl, crawl_death), do_zombie_rise (traverse_ground_*), the window climb (traverse_v1 ...)
BODY_CLIPS = (
    ("walk1", "ai_zombie_walk_v1", 0), ("walk2", "ai_zombie_walk_v2", 0), ("walk3", "ai_zombie_walk_v3", 0),
    ("walk4", "ai_zombie_walk_v4", 0), ("walkf1", "ai_zombie_walk_fast_v1", 0), ("walkf2", "ai_zombie_walk_fast_v2", 0),
    ("walkf3", "ai_zombie_walk_fast_v3", 0),
    ("run1", "ai_zombie_run_v1", 0), ("run2", "ai_zombie_run_v2", 0), ("run3", "ai_zombie_run_v3", 0), ("run4", "ai_zombie_run_v4", 0),
    ("sprint1", "ai_zombie_sprint_v1", 0), ("sprint2", "ai_zombie_sprint_v2", 0),
    ("attack1", "ai_zombie_attack_v1", 0), ("attack2", "ai_zombie_attack_v2", 0), ("attack3", "ai_zombie_attack_v3", 0),
    ("attack4", "ai_zombie_attack_v4", 0), ("attackf1", "ai_zombie_attack_forward_v1", 0), ("attackf2", "ai_zombie_attack_forward_v2", 0),
    ("wattack1", "ai_zombie_walk_attack_v1", 0), ("wattack2", "ai_zombie_walk_attack_v2", 0),
    ("rattack1", "ai_zombie_run_attack_v1", 0), ("rattack2", "ai_zombie_run_attack_v2", 0),
    ("death1", "ai_zombie_death_v1", 0), ("death2", "ai_zombie_death_v2", 0),
    ("crawl1", "ai_zombie_crawl", 0), ("crawl2", "ai_zombie_crawl_v1", 0), ("crawl3", "ai_zombie_crawl_v2", 0),
    ("crawls1", "ai_zombie_crawl_sprint", 0), ("crawls2", "ai_zombie_crawl_sprint_1", 0),
    ("cattack1", "ai_zombie_attack_crawl", 0), ("cattack2", "ai_zombie_attack_crawl_lunge", 0),
    ("cdeath1", "ai_zombie_crawl_death_v1", 0), ("cdeath2", "ai_zombie_crawl_death_v2", 0),
    ("legl", "ai_zombie_shot_leg_left_2_crawl", 0), ("legr", "ai_zombie_shot_leg_right_2_crawl", 0),
    ("idle", "ai_zombie_idle_v1", 0), ("cidle", "ai_zombie_idle_crawl", 0),
    ("rise_walk", "ai_zombie_traverse_ground_v1_walk", 0), ("rise_run", "ai_zombie_traverse_ground_v1_run", 0),
    ("rise_crawl", "ai_zombie_traverse_ground_v1_crawl", 0), ("rise_walk2", "ai_zombie_traverse_ground_v2_walk", 0),
    ("rise_fast", "ai_zombie_traverse_ground_climbout_fast", 0),
    ("win_l", "ai_zombie_window_attack_arm_l_out", 0), ("win_r", "ai_zombie_window_attack_arm_r_out", 0),
    ("climb1", "ai_zombie_traverse_v1", 0), ("climb2", "ai_zombie_traverse_v2", 0), ("climb_crawl", "ai_zombie_traverse_crawl_v1", 0),
    ("tear1", "ai_zombie_door_tear_v1", 0), ("tear2", "ai_zombie_door_tear_v2", 0), ("tear_low", "ai_zombie_door_tear_low", 0),
    ("tear_high", "ai_zombie_door_tear_high", 0), ("tear_left", "ai_zombie_door_tear_left", 0), ("tear_right", "ai_zombie_door_tear_right", 0),
    ("pound1", "ai_zombie_door_pound_v1", 0), ("taunt1", "ai_zombie_taunts_1", 0), ("taunt2", "ai_zombie_taunts_2", 0),
    # the rest of init_anims' walk1-8 / run1-5 / sprint1-4 / melee / crawl tables + set_zombie_run_cycle's deaths (ch_dazed_*_death)
    ("walk6", "ai_zombie_walk_v6", 0), ("walk7", "ai_zombie_walk_v7", 0), ("walk8", "ai_zombie_walk_v8", 0), ("walk9", "ai_zombie_walk_v9", 0),
    ("sprint4", "ai_zombie_sprint_v4", 0), ("sprint5", "ai_zombie_sprint_v5", 0), ("attack6", "ai_zombie_attack_v6", 0),
    ("wattack3", "ai_zombie_walk_attack_v3", 0), ("wattack4", "ai_zombie_walk_attack_v4", 0), ("rattack3", "ai_zombie_run_attack_v3", 0),
    ("crawl4", "ai_zombie_crawl_v3", 0), ("crawl5", "ai_zombie_crawl_v4", 0), ("crawl6", "ai_zombie_crawl_v5", 0),
    ("crawls3", "ai_zombie_crawl_sprint_2", 0),
    ("dazed_a", "ch_dazed_a_death", 0), ("dazed_b", "ch_dazed_b_death", 0), ("dazed_c", "ch_dazed_c_death", 0), ("dazed_d", "ch_dazed_d_death", 0),
    ("rise_walk2a", "ai_zombie_traverse_ground_v2_walk_alta", 0),
)
# codwaw-zmaps: the hellhounds (maps/_zombiemode_dogs.gsc + animscripts/dog_*.gsc, anim.dogAnims["zombie"]) in the same CZAN: the dog
# skeleton is renamed DOG_PREFIX + name (it shares bone names like j_head / j_spine* with the zombies but not their hierarchy), so its
# bones sit beside the zombies' in the canonical skeleton; the dog meshes are the soldiers after the 4 zombie variants (CAUD "dogs").
# Appended to BODY_CLIPS (append only); maps without dogs simply have no such xanims (empty clips, no texels).
DOG_PREFIX = "zd_"
DOG_CLIPS = (
    ("dog_run", "zombie_dog_run", 0), ("dog_run2", "zombie_dog_run_2", 0), ("dog_walk", "zombie_dog_walk", 0),
    ("dog_attack", "zombie_dog_run_attack", 0), ("dog_attack_low", "zombie_dog_run_attack_low", 0),
    ("dog_miss", "zombie_dog_run_attack_miss", 0), ("dog_bark", "zombie_dog_run_bark", 0), ("dog_start", "zombie_dog_run_start", 0),
    ("dog_idle", "zombie_dog_attackidle", 0), ("dog_growl", "zombie_dog_attackidle_growl", 0),
    ("dog_death_f", "zombie_dog_death_front", 0), ("dog_death_b", "zombie_dog_death_hit_back", 0),
    ("dog_death_l", "zombie_dog_death_hit_left", 0), ("dog_death_r", "zombie_dog_death_hit_right", 0),
    ("dog_tesla_a", "zombie_dog_tesla_death_a", 0), ("dog_tesla_b", "zombie_dog_tesla_death_b", 0),
    ("dog_jump", "zombie_dog_run_jump_40", 0),
)
BODY_CLIPS = BODY_CLIPS + DOG_CLIPS
# the dog sounds (_zombiemode_dogs.gsc dog_spawn_fx pre_spawn / bolt / spawn, dog_round_start / dark_sting / bright_sting /
# ann_vox_dog_start of the round, dog_fx_trail dog_trail_fire*, dog_death zombie_dog_death*, the dog animscripts anml_dog_*,
# dogstep_run_default, zdog_close behind the player); only requested when the map has dog rounds
DOG_SOUND_ALIASES = ("pre_spawn", "bolt", "spawn", "dog_round_start", "dark_sting", "bright_sting", "ann_vox_dog_start",
                     "dog_trail_fire", "dog_trail_fire_breath", "zombie_dog_death", "zombie_dog_death_2", "zombie_dog_death_vox",
                     "anml_dog_attack_bite", "anml_dog_attack_jump", "anml_dog_bark", "anml_dog_growl", "anml_dog_idle_look",
                     "anml_dog_run_start", "dogstep_run_default", "zdog_close")
# codwaw-zmaps: zombie maps whose own zone lacks most SOUND_ALIASES (Shi No Numa on the German retail install: 14 / 88) take the missing
# ones from these zones of the same install when an alias of the SAME NAME is there (the shared _zombiemode scripts play the same names)
ALIAS_DONORS = ("nazi_zombie_asylum", "nazi_zombie_prototype")
# not donated (size; the world never plays them): the easter-egg song, the 4 MB ambient zombie beds, the splash / numbers music
DONOR_SKIP = ("mx_eggs", "the_numbers", "mx_splash_screen", "amb_zombies_left", "amb_zombies_right")
SET_MODEL = re.compile(r'setModel\(\s*"(\w+)"\s*\)')


def dog_models(raw):
    """aitype/zombie_dog.gsc -> character/character_sp_zombie_dog*.gsc setModel (zombie_wolf, zombie_wolf_variant_a ...), in name order"""
    out = []
    for k in sorted(raw):
        if k.startswith("character/") and "zombie_dog" in k:
            for m in SET_MODEL.findall(strip_gsc(raw[k])):
                if m not in out:
                    out.append(m)
    return out


def dog_clip(name):
    """bone_prefix for waw_body.build: the dog clips play on the renamed dog skeleton"""
    return DOG_PREFIX if name.startswith("dog_") else ""


BODY_ROOT_MOTION = ("death", "cdeath", "dazed", "legl", "legr")   # clips that keep the delta part (the body falls / drops where the anim moves it)
# the Nazi Zombies sounds (CAUD path of the zombie pack, maps/_zombiemode*.gsc + clientscripts/<map>_amb.csc callers): zombie vox, the
# round music, box, perks, power, barriers, power-ups, the player's down / revive
SOUND_ALIASES = ("amb_vocals", "attack_vocals", "behind_vocals", "death_vocals", "sprint_vocals", "taunt_vocals", "crawl_vocals",
                 "crawl_vocals_slow", "board_vocals", "elec_vocals", "zombie_spawn", "zombie_head_gib", "zombie_fall", "attack_whoosh",
                 "mx_zombie_wave_1", "round_over", "mx_game_over", "mx_splash_screen", "mx_zombie_splash_screen", "mx_death",
                 "mx_eggs", "the_numbers",
                 "music_box", "box_move", "box_poof", "lid_open", "lid_close", "laugh_child", "cha_ching", "no_cha_ching", "deny",
                 "mx_jugger_jingle", "mx_jugger_sting", "mx_revive_jingle", "mx_revive_sting", "mx_speed_jingle", "mx_speed_sting",
                 "mx_doubletap_jingle", "mx_doubletap_sting", "bottle_dispense", "bottle_dispense3d", "bottle_open", "bottle_break",
                 "belch", "swallow", "perks_machine_loop", "perks_power_on", "perks_rattle",
                 "switch_flip", "turn_on", "electrical_surge", "elec_start", "elec_arc", "door_slide_open", "door_buzzer", "door_deny",
                 "repair_boards", "remove_boards", "board_slam", "break_boards", "boards_float", "break_stone", "wood_debris",
                 "stone_debris", "spawn_powerup", "spawn_powerup_loop", "powerup_grabbed", "insta_kill", "insta_kill_loop", "nuke_flash",
                 "nuked", "full_ammo", "double_point_loop", "revive_gasp", "breathing_hurt", "breathing_better", "player_death",
                 "amb_spooky", "amb_spooky_2d", "amb_zombies_left", "amb_zombies_right", "ann_vox_laugh_l", "ann_vox_laugh_r",
                 "ammo_pickup", "weap_wall", "points_loop_off", "score_tally_loop", "raygun_stinger")
# character/char_ger_honorguard_zombies.gsc: setModelFromArray(char_ger_honorgd_bodyalias) + attach(random zombie head)
RIG_VARIANTS = (("char_ger_honorgd_body1_1", "char_ger_honorgd_zombiehead1_1"), ("char_ger_honorgd_body2_1", "char_ger_honorgd_zombiehead2_3"),
                ("char_ger_honorgd_body1_1", "char_ger_honorgd_zombiehead3_2"), ("char_ger_honorgd_body2_1", "char_ger_honorgd_zombiehead4_6"))
# zombie weapon (SP name) -> the MP weapon catalogue code of the world's loadout packs (tools/codwaw_pack.py CATALOG); "" = no MP twin
MP_TWIN = {"colt": "colt", "sw_357": "m357", "walther": "wal", "nambu": "nam", "tokarev": "tok", "m1carbine": "m1c", "m1garand": "gar",
           "m1garand_gl_zombie": "gar", "gewehr43": "g43", "svt40": "svt", "stg44": "stg", "thompson": "tom", "mp40": "mp40",
           "ppsh": "ppsh", "type100_smg": "t100", "kar98k": "k98", "springfield": "spr", "mosin_rifle": "mos", "type99_rifle": "ari",
           "kar98k_scoped_zombie": "k98s", "springfield_scoped_zombie": "sprs", "ptrs41_zombie": "ptrs", "doublebarrel": "dbs",
           "doublebarrel_sawed_grip": "dbsg", "shotgun": "sg", "fg42": "fg42", "fg42_bipod": "fg42", "mg42": "mg42", "mg42_bipod": "mg42",
           "30cal": "c30", "30cal_bipod": "c30", "bar": "bar", "bar_bipod": "bar", "dp28": "dp", "dp28_bipod": "dp", "type99_lmg": "t99l",
           "stielhandgranate": "frag", "fraggrenade": "frag", "stick_grenade": "frag", "type97_frag": "frag"}
NUM_LOCS = 19


def to_unity(p):
    return (p[0] * INCH, p[2] * INCH, p[1] * INCH)


def strip_gsc(t):
    t = re.sub(r"/\*.*?\*/", " ", t, flags=re.S)
    return re.sub(r"//[^\n]*", "", t)


def round_up_to_ten(score):
    """_zombiemode_utility.gsc round_up_to_ten"""
    n = score - score % 10
    return n + 10 if n < score else n


def vec(s):
    try:
        v = [float(x) for x in (s or "").split()]
    except ValueError:
        return None
    return tuple(v) if len(v) == 3 else None


def f3(v):
    return " ".join(f"{x:.4f}" for x in v)


def fwd_of(angles):
    a = vec(angles) or (0.0, 0.0, 0.0)
    y = math.radians(a[1])
    return (math.cos(y), math.sin(y))          # game (x, y) = Unity (x, z)


# ───────────────────────── sources ─────────────────────────

def rawfiles_of(u, w):
    out = {}
    for tn, obj, _ in w.assets:
        if tn != "RawFile" or not isinstance(obj, dict):
            continue
        b = obj.get("buffer")
        n = obj.get("name")
        n = n if isinstance(n, str) else wm.kstr(n)
        if isinstance(b, wm.wz.Blob) and b.pos is not None and n:
            out[n] = bytes(u[b.pos:b.pos + max(0, obj["len"])]).decode("latin-1")
    return out


def string_tables(w):
    out = {}
    for tn, obj, _ in w.assets:
        if tn == "StringTable" and isinstance(obj, dict):
            v = wm.deref(obj.get("values"))
            cc = obj.get("columnCount") or 0
            if isinstance(v, list) and cc:
                out[wm.kstr(obj.get("name"))] = [v[i:i + cc] for i in range(0, len(v), cc)]
    return out


def weapon_defs(w):
    out = {}
    for tn, o, _ in w.assets:
        if tn != "WeaponDef" or not isinstance(o, dict):
            continue
        nm = wm.kstr(o.get("szInternalName"))
        lm = wm.deref(o.get("locationDamageMultipliers"))
        mult = list(lm.values())[:NUM_LOCS] if isinstance(lm, wm.wz.Blob) else (list(lm)[:NUM_LOCS] if isinstance(lm, list) else [])
        out[nm] = {"damage": o.get("damage") or 0, "minDamage": o.get("minDamage") or 0,
                   "maxRange": float(o.get("fMaxDamageRange") or 0.0), "minRange": float(o.get("fMinDamageRange") or 0.0),
                   "melee": o.get("iMeleeDamage") or 0, "fireMs": o.get("iFireTime") or 0, "clip": o.get("iClipSize") or 0,
                   "maxAmmo": o.get("iMaxAmmo") or 0, "shots": o.get("shotCount") or 1, "class": o.get("weapClass") or 0,
                   "reloadMs": o.get("iReloadTime") or 0, "mult": [float(x) for x in mult] + [1.0] * (NUM_LOCS - len(mult))}
    return out


def open_zone(path):
    import waw_ff
    _, u = waw_ff.load_zone(path, wm.CACHE)
    w = wm.wz.Walker(u)
    w.walk()
    return u, w


def sources(md, ff, name, log=print):
    """rawfiles (the map zone, <map>_patch.ff overrides), the string tables + SP weapon files of common.ff + the map zone."""
    raw = rawfiles_of(md.u, md.w)
    zdir = os.path.dirname(os.path.abspath(ff))
    patched = []
    p = os.path.join(zdir, name + "_patch.ff")
    if os.path.isfile(p):
        try:
            pu, pw = open_zone(p)
            pr = rawfiles_of(pu, pw)
            patched = sorted(k for k in pr if k in raw or k.startswith("maps/_zombiemode"))
            raw.update(pr)
        except Exception as e:                                   # noqa: BLE001 - the map zone's own scripts are used then
            log(f"  {name}_patch.ff unreadable ({e})")
    tables, wdefs = {}, {}
    c = os.path.join(zdir, "common.ff")
    if os.path.isfile(c):
        try:
            cu, cw = open_zone(c)
            tables = string_tables(cw)
            wdefs = weapon_defs(cw)
        except Exception as e:                                   # noqa: BLE001
            log(f"  common.ff unreadable ({e}): gsc defaults, no SP weapon numbers for the common weapons")
    wdefs.update(weapon_defs(md.w))
    return raw, tables.get("mp/zombiemode.csv", []), wdefs, patched


def is_zombie(md):
    if not any(tn == "GameWorldSp" for tn, _, _ in md.assets):
        return False
    return any(tn == "RawFile" and isinstance(o, dict) and wm.kstr(o.get("name")) == "maps/_zombiemode.gsc" for tn, o, _ in md.assets)


# ───────────────────────── rules (the gsc scripts) ─────────────────────────
SZV = re.compile(r'set_zombie_var\(\s*"(\w+)"\s*,\s*([-\w.]+)\s*(?:,\s*([\d.]+)\s*)?\)')
AZW = re.compile(r'add_zombie_weapon\(\s*"(\w+)"\s*,\s*&?"[^"]*"\s*,\s*(\d+)\s*(?:,\s*"[^"]*"\s*)?(?:,\s*(\d+)\s*)?(?:,\s*(\d+)\s*)?\)')
INCW = re.compile(r'include_weapon\(\s*"(\w+)"\s*\)')
INCP = re.compile(r'include_powerup\(\s*"(\w+)"\s*\)')
LIMW = re.compile(r'add_limited_weapon\(\s*"(\w+)"\s*,\s*(\d+)\s*\)')
PERKC = re.compile(r'case\s+"(specialty_\w+)"\s*:\s*cost\s*=\s*(\d+)\s*;')


def zombie_vars(raw, table):
    """level.zombie_vars: the first set_zombie_var per var in _zombiemode / _powerups / _perks / the map script (later calls are
    cheat / debug branches), the table mp/zombiemode.csv first (set_zombie_var: TableLookUp col 1 -> int), then / div."""
    tab = {r[0]: r[1] for r in table if len(r) >= 2}
    out = {}
    for f in ("maps/_zombiemode.gsc", "maps/_zombiemode_powerups.gsc", "maps/_zombiemode_perks.gsc", "maps/_zombiemode_spawner.gsc",
              "maps/_zombiemode_blockers.gsc", "maps/_zombiemode_weapons.gsc", "maps/_zombiemode_dogs.gsc"):
        for k, v, div in SZV.findall(strip_gsc(raw.get(f, ""))):
            if k in out:
                continue
            if v in ("true", "false"):
                val = 1.0 if v == "true" else 0.0
            else:
                try:
                    val = float(v)
                except ValueError:
                    continue
            if tab.get(k, "") != "":
                try:
                    val = float(int(tab[k]))
                except ValueError:
                    pass
            if div:
                val = val / float(div)
            out[k] = val
    return out


def weapon_rules(raw, name, table, wdefs):
    """level.zombie_weapons: add_zombie_weapon of init_weapons + the map's main, only names of include_weapon (when the map has the
    list), cost / ammo cost from mp/zombiemode.csv (round_up_to_ten) else the gsc, ammo cost = round_up_to_ten(int(cost * 0.5));
    box = treasure_chest_ChooseRandomWeapon (every zombie weapon but mine_bouncing_betty); grenade = WeaponType grenade (wall buy
    ammo costs the full price)."""
    tab = {r[0]: r for r in table if len(r) >= 2}
    mg = strip_gsc(raw.get(f"maps/{name}.gsc", ""))
    inc = INCW.findall(mg)
    lim = dict((k, int(v)) for k, v in LIMW.findall(mg))
    out = []
    seen = set()
    calls = []
    # the map's main adds its own weapons before include_weapons() (mine_bouncing_betty): added whatever the include list says
    main = mg.split("include_weapons()", 1)[0]
    calls += [(c, True) for c in AZW.findall(main)]
    calls += [(c, False) for c in AZW.findall(strip_gsc(raw.get("maps/_zombiemode_weapons.gsc", "")))]
    for (wn, cost, var, ammo), forced in calls:
        if wn in seen or (inc and not forced and wn not in inc):
            continue
        seen.add(wn)
        c = int(cost)
        a = int(ammo) if ammo else None
        t = tab.get(wn)
        if t and len(t) > 1 and t[1] != "":
            c = round_up_to_ten(int(t[1]))
        if t and len(t) > 2 and t[2] != "":
            a = round_up_to_ten(int(t[2]))
        if a is None:
            a = round_up_to_ten(int(c * 0.5))
        d = wdefs.get(wn, {})
        out.append({"name": wn, "cost": c, "ammo": a, "mp": MP_TWIN.get(wn, ""), "box": 0 if wn == "mine_bouncing_betty" else 1,
                    "grenade": 1 if d.get("class") == 5 else 0, "limit": lim.get(wn, 0), "def": d})
    return out


LSP = re.compile(r'level\.laststandpistol\s*=\s*"(\w+)"')


def start_weapon(raw, weapons, wdefs):
    """level.laststandpistol of _zombiemode.gsc main ("colt": the pistol of the start loadout and of last stand; the start loadout
    itself is the engine's / _loadout.gsc, not in the zone): a weapon row with cost 0, never in the box."""
    m = LSP.search(strip_gsc(raw.get("maps/_zombiemode.gsc", "")))
    name = m.group(1) if m else "colt"
    if not any(w["name"] == name for w in weapons):
        weapons.append({"name": name, "cost": 0, "ammo": 0, "mp": MP_TWIN.get(name, ""), "box": 0, "grenade": 0, "limit": 0,
                        "def": wdefs.get(name, {})})
    return name


def perk_costs(raw):
    return [(k, int(v)) for k, v in PERKC.findall(strip_gsc(raw.get("maps/_zombiemode_perks.gsc", "")))]


def powerups(raw, name):
    return INCP.findall(strip_gsc(raw.get(f"maps/{name}.gsc", "")))


# ───────────────────────── layout (the map's entities) ─────────────────────────

class Pieces:
    """Movable / buyable things drawn by the world: brush models (local space in the GfxWorld), script_model xmodels, clip boxes."""

    def __init__(self, md):
        self.md = md
        self.items = []
        self.by_ent = {}
        self.xm = None
        self.cb = None

    def _xmodels(self):
        if self.xm is None:
            self.xm = {}
            for tn, obj, _ in self.md.assets:
                if tn == "XModel" and isinstance(obj, dict):
                    n = obj["name"] if isinstance(obj["name"], str) else wm.kstr(obj["name"])
                    self.xm.setdefault(n.lstrip(","), obj)
        return self.xm

    def _cmodels(self):
        if self.cb is None:
            try:
                self.cb = [(tuple(c["mins"]), tuple(c["maxs"])) for c in wm.items(self.md.c["cmodels"])]
            except Exception:                                     # noqa: BLE001
                self.cb = []
        return self.cb

    def add(self, ei, e):
        """piece index of entity ei (script_brushmodel "*N" / script_model), -1 when there is nothing to draw or collide."""
        if ei in self.by_ent:
            return self.by_ent[ei]
        o = vec(e.get("origin")) or (0.0, 0.0, 0.0)
        p = None
        mdl = e.get("model", "")
        if mdl.startswith("*"):
            try:
                k = int(mdl[1:])
            except ValueError:
                k = -1
            bm = self.md.brushmodels[k] if 0 <= k < len(self.md.brushmodels) else None
            surfs = []
            if bm and bm["surfaceCount"] and bm["startSurfIndex"] < len(self.md.surfaces):
                s0 = bm["startSurfIndex"]
                surfs = [s for s in self.md.surfaces[s0:s0 + bm["surfaceCount"]]]
            cb = self._cmodels()[k] if 0 <= k < len(self._cmodels()) else None
            if surfs:
                p = {"kind": 0, "ent": ei, "origin": o, "surfs": surfs, "box": cb}
            elif cb is not None:
                p = {"kind": 2, "ent": ei, "origin": o, "box": cb}
        elif e.get("classname") == "script_model" and mdl:
            xm = self._xmodels().get(mdl)
            if isinstance(xm, dict) and xm.get("numLods", 0) > 0:
                a = vec(e.get("angles")) or (0.0, 0.0, 0.0)
                p = {"kind": 1, "ent": ei, "origin": o, "xm": xm, "axis": angles_axis(*a), "model": mdl}
        if p is None:
            self.by_ent[ei] = -1
            return -1
        self.by_ent[ei] = len(self.items)
        self.items.append(p)
        return len(self.items) - 1


def angles_axis(p, y, r):
    cp, sp = math.cos(math.radians(p)), math.sin(math.radians(p))
    cy, sy = math.cos(math.radians(y)), math.sin(math.radians(y))
    cr, sr = math.cos(math.radians(r)), math.sin(math.radians(r))
    return [[cp * cy, cp * sy, -sp], [sr * sp * cy - cr * sy, sr * sp * sy + cr * cy, sr * cp],
            [cr * sp * cy + sr * sy, cr * sp * sy - sr * cy, cr * cp]]


def trigger_box(md, e, pieces):
    """AABB (Unity m) of a trigger brush entity: its cmodel bounds around the entity origin; a 64 x 64 x 72 box without a model."""
    o = vec(e.get("origin")) or (0.0, 0.0, 0.0)
    lo, hi = (-32.0, -32.0, 0.0), (32.0, 32.0, 72.0)
    mdl = e.get("model", "")
    if mdl.startswith("*"):
        cb = pieces._cmodels()
        try:
            k = int(mdl[1:])
            if 0 <= k < len(cb):
                lo, hi = cb[k]
        except ValueError:
            pass
    a = to_unity((o[0] + lo[0], o[1] + lo[1], o[2] + lo[2]))
    b = to_unity((o[0] + hi[0], o[1] + hi[1], o[2] + hi[2]))
    return tuple(min(a[k], b[k]) for k in range(3)), tuple(max(a[k], b[k]) for k in range(3))


def layout(md, name):
    ents = md.ents
    by_tn, by_link = {}, {}
    for i, e in enumerate(ents):
        if e.get("targetname"):
            by_tn.setdefault(e["targetname"], []).append(i)
        if e.get("script_linkname"):
            by_link.setdefault(e["script_linkname"], []).append(i)
    pieces = Pieces(md)
    L = {"spawns": [], "spawners": [], "zones": [], "windows": [], "doors": [], "debris": [], "walls": [], "chests": [], "perks": [],
         "power": None, "volumes": []}
    tgt = lambda e: by_tn.get(e.get("target", ""), []) if e.get("target") else []   # noqa: E731

    for i, e in enumerate(ents):
        if e.get("targetname") == "initial_spawn_points":
            o = vec(e.get("origin"))
            if o:
                L["spawns"].append((to_unity(o), fwd_of(e.get("angles")), e.get("script_noteworthy", "")))
    # spawner groups opened by a blocker (door pieces / debris junk targeting them; _zombiemode_blockers add_new_zombie_spawners)
    spawner_names = set(e.get("targetname", "") for e in ents if e.get("classname", "").startswith("actor_")) - {""}
    blocker_groups = set()
    for i, e in enumerate(ents):
        if e.get("targetname") in ("zombie_door", "zombie_debris"):
            for j in tgt(e):
                for g in (ents[j].get("target"), ents[j].get("script_string")):
                    if g in spawner_names:
                        blocker_groups.add(g)
    for i, e in enumerate(ents):
        nw = e.get("script_noteworthy", "")
        if not e.get("classname", "").startswith("actor_") or nw not in ("zombie_spawner", "later_round_spawners"):
            continue
        o = vec(e.get("origin"))
        if not o:
            continue
        tn = e.get("targetname", "")
        fl = (1 if tn == "zombie_spawner_init" else 0) | (2 if tn in blocker_groups else 0) | \
             (4 if e.get("script_string") == "riser" else 0) | (8 if nw == "later_round_spawners" else 0)
        L["spawners"].append((len(L["spawners"]), to_unity(o), tn, fl, e.get("script_string", "")))
    for i, e in enumerate(ents):
        if e.get("classname") == "info_volume" and e.get("target"):
            lo, hi = trigger_box(md, e, pieces)
            L["zones"].append((len(L["zones"]), e.get("targetname", ""), lo, hi, e["target"]))
        if e.get("targetname") == "playable_area":
            lo, hi = trigger_box(md, e, pieces)
            L["volumes"].append(("playable_area", lo, hi))
    # windows: exterior_goal structs -> the boards (_zombiemode_blockers blocker_init: targets, "clip" = the clip brush, the struct of
    # the same targetname = the rebuild trigger location with radius / height)
    for i, e in enumerate(ents):
        if e.get("targetname") != "exterior_goal":
            continue
        o = vec(e.get("origin"))
        if not o:
            continue
        chunks, clip, trig = [], -1, None
        for j in tgt(e):
            t = ents[j]
            if t.get("classname") == "script_struct":
                trig = t
                continue
            pi = pieces.add(j, t)
            if pi < 0:
                continue
            if t.get("script_noteworthy") == "clip":
                clip = pi
            else:
                chunks.append(pi)
        to = vec(trig.get("origin")) if trig else o
        rad = float(trig.get("radius", 96)) if trig else 96.0
        hgt = float(trig.get("height", 96)) if trig else 96.0
        L["windows"].append((len(L["windows"]), to_unity(o), fwd_of(e.get("angles")), chunks, clip, to_unity(to or o), rad * INCH, hgt * INCH,
                             e.get("script_noteworthy", ""), e.get("script_string", "")))
    for i, e in enumerate(ents):
        tn = e.get("targetname")
        if tn == "zombie_door":
            lo, hi = trigger_box(md, e, pieces)
            ps, groups, dp = [], [], []
            for j in tgt(e):
                t = ents[j]
                pi = pieces.add(j, t)
                if pi < 0:
                    continue
                ps.append(pi)
                kind, v = 0, (0.0, 0.0, 0.0)
                if t.get("script_angles"):
                    kind, v = 1, vec(t["script_angles"]) or (0.0, 0.0, 0.0)
                elif t.get("script_vector"):
                    kind, v = 0, to_unity(vec(t["script_vector"]) or (0.0, 0.0, 0.0))
                if t.get("script_string") == "slide_apart":
                    kind = 2
                dp.append((pi, kind, v, float(t.get("script_transition_time", 1))))
                for g in (t.get("target"), t.get("script_string")):
                    if g and g in blocker_groups and g not in groups:
                        groups.append(g)
            L["doors"].append((len(L["doors"]), int(e.get("zombie_cost", 1000)), e.get("script_flag", ""), e.get("script_noteworthy", ""),
                               lo, hi, ps, groups, dp))
        elif tn == "zombie_debris":
            lo, hi = trigger_box(md, e, pieces)
            junk, clips, groups, moves = [], [], [], []
            for j in tgt(e):
                t = ents[j]
                pi = pieces.add(j, t)
                if pi < 0:
                    continue
                if t.get("script_noteworthy") == "clip":
                    clips.append(pi)
                else:
                    junk.append(pi)
                    lk = t.get("script_linkto")
                    dst = [k for k in by_link.get(lk, []) if ents[k].get("classname") == "script_struct"] if lk else []
                    if dst:
                        d = vec(ents[dst[0]].get("origin"))
                        if d:
                            moves.append((pi, to_unity(d), float(t.get("script_transition_time", 0.5))))
                if t.get("target") and t["target"] in blocker_groups and t["target"] not in groups:
                    groups.append(t["target"])
            L["debris"].append((len(L["debris"]), int(e.get("zombie_cost", 1000)), e.get("script_flag", ""), e.get("script_noteworthy", ""),
                                lo, hi, junk, clips, groups, moves))
        elif tn == "weapon_upgrade":
            lo, hi = trigger_box(md, e, pieces)
            mp = -1
            for j in tgt(e):
                mp = pieces.add(j, ents[j])
                if mp >= 0:
                    break
            L["walls"].append((len(L["walls"]), e.get("zombie_weapon_upgrade", ""), lo, hi, mp))
        elif tn == "treasure_chest_use":
            lo, hi = trigger_box(md, e, pieces)
            lid = base = rub = -1
            spawn = None
            for j in tgt(e):
                lid = pieces.add(j, ents[j])
                for k in tgt(ents[j]):
                    so = vec(ents[k].get("origin"))
                    spawn = to_unity(so) if so else spawn
                    for b in tgt(ents[k]):
                        base = pieces.add(b, ents[b])
            nw = e.get("script_noteworthy", "")
            for k, t in enumerate(ents):
                if nw and t.get("script_noteworthy") == nw + "_rubble":
                    rub = pieces.add(k, t)
            L["chests"].append((len(L["chests"]), int(e.get("zombie_cost", 950)), 1 if nw == "start_chest" else 0, lo, hi, lid, base,
                                spawn or tuple((lo[k] + hi[k]) * 0.5 for k in range(3)), rub, nw))
        elif tn == "zombie_vending":
            lo, hi = trigger_box(md, e, pieces)
            mp = -1
            for j in tgt(e):
                mp = pieces.add(j, ents[j])
            L["perks"].append((len(L["perks"]), e.get("script_noteworthy", ""), lo, hi, mp))
        elif tn == "use_master_switch":
            lo, hi = trigger_box(md, e, pieces)
            sw = -1
            for k, t in enumerate(ents):
                if t.get("targetname") == "master_switch":
                    sw = pieces.add(k, t)
            L["power"] = (lo, hi, sw)
    return L, pieces


# ───────────────────────── electric traps (maps/<map>.gsc init_elec_trap_trigs) ─────────────────────────
# Verrückt: two throw switches (trigger_use targetname gas_access, script_string north / south) with a damage trigger_multiple + fire
# points on the same target. electric_trap_think: zombie_cost 1000, needs the master switch (is_available), electric_trap_fx lives
# wait(25) s, then wait(25) before the valves are back. Numbers come from the map script; TRAP_DEFAULTS only fills what a regex misses.
TRAP_DEFAULTS = {"cost": 1000, "active": 25.0, "cool": 25.0}


def trap_rules(raw, name):
    """Trap rules of the map script, None when the map has no init_elec_trap_trigs call (Shi No Numa uses other, bigger traps)."""
    src = strip_gsc(raw.get("maps/" + name + ".gsc", ""))
    if "init_elec_trap_trigs()" not in src or "gas_access" not in src:
        return None
    d = dict(TRAP_DEFAULTS)
    th = _func_body(src, "electric_trap_think")
    m = re.search(r"self\.zombie_cost\s*=\s*(\d+)\s*;", th)
    if m:
        d["cost"] = int(m.group(1))
    m = re.search(r"elec_done\"\s*\)\s*;(?:(?!wait\().)*?wait\(\s*([\d.]+)\s*\)", th, re.S)
    if m:
        d["cool"] = float(m.group(1))
    fx = _func_body(src, "electric_trap_fx")
    m = re.search(r"wait\(\s*([\d.]+)\s*\)", fx)
    if m:
        d["active"] = float(m.group(1))
    return d


def trap_layout(ents, box_fn):
    """The traps of a map: [(side, use_lo, use_hi, dmg_lo, dmg_hi)], sorted north first, from the trigger_use entities named gas_access
    and the trigger_multiple sharing their target. box_fn(entity) = AABB in Unity metres."""
    out = []
    for e in ents:
        if e.get("targetname") != "gas_access" or e.get("classname") != "trigger_use" or not e.get("target"):
            continue
        dm = [t for t in ents if t.get("targetname") == e["target"] and t.get("classname") == "trigger_multiple"]
        if not dm:
            continue
        ulo, uhi = box_fn(e)
        dlo, dhi = box_fn(dm[0])
        out.append((e.get("script_string", ""), ulo, uhi, dlo, dhi))
    out.sort(key=lambda t: (t[0] != "north", t[0]))
    return out


# ───────────────────────── hellhounds (maps/_zombiemode_dogs.gsc) ─────────────────────────
# Shi No Numa (and Der Riese) run dog rounds: _zombiemode.gsc calls maps\_zombiemode_dogs::init(), whose init starts dog_round_tracker
# (Verrückt ships the script too, but its _zombiemode.gsc does not call it). Every number below is read from the map's own scripts;
# DOG_DEFAULTS only fills a value a regex does not find (the shipped Shi No Numa numbers).
DOG_DEFAULTS = {"first": (5, 8), "next": (4, 6), "count_switch": 3, "per_player": (6, 8), "health": (350, 700, 1000, 1250), "cap": 1250,
                "waits": (3.0, 2.5, 2.0), "wait_default": 1.5, "alive_per_player": 2, "start_wait": 7.0, "near": 200.0, "far": 700.0,
                "dz": 100.0}
RIR = r"randomintrange\(\s*(\d+)\s*,\s*(\d+)\s*\)"


def _func_body(src, name):
    """the text of a gsc function body (braces counted), '' when missing"""
    m = re.search(r"(?m)^\s*" + re.escape(name) + r"\s*\([^)]*\)\s*\{", src)
    if not m:
        return ""
    i, depth = m.end(), 1
    while i < len(src) and depth:
        depth += {"{": 1, "}": -1}.get(src[i], 0)
        i += 1
    return src[m.end():i - 1]


def dog_rules(raw):
    """The dog round rules of the map, None when the map has no dog rounds (no _zombiemode_dogs.gsc, or _zombiemode.gsc does not call
    its init / the init does not start dog_round_tracker). Sources: dog_round_tracker (first round randomintrange(5, 8), then
    round + randomintrange(4, 6); randomintrange's max is exclusive), dog_round_spawning (players * 6 dogs while dog_round_count < 3,
    then players * 8; at most valid players * 2 alive; wait(7) after the announcer), dog_health_increase (350 / 700 / 1000 / 1250 by
    dog_round_count, capped), waiting_for_next_dog_spawn (3 / 2.5 / 2, else 1.5 s, minus count / max), dog_spawn_sumpf_logic (a
    spawner 200-700 units from the hunted player and within 100 units of its height)."""
    mode = strip_gsc(raw.get("maps/_zombiemode.gsc", ""))
    src = strip_gsc(raw.get("maps/_zombiemode_dogs.gsc", ""))
    if not src or "_zombiemode_dogs::init" not in mode:
        return None
    init = _func_body(src, "init")
    if "dog_round_tracker" not in init:
        return None
    d = {k: (list(v) if isinstance(v, tuple) else v) for k, v in DOG_DEFAULTS.items()}
    tr = _func_body(src, "dog_round_tracker")
    m = re.search(r"next_dog_round\s*=\s*" + RIR, tr)
    if m:
        d["first"] = [int(m.group(1)), int(m.group(2))]
    m = re.search(r"next_dog_round\s*=\s*level\.round_number\s*\+\s*" + RIR, tr)
    if m:
        d["next"] = [int(m.group(1)), int(m.group(2))]
    sp = _func_body(src, "dog_round_spawning")
    m = re.search(r"dog_round_count\s*<\s*(\d+)", sp)
    if m:
        d["count_switch"] = int(m.group(1))
    pp = [int(x) for x in re.findall(r"max\s*=\s*players\.size\s*\*\s*(\d+)", sp)]
    if len(pp) >= 2:
        d["per_player"] = pp[:2]
    m = re.search(r"get_enemy_count\(\)\s*>=\s*num_player_valid\s*\*\s*(\d+)", sp)
    if m:
        d["alive_per_player"] = int(m.group(1))
    m = re.search(r"play_dog_round\s*\)\s*;\s*wait\s*\(\s*([\d.]+)\s*\)", sp)
    if m:
        d["start_wait"] = float(m.group(1))
    hi = _func_body(src, "dog_health_increase")
    hs = re.findall(r"dog_round_count\s*==\s*(\d+)\s*\)\s*\{\s*level\.dog_health\s*=\s*(\d+)", hi)
    if hs:
        d["health"] = [int(h) for _, h in sorted(hs, key=lambda x: int(x[0]))]
    m = re.search(r"level\.dog_health\s*>\s*(\d+)", hi)
    if m:
        d["cap"] = int(m.group(1))
    wf = _func_body(src, "waiting_for_next_dog_spawn")
    ws = re.findall(r"dog_round_count\s*==\s*(\d+)\s*\)\s*\{\s*default_wait\s*=\s*([\d.]+)", wf)
    if ws:
        d["waits"] = [float(w) for _, w in sorted(ws, key=lambda x: int(x[0]))]
    m = re.search(r"else\s*\{\s*default_wait\s*=\s*([\d.]+)", wf)
    if m:
        d["wait_default"] = float(m.group(1))
    lg = _func_body(src, "dog_spawn_sumpf_logic")
    m = re.search(r">\s*\(\s*(\d+)\s*\*\s*\1\s*\)\s*&&\s*DistanceSquared\([^;]*?<\s*\(\s*(\d+)\s*\*\s*\2\s*\)", lg)
    if m:
        d["near"], d["far"] = float(m.group(1)), float(m.group(2))
    m = re.search(r"\)\s*>\s*(\d+)\s*\*\s*\1\s*\)", lg[lg.find("origin[2]"):] if "origin[2]" in lg else "")
    if m:
        d["dz"] = float(m.group(1))
    return d


VOLFOG = re.compile(r"SetVolFog\(\s*([-\d.]+)\s*,\s*([-\d.]+)\s*,\s*([-\d.]+)\s*,\s*([-\d.]+)\s*,\s*([-\d.]+)\s*,\s*([-\d.]+)\s*,\s*([-\d.]+)"
                    r"\s*,\s*([-\d.]+)\s*\)")


def dog_fog(raw, name):
    """clientscripts/<map>_fx.csc dog_start_monitor / dog_stop_monitor: the SetVolFog of the dog round and the one after it
    -> [(0 start / 1 stop, start m, halfway m, (r, g, b), transition s)] (start / halfway distances in Unity metres)."""
    out = []
    src = strip_gsc(raw.get(f"clientscripts/{name}_fx.csc", ""))
    for k, fn in enumerate(("dog_start_monitor", "dog_stop_monitor")):
        m = VOLFOG.search(_func_body(src, fn))
        if m:
            v = [float(x) for x in m.groups()]
            out.append((k, v[0] * INCH, v[1] * INCH, (v[4], v[5], v[6]), v[7]))
    return out


def dog_spawns(md):
    """level.enemy_dog_spawns = getEntArray("zombie_spawner_dog_init", "targetname") (the map's zone management adds no more: the
    Shi No Numa additions are commented out) -> [(spawner xyz, lightning struct xyz)]; dog_spawn_fx plays the lightning at the
    spawner's target struct."""
    ents = md.ents
    by_tn = {}
    for i, e in enumerate(ents):
        if e.get("targetname"):
            by_tn.setdefault(e["targetname"], []).append(i)
    out = []
    for e in ents:
        if e.get("targetname") != "zombie_spawner_dog_init" or not e.get("classname", "").startswith("actor_"):
            continue
        o = vec(e.get("origin"))
        if not o:
            continue
        fx = o
        for j in by_tn.get(e.get("target", ""), []) if e.get("target") else []:
            so = vec(ents[j].get("origin"))
            if so:
                fx = so
                break
        out.append((to_unity(o), to_unity(fx)))
    return out


# ───────────────────────── the zombie rig ─────────────────────────

def u_pos(p):
    return (-p[1] * INCH, p[2] * INCH, p[0] * INCH)


def u_dir(n):
    v = (-n[1], n[2], n[0])
    ln = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    return (v[0] / ln, v[1] / ln, v[2] / ln) if ln > 1e-12 else (0.0, 1.0, 0.0)


def u_quat(q):
    n = math.sqrt(sum(x * x for x in q)) or 1.0
    x, y, z, w = (c / n for c in q)
    if w < 0:
        x, y, z, w = -x, -y, -z, -w
    return (y, -z, -x, w)


def root_speed(parts):
    """|root motion| / duration in game units per second from XAnimParts.deltaPart (the stored delta: frames = uint16 x 3 per key,
    trans = mins + size * raw); 0 when the clip has none."""
    dp = parts.get("deltaPart")
    dp = dp[0] if isinstance(dp, list) and dp else dp
    if not isinstance(dp, dict):
        return 0.0
    tr = dp.get("trans")
    tr = tr[0] if isinstance(tr, list) and tr else tr
    if not isinstance(tr, dict) or not tr.get("size"):
        return 0.0
    fr = tr["u"]["frames"]
    mins = fr["mins"]["v"]
    size = fr["size"]["v"]
    src = fr["frames"].get("_1") if tr.get("smallTrans") else fr["frames"].get("_2")
    if not isinstance(src, wm.wz.Blob) or src.pos is None:
        return 0.0
    n = tr["size"] + 1
    fmt = "B" if tr.get("smallTrans") else "H"
    raw = struct.unpack_from(f"<{3 * n}{fmt}", src.u, src.pos)
    a = [mins[k] + size[k] * raw[k] for k in range(3)]
    b = [mins[k] + size[k] * raw[3 * (n - 1) + k] for k in range(3)]
    dur = parts["numframes"] / parts["framerate"] if parts.get("framerate") else 0.0
    d = math.sqrt((b[0] - a[0]) ** 2 + (b[1] - a[1]) ** 2)
    return d / dur if dur > 0 else 0.0


ALIAS_ITEM = re.compile(r'a\[\d+\]\s*=\s*"(\w+)"')
SET_BODY = re.compile(r'setModelFromArray\(\s*xmodelalias\\(\w+)::main\(\)\s*\)|setModel\(\s*"(\w+)"\s*\)')
SET_HEAD = re.compile(r'self\.headModel\s*=\s*(?:codescripts\\character::randomElement\(\s*xmodelalias\\(\w+)::main\(\)\s*\)|"(\w+)")')


def rig_variants(raw, have):
    """(body, head) pairs of the map's zombie character scripts (character/*zombie*.gsc: setModelFromArray(<body alias>) /
    setModel, self.headModel = randomElement(<head alias>) / a name; xmodelalias/<alias>.gsc lists the models), at most 4, only models
    in the zone (have(name)); RIG_VARIANTS (Verrückt's honour guard) when the scripts give none."""
    def alias(n):
        return ALIAS_ITEM.findall(raw.get(f"xmodelalias/{n}.gsc", ""))
    bodies, heads = [], []
    for k in sorted(raw):
        if not (k.startswith("character/") and "zombie" in k and "dog" not in k):
            continue
        t = strip_gsc(raw[k]).split("precache()", 1)[0]
        for al, nm in SET_BODY.findall(t):
            bodies += alias(al) if al else [nm]
        for al, nm in SET_HEAD.findall(t):
            heads += alias(al) if al else [nm]
    bodies = [x for i, x in enumerate(bodies) if have(x) and x not in bodies[:i]]
    heads = [x for i, x in enumerate(heads) if have(x) and x not in heads[:i]]
    if not bodies or not heads:
        return list(RIG_VARIANTS)
    out = []
    for i in range(4):
        pair = (bodies[i % len(bodies)], heads[(i * 5) % len(heads)])
        if pair not in out:
            out.append(pair)
    return out


def build_rig(md, log=print, raw=None):
    """The zombie: char_ger_honorgd body + zombie head variants on one skeleton (body bones + the first head's bones, by name),
    the RIG_CLIPS baked at RIG_FPS. None when the models are not in the zone."""
    import waw_xmodel as X
    import waw_xanim
    import waw_pose
    w = md.w
    models = {}
    have = lambda n: ("XModel", n) in w.by_name or ("XModel", "," + n) in w.by_name   # noqa: E731
    variants_wanted = rig_variants(raw or {}, have)
    for b, h in variants_wanted:
        for n in (b, h):
            if n not in models:
                try:
                    models[n] = X.model_from_zone(w, n)
                except KeyError:
                    models[n] = None
    b0, h0 = variants_wanted[0]
    if not models.get(b0) or not models.get(h0):
        log("zombie rig: " + b0 + " / " + h0 + " not in the zone - no CZRG")
        return None
    head_root = models[h0]["bones"][0]["name"]
    rig = waw_pose.build_rig([(models[b0], None), (models[h0], head_root)])
    nb = len(models[b0]["bones"])
    if len(rig["bones"]) > 255:
        log("zombie rig: more than 255 bones - no CZRG")
        return None
    bind = waw_pose.bind_world(rig)
    head_index = {b["name"]: nb + i for i, b in enumerate(models[h0]["bones"])}
    body_index = {b["name"]: i for i, b in enumerate(models[b0]["bones"])}
    variants = []
    for bn, hn in variants_wanted:
        bm, hm = models.get(bn), models.get(hn)
        if not bm or not hm:
            continue
        bmap = [body_index.get(b["name"], -1) for b in bm["bones"]]
        hmap = [head_index.get(b["name"], -1) for b in hm["bones"]]
        if -1 in bmap or -1 in hmap:
            log(f"zombie rig: {bn} + {hn} has bones the skeleton lacks - skipped")
            continue
        surfs = []
        raws = []
        for m, mp in ((bm, bmap), (hm, hmap)):
            rawm = w.by_name.get(("XModel", m["name"])) or w.by_name.get(("XModel", "," + m["name"]))
            mats = wm.items(rawm.get("materialHandles")) if rawm else []
            s0 = rawm["lodInfo"][0]["surfIndex"] if rawm else 0
            for k, s in enumerate(m["lods"][0]["surfs"]):
                mi = md.material_info(wm.deref(mats[s0 + k])) if s0 + k < len(mats) else None
                surfs.append((s, mp, mi))
            raws.append(rawm)
        variants.append({"name": bn + "+" + hn, "surfs": surfs})
    clips = []
    for cn in RIG_CLIPS:
        parts = w.by_name.get(("XAnimParts", cn))
        if parts is None:
            clips.append(None)
            continue
        a = waw_xanim.decode(w, parts)
        frames = waw_xanim.bake(a, RIG_FPS) if a["framerate"] else [waw_xanim.sample(a, 0)]
        clips.append({"name": cn, "frames": [waw_pose.pose(rig, fr) for fr in frames], "loop": a["loop"],
                      "seconds": a["duration"], "speed": root_speed(parts) * INCH})
    return {"rig": rig, "bind": bind, "variants": variants, "clips": clips}


# ───────────────────────── plan / sections ─────────────────────────

def plan(md, ff, name, log=print):
    raw, table, wdefs, patched = sources(md, ff, name, log)
    zv = zombie_vars(raw, table)
    weapons = weapon_rules(raw, name, table, wdefs)
    start = start_weapon(raw, weapons, wdefs)
    perks = perk_costs(raw)
    pups = powerups(raw, name)
    L, pieces = layout(md, name)
    trules = trap_rules(raw, name)
    traps = trap_layout(md.ents, lambda e: trigger_box(md, e, pieces)) if trules else []
    if trules and not traps:
        log("  electric traps: script found but no gas_access trigger with a damage trigger, left out")
        trules = None
    dogs = dog_rules(raw)
    if dogs is not None:
        dogs["spawns"] = dog_spawns(md)
        dogs["fog"] = dog_fog(raw, name)
        if not dogs["spawns"]:
            log("  dog rounds: no zombie_spawner_dog_init spawner, left out")
            dogs = None
    rig = build_rig(md, log, raw)
    images = {}
    import waw_mappack as mp
    for p in pieces.items:
        if p["kind"] == 0:
            for s in p["surfs"]:
                mi = md.materials.get(s["mat"])
                if mp.drawable(mi):
                    img, mode = mp.material_color(mi)
                    images.setdefault(img, (mode, mi))
        elif p["kind"] == 1:
            lod = 0
            p["geo"] = [(mi, vs, ts) for mi, vs, ts in mp.xmodel_lod_geom(md, p["xm"], lod) if mp.drawable(mi)]
            for mi, _, _ in p["geo"]:
                img, mode = mp.material_color(mi)
                images.setdefault(img, (mode, mi))
    if rig:
        for v in rig["variants"]:
            for _s, _m, mi in v["surfs"]:
                if mp.drawable(mi):
                    img, mode = mp.material_color(mi)
                    images.setdefault(img, (mode, mi))
    log(f"zombies: {len(weapons)} weapons, {len(perks)} perks, {len(L['windows'])} windows, {len(L['doors'])} doors, "
        f"{len(L['debris'])} debris, {len(L['walls'])} wall weapons, {len(L['chests'])} boxes, {len(L['perks'])} perk machines, "
        f"{len(L['spawners'])} spawners, {len(pieces.items)} pieces, rig {'yes' if rig else 'no'}"
        + (f", patch {len(patched)} scripts" if patched else "")
        + (f", dog rounds ({len(dogs['spawns'])} dog spawners)" if dogs else ""))
    zp = {"traps": traps, "trap_rules": trules, "dogs": dogs, "name": name, "start": start, "vars": zv, "weapons": weapons, "perks": perks, "powerups": pups, "layout": L, "pieces": pieces, "rig": rig,
          "images": images, "patched": patched, "md": md}
    zp["est_bytes"] = estimate(zp)
    return zp


def estimate(zp):
    n = 4096 + 64 * len(zp["pieces"].items)
    for p in zp["pieces"].items:
        if p["kind"] == 0:
            nv = sum(s["vertexCount"] for s in p["surfs"])
            nt = sum(s["triCount"] for s in p["surfs"])
            n += nv * 44 + nt * 24 + nv * 12
        elif p["kind"] == 1:
            nv = sum(len(vs) for _, vs, _ in p["geo"])
            nt = sum(len(ts) for _, _, ts in p["geo"])
            n += nv * 56 + nt * 24
        else:
            n += 8 * 12 + 36 * 4
    r = zp["rig"]
    if r:
        nb = len(r["rig"]["bones"])
        n += nb * 36 + sum(32 * nb * len(c["frames"]) for c in r["clips"] if c)
        for v in r["variants"]:
            n += sum(len(s["pos"]) * 52 + len(s["tris"]) * 12 for s, _, _ in v["surfs"])
    nn = len(getattr(zp["md"], "_zn", ())) or 2048
    return n + 65536 + 4 * (40000 * 4 + nn * (2 + len(zp["layout"]["windows"])))


def _rect(rect_of, mi):
    import waw_mappack as mp
    img, _ = mp.material_color(mi)
    r = rect_of(img) if img else None
    return r or (0.0, 0.0, 0.0, 0.0)


def _winding(P, N, ts):
    out = []
    for a, b, c in ts:
        A, B, C = P[a], P[b], P[c]
        g = ((B[1] - A[1]) * (C[2] - A[2]) - (B[2] - A[2]) * (C[1] - A[1]),
             (B[2] - A[2]) * (C[0] - A[0]) - (B[0] - A[0]) * (C[2] - A[2]),
             (B[0] - A[0]) * (C[1] - A[1]) - (B[1] - A[1]) * (C[0] - A[0]))
        nn = [N[a][k] + N[b][k] + N[c][k] for k in range(3)]
        out.append((a, c, b) if g[0] * nn[0] + g[1] * nn[1] + g[2] * nn[2] < 0 else (a, b, c))
    return out


def czbm(zp, rect_of, lmap_below, fallback_uv):
    import waw_mappack as mp
    md = zp["md"]
    recs, V, I, CV, CI = [], [], [], [], []
    for p in zp["pieces"].items:
        o = p["origin"]
        uo = to_unity(o)
        fv, fi, fcv, fci = len(V) // 11, len(I), len(CV) // 3, len(CI)
        P, N, rest = [], [], []
        tris = []
        if p["kind"] == 0:
            vmap = {}
            for s in p["surfs"]:
                mi = md.materials.get(s["mat"])
                if not mp.drawable(mi):
                    continue
                rc = _rect(rect_of, mi)
                lm_ok = s["lightmap"] == 0
                lmo = None if lm_ok else (lmap_below(o) or fallback_uv)
                for t in md.surface_tris(s):
                    tri = []
                    for vi in t:
                        k = (vi, rc)
                        j = vmap.get(k)
                        if j is None:
                            j = vmap[k] = len(P)
                            pos, uv, lmuv, _c, nrm = md.verts[vi]
                            P.append(to_unity(pos))
                            N.append(to_unity(nrm))
                            rest.append((uv, lmuv if lm_ok else lmo, rc))
                        tri.append(j)
                    tris.append(tuple(tri))
        elif p["kind"] == 1:
            lmo = lmap_below(o) or fallback_uv
            ax = p["axis"]
            for mi, vs, ts in p["geo"]:
                rc = _rect(rect_of, mi)
                base = len(P)
                for pos, uv, nrm in vs:
                    w = tuple(pos[0] * ax[0][k] + pos[1] * ax[1][k] + pos[2] * ax[2][k] for k in range(3))
                    n = tuple(nrm[0] * ax[0][k] + nrm[1] * ax[1][k] + nrm[2] * ax[2][k] for k in range(3))
                    P.append(to_unity(w))
                    N.append(to_unity(n))
                    rest.append((uv, lmo, rc))
                tris += [(a + base, b + base, c + base) for a, b, c in ts]
        tris = _winding(P, N, tris) if P else []
        for k, q in enumerate(P):
            uv, lm, rc = rest[k]
            V.extend((q[0], q[1], q[2], uv[0], uv[1], lm[0], lm[1], rc[0], rc[1], rc[2], rc[3]))
        for t in tris:
            I.extend(t)
        # collision: the render triangles; a clip brush (no surfaces) = its cmodel box
        if p["kind"] == 2 or (p["kind"] == 0 and not tris and p.get("box")):
            lo, hi = p["box"]
            cs = [(x, y, z) for z in (lo[2], hi[2]) for y in (lo[1], hi[1]) for x in (lo[0], hi[0])]
            for c in cs:
                CV.extend(to_unity(c))
            for a, b, c in ((0, 2, 1), (1, 2, 3), (4, 5, 6), (5, 7, 6), (0, 1, 4), (1, 5, 4), (2, 6, 3), (3, 6, 7), (0, 4, 2),
                            (2, 4, 6), (1, 3, 5), (3, 7, 5)):
                CI.extend((a, c, b))          # outward in game axes -> (a, c, b) after the mirroring y / z swap
        else:
            for q in P:
                CV.extend(q)
            for t in tris:
                CI.extend(t)
        pts = P if P else [tuple(CV[3 * k:3 * k + 3]) for k in range(fcv, len(CV) // 3)]
        mn = tuple(min(q[k] for q in pts) for k in range(3)) if pts else (0.0, 0.0, 0.0)
        mx = tuple(max(q[k] for q in pts) for k in range(3)) if pts else (0.0, 0.0, 0.0)
        recs.append(struct.pack("<9i9f", p["kind"], fv, len(V) // 11 - fv, fi, len(I) - fi, fcv, len(CV) // 3 - fcv, fci,
                                len(CI) - fci, uo[0], uo[1], uo[2], mn[0], mn[1], mn[2], mx[0], mx[1], mx[2]))
    import array
    data = struct.pack("<8i", VERSION, len(recs), len(V) // 11, len(I), len(CV) // 3, len(CI), 0, 0) + b"".join(recs) + \
        array.array("f", V).tobytes() + array.array("i", I).tobytes() + array.array("f", CV).tobytes() + array.array("i", CI).tobytes()
    return data + b"\0" * (-len(data) % 4), {"pieces": len(recs), "verts": len(V) // 11, "tris": len(I) // 3, "col_tris": len(CI) // 3}


def czrg(zp, rect_of):
    import array
    r = zp["rig"]
    if not r:
        return None, {}
    rig, bind = r["rig"], r["bind"]
    B = len(rig["bones"])
    out = bytearray()
    bones = b"".join(struct.pack("<i8f", b["parent"], *u_quat(bq), *u_pos(bt), 0.0) for b, (bq, bt) in zip(rig["bones"], bind))
    tex = array.array("f")
    crec = []
    for c in r["clips"]:
        if not c:
            crec.append(struct.pack("<4i4f", 0, 0, 0, 0, 0.0, 0.0, 0.0, 0.0))
            continue
        tf = len(tex) // 4
        for fr in c["frames"]:
            for q, t in fr:
                tex.extend(u_quat(q))
                ut = u_pos(t)
                tex.extend((ut[0], ut[1], ut[2], 0.0))
        crec.append(struct.pack("<4i4f", len(c["frames"]), tf, 1 if c["loop"] else 0, 0, float(RIG_FPS), c["seconds"], c["speed"], 0.0))
    vrec, irec, mrec = array.array("f"), array.array("i"), []
    vb = array.array("i")
    nverts = 0
    import waw_mappack as mp
    for v in r["variants"]:
        fv, fi = nverts, len(irec)
        for s, bmap, mi in v["surfs"]:
            if not mp.drawable(mi):
                continue
            rc = _rect(rect_of, mi)
            base = nverts
            P = [u_pos(p) for p in s["pos"]]
            N = [u_dir(n) for n in s["nrm"]]
            for k, q in enumerate(P):
                uu, vv = s["uv"][k]
                uu = min(0.999, max(0.001, uu - math.floor(uu) if not 0.0 <= uu <= 1.0 else uu))
                vv = min(0.999, max(0.001, vv - math.floor(vv) if not 0.0 <= vv <= 1.0 else vv))
                wl = sorted(s["weights"][k], key=lambda x: -x[1])[:4]
                tot = sum(x[1] for x in wl) or 1.0
                bs = [bmap[b] for b, _ in wl] + [0] * (4 - len(wl))
                ws = [x[1] / tot for x in wl] + [0.0] * (4 - len(wl))
                vrec.extend((q[0], q[1], q[2], N[k][0], N[k][1], N[k][2], rc[0] + uu * rc[2], rc[1] + vv * rc[3]))
                vrec.extend(ws)
                vb.append(bs[0] | bs[1] << 8 | bs[2] << 16 | bs[3] << 24)
            nverts += len(P)
            for a, b, c in _winding(P, N, s["tris"]):
                irec.extend((a + base - fv, b + base - fv, c + base - fv))
        mrec.append(struct.pack("<4i", fv, nverts - fv, fi, len(irec) - fi))
    # vertex record: 8 floats, int bones, 4 floats -> written as 13 x 4 bytes
    vbytes = bytearray()
    for k in range(nverts):
        vbytes += vrec[12 * k:12 * k + 8].tobytes() + struct.pack("<i", vb[k]) + vrec[12 * k + 8:12 * k + 12].tobytes()
    T = len(tex) // 4
    hdr = struct.pack("<16i", VERSION, B, len(crec), nverts, len(irec), T, TEXW, len(mrec), 0, 0, 0, 0, 0, 0, 0, 0)
    out = hdr + bones + b"".join(crec) + b"".join(mrec) + bytes(vbytes) + irec.tobytes() + tex.tobytes()
    st = {"bones": B, "clips": sum(1 for c in r["clips"] if c), "variants": len(mrec), "verts": nverts, "tris": len(irec) // 3,
          "texels": T, "bytes": len(out), "speeds": {c["name"]: round(c["speed"], 3) for c in r["clips"] if c}}
    return bytes(out) + b"\0" * (-len(out) % 4), st


def czom_text(zp):
    L = zp["layout"]
    lines = [f"czom\t{VERSION}\t{zp['name']}"]
    for k in sorted(zp["vars"]):
        lines.append(f"var\t{k}\t{zp['vars'][k]:g}")
    for wpn in zp["weapons"]:
        d = wpn["def"]
        m = ",".join(f"{x:g}" for x in d.get("mult", [1.0] * NUM_LOCS))
        lines.append("\t".join(str(x) for x in (
            "weapon", wpn["name"], wpn["cost"], wpn["ammo"], wpn["mp"], wpn["box"], wpn["grenade"], wpn["limit"], d.get("damage", 0),
            d.get("minDamage", 0), f"{d.get('maxRange', 0.0):g}", f"{d.get('minRange', 0.0):g}", d.get("melee", 0), d.get("fireMs", 0),
            d.get("clip", 0), d.get("maxAmmo", 0), d.get("shots", 1), d.get("class", 0), d.get("reloadMs", 0), m)))
    lines.append(f"start\t{zp['start']}\tstielhandgranate")
    for k, c in zp["perks"]:
        lines.append(f"perk\t{k}\t{c}")
    for p in zp["powerups"]:
        lines.append(f"powerup\t{p}")
    for o, fw, nw in L["spawns"]:
        lines.append(f"spawn\t{f3(o)}\t{fw[0]:.4f} {fw[1]:.4f}\t{nw}")
    for i, o, tn, fl, ss in L["spawners"]:
        lines.append(f"spawner\t{i}\t{f3(o)}\t{tn}\t{fl}\t{ss}")
    for i, nm, lo, hi, g in L["zones"]:
        lines.append(f"zone\t{i}\t{nm}\t{f3(lo)}\t{f3(hi)}\t{g}")
    for i, o, fw, ch, cl, to, rad, hgt, nw, ss in L["windows"]:
        lines.append(f"window\t{i}\t{f3(o)}\t{fw[0]:.4f} {fw[1]:.4f}\t{','.join(map(str, ch))}\t{cl}\t{f3(to)}\t{rad:.4f}\t{hgt:.4f}\t{nw}\t{ss}")
    for i, cost, fl, nw, lo, hi, ps, gr, dp in L["doors"]:
        lines.append(f"door\t{i}\t{cost}\t{fl}\t{nw}\t{f3(lo)}\t{f3(hi)}\t{','.join(map(str, ps))}\t{','.join(gr)}")
        for pi, kind, v, sec in dp:
            lines.append(f"dpiece\t{pi}\t{kind}\t{f3(v)}\t{sec:g}")
    for i, cost, fl, nw, lo, hi, junk, clips, gr, moves in L["debris"]:
        lines.append(f"debris\t{i}\t{cost}\t{fl}\t{nw}\t{f3(lo)}\t{f3(hi)}\t{','.join(map(str, junk))}\t{','.join(map(str, clips))}\t{','.join(gr)}")
        for pi, d, sec in moves:
            lines.append(f"dmove\t{pi}\t{f3(d)}\t{sec:g}")
    for i, wn, lo, hi, mp_ in L["walls"]:
        lines.append(f"wall\t{i}\t{wn}\t{f3(lo)}\t{f3(hi)}\t{mp_}")
    for i, cost, st, lo, hi, lid, base, sp, rub, nw in L["chests"]:
        lines.append(f"chest\t{i}\t{cost}\t{st}\t{f3(lo)}\t{f3(hi)}\t{lid}\t{base}\t{f3(sp)}\t{rub}\t{nw}")
    for i, pk, lo, hi, mp_ in L["perks"]:
        lines.append(f"perkm\t{i}\t{pk}\t{f3(lo)}\t{f3(hi)}\t{mp_}")
    if L["power"]:
        lo, hi, sw = L["power"]
        lines.append(f"power\t{f3(lo)}\t{f3(hi)}\t{sw}")
    tr = zp.get("trap_rules")
    for i, (side, ulo, uhi, dlo, dhi) in enumerate(zp.get("traps") or []):
        lines.append(f"trap\t{i}\t{tr['cost']}\t{side}\t{f3(ulo)}\t{f3(uhi)}\t{f3(dlo)}\t{f3(dhi)}\t{tr['active']:g}\t{tr['cool']:g}")
    for nm, lo, hi in L["volumes"]:
        lines.append(f"volume\t{nm}\t{f3(lo)}\t{f3(hi)}")
    dg = zp.get("dogs")
    if dg:
        lines.append("\t".join(str(x) for x in (
            "dogs", f"{dg['first'][0]} {dg['first'][1]}", f"{dg['next'][0]} {dg['next'][1]}",
            f"{dg['count_switch']} {dg['per_player'][0]} {dg['per_player'][1]}", ",".join(map(str, dg["health"])), dg["cap"],
            ",".join(f"{w:g}" for w in dg["waits"]), f"{dg['wait_default']:g}", dg["alive_per_player"], f"{dg['start_wait']:g}",
            f"{dg['near'] * INCH:.4f} {dg['far'] * INCH:.4f} {dg['dz'] * INCH:.4f}")))
        for i, (o, fx) in enumerate(dg["spawns"]):
            lines.append(f"dogspawn\t{i}\t{f3(o)}\t{f3(fx)}")
        for k, a, b, c, t in dg["fog"]:
            lines.append(f"dogfog\t{k}\t{a:.3f} {b:.3f}\t{c[0]:g} {c[1]:g} {c[2]:g}\t{t:g}")
    if zp["rig"]:
        for k, c in enumerate(zp["rig"]["clips"]):
            lines.append(f"rig\t{k}\t{k if c else -1}\t{RIG_CLIPS[k]}")
        bn = zp["rig"]["rig"]["byname"]
        for nm in ("j_head", "j_neck", "j_spine4", "j_mainroot"):
            if nm in bn:
                lines.append(f"rigbone\t{nm}\t{bn[nm]}")
    return "\n".join(lines) + "\n"


def piece_box(md, p):
    """world AABB (game units) of a piece."""
    o = p["origin"]
    pts = []
    if p["kind"] == 0:
        for sf in p["surfs"]:
            for t in md.surface_tris(sf):
                for vi in t:
                    q = md.verts[vi][0]
                    pts.append((o[0] + q[0], o[1] + q[1], o[2] + q[2]))
    elif p["kind"] == 1:
        ax = p["axis"]
        for _mi, vs, _ts in p["geo"]:
            for q, _uv, _n in vs:
                pts.append(tuple(o[k] + q[0] * ax[0][k] + q[1] * ax[1][k] + q[2] * ax[2][k] for k in range(3)))
    if not pts and p.get("box"):
        lo, hi = p["box"]
        pts = [(o[0] + lo[0], o[1] + lo[1], o[2] + lo[2]), (o[0] + hi[0], o[1] + hi[1], o[2] + hi[2])]
    if not pts:
        return None
    return tuple(min(q[k] for q in pts) for k in range(3)), tuple(max(q[k] for q in pts) for k in range(3))


def seg_box(a, b, lo, hi, pad=8.0):
    """segment a-b (game units) crosses the box grown by pad (slab test)."""
    t0, t1 = 0.0, 1.0
    for k in range(3):
        d = b[k] - a[k]
        l, h = lo[k] - pad, hi[k] + pad
        if abs(d) < 1e-9:
            if a[k] < l or a[k] > h:
                return False
            continue
        u0, u1 = (l - a[k]) / d, (h - a[k]) / d
        if u0 > u1:
            u0, u1 = u1, u0
        t0, t1 = max(t0, u0), min(t1, u1)
        if t0 > t1:
            return False
    return True


def cznv(zp):
    import heapq
    import waw_mappack as mp
    md = zp["md"]
    nodes = mp.path_nodes(md)
    N = len(nodes)
    if not N:
        return None, {"nodes": 0}
    pos = [n[0] for n in nodes]
    frm, to = [], []
    for i, n in enumerate(nodes):
        for j in n[4]:
            if 0 <= j < N:
                frm.append(i)
                to.append(j)
    L = len(frm)
    rev = [[] for _ in range(N)]
    for l in range(L):
        rev[to[l]].append((frm[l], l))
    revFirst, revCount, revFrom, revLink = [], [], [], []
    for m in range(N):
        revFirst.append(len(revFrom))
        revCount.append(len(rev[m]))
        for a, l in rev[m]:
            revFrom.append(a)
            revLink.append(l)
    lay = zp["layout"]
    items = zp["pieces"].items
    boxes = [piece_box(md, p) for p in items]
    blockers = []
    for w in lay["windows"]:
        blockers.append((w[0], list(w[3]) + ([w[4]] if w[4] >= 0 else [])))
    for d in lay["doors"]:
        blockers.append((64 + d[0], list(d[6])))
    for d in lay["debris"]:
        blockers.append((128 + d[0], list(d[6]) + list(d[7])))
    lb = [-1] * L
    cut = {}
    for bid, ps in blockers:
        bx = [boxes[k] for k in ps if 0 <= k < len(boxes) and boxes[k]]
        if not bx:
            continue
        lo = tuple(min(b[0][k] for b in bx) for k in range(3))
        hi = tuple(max(b[1][k] for b in bx) for k in range(3))
        for l in range(L):
            if lb[l] < 0 and seg_box(pos[frm[l]], pos[to[l]], lo, hi):
                lb[l] = bid
                cut[bid] = cut.get(bid, 0) + 1
    # per window: next node toward the node nearest the exterior goal, over links not cut by a closed door / debris (outside paths)
    def nearest(p):
        best, bd = -1, 1e30
        for i, q in enumerate(pos):
            d = (q[0] - p[0]) ** 2 + (q[1] - p[1]) ** 2 + 4.0 * (q[2] - p[2]) ** 2
            if d < bd:
                best, bd = i, d
        return best
    wgoal, wnext = [], []
    for w in lay["windows"]:
        g = nearest(tuple(x / INCH for x in (w[1][0], w[1][2], w[1][1])))
        wgoal.append(g)
        dist = [1e30] * N
        nxt = [-1] * N
        dist[g] = 0.0
        hq = [(0.0, g)]
        while hq:
            d, m = heapq.heappop(hq)
            if d > dist[m]:
                continue
            for a, l in rev[m]:
                bid = lb[l]
                if bid >= 64:                    # doors / debris start closed
                    continue
                if 0 <= bid < 64 and bid != w[0]:     # other windows' boards
                    continue
                q, r = pos[a], pos[m]
                nd = d + math.sqrt((q[0] - r[0]) ** 2 + (q[1] - r[1]) ** 2 + (q[2] - r[2]) ** 2)
                if nd < dist[a]:
                    dist[a] = nd
                    nxt[a] = m
                    heapq.heappush(hq, (nd, a))
        wnext.append(nxt)
    W = len(wgoal)
    data = struct.pack("<8i", VERSION, N, L, W, 0, 0, 0, 0)
    data += struct.pack(f"<{N}i", *revFirst) + struct.pack(f"<{N}i", *revCount)
    data += struct.pack(f"<{L}i", *revFrom) + struct.pack(f"<{L}i", *revLink) + struct.pack(f"<{L}i", *lb)
    data += struct.pack(f"<{W}i", *wgoal)
    for nx in wnext:
        data += struct.pack(f"<{N}i", *nx)
    reach = [sum(1 for x in nx if x >= 0) for nx in wnext]
    return data, {"nodes": N, "links": L, "windows": W, "cut_links": cut, "window_reach": reach, "bytes": len(data)}


def sections(zp, rect_of, lmap_below, fallback_uv):
    """[(tag, data, count)] + stats; rect_of(image) = the normalised atlas rect of a colour image (None = not in the atlas)."""
    text = czom_text(zp).encode("utf-8")
    czom = struct.pack("<i", len(text)) + text
    czom += b"\0" * (-len(czom) % 4)
    bm, bst = czbm(zp, rect_of, lmap_below, fallback_uv)
    secs = [(b"CZOM", czom, text.count(b"\n")), (b"CZBM", bm, bst["pieces"])]
    rg, rst = czrg(zp, rect_of)
    if rg:
        secs.append((b"CZRG", rg, rst["clips"]))
    nv, nst = cznv(zp)
    if nv:
        secs.append((b"CZNV", nv, nst["nodes"]))
    L = zp["layout"]
    st = {"czom_bytes": len(czom), "pieces": bst, "rig": rst, "weapons": len(zp["weapons"]), "perks": dict(zp["perks"]),
          "windows": len(L["windows"]), "doors": len(L["doors"]), "debris": len(L["debris"]), "walls": len(L["walls"]),
          "chests": len(L["chests"]), "perk_machines": len(L["perks"]), "spawners": len(L["spawners"]), "spawns": len(L["spawns"]),
          "zones": len(L["zones"]), "power": L["power"] is not None, "patched_scripts": zp["patched"], "nav": nst}
    return secs, st
