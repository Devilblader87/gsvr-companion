#!/usr/bin/env python3
"""CoD: World at War weapon pack for GSVR (VRChat): GSM1 + GSX1 chunks, built from the player's OWN WaW install.
Python 3 stdlib only (pypy3 is faster, CPython 3.9+ works: the frozen companion has no pypy). BYOG: nothing from the
game is in this repo; the pack is written where --out says (the companion cache), never into git.

  codwaw_pack.py build --game-root <WaW install> [--lang auto] [--zone-dir DIR] --out pack.gsm
                       [--weapons thompson_mp,kar98k_mp,m1garand_mp] [--arms viewmodel_rus_guard_arms,...]
                       [--max-px 512] [--max-clip-s 6] [--impacts small,large|none]
  codwaw_pack.py build ... --loadout tom.colt.frag     one loadout pack (catalogue codes, see CATALOG; replaces --weapons)
  codwaw_pack.py build ... --audio russian           the NATION pack of one nation (PACK_REV 11 + CMPH 12, docs/nation_pack.md; or --loadout
                                                      snd_<nation>, the companion's models=codwaw.snd_<nation>): audio (footsteps per
                                                      surface, leader dialog, battle chatter, music stingers, pain / death foley,
                                                      AUDIO_NATIONS) + CXAN body anims + CFX1 effects; no weapons, see below
  codwaw_pack.py catalog                 the weapon catalogue as JSON (codes, classes, families, bipod twins)
  codwaw_pack.py check pack.gsm          validate + decode every table, print a summary (exit 1 on any error)
  codwaw_pack.py info  pack.gsm --json   the decoded tables as JSON (without the big arrays)
  codwaw_pack.py --version               cache version of the converter output ("<VERSION>-r<PACK_REV>")

Progress: '@plan <stage>=<weight> ...' and '@progress <stage> <done> <total>' lines on stdout (same protocol as the
half-life companion's tools/bprog.py / companion/buildprog.py).

Why GSM1: the half-life companion already serves GSM1 packs at /pack/models.bin and the world's GsvrModelLoader decodes
them (header arithmetic, mesh build, atlas, AudioClip build, GSX1 chunk scan). A CoD pack in the same container loads
in the existing loader as it is: weapon records, P/W/V meshes (V = arms + gun, 4 key poses), sounds, sound events.
Everything CoD specific is in new GSX1 chunks that old loaders skip: skinned 30 fps view rigs (CSK1), the weapon
definition table of all MP weapons (WDF1 + WDJ1), the sound alias table (SAL1) and the hit marker image (CHUD).

── GSM1 part (exact layout: half-life tools/modelpack.py header; this writer uses header version 2, no player models) ──
  weapon [W*24] / weaponF [W*8] / mesh [M*8] / sound [S*6] / event [E*4] / idx / uv / pos / nrm / samples / atlas / names
  (GSX1 block at the end of names) / v2 tail: player [0] panim [0] panimF [0] hand [0] grip [W*4] (identity quaternions)
  weapon id = 1 + record index (GsvrModelLoader.MaxWeaponId is 63), weapon int 20 = the weapon's WDF1 row (all MP weapon
  files sorted by name; the full numbers live there), name = WaW internal name ("thompson_mp"). Mesh field 7 (wid) = the
  weapon id as well (-1 for the shared arms meshes).
  sound kinds (weapon int 4..13): 0 fire = fireSoundPlayer, 1 fire2 = fireLastSoundPlayer, 2 empty = emptyFireSoundPlayer,
    3 draw = raiseSoundPlayer, 4..6 reload1..3 = the first three notetrack sounds of the reload clip, 7 special1 = first
    notetrack sound of the rechamber clip (bolt), 8 special2 = meleeSwipeSoundPlayer, 9 special3 = meleeHitSound; the
    index is the FIRST variant of that alias (SAL1 has all variants + volume / pitch / distance). -1 = none.
  events: anim 0 reload, 1 draw (raise clip), 2 attack (fire clip): notetrack sounds, time ms, frame at 30 fps.
  weaponF: muzzleP (tag_flash in the P frame), muzzleV (tag_flash at idle frame 0, view frame), reload / raise seconds.
  mesh kinds: 0 P held (gun only, bind pose, gun frame: origin j_gun, barrel +Z), 1 W world model (LOD0, model space),
    2 V view (arms 0 + gun, 4 poses: 0 idle, 1 fire frame 1, 2 reload first sound note, 3 reload last sound note),
    7 skinned gun part (bind pose, view-rig model space, 1 pose), 8 skinned arms part (bind pose, 1 pose),
    9 target dummy (MP soldier body + head, posed, model space: feet at y 0, facing +Z; CDUM has its hit boxes).
    10 / 11 / 12 vehicle hull / turret / barrel (CVEH: the MP tank xmodel LOD0 at its bind pose, model space, split by the bone
    every vertex is bound to: under tag_barrel = barrel, else under tag_turret = turret, else hull; facing +Z, ground at y 0).
    hideTags are applied: every surface whose bones all sit under a hidden tag is left out (P, W, V, 7).
  atlas: RGBA32, 4 mips, colour maps only (TS_COLOR_MAP), each texture <= --max-px (a lower stored IWI mip, no resampling),
    8 px edge-extended gutter. samples: mono float32 (stereo files are averaged), the sound's own (odd) rate.

FRAMES (same as the GoldSrc packs): Unity +X right, +Y up, +Z forward, metres. WaW (x fwd, y left, z up, inches) ->
  Unity (-y, z, x) * 0.0254. This is a reflection, so rotations convert as C R C^T: quaternion (x,y,z,w) -> (y,-z,-x,w),
  and the triangle winding is chosen per surface by a vote against the vertex normals (Unity front face = cross(b-a, c-a)
  along the normal). View frame origin = the eye (rig root tag_view), +Z = view direction.

── GSX1 chunks (payload layouts; all int32 / float32 little endian, names = (offset, length) into the GSM1 names region) ──
"CSK1" skinned view rigs, one per (weapon, arms model):
  int32 hdr[12]  version 1, rigs R, bones B, clips C, notes N, skin rows K, weight verts V, texels T, texW 1024,
                 slots S (= NUM_WEAP_ANIMS 35, the WEAP_ANIM_* enum), 0, 0
  int32 rig[R*12]   weapon record, arms index, boneFirst, boneCount, clipFirst, clipCount, armsNameOff, armsNameLen,
                    tag_flash, j_gun, tag_brass, tag_view (rig-local bone or -1)
  int32 slot[R*S]   per WEAP_ANIM slot: global clip index or -1 (e.g. slot 9 RELOAD, 13 RAISE, 15 DROP, 33 ADS_UP)
  int32 bone[B*4]   parent (rig-local, -1 = root), nameOff, nameLen, flags (bit0 arms model, bit1 gun model, bit2 hidden tag)
  float boneF[B*8]  bind pose in rig model space: quat xyzw, pos xyz (m, Unity axes), 0   (the space the meshes are in)
  int32 clip[C*8]   rig, frameCount F, texelFirst, noteFirst, noteCount, nameOff, nameLen (xanim name), flags (bit0 loop)
  float clipF[C*4]  fps (30), seconds, source fps (24 or 30), 0
  int32 note[N*4]   clip, SAL1 alias row (-1 = no sound), nameOff, nameLen (notetrack name, "end" included)
  float noteF[N*2]  seconds from the clip start, frame (fractional, 30 fps)
  int32 skin[K*4]   GSM1 mesh (kind 7 / 8), rig, vertFirst, vertCount (= the mesh's vertex count, same order)
  int32 vbone[V]    4 rig-local bone indices, one byte each (b0 | b1 << 8 | b2 << 16 | b3 << 24)
  float vweight[V*4] weights (sum 1, unused = 0)
  float tex[T*4]    bone texture (RGBAFloat, texW wide): frame f of a clip, bone b: texel texelFirst + f * 2 * boneCount + 2 b
                    = world quaternion xyzw, + 1 = world position xyz, 0 (rig model space = view frame, Unity axes, m)
  skinning: v' = sum_i w_i * (Wq_i * (Bq_i^-1 * (v - Bt_i)) + Wt_i)  (W = tex pose of the frame, B = boneF bind)
"WDF1" weapon definition table (every weapons/mp/* WEAPONFILE of the install's iwds, later iwds override earlier ones):
  int32 hdr[4]   rows R, columns C, enum strings E, 0
  int32 col[C*4] nameOff, nameLen (WEAPONFILE key), enumFirst, enumCount (0 = numeric column)
  int32 enum[E*2] nameOff, nameLen            int32 row[R*2] nameOff, nameLen (weapon file name, "thompson_mp")
  float val[R*C] the value (enum columns: index into the column's enum strings); NaN = not set / not a number
  Units as in the files: seconds, game units (inches), degrees; docs/weapondef.md has the key meanings.
"WDJ1" int32 byteLen + UTF-8 JSON (padded to 4): {"version": 1, "weapons": {name: waw_weapon.summary(...)}} (strings too)
"SAL1" sound aliases (weapon sounds, notetrack sounds, layers, MP_hit_alert, bullet impacts):
  int32 hdr[4]     aliases A, variants V, 0, 0
  int32 alias[A*6] nameOff, nameLen, variantFirst, variantCount, secondary alias row (-1), chain alias row (-1)
  int32 var[V*8]   GSM1 sound (-1 = streamed / unsupported codec / no file), flags, sequence, volumeFalloffCurve, limitType,
                   entityLimitCount, fileNameOff, fileNameLen (original LoadedSound name)
  float varF[V*12] volMin, volMax, pitchMin, pitchMax, distMin, distMax, distReverbMax (units), probability, slavePercentage,
                   reverbSend, occlusionLevel, startDelay (ms)
"CAUD" nation pack info (PACK_REV 10 audio pack, PACK_REV 11 nation pack; only in the nation pack): int32 byteLen + ASCII JSON (padded
  to 4) {version 1, nation, voices (chatter voices in the pack), rateDiv (every sound stored at rate / rateDiv), zone (the localized map
  zone of the voices), surfaces (AUDIO_SURFACES = waw_mappack SURF_TYPES = the map pack's CSRF ids); PACK_REV 11 adds pack "nation",
  packRev, sections (["SAL1", "CXAN", "CFX1"] as present), dummies [{row, body, head, verts}] (the CDUM rows CXAN skins: the weapon
  pack's CDUM[row] must have that body / head and a kind-9 mesh of exactly verts vertices, else the world leaves the body anims off)}.
  The nation pack itself is a GSM1 pack with ONE placeholder
  weapon record (gsvr_audio_<nation>, one 1 mm triangle, 8 x 8 atlas: GsvrModelLoader / validate_models want W, M > 0), empty CSK1 + WDF1
  (GsvrCodPack.Parse wants both), SAL1 with every alias of audio_common_aliases() (common_mp.ff) + audio_voice_aliases() (the nation's
  localized_mp_<map>.ff: leader dialog <voice>_1mc_*, chatter <pfx>_<n>_*, music mp_spawn / mp_victory / mx_*), the streamed ones read
  from sound/<dir>/<name> of the iwds; the world plays it through a second GsvrModelLoader (GSVR GsvrCodAudio, docs/codwaw_sound.md).
"CDUM" target dummies (original MP soldier models of the localized map zone, body + head, posed at frame 0 of the MP stand anim):
  int32 hdr[4]       dummies D, boxes B, 0, 0
  int32 dum[D*8]     GSM1 mesh (kind 9), boxFirst, boxCount, bodyNameOff, bodyNameLen, headNameOff, headNameLen, team (0 allies, 1 axis)
  float dumF[D*8]    mins xyz, maxs xyz (Unity m, model space, feet at y 0, facing +Z), eye height (tag_eye y, m), 0
  int32 box[B*4]     hit location (HITLOC_*: 1 helmet, 2 head, 3 neck, 4 torso upper, 5 torso lower, 6/7 right/left arm upper,
                     8/9 arm lower, 10/11 hand, 12/13 right/left leg upper, 14/15 leg lower, 16/17 foot), boneNameOff, boneNameLen, dummy
  float boxF[B*12]   centre xyz, half extents xyz (box local axes), rotation quat xyzw (Unity, model space), 0, 0
  The boxes are the model's own XBoneInfo bounds (bone-local hit boxes the game traces bullets against, DObj trace) of every
  bone with partClassification != 0, at the dummy pose; partClassification is the hit location. A bullet takes the box it
  enters first.
"CNS1" detail atlas (normal + specular maps, tools/waw_gfx.py): int32 hdr[8] = version 1, width, height, mips, normal maps,
  specular maps, 0, 0 + RGBA32 mips. The colour atlas at half resolution (same normalised rects): R / G = normal X / Y
  (tangent space, X along +u, Y along +v), B = specular intensity, A = gloss; (128, 128, 0, 0) where a texture has none.
"CVEH" MP vehicles (the tanks of the install's MP maps: the script_vehicle xmodels + their VEHICLEFILE vehicles/<type> rawfile,
  both from the first map zone that has them, mp_roundhouse / mp_downfall / mp_seelow / mp_outskirts):
  int32 hdr[4]       vehicles V, tags T, keys K, 0
  int32 veh[V*12]    hull mesh, turret mesh, barrel mesh (GSM1 kinds 10 / 11 / 12, -1 = none), tagFirst, tagCount, keyFirst, keyCount,
                     typeNameOff, typeNameLen (vehicletype "t34_mp"), modelNameOff, modelNameLen, 0
  float vehF[V*8]    mins xyz, maxs xyz (LOD0 mesh bounds, Unity m, model space), 0, 0
  int32 tag[T*4]     vehicle, nameOff, nameLen, parent tag row (-1 = none)
  float tagF[T*4]    bind position xyz (Unity m, model space), 0     (every bone of the model, e.g. tag_turret, tag_barrel, tag_flash)
  int32 key[K*4]     vehicle, keyOff, keyLen (VEHICLEFILE key), strOff, strLen (the value as written)
  float keyF[K]      the value as a number (NaN = not a number / empty)
"CXAN" MP soldier body animations (tools/waw_body.py; PACK_REV 10 in the weapon pack, PACK_REV 11: ONLY in the nation pack): the CDUM soldiers' kind-9 meshes skinned on one
  canonical MP skeleton + pb_* full-body / pt_* torso clips of common_mp.ff at 15 fps (long loops cut to 4 s, seamless):
  int32 hdr[16]      version 1, soldiers S, bones B (<= 255 skin bones), clips C, weight verts V, texels T, texW 1024, attach[5]
                     (tag_weapon_right, tag_weapon_left, tag_eye, torso root torso_stabilizer, pitch pivot j_spinelower; bone or -1), 0 x 4
  int32 sold[S*4]    CDUM row, GSM1 mesh (the kind-9 mesh, same vertex order; -1 in the nation pack = CDUM[row].mesh of the WEAPON
                     pack), vertFirst, vertCount
  int32 bone[B*4]    parent (-1), nameOff, nameLen, flags (bit0 torso layer bone, bit1 head model)
  float bind[S*B*8]  per soldier per bone: the soldier's frame-0 pose (= its mesh pose) quat xyzw, pos xyz (Unity m), torso flag
  int32 clip[C*8]    role (= index in waw_body.CLIPS), layer (0 body, 1 torso), frames F (0 = xanim missing), texelFirst, flags (bit0 loop,
                     bit1 cut loop), nameOff, nameLen (clip name), xanimLen (the xanim name follows the clip name in the names region)
  float clipF[C*4]   fps (15), seconds, source fps, 0
  int32 vbone[V]     4 bone indices (one byte each)            float vweight[V*4] weights (sum 1)
  half tex[T*4]      (float16, hdr[12] = 1, T even) frame f of clip c, bone b: texel texelFirst + f * 2B + 2b = quat xyzw, + 1 = pos xyz, 0 (model space of the
                     CDUM mesh; torso clips: torso bones relative to the torso root, re-rooted on the base clip's torso root at draw time)
"CFX1" the game's own effects (FX lane, PACK_REV 10 in the weapon pack, PACK_REV 11: ONLY in the nation pack): FxEffectDefs of localized_code_post_gfx_mp / common_mp / localized_common_mp
  (+ the vehicle map zone) reachable from the MP FxImpactTable, every WeaponDef's flash / explosion effect and waw_fx.EXTRA_ROOTS:
  elems, curves (RGBAHalf), one DXT5 atlas, the impact table, weapon -> effect rows. Exact layout: tools/waw_fx.py header,
  docs/codwaw_fx.md. --fx none leaves it out.
"CHUD" HUD images: int32 count, 0; per image int32[8] nameOff, nameLen, w, h, byteOffset (into the pixel area after the
  table), 0, 0, 0 + float[8] drawW, drawH, offsetX, offsetY (virtual 640x480 screen px), fadeSeconds, 0, 0, 0; then the
  RGBA32 pixels (top row first). damage_feedback = the MP hit marker (maps/mp/gametypes/_damagefeedback.gsc: 24x48 at
  (-12, -12) from the centre, alpha 1 -> 0 over 1 s), damage_feedback_j = the flak jacket variant.
"CUIM" menu images + texts for the world's host panel (GSVR CoD match setup, built like the game's own createserver /
  settings_quick_<gt> menus of ui_mp.ff): int32 version (1), images I, strings S, blobBytes; I x int32[6] nameOff, nameLen,
  w, h, pixelOffset (into the pixel area), 0; S x int32[4] keyOff, keyLen, valueOff, valueLen; then the blob (UTF-8 names,
  keys and values, offsets relative to its start, padded to 4) and the RGBA32 pixels (top row first). Images: the map
  previews loadscreen_mp_<map> (box-filtered to UI_PREVIEW_PX) of UI_MAPS, the menu background
  menu_background_mp_tank_blurred, the highlight bar menu_button_backing_highlight, ui_host. Strings (the install's own
  language, zone/<lang>/localized_code_post_gfx_mp.ff + localized_common_mp.ff LocalizeEntry): "map/<map>" display
  name (PATCH_<MAP> before MPUI_<MAP>: the patch renames mp_kwai -> Banzai ...), "desc/<map>" MPUI_DESC_MAP_<MAP>
  (placeholders left out), "mode/<gt>" and "obj/<gt>" (the gametype name + its objective text, "&&1" = the score limit).
  Team status + class menus (GSVR docs/codwaw_teams.md, PACK_REV 9): the icons of the player's files, resolved through their 2d
  Materials (code_post_gfx_mp.ff + localized_common_mp.ff) and the StringTables of code_post_gfx_mp.ff: every rank icon of
  mp/rankIconTable.csv (rank_pvt1 .. rank_comm1, rank_prestige1 .. 10; "mat/<material>" = its image, many share one),
  the weapon + perk images of mp/statsTable.csv (column 6 material; "icon/<ref>" = image, "name/<ref>" = the localized column 3
  name, ref = column 4), the team flags mpflag_<nation> ("mat/mpflag_*"), menu_lobby_ready / menu_lobby_not_ready; texts
  "nation/<nation>" (MP_<NATION>_NAME, GAME_MARINES) and "ui/<KEY>" for the localized strings of UI_TEXT_KEYS (team menu,
  lobby, spectator, class menu, auto-balance).
"CMPH" the original MP HUD pieces (PACK_REV 12, codwaw-mphud, docs/codwaw_mphud.md; ONLY in the nation pack): the CUIM payload layout
  (enc_cuim / dec_cuim). Images (RGBA32, top row first): every MP WeaponDef's killIcon image (<= MPHUD_KILL_PX), the obituary materials
  MPHUD_SPECIAL (killiconheadshot, killiconsuicide, killiconmelee, killiconcrush, ...), the hardpoint images of radar_mp / artillery_mp /
  dogs_mp. Strings: "kill/<weapon file>" = "<image>|<killIconRatio 0 1:1, 1 2:1, 2 4:1>|<flipKillIcon 0/1>", "kmat/<material>" = image,
  "hp/<hardpoint weapon>" = image, "rank/<id>" = the localized full rank name of the rank-up notify (rankTable column 16 + RANK_ROMANI..),
  "loc/<KEY>" = the localized texts of MPHUD_TEXT_KEYS (RANK_PROMOTED, MP_PLUS, MP_CHALLENGE_COMPLETED, MP_KILLSTREAK_N, MP_EARNED_*, ...),
  "ch/<ref>" = one challenge row of mp/challengeTable_tier1..12.csv: "tier|stateid|statid|maxval|minval|levels|level|reward|unlockRank|
  base|name|desc" (names / descriptions localized; unlockRank from rankTable column 10, -1 = never). The sounds mp_level_up /
  mp_challenge_complete are added to the nation pack's SAL1 (MPHUD_ALIASES, from the localized map zone). --mphud none leaves it out.
"CLRM" the load room props (codwaw-loadroom, docs/load_room.md, ONLY in the nation pack; additive, no PACK_REV bump of its own): original
  static xmodels of mp_dome.ff (waw_room.ROOM_MODELS: bunker map table, Berlin sandbag walls, Peleliu crates, ammo box, German field
  radio + headset, lantern, tin-hat lamp) as separate meshes (Unity m, model space) + one small RGBA32 atlas (tiled blocks for repeating
  uvs). Layout: tools/waw_room.py header. The world builds its own meshes + texture from it (GsvrCodLoadRoom). --room none leaves it out.
"CGRP" weapon GRIP FRAMES (PACK_REV 17, codwaw-gripfit, docs/gripfit.md; weapon / loadout / zombie weapons packs): per held (P) mesh the
  grip point the closed hand holds, the grip rotation (+Z = tag_flash's barrel, +Y = up), the fore-grip point of two-handed guns, tag_flash,
  flags, derived from the view model's idle hands (raise / first raise end frames, then a class template, when the idle hand is off the gun).
  Layout + rules: tools/waw_grip.py header. The world (GsvrGripFit) aligns that frame with the player's (calibrated) hand. Weapons without a
  derivable grip (satchel) have no row: the world keeps its default hold.
"""
import argparse
import glob
import json
import math
import os
import re
import struct
import sys
import time
import zipfile
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import waw_ff  # noqa: E402
import waw_zone  # noqa: E402
import waw_xmodel as X  # noqa: E402
import waw_xanim  # noqa: E402
import waw_pose  # noqa: E402
import waw_export  # noqa: E402
import waw_weapon  # noqa: E402
import waw_tex  # noqa: E402
import waw_grip  # noqa: E402
import waw_iwd  # noqa: E402
import waw_gfx  # noqa: E402
import waw_body  # noqa: E402
import waw_fx  # noqa: E402
import waw_zombies  # noqa: E402
import waw_room  # noqa: E402
import waw_dogs  # noqa: E402
import t4_schema as S  # noqa: E402

VERSION = "cwp-1.0"
PACK_REV = 19               # 19 (codwaw-bulletclip + codwaw-conv19): map pack VERSION 13 CCLS (per CLIP triangle: players / bullets / grenades; the movement-only player clip of the windows no longer stops bullets in the world; conv19: see-through grates with collision of their own and glass models not bullet-solid, model surface types one higher = right), every cached 18 pack rebuilt; 18 (codwaw-menuskin): CUIM + menu_button_backing (the menu bar image of every skinned button), every cached 17 pack rebuilt; 17 (codwaw-gripfit): CGRP weapon grip frames (tools/waw_grip.py) in every weapon / loadout / zombie weapons pack, every cached 16 pack rebuilt; 16 (codwaw-u13): codwaw-walls3 (map pack VERSION 12: external material stubs drawn, undrawable models / shadow cards out of the collision) + codwaw-zwd (zombie weapons pack zmw_<map>), every cached 15 pack rebuilt; 15 (codwaw-u12): codwaw-loadroom (CLRM load room props) + codwaw-watch (NATION_PROPS binoculars id 60, CMPH binocular_overlay) + codwaw-mpdogs (CZAN attack dogs + dog SAL1/CAUD) in the nation pack, every cached 14 pack rebuilt; 14 (codwaw-u11): codwaw-zmaps merged into u10 (Shi No Numa zm_sumpf zombie pack: hellhounds, CAUD dog sounds, donated aliases), every cached 13 pack rebuilt; 13: merge of the two 12s (codwaw-u10): zombie pack weapons + CMPH, every cached 12 pack rebuilt; 12 (codwaw-zweap): zombie pack weapons (codwaw-zweap, docs/zombie_pack.md "Weapons"): the zombie-only box / wall weapons (ray_gun, m2_flamethrower_zombie, panzerschrek_zombie) as full records with view rigs, a box model per box weapon, the teddy bear, WDF1 of the zombie weapons, the zone's weapon effects in CFX1; 12 (codwaw-mphud): CMPH MP HUD pieces in the nation pack (docs/codwaw_mphud.md: kill icons, hardpoint images, rank names, popup texts, challenge tables); 11: the NATION pack (codwaw-u7, docs/nation_pack.md): CXAN body anims + CFX1 effects moved out of the weapon / loadout packs into the per-nation audio pack (CAUD + SAL1 + CXAN + CFX1), weapon packs back under the cap; 10: CXAN MP soldier body animations (codwaw-xanim) / audio pack --audio <nation> + back referenced loaded sounds (codwaw-sound) / CFX1 the game's own effects (codwaw-fx), each lane on its own; 9: CUIM team status + class menus (rank / weapon / perk icons, flags, lobby + team menu texts); 8: CVEH MP tanks (vehicle lane, codwaw-lanec); 7: killstreak sounds + compass icons (streaks lane); 6: CNS1 normal / specular detail atlas (WaW look); 5: CUIM host panel images + texts; 2: CDUM target dummies (kind 9 meshes + hit boxes); 3: loadout packs, scope overlay image, overlay enum columns (weapons lane) / + marines + japanese soldiers (maps lane); 4: both
MAGIC = b"GSM1"
HEADER = 80
GSM_VERSION = 2
MIPS = 4
GUTTER = 8
FPS = 30.0
TEX_W = 1024
INCH = 0.0254
MAX_PACK = 100 * 1024 * 1024
MAX_WEAPONS = 63            # GsvrModelLoader.MaxWeaponId
NUM_SLOTS = S.ENUMS["NUM_WEAP_ANIMS"]
SLOT_NAMES = {v: k[len("WEAP_ANIM_"):].lower() for k, v in S.ENUMS.items()
              if k.startswith("WEAP_ANIM_") and v < NUM_SLOTS}
SLOT_OF = {n: v for v, n in SLOT_NAMES.items()}
KINDS = ("fire", "fire2", "empty", "draw", "reload1", "reload2", "reload3", "special1", "special2", "special3")
K_P, K_W, K_V, K_SKIN_GUN, K_SKIN_ARMS, K_DUMMY = 0, 1, 2, 7, 8, 9
K_VEH_HULL, K_VEH_TURRET, K_VEH_BARREL = 10, 11, 12
# MP tanks (maps/mp/_vehicles.gsc vehicle_is_tank: sherman_mp, panzer4_mp, type97_mp, t34_mp; the shipped MP maps place t34_mp + panzer4_mp
# script_vehicles: mp_roundhouse 3, mp_downfall 8, mp_seelow 10, mp_outskirts 11): (vehicletype, xmodel of the map entity)
DEFAULT_VEHICLES = (("t34_mp", "veh_t34_mp_dpm_main"), ("panzer4_mp", "veh_ger_panzer_mp_dpm_main"))
VEHICLE_ZONES = ("mp_roundhouse", "mp_downfall", "mp_seelow", "mp_outskirts")
VEHICLE_MAX_PX = 512
# target dummies / team soldiers: (body xmodel, head xmodel, team 0 allies / 1 axis) from the localized MP map zones, posed at frame 0
# of DUMMY_ANIM. One per MP nation (_teams.gsc: russian = mptype_rus_guard, german = mptype_ger_hnrgrd (models char_ger_hnrgd_*),
# marines = mptype_usa_raider, japanese = mptype_jap_impinf; the rifle class = game["*_model"]["SNIPER"]). The world picks the
# soldier of a map's game["allies"] / game["axis"] by the body name (GsvrCodTdm.DummyForNation); 0 / 1 stay the range dummies.
DEFAULT_DUMMIES = (("char_rus_guard_player_body_rifle", "char_rus_guard_player_head_rifle", 0),
                   ("char_ger_hnrgd_player_body_rifle", "char_ger_hnrgd_player_head_rifle", 1),
                   ("char_usa_raider_player_body_rifle", "char_usa_raider_player_head_rifle", 0),
                   ("char_jap_impinf_player_body_rifle", "char_jap_impinf_player_head_rifle", 1))
DUMMY_ANIM = "pb_stand_alert"
DUMMY_MAX_PX = 256             # dummy textures: seen at 10-100 m on the range, 512 px would double the atlas
DEFAULT_WEAPONS = ("thompson_mp", "kar98k_mp", "m1garand_mp")
DEFAULT_ARMS = ("viewmodel_rus_guard_arms", "viewmodel_ger_waffen_rolledup_arms")

# ───────────── weapon catalogue + loadout packs ─────────────
# One pack holds ONE loadout (<= LOADOUT_MAX weapon records): every weapon costs ~13-20 MB (colour atlas 5.8-14 MB, ~8 MB of mono
# float32 sounds, 2-5 MB view rig clips), so the 70 catalogue weapons cannot share a pack (VRChat 100 MB). Variants of the same gun
# (bayonet / scoped / silenced ...) and the bipod twin share the sounds and most textures, so a second record of a gun costs only its
# meshes + rig clips (about 2-5 MB). The companion builds the pack of the loadout the world asks for: `models=codwaw.<code>.<code>...`
# (codes below, <= 64 chars), cached per loadout. `models=codwaw` = the three range starter guns (DEFAULT_WEAPONS).
# (code, weapon file, class); class: bolt semi smg lmg shotgun pistol frag smoke
CATALOG = (
    ("k98", "kar98k_mp", "bolt"), ("k98s", "kar98k_scoped_mp", "bolt"), ("k98b", "kar98k_bayonet_mp", "bolt"),
    ("spr", "springfield_mp", "bolt"), ("sprs", "springfield_scoped_mp", "bolt"), ("sprb", "springfield_bayonet_mp", "bolt"),
    ("ari", "type99rifle_mp", "bolt"), ("aris", "type99rifle_scoped_mp", "bolt"), ("arib", "type99rifle_bayonet_mp", "bolt"),
    ("mos", "mosinrifle_mp", "bolt"), ("moss", "mosinrifle_scoped_mp", "bolt"), ("mosb", "mosinrifle_bayonet_mp", "bolt"),
    ("ptrs", "ptrs41_mp", "bolt"),
    ("gar", "m1garand_mp", "semi"), ("gars", "m1garand_scoped_mp", "semi"), ("garb", "m1garand_bayonet_mp", "semi"),
    ("garf", "m1garand_flash_mp", "semi"),
    ("g43", "gewehr43_mp", "semi"), ("g43s", "gewehr43_telescopic_mp", "semi"), ("g43x", "gewehr43_silenced_mp", "semi"),
    ("g43a", "gewehr43_aperture_mp", "semi"),
    ("svt", "svt40_mp", "semi"), ("svts", "svt40_telescopic_mp", "semi"), ("svtf", "svt40_flash_mp", "semi"),
    ("svta", "svt40_aperture_mp", "semi"),
    ("m1c", "m1carbine_mp", "semi"), ("m1cb", "m1carbine_bayonet_mp", "semi"), ("m1cg", "m1carbine_bigammo_mp", "semi"),
    ("m1cf", "m1carbine_flash_mp", "semi"), ("m1ca", "m1carbine_aperture_mp", "semi"),
    ("tom", "thompson_mp", "smg"), ("tomx", "thompson_silenced_mp", "smg"), ("tomg", "thompson_bigammo_mp", "smg"),
    ("toma", "thompson_aperture_mp", "smg"),
    ("mp40", "mp40_mp", "smg"), ("mp40x", "mp40_silenced_mp", "smg"), ("mp40g", "mp40_bigammo_mp", "smg"),
    ("mp40a", "mp40_aperture_mp", "smg"),
    ("t100", "type100smg_mp", "smg"), ("t100x", "type100smg_silenced_mp", "smg"), ("t100g", "type100smg_bigammo_mp", "smg"),
    ("t100a", "type100smg_aperture_mp", "smg"),
    ("ppsh", "ppsh_mp", "smg"), ("ppshg", "ppsh_bigammo_mp", "smg"), ("ppsha", "ppsh_aperture_mp", "smg"),
    ("stg", "stg44_mp", "smg"), ("stgs", "stg44_telescopic_mp", "smg"), ("stgf", "stg44_flash_mp", "smg"),
    ("stga", "stg44_aperture_mp", "smg"),
    ("bar", "bar_mp", "lmg"), ("t99l", "type99lmg_mp", "lmg"), ("t99lb", "type99lmg_bayonet_mp", "lmg"),
    ("dp", "dp28_mp", "lmg"), ("mg42", "mg42_mp", "lmg"), ("fg42", "fg42_mp", "lmg"), ("fg42s", "fg42_telescopic_mp", "lmg"),
    ("c30", "30cal_mp", "lmg"),
    ("sg", "shotgun_mp", "shotgun"), ("sgb", "shotgun_bayonet_mp", "shotgun"), ("sgg", "shotgun_grip_mp", "shotgun"),
    ("dbs", "doublebarreledshotgun_mp", "shotgun"), ("dbss", "doublebarreledshotgun_sawoff_mp", "shotgun"),
    ("dbsg", "doublebarreledshotgun_grip_mp", "shotgun"),
    ("colt", "colt_mp", "pistol"), ("wal", "walther_mp", "pistol"), ("nam", "nambu_mp", "pistol"), ("tok", "tokarev_mp", "pistol"),
    ("m357", "357magnum_mp", "pistol"),
    ("frag", "frag_grenade_mp", "frag"), ("stk", "sticky_grenade_mp", "frag"), ("smk", "m8_white_smoke_mp", "smoke"),
    # codwaw-u8: the special grenades + perk-1 items as catalogue codes (append only: the world's loadout key holds catalogue indices).
    # A loadout record of them is a full weapon record (view rig, clips, sounds); the world's offhand gear does not ask for them in its
    # loadout (the big loadouts are within 0.3 MB of MAX_PACK) but takes the EQUIPMENT models of the nation / zombie pack (EQUIP_WEAPONS)
    ("mol", "molotov_mp", "smoke"), ("tab", "tabun_gas_mp", "smoke"), ("flr", "signal_flare_mp", "smoke"),
    ("sat", "satchel_charge_mp", "equip"), ("bet", "mine_bouncing_betty_mp", "equip"),
)
CLASSES = ("bolt", "semi", "smg", "lmg", "shotgun", "pistol", "frag", "smoke", "equip")
# converter-only codes: the world's rack / Create-a-Class catalogue (GsvrCodClass.CatalogText) leaves them out (a class with them would
# ask for full records and can push a big loadout over MAX_PACK); catalog() marks them gearOnly
GEAR_ONLY = ("mol", "tab", "flr", "sat", "bet")
# ───────────── equipment models (codwaw-u8, docs/nation_pack.md "Equipment models") ─────────────
# The offhand gear's own WORLD models (worldModel of the MP WeaponDef, textures <= EQUIP_MAX_PX) travel in every nation pack and every
# zombie pack as weapon records with FIXED ids: id = EQUIP_WID0 + index = 2 + GsvrCodClass.GrenadeKind (frag 0, sticky 1, smoke 2,
# molotov 3, tabun 4, satchel 5, betty 6, flare 7), meshW only (the loader's GetMesh falls back to it for the VR hand), wdfRow -1 (the
# nation pack's WDF1 is empty: the world maps rows to ids by the weapon file name). A loaded loadout record of the same weapon wins.
EQUIP_WEAPONS = ("frag_grenade_mp", "sticky_grenade_mp", "m8_white_smoke_mp", "molotov_mp", "tabun_gas_mp", "satchel_charge_mp",
                 "mine_bouncing_betty_mp", "signal_flare_mp")
EQUIP_WID0 = 2
EQUIP_MAX_PX = 256
# ───────────── nation pack props (codwaw-watch, docs/nation_pack.md "Props") ─────────────
# Static models of the install the world holds in the hand without a WeaponDef: (name, zone file, xmodel, fixed weapon id). The
# binoculars of the artillery call (owner MC 2026-11-29: aimed through binoculars; WaW MP's own artillery_mp is a handheld radio) =
# the MP map prop static_global_jap_binoculars of mp_airfield (images in the iwds), id 60 = GsvrCodStreaks.BinocWid (clear of the
# zombie pack's ids 10.., nation pack only). Meshes as world records (meshW), textures <= EQUIP_MAX_PX. A missing zone / model only
# costs that record (the world draws its stand-in). Needs a PACK_REV bump when merged (cached nation packs have no prop record).
NATION_PROPS = (("binoculars", "mp_airfield.ff", "static_global_jap_binoculars", 60),)
# plain install images of the CMPH chunk ("img/<name>" -> image name): the binocular view overlay
MPHUD_PLAIN_IMAGES = (("binocular_overlay", 512),)


def equip_wid(weapon):
    """Fixed weapon id of an equipment model in the nation / zombie pack ('satchel_charge_mp' -> 7), -1 = no equipment weapon."""
    return EQUIP_WID0 + EQUIP_WEAPONS.index(weapon) if weapon in EQUIP_WEAPONS else -1
# LMGs with a deployed-bipod weapon file: the loadout gets the twin as an extra record (WaW swaps the weapon when the bipod goes down)
BIPOD_TWINS = {"bar_mp": "bar_bipod_mp", "type99lmg_mp": "type99lmg_bipod_mp", "dp28_mp": "dp28_bipod_mp", "mg42_mp": "mg42_bipod_mp",
               "fg42_mp": "fg42_bipod_mp", "30cal_mp": "30cal_bipod_mp"}
ATTACH_SUFFIX = (("_scoped", "scope"), ("_telescopic", "scope"), ("_bayonet", "bayonet"), ("_silenced", "silencer"),
                 ("_bigammo", "big magazine"), ("_aperture", "aperture sight"), ("_flash", "flash hider"), ("_grip", "grip"),
                 ("_sawoff", "sawn-off"))
LOADOUT_MAX = 9             # weapon records of one loadout pack: primary + bipod twin + secondary + 2 grenades + spare variants
CODE_OF = {f: c for c, f, _k in CATALOG}
FILE_OF = {c: f for c, f, _k in CATALOG}
CLASS_OF = {f: k for _c, f, k in CATALOG}


def family_of(weapon):
    """weapon file -> (family name, attachment label): "kar98k_scoped_mp" -> ("kar98k", "scope"), "thompson_mp" -> ("thompson", "")."""
    base = weapon[:-3] if weapon.endswith("_mp") else weapon
    for suf, label in ATTACH_SUFFIX:
        if base.endswith(suf):
            return base[:-len(suf)], label
    return base, ""


def catalog():
    """-> [{code, weapon, class, family, attachment, bipodTwin, gearOnly}] in CATALOG order (the world's rack uses the same table
    without the gearOnly rows, which come last)."""
    out = []
    for c, f, k in CATALOG:
        fam, att = family_of(f)
        out.append({"code": c, "weapon": f, "class": k, "family": fam, "attachment": att, "bipodTwin": BIPOD_TWINS.get(f, ""),
                    "gearOnly": c in GEAR_ONLY})
    return out


def loadout_weapons(spec):
    """Loadout spec -> weapon files in pack order (the weapon id is 1 + the index). spec = catalogue codes or weapon files separated
    by '.', '+' or ','; an LMG gets its bipod twin right after it; duplicates are dropped; at most LOADOUT_MAX records."""
    out = []
    for tok in re.split(r"[.+,]", spec.lower()):
        if not tok:
            continue
        f = FILE_OF.get(tok) or (tok if tok.endswith("_mp") else tok + "_mp")
        if f not in CLASS_OF and f not in BIPOD_TWINS.values() and f not in DEFAULT_WEAPONS:
            raise ValueError(f"weapon '{tok}' is not in the catalogue")
        for w in (f, BIPOD_TWINS.get(f)):
            if w and w not in out:
                out.append(w)
    if not out:
        raise ValueError("empty loadout")
    if len(out) > LOADOUT_MAX:
        raise ValueError(f"loadout has {len(out)} weapon records (max {LOADOUT_MAX})")
    return out


def loadout_spec(weapons):
    """Inverse of loadout_weapons for the companion's cache key / mod name: catalogue codes joined by '.' (bipod twins left out)."""
    twins = set(BIPOD_TWINS.values())
    return ".".join(CODE_OF.get(w, w) for w in weapons if w not in twins)

HUD_IMAGES = (("damage_feedback", 24.0, 48.0, -12.0, -12.0, 1.0), ("damage_feedback_j", 24.0, 48.0, -12.0, -12.0, 1.0))
# CUIM (host panel): the maps of the world (= GSVR companion/codwaw.py MAPS, same order), menu images, localized texts
UI_MAPS = ("mp_dome", "mp_makin", "mp_courtyard", "mp_asylum", "mp_castle", "mp_roundhouse", "mp_downfall", "mp_seelow",
           "mp_airfield", "mp_hangar", "mp_suburban", "mp_subway", "mp_outskirts", "mp_kneedeep", "mp_nachtfeuer", "mp_kwai",
           "mp_stalingrad", "mp_docks", "mp_drum", "mp_bgate", "mp_vodka", "mp_shrine", "mp_makin_day")
UI_PREVIEW_PX = 256
UI_IMAGES = (("menu_background_mp_tank_blurred", 256), ("menu_button_backing_highlight", 256), ("menu_button_backing", 256), ("ui_host", 32),
             ("loadscreen_zombie1", 256))
# Nazi Zombies (docs/zombie_pack.md): the zombie maps' own loadscreen_zombie_<map> images live inline in <map>_load.ff (no iwd copy);
# the SP zombie loading image of the iwds (loadscreen_zombie1) stands in for both on the world's loading screen
UI_MODES = (("tdm", ("MENU_TEAM_DEATHMATCH",), ("OBJECTIVES_TDM_SCORE", "MP_OBJ_TDM_ELIMINATE_ENEMIES_SCORE")),
            ("dm", ("MENU_FREE_FOR_ALL", "MPUI_DEATHMATCH"), ("OBJECTIVES_DM_SCORE", "MP_OBJ_DM_ELIMINATE_OTHERS_SCORE")),
            ("ctf", ("MENU_CAPTURE_THE_FLAG",), ("OBJECTIVES_CTF_SCORE", "MP_CTF_OBJ_TEXT", "MENU_CTF_DESC")),
            ("sd", ("MENU_SEARCH_AND_DESTROY",), ("OBJECTIVES_SD_ATTACKER_SCORE", "MP_OBJ_ATTACKERS", "MENU_SD_DESC")))
UI_LOC_ZONES = ("localized_code_post_gfx_mp.ff", "localized_common_mp.ff")
# team status + class menus (PACK_REV 9): icon materials + string tables, sizes of the stored icons, localized UI strings
UI_ICON_ZONES = ("code_post_gfx_mp.ff", "localized_common_mp.ff")
UI_RANK_PX, UI_WEAPON_PX, UI_PERK_PX, UI_FLAG_PX = 64, 128, 64, 256
UI_MAX_IMAGES = 256          # the world's CUIM reader (GsvrCodPack.ParseUi) takes at most 256 images
UI_FLAGS = ("mpflag_russian", "mpflag_german", "mpflag_japanese", "mpflag_american", "mpflag_spectator")
UI_EXTRA_IMAGES = (("menu_lobby_ready", 32), ("menu_lobby_not_ready", 32))
UI_NATIONS = (("russian", ("MP_RUSSIAN_NAME", "MPUI_RUSSIAN_SHORT")), ("german", ("MP_GERMAN_NAME", "MPUI_GERMAN_SHORT")),
              ("japanese", ("MP_JAPANESE_NAME", "MPUI_JAPANESE_SHORT")), ("marines", ("GAME_MARINES", "MP_UPTEAM")))
UI_TEXT_KEYS = ("MPUI_CHOOSE_TEAM", "MPUI_AUTOASSIGN", "MPUI_SPECTATE", "MPUI_SPECTATOR", "MPUI_CHANGE_TEAM", "MPUI_CHOOSE_CLASS", "MPUI_TEAM",
                "MENU_BACK", "MENU_FREE_LOOK", "MENU_HOST_NAME", "MENU_LOBBYPLAYERCOUNT", "MENU_AUTOBALANCE_TEAMS", "MPUI_PRIVATE_MATCH_LOBBY",
                "EXE_READY", "CGAME_SPECTATORS", "CGAME_FOLLOWING", "PLATFORM_FOLLOWNEXTPLAYER", "PLATFORM_FOLLOWPREVIOUSPLAYER",
                "PLATFORM_FOLLOWSTOP", "MP_CANTJOINTEAM", "MP_CHANGE_CLASS_NEXT_SPAWN", "MP_AUTOBALANCE_NOW", "MP_AUTOBALANCE_SECONDS",
                "MP_AUTOBALANCE_NEXT_ROUND", "MP_TEAMBALANCE_NOTIFICATION_RUSSIAN", "MP_TEAMBALANCE_NOTIFICATION_GERMAN",
                "MP_TEAMBALANCE_NOTIFICATION_JAPANESE", "MP_TEAMBALANCE_NOTIFICATION_MARINE", "MP_JOINED_RUSSIAN", "MP_JOINED_GERMAN",
                "MP_JOINED_JAPANESE", "MP_JOINED_MARINE", "MPUI_ALREADY_SELECTED")
UI_PLACEHOLDER = re.compile(r"(?i)(kartenbeschreibung|map description|description de la carte|descrizione mappa|descripci)")
SCOPE_MAX_PX = 512          # scope overlay image (adsOverlayShader, 1024 px DXT5 without mips) is box-filtered down to this
SCOPE_DRAW = 480.0          # adsOverlayWidth / Height of every scoped weapon file (virtual 640 x 480 px, centred)
# thrown grenades (WDF1 weaponType grenade): sound aliases the world plays by name (pin, bounce, explosion); the explosion alias of a
# frag grenade is chosen per surface by the game's scripts (grenade_explode_<surface>), the range uses the default one
GRENADE_ALIASES = ("grenade_explode_default", "grenade_bounce_default", "grenade_pull_pin", "foley_throw", "sticky_gren_bounce",
                   "smoke_grenade_explode", "smoke_pull_pin_plyr", "smoke_bounce")
EXTRA_ALIASES = ("MP_hit_alert", "bullet_impact_headshot", "bullet_impact_headshot_2", "bullet_impact_headshot_helmet",
                 "melee_hit", "melee_knife_hit_body", "melee_knife_hit_other")
# killstreaks (_hardpoints.gsc, _dogs.gsc; docs of the GSVR port: half-life docs/codwaw_streaks.md): the earned / used notify sounds,
# the artillery shell sounds (artillery_mp projectileSound / projIgnitionSound / projExplosionSound, air_raid_audio) and the dogs'
# barks; leader dialog = game["voice"][team] (RU_1mc_ / US_1mc_ / GE_1mc_ / JP_1mc_) + game["dialog"][...] of _hardpoints.gsc init
STREAK_ALIASES = ("mp_killstreak_radar", "mp_killstreak_jet", "mp_killstreak_dogs", "artillery_whistle", "artillery_launch",
                  "artillery_impact", "air_raid_a", "anml_dog_bark", "anml_dog_bark_close", "anml_dog_bark_attack_close",
                  "anml_dog_attack_jump", "anml_dog_attack_miss", "anml_dog_growl", "anml_dog_pain", "anml_dog_death")
STREAK_VOICES = ("RU_1mc_", "US_1mc_", "GE_1mc_", "JP_1mc_")
STREAK_DIALOG = ("ourradaronline", "enemyradar", "friendlyartillery", "enemyartillery", "friendlydogs", "enemydogs", "radar",
                 "artillery", "dogsupport")
# compass icons of the killstreaks (draw sizes = cg_hudMap*Width / Height 15 of default_mp_gamesettings.cfg, virtual px)
STREAK_HUD = (("compass_radarline", 15.0, 15.0, 0.0, 0.0, 0.0), ("compassping_player", 15.0, 15.0, -7.5, -7.5, 0.0),
              ("compassping_enemyfiring", 15.0, 15.0, -7.5, -7.5, 0.0), ("compassping_green_mp", 15.0, 15.0, -7.5, -7.5, 0.0),
              ("compassping_dog", 15.0, 15.0, -7.5, -7.5, 0.0), ("compassping_explosion", 15.0, 15.0, -7.5, -7.5, 0.0))
# ───────────── audio pack (PACK_REV 10, sound lane: footsteps, announcer, battle chatter, music, pain / death) ─────────────
# One pack per NATION (`--audio <nation>` or the loadout code `snd_<nation>`: models=codwaw.snd_russian): what a player of that nation hears
# in the original. The leader dialog is game["voice"][own team] (_globallogic.gsc playLeaderDialogOnPlayer), battle chatter is
# playSoundToTeam (_battlechatter_mp.gsc doSound: only the speaker's team hears it), the spawn / victory music is the own team's
# (game["music"]["spawn_" + team]). All voices + music are STREAMED in the install (type 2 aliases of the localized map zone,
# sound/... wavs in main/localized_<lang>_iw*.iwd + iw_*.iwd, MS-ADPCM 44.1 kHz): about 500 s per nation = 90 MB as the world's
# mono float32 at 44.1 kHz, so every sound of the audio pack is stored at half rate (AUDIO_RATE_DIV, 22.05 kHz, 2:1 with a
# [1 2 1] / 4 low pass). Footsteps / foley come from common_mp.ff (loaded sounds). A weapon pack never carries any of this.
AUDIO_SURFACES = ("default", "bark", "brick", "carpet", "cloth", "concrete", "dirt", "flesh", "foliage", "glass", "grass",
                  "gravel", "ice", "metal", "mud", "paper", "plaster", "rock", "sand", "snow", "water", "wood", "asphalt",
                  "ceramic", "plastic", "rubber", "cushion", "fruit", "paintedmetal", "player", "tallgrass")   # = waw_mappack.SURF_TYPES (CSRF)
AUDIO_MOVES = ("walk", "run", "sprint", "prone")
# nation -> (leader voice prefix game["voice"], chatter prefix level.teamPrefix, chatter voices of the game (bcVoiceNumber 0..n-1:
# allies randomIntRange(0, 3), axis (0, 2)), music suffix, game["music"] key, localized map zones that carry that nation's voices)
_LOC_RG = ("localized_mp_dome", "localized_mp_downfall", "localized_mp_roundhouse", "localized_mp_seelow", "localized_mp_outskirts")
_LOC_UJ = ("localized_mp_makin", "localized_mp_airfield", "localized_mp_castle", "localized_mp_courtyard", "localized_mp_shrine")
AUDIO_NATIONS = {"russian": ("RU_1mc_", "RU", 3, "ru", "soviet", _LOC_RG), "german": ("GE_1mc_", "GE", 2, "ge", "german", _LOC_RG),
                 "marines": ("US_1mc_", "US", 3, "us", "usa", _LOC_UJ), "japanese": ("JP_1mc_", "JA", 2, "ja", "japanese", _LOC_UJ)}
AUDIO_VOICES = 2            # chatter voices per nation in the pack (~12 MB each at 22 kHz; the axis nations have 2 in the game)
AUDIO_RATE_DIV = 2
AUDIO_MAX_CLIP_S = 45.0     # mx_match_end is 41 s; the mx_underscore loop (195 s, 17 MB) after it is left out
# game["dialog"] values the world's modes say (_globallogic.gsc 4240-4300 + tdm / dm / ctf / sd.gsc), + the killstreak ones (STREAK_DIALOG)
LEADER_DIALOG = ("team_deathmatch", "freeforall", "ctf", "searchdestroy", "tdm_boost", "ffa_boost", "ctf_boost", "obj_destroy",
                 "obj_defend", "suddendeath_boost", "mission_success", "mission_fail", "draw", "winning", "losing", "lead_taken",
                 "lead_lost", "timesup", "encourage_win", "encourage_lost", "halftime", "overtime", "wetake_flag", "theytake_flag",
                 "theydrop_flag", "wedrop_flag", "wereturn_flag", "theyreturn_flag", "theycap_flag", "wecap_flag", "bomb_planted",
                 "bomb_defused", "bomb_taken")
# battle chatter lines MP plays (_battlechatter_mp.gsc level.bcSounds[partOne] + "_" + partTwo of every mpSayLocalSound caller; the
# landmark / threat lines need trigger_landmark volumes the world has no copy of, so they are left out)
CHATTER_LINES = ("inform_reloading_generic", "inform_attack_grenade", "inform_attack_smoke", "inform_attack_molotov",
                 "inform_attack_satchel", "inform_attack_gas", "inform_attack_flare", "inform_attack_sticky", "inform_incoming_grenade",
                 "inform_incoming_satchel", "inform_incoming_sticky", "inform_killfirm_infantry", "killstreak_enemy_artillery",
                 "killstreak_enemy_dogs", "killstreak_enemy_recon", "taunt_killstreak_5friendly", "taunt_killstreak_10friendly",
                 "taunt_killstreak_15friendly", "taunt_kill_killstreak", "teammate_near_suicide", "teammate_near_teamkill",
                 "perk_loadout_deepimpact", "perk_loadout_juggernaut", "destructible_near_barrel", "destructible_near_car",
                 "gametype_sd_enemyplant", "gametype_sd_friendlyplant")
# music: game["music"] (spawn / victory of the nation, defeat, match_end = clientscripts/mp/_music.csc MATCH_END) + the gametype stingers
# (mx_round_* of _globallogic.gsc endGame, mx_CTF_* of ctf.gsc, mx_SD_* of sd.gsc) with the nation's suffix
MUSIC_NATION = ("mp_spawn_{key}", "mp_victory_{key}", "mx_round_win_{sfx}", "mx_round_loss_{sfx}", "mx_round_draw_{sfx}",
                "mx_CTF_score_{sfx}", "mx_CTF_taken_{sfx}", "mx_CTF_return_{sfx}", "mx_SD_planted_{sfx}", "mx_SD_defused_{sfx}",
                "mx_SD_pickup_{sfx}")
MUSIC_SHARED = ("mp_defeat", "mx_match_end")
# stingers every player hears in the SCORING team's version (playSoundOnPlayers without a team: ctf.gsc onCapture, sd.gsc onUsePlantObject /
# bombDefused): the opposing nation's (AUDIO_PARTNER, the WaW MP maps pair them so) go along
MUSIC_PARTNER = ("mx_CTF_score_{sfx}", "mx_SD_planted_{sfx}", "mx_SD_defused_{sfx}")
AUDIO_PARTNER = {"russian": "german", "german": "russian", "marines": "japanese", "japanese": "marines"}
# pain / death (MP has no pain or death VOICE: player_death is null.wav, the player only hears _healthoverlay.gsc's breathing and the
# flame pain; others hear the body fall per surface and the gibs of _gib.gsc)
PAIN_ALIASES = ("player_pain_small", "breathing_hurt", "breathing_hurt_start", "breathing_better", "breathing_heartbeat", "death_gibs",
                "land_damage", "land_damage_plr")
AUDIO_CODE = re.compile(r"^snd_([a-z]+)$")
# Nazi Zombies pack (docs/zombie_pack.md): loadout code zm_<map> (the companion's models=codwaw.zm_asylum) -> the SP zombie map zone
ZOMBIE_CODE = re.compile(r"^zm_([a-z]+)$")
ZOMBIE_PACK_MAPS = {"asylum": "nazi_zombie_asylum", "sumpf": "nazi_zombie_sumpf", "prototype": "nazi_zombie_prototype"}
ZOMBIE_MAX_PX = 512            # the zombie skins are seen at arm's length: 512 px like the weapons


def zombie_of_loadout(spec):
    """'zm_asylum' -> 'nazi_zombie_asylum'; None for any other loadout; ValueError for an unknown zombie map."""
    m = ZOMBIE_CODE.match((spec or "").lower())
    if not m:
        return None
    if m.group(1) not in ZOMBIE_PACK_MAPS:
        raise ValueError(f"unknown zombie map '{m.group(1)}' (one of {', '.join(ZOMBIE_PACK_MAPS)})")
    return ZOMBIE_PACK_MAPS[m.group(1)]



# ── codwaw-zwd: the ZOMBIE WEAPONS pack (docs/zombie_pack.md "Zombie weapons pack") ──
# models=codwaw.zmw_<map>: ONE pack with every weapon a zombie map can hand out that has an MP twin (the start pistol, the box / wall
# weapons of level.zombie_weapons, their bipod twins, the grenade), so a buy never asks the companion for a new loadout pack (owner VR
# test 7.6.4: a new ~100 MB loadout build per buy, "Loading weapon" for a long time). The world keeps it loaded for the whole zombie game
# and only changes the slots (GsvrCodWeapon.zOwn). Smaller per weapon than a loadout pack, so ~24 records fit under MAX_PACK:
#   one arms rig (ZOMBIE_ARMS, else DEFAULT_ARMS[0]; the world plays rig 0 only), the V mesh with 1 pose (the world never draws poses
#   1-3), the sounds at 1 / ZMW_RATE_DIV rate, no killstreak / dog sounds, no target dummies / tanks (not in a zombie game); the colour
#   textures step down ZMW_PX_STEPS until the pack fits (the menu images give way first, as in a loadout pack).
ZMW_CODE = re.compile(r"^zmw_([a-z]+)$")
ZMW_RATE_DIV = 2
ZMW_VIEW_POSES = 1
ZMW_PX_STEPS = (256, 128)


def zmw_of_loadout(spec):
    """'zmw_asylum' -> 'nazi_zombie_asylum'; None for any other loadout; ValueError for an unknown zombie map."""
    m = ZMW_CODE.match((spec or "").lower())
    if not m:
        return None
    if m.group(1) not in ZOMBIE_PACK_MAPS:
        raise ValueError(f"unknown zombie map '{m.group(1)}' (one of {', '.join(ZOMBIE_PACK_MAPS)})")
    return ZOMBIE_PACK_MAPS[m.group(1)]


def zmw_weapon_files(rules, start="colt"):
    """level.zombie_weapons rows (waw_zombies.weapon_rules) + the start pistol -> the MP weapon files of the zombie weapons pack in
    pack order: the start pistol first, then every row's MP twin (waw_zombies.MP_TWIN code) in rule order, an LMG's bipod twin right
    after it, duplicates dropped (m1garand_gl_zombie and m1garand share gar). Rows without an MP twin (ray gun, panzerschrek,
    flamethrower, molotov, betty) stay in the zombie pack."""
    out = []
    codes = [waw_zombies.MP_TWIN.get(start, "")] + [r.get("mp", "") for r in rules]
    for c in codes:
        f = FILE_OF.get(c) if c else None
        if not f:
            continue
        for w in (f, BIPOD_TWINS.get(f)):
            if w and w not in out:
                out.append(w)
    if len(out) > MAX_WEAPONS:
        raise ValueError(f"zombie weapons pack: {len(out)} weapon records (the loader has {MAX_WEAPONS} ids)")
    return out


def zmw_rules(zone_dir, zmap):
    """(level.zombie_weapons rows, start pistol) of a zombie map zone (+ its _patch.ff scripts, as Builder.zombie_weapons reads them)."""
    w = open_walker(os.path.join(zone_dir, zmap + ".ff"))
    raw = waw_zombies.rawfiles_of(w.u, w)
    ppatch = os.path.join(zone_dir, zmap + "_patch.ff")
    if os.path.isfile(ppatch):
        try:
            pw = open_walker(ppatch)
            raw.update(waw_zombies.rawfiles_of(pw.u, pw))
        except Exception as ex:      # noqa: BLE001 - the map zone's own scripts are used then
            log(f"{zmap}_patch.ff unreadable ({ex})")
    wdefs = waw_zombies.weapon_defs(w)
    rules = waw_zombies.weapon_rules(raw, zmap, [], wdefs)
    m = waw_zombies.LSP.search(waw_zombies.strip_gsc(raw.get("maps/_zombiemode.gsc", "")))
    return rules, (m.group(1) if m else "colt")

# ── codwaw-zweap: the zombie pack's weapons (docs/zombie_pack.md "Weapons") ──
ZOMBIE_TEDDY_WID = 10          # the box's teddy bear (zombie_teddybear, the joker that moves the box): world model only
ZOMBIE_WEAPON_WID0 = 11        # first zombie weapon record: the FULL records (no MP twin), then one box model per other box weapon
ZOMBIE_FULL_MAX = 6            # full records (view rig + P / W / V meshes) per zombie pack
ZOMBIE_ARMS = ("viewmodel_usa_marine_arms",)    # the zombie map's player arms (one rig per full weapon)
BOX_MAX_PX = 128               # box model textures: the model floats in the box, a metre away (22 models on Verrückt: 1.4 MB, 256 px
                               # would cost 6 MB of the 100 MB cap)
ZOMBIE_SOUND_VARIANTS = 2      # variants per alias of the zombie weapons' sounds (the panzerschrek explosion layers have 6-8 each: 7 MB)
SP_PREFIX = "weapons/sp/"
WEAPTYPES = ("bullet", "grenade", "projectile", "binoculars", "gas", "bomb", "mine")     # t4 weapType_t
# the map zone's WeaponDef numbers win over the SP weapon file (the zone is what the game loads; panzerschrek_zombie has no file):
# (WeaponDef field, WEAPONFILE key, scale)
ZONE_WEAPON_FIELDS = (("damage", "damage", 1.0), ("minDamage", "minDamage", 1.0), ("iMeleeDamage", "meleeDamage", 1.0),
                      ("iFireTime", "fireTime", 0.001), ("iFireDelay", "fireDelay", 0.001), ("iMeleeTime", "meleeTime", 0.001),
                      ("iReloadTime", "reloadTime", 0.001), ("iReloadEmptyTime", "reloadEmptyTime", 0.001),
                      ("iReloadAddTime", "reloadAddTime", 0.001), ("iRaiseTime", "raiseTime", 0.001), ("iDropTime", "dropTime", 0.001),
                      ("iAdsTransInTime", "adsTransInTime", 0.001), ("iAdsTransOutTime", "adsTransOutTime", 0.001),
                      ("iClipSize", "clipSize", 1.0), ("iMaxAmmo", "maxAmmo", 1.0), ("iStartAmmo", "startAmmo", 1.0),
                      ("iExplosionRadius", "explosionRadius", 1.0), ("iExplosionInnerDamage", "explosionInnerDamage", 1.0),
                      ("iExplosionOuterDamage", "explosionOuterDamage", 1.0), ("iProjectileSpeed", "projectileSpeed", 1.0),
                      ("iProjectileSpeedUp", "projectileSpeedUp", 1.0), ("projLifetime", "projectileLifetime", 1.0),
                      ("bProjImpactExplode", "projImpactExplode", 1.0), ("fMaxDamageRange", "maxDamageRange", 1.0),
                      ("fMinDamageRange", "minDamageRange", 1.0), ("moveSpeedScale", "moveSpeedScale", 1.0),
                      ("bNoPartialReload", "noPartialReload", 1.0), ("iReloadAmmoAdd", "reloadAmmoAdd", 1.0),
                      ("damageDuration", "damageDuration", 1.0), ("damageInterval", "damageInterval", 1.0))
# weapon sounds of the full records besides weapon() (projectile flight / explosion, the flamethrower's loops)
ZOMBIE_WEAPON_SOUND_KEYS = ("projExplosionSound", "projectileSound", "flameIgniteSoundPlayer", "flameOnLoopSoundPlayer",
                            "flameCooldownSoundPlayer", "flameOffLoopSoundPlayer")
# string keys of the zombie weapons' WDF1 as enum columns (the world reads the names: GsvrCodPack.WdEnum): sounds + effects by name
ZOMBIE_ENUM_KEYS = ("projExplosionSound", "projectileSound", "projExplosionEffect", "projTrailEffect", "viewFlashEffect",
                    "worldFlashEffect", "flameIgniteSoundPlayer", "flameOnLoopSoundPlayer", "flameCooldownSoundPlayer",
                    "flameOffLoopSoundPlayer")
# effects of the zombie zone the world plays by name besides the weapons' own (CFX1 weapon rows: flash / projExplosion)
ZOMBIE_FX_ROOTS = ("misc/fx_exp_raygun_impact", "misc/fx_trail_raygun_ring_emit", "misc/fx_trail_raygun_geotrail",
                   "weapon/muzzleflashes/fx_raygun_world", "weapon/rocket/fx_trail_panzerfaust_geotrail",
                   "weapon/muzzleflashes/fx_flamethrower_world", "explosions/fx_flamethrower_char_explosion")


def load_sp_weapon_files(main_dir):
    """weapons/sp/<name> WEAPONFILEs of every iwd (later iwds override earlier ones), names lower case."""
    out = {}
    for f in sorted(glob.glob(os.path.join(main_dir, "*.iwd"))):
        try:
            z = zipfile.ZipFile(f)
        except (OSError, zipfile.BadZipFile):
            continue
        for n in z.namelist():
            if n.lower().startswith(SP_PREFIX) and not n.endswith("/"):
                try:
                    out[n[len(SP_PREFIX):].lower()] = waw_weapon.parse_weaponfile(z.read(n))
                except ValueError:
                    pass
    return out


def zombie_weapon_file(name, sp_files, wd=None):
    """The WDF1 row source of a zombie weapon: its SP weapon file (else the file without the _zombie suffix, panzerschrek_zombie ->
    panzerschrek), the zone WeaponDef's numbers over it (ZONE_WEAPON_FIELDS), weaponType from weapType when the file has none.
    -> dict (empty when there is neither a file nor a WeaponDef)."""
    base = sp_files.get(name)
    if base is None and name.endswith("_zombie"):
        base = sp_files.get(name[:-len("_zombie")])
    out = dict(base or {})
    if isinstance(wd, dict):
        for fld, key, scale in ZONE_WEAPON_FIELDS:
            v = wd.get(fld)
            if isinstance(v, bool):
                v = int(v)
            if isinstance(v, (int, float)):
                x = float(v) * scale
                out[key] = int(x) if scale == 1.0 and float(x).is_integer() and not isinstance(v, float) else round(x, 6)
        t = wd.get("weapType")
        if not out.get("weaponType") and isinstance(t, int) and 0 <= t < len(WEAPTYPES):
            out["weaponType"] = WEAPTYPES[t]
    return out


def zombie_weapon_plan(rules, zone_has):
    """level.zombie_weapons rows (waw_zombies.weapon_rules) -> (full, box): full = box weapons without an MP twin that are no grenade
    (ray_gun, m2_flamethrower_zombie, panzerschrek_zombie on Verrückt: the zombie pack holds their whole record), at most ZOMBIE_FULL_MAX;
    box = every other box weapon (a world model only, for the floating model in the box). zone_has(name) = the map zone has its
    WeaponDef."""
    full, box = [], []
    for r in rules:
        if not r.get("box") or not zone_has(r["name"]):
            continue
        if not r.get("mp") and not r.get("grenade") and len(full) < ZOMBIE_FULL_MAX:
            full.append(r["name"])
        else:
            box.append(r["name"])
    return full, box


def audio_nation(nation):
    """'russian' / 'ru' / 'soviet' ... -> the AUDIO_NATIONS key."""
    k = (nation or "").lower()
    alias = {"ru": "russian", "rus": "russian", "soviet": "russian", "ussr": "russian", "ge": "german", "ger": "german",
             "us": "marines", "usa": "marines", "usmc": "marines", "american": "marines", "jp": "japanese", "ja": "japanese",
             "jap": "japanese"}
    k = alias.get(k, k)
    if k not in AUDIO_NATIONS:
        raise ValueError(f"unknown nation '{nation}' (one of {', '.join(AUDIO_NATIONS)})")
    return k


def audio_of_loadout(spec):
    """'snd_russian' (the companion's models=codwaw.snd_<nation>) -> 'russian'; None for a weapon loadout."""
    m = AUDIO_CODE.match((spec or "").lower())
    return audio_nation(m.group(1)) if m else None


def audio_common_aliases():
    """Alias names of the audio pack that live in common_mp.ff: footsteps (normal + quiet, every move and surface, the player's own _plr
    set), landings, pain / death foley. Missing combinations (e.g. step_walk_snow) are simply not in the install."""
    out = []
    for q in ("", "q"):
        for m in AUDIO_MOVES:
            for p in ("", "_plr"):
                out += [f"{q}step_{m}{p}_{s}" for s in AUDIO_SURFACES]
        for p in ("", "_plr"):
            out += [f"{q}Land{p}_{s}" for s in AUDIO_SURFACES]
    out += list(PAIN_ALIASES) + [f"bodyfall_{s}_large" for s in AUDIO_SURFACES]
    return out


def audio_voice_aliases(nation, voices=AUDIO_VOICES):
    """Alias names of the nation's localized map zone: leader dialog, battle chatter of voices 0..voices-1, the nation's music + shared music."""
    lead, bc, nvo, sfx, key, _z = AUDIO_NATIONS[audio_nation(nation)]
    out = [lead + d for d in LEADER_DIALOG + STREAK_DIALOG]
    for v in range(min(voices, nvo)):
        out += [f"{bc}_{v}_{x}" for x in CHATTER_LINES]
    out += [m.format(key=key, sfx=sfx) for m in MUSIC_NATION] + list(MUSIC_SHARED)
    psfx = AUDIO_NATIONS[AUDIO_PARTNER[audio_nation(nation)]][3]
    out += [m.format(sfx=psfx) for m in MUSIC_PARTNER]
    return out


def half_rate(sm):
    """mono float32 array -> half the sample rate: [1 2 1] / 4 low pass, every second sample."""
    n = len(sm)
    out = array("f", bytes(4 * ((n + 1) // 2)))
    for j in range(len(out)):
        i = 2 * j
        a = sm[i - 1] if i > 0 else sm[i]
        c = sm[i + 1] if i + 1 < n else sm[i]
        out[j] = 0.25 * a + 0.5 * sm[i] + 0.25 * c
    return out


def stream_key(dirname, name):
    """StreamFileName (dir, name) -> the lower-case iwd member path 'sound/<dir>/<name>' ('\\' -> '/')."""
    d = (dirname or "").replace("\\", "/").strip("/")
    n = (name or "").replace("\\", "/").lstrip("/")
    return ("sound/" + (d + "/" if d else "") + n).lower()


def sound_iwd_index(main_dir):
    """lower-case 'sound/...' member -> (iwd path, member name) over main/*.iwd (later iwds in name order override earlier ones, so a
    localized_<lang>_iw*.iwd wins over iw_*.iwd like the game's search path)."""
    out = {}
    for f in sorted(glob.glob(os.path.join(main_dir, "*.iwd"))):
        try:
            z = zipfile.ZipFile(f)
        except (OSError, zipfile.BadZipFile):
            continue
        for n in z.namelist():
            if n.lower().startswith("sound/") and not n.endswith("/"):
                out[n.lower()] = (f, n)
    return out


ENUM_KEYS = ("weaponType", "weaponClass", "fireType", "penetrateType", "impactType", "inventoryType", "clipType",
             "offhandClass", "stance", "activeReticleType", "playerAnimType", "overlayReticle", "overlayInterface",
             "guidedMissileType", "projExplosionType", "adsOverlayShader", "adsOverlayReticle")
STAGES = {"zone": 15, "weapons": 30, "textures": 25, "sounds": 25, "write": 5}


def log(*a):
    print(*a, flush=True)


def plan(**w):
    print("@plan " + " ".join(f"{k}={v}" for k, v in w.items()), flush=True)


_plast = {}


def progress(stage, done, total):
    total = max(1, int(total))
    done = max(0, min(int(done), total))
    now = time.monotonic()
    if done < total and now - _plast.get(stage, -1.0) < 0.25:
        return
    _plast[stage] = now
    print(f"@progress {stage} {done} {total}", flush=True)


# ───────────────────────────── frames ─────────────────────────────
def u_pos(p):
    return (-p[1] * INCH, p[2] * INCH, p[0] * INCH)


def u_dir(n):
    v = (-n[1], n[2], n[0])
    ln = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    return (v[0] / ln, v[1] / ln, v[2] / ln) if ln > 1e-12 else (0.0, 1.0, 0.0)


def u_quat(q):
    """WaW rotation -> Unity rotation for the reflection (x,y,z)->(-y,z,x): C R C^T = quaternion (y, -z, -x, w)."""
    x, y, z, w = X.qnorm(q)
    if w < 0:
        x, y, z, w = -x, -y, -z, -w
    return (y, -z, -x, w)


def skin_mats(world, bind):
    out = []
    for (wq, wt), (bq, bt) in zip(world, bind):
        q = X.qnorm(X.qmul(wq, X.qconj(X.qnorm(bq))))
        r = X.qrot(q, bt)
        out.append((q, (wt[0] - r[0], wt[1] - r[1], wt[2] - r[2])))
    return out


def skin_surface(s, mats, off):
    P, N = [], []
    for p, n, wl in zip(s["pos"], s["nrm"], s["weights"]):
        x = y = z = nx = ny = nz = 0.0
        for bi, wgt in wl:
            q, t = mats[off + bi]
            v = X.qrot(q, p)
            m = X.qrot(q, n)
            x += wgt * (v[0] + t[0]); y += wgt * (v[1] + t[1]); z += wgt * (v[2] + t[2])
            nx += wgt * m[0]; ny += wgt * m[1]; nz += wgt * m[2]
        P.append((x, y, z)); N.append((nx, ny, nz))
    return P, N


def winding(tris, P, N):
    """triangles in Unity front-face order: keep (a,b,c) when cross(b-a, c-a) agrees with the vertex normals for the
    majority of the surface's triangles (P, N already in Unity axes), else (a,c,b) for all."""
    agree = 0
    for a, b, c in tris:
        pa, pb, pc = P[a], P[b], P[c]
        e1 = (pb[0] - pa[0], pb[1] - pa[1], pb[2] - pa[2])
        e2 = (pc[0] - pa[0], pc[1] - pa[1], pc[2] - pa[2])
        cr = (e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0])
        nn = (N[a][0] + N[b][0] + N[c][0], N[a][1] + N[b][1] + N[c][1], N[a][2] + N[b][2] + N[c][2])
        d = cr[0] * nn[0] + cr[1] * nn[1] + cr[2] * nn[2]
        agree += 1 if d > 0 else (-1 if d < 0 else 0)
    flip = agree < 0
    return [(a, c, b) if flip else (a, b, c) for a, b, c in tris], flip


# ───────────────────────────── binary: GSM1 + GSX1 ─────────────────────────────
def _i(a):
    return array("i", a)


def _f(a):
    return array("f", a)


def _b(a):
    if sys.byteorder != "little":
        a = array(a.typecode, a)
        a.byteswap()
    return a.tobytes()


def _arr(code, data, off, n):
    a = array(code)
    a.frombytes(data[off:off + n * a.itemsize])
    if len(a) != n:
        raise ValueError(f"truncated table ({len(a)} of {n})")
    if sys.byteorder != "little":
        a.byteswap()
    return a, off + n * a.itemsize


def _pad4(b):
    return b + b"\0" * (-len(b) % 4)


def enc_csk1(o, name):
    h = _i([1, len(o["rigs"]), len(o["bones"]), len(o["clips"]), len(o["notes"]), len(o["skins"]), len(o["vbone"]),
            len(o["tex"]) // 4, o["texW"], NUM_SLOTS, 0, 0])
    rig, slot, bone, boneF, clip, clipF, note, noteF, skin = (_i([]), _i([]), _i([]), _f([]), _i([]), _f([]), _i([]),
                                                              _f([]), _i([]))
    for r in o["rigs"]:
        no, nl = name(r["armsName"])
        rig.extend([r["weapon"], r["arms"], r["boneFirst"], r["boneCount"], r["clipFirst"], r["clipCount"], no, nl]
                   + list(r["tags"]))
        if len(r["slots"]) != NUM_SLOTS:
            raise ValueError("rig slot map must have NUM_SLOTS entries")
        slot.extend(r["slots"])
    for b in o["bones"]:
        no, nl = name(b["name"])
        bone.extend([b["parent"], no, nl, b["flags"]])
        boneF.extend(list(b["q"]) + list(b["t"]) + [0.0])
    for c in o["clips"]:
        no, nl = name(c["name"])
        clip.extend([c["rig"], c["frames"], c["texelFirst"], c["noteFirst"], c["noteCount"], no, nl, c["flags"]])
        clipF.extend([c["fps"], c["seconds"], c["srcFps"], 0.0])
    for n in o["notes"]:
        no, nl = name(n["name"])
        note.extend([n["clip"], n["alias"], no, nl])
        noteF.extend([n["seconds"], n["frame"]])
    for k in o["skins"]:
        skin.extend([k["mesh"], k["rig"], k["vertFirst"], k["vertCount"]])
    return b"".join(_b(a) for a in (h, rig, slot, bone, boneF, clip, clipF, note, noteF, skin, o["vbone"], o["vweight"],
                                     o["tex"]))


def dec_csk1(p, s):
    h, off = _arr("i", p, 0, 12)
    ver, R, B, C, N, K, V, T, tw, ns = h[:10]
    if ver != 1 or ns != NUM_SLOTS or tw <= 0:
        raise ValueError("CSK1 header")
    rig, off = _arr("i", p, off, R * 12)
    slot, off = _arr("i", p, off, R * ns)
    bone, off = _arr("i", p, off, B * 4)
    boneF, off = _arr("f", p, off, B * 8)
    clip, off = _arr("i", p, off, C * 8)
    clipF, off = _arr("f", p, off, C * 4)
    note, off = _arr("i", p, off, N * 4)
    noteF, off = _arr("f", p, off, N * 2)
    skin, off = _arr("i", p, off, K * 4)
    vbone, off = _arr("i", p, off, V)
    vweight, off = _arr("f", p, off, V * 4)
    tex, off = _arr("f", p, off, T * 4)
    if off != len(p):
        raise ValueError(f"CSK1 size {len(p)} != {off}")
    o = {"texW": tw, "vbone": vbone, "vweight": vweight, "tex": tex, "rigs": [], "bones": [], "clips": [], "notes": [],
         "skins": []}
    for i in range(R):
        r = rig[i * 12:i * 12 + 12]
        o["rigs"].append({"weapon": r[0], "arms": r[1], "boneFirst": r[2], "boneCount": r[3], "clipFirst": r[4],
                          "clipCount": r[5], "armsName": s(r[6], r[7]), "tags": list(r[8:12]),
                          "slots": list(slot[i * ns:i * ns + ns])})
    for i in range(B):
        o["bones"].append({"parent": bone[i * 4], "name": s(bone[i * 4 + 1], bone[i * 4 + 2]), "flags": bone[i * 4 + 3],
                           "q": tuple(boneF[i * 8:i * 8 + 4]), "t": tuple(boneF[i * 8 + 4:i * 8 + 7])})
    for i in range(C):
        c = clip[i * 8:i * 8 + 8]
        o["clips"].append({"rig": c[0], "frames": c[1], "texelFirst": c[2], "noteFirst": c[3], "noteCount": c[4],
                           "name": s(c[5], c[6]), "flags": c[7], "fps": clipF[i * 4], "seconds": clipF[i * 4 + 1],
                           "srcFps": clipF[i * 4 + 2]})
    for i in range(N):
        o["notes"].append({"clip": note[i * 4], "alias": note[i * 4 + 1], "name": s(note[i * 4 + 2], note[i * 4 + 3]),
                           "seconds": noteF[i * 2], "frame": noteF[i * 2 + 1]})
    for i in range(K):
        o["skins"].append({"mesh": skin[i * 4], "rig": skin[i * 4 + 1], "vertFirst": skin[i * 4 + 2],
                           "vertCount": skin[i * 4 + 3]})
    return o


def enc_wdf1(o, name):
    col, enum, row = _i([]), _i([]), _i([])
    for c in o["cols"]:
        no, nl = name(c["name"])
        col.extend([no, nl, len(enum) // 2, len(c["enum"])])
        for e in c["enum"]:
            enum.extend(name(e))
    for r in o["rows"]:
        row.extend(name(r))
    if len(o["val"]) != len(o["rows"]) * len(o["cols"]):
        raise ValueError("WDF1 value count")
    return b"".join(_b(a) for a in (_i([len(o["rows"]), len(o["cols"]), len(enum) // 2, 0]), col, enum, row, o["val"]))


def dec_wdf1(p, s):
    h, off = _arr("i", p, 0, 4)
    R, C, E = h[0], h[1], h[2]
    col, off = _arr("i", p, off, C * 4)
    enum, off = _arr("i", p, off, E * 2)
    row, off = _arr("i", p, off, R * 2)
    val, off = _arr("f", p, off, R * C)
    if off != len(p):
        raise ValueError("WDF1 size")
    ens = [s(enum[2 * i], enum[2 * i + 1]) for i in range(E)]
    cols = []
    for i in range(C):
        no, nl, ef, ec = col[i * 4:i * 4 + 4]
        if ef < 0 or ef + ec > E:
            raise ValueError("WDF1 enum range")
        cols.append({"name": s(no, nl), "enum": ens[ef:ef + ec]})
    return {"cols": cols, "rows": [s(row[2 * i], row[2 * i + 1]) for i in range(R)], "val": val}


def enc_wdj1(o, name):
    b = o["json"].encode("utf-8")
    return struct.pack("<i", len(b)) + _pad4(b)


def dec_wdj1(p, s):
    n = struct.unpack_from("<i", p, 0)[0]
    if n < 0 or 4 + n > len(p) or len(p) != 4 + n + (-n % 4):
        raise ValueError("WDJ1 size")
    return {"json": p[4:4 + n].decode("utf-8")}


def enc_sal1(o, name):
    al, va, vf = _i([]), _i([]), _f([])
    for a in o["aliases"]:
        no, nl = name(a["name"])
        al.extend([no, nl, a["varFirst"], a["varCount"], a["secondary"], a["chain"]])
    for v in o["variants"]:
        fo, fl = name(v["file"])
        va.extend([v["sound"], v["flags"], v["sequence"], v["falloff"], v["limitType"], v["limitCount"], fo, fl])
        vf.extend(v["f"])
    return b"".join(_b(a) for a in (_i([len(o["aliases"]), len(o["variants"]), 0, 0]), al, va, vf))


SAL_F = ("volMin", "volMax", "pitchMin", "pitchMax", "distMin", "distMax", "distReverbMax", "probability",
         "slavePercentage", "reverbSend", "occlusionLevel", "startDelay")


def dec_sal1(p, s):
    h, off = _arr("i", p, 0, 4)
    A, V = h[0], h[1]
    al, off = _arr("i", p, off, A * 6)
    va, off = _arr("i", p, off, V * 8)
    vf, off = _arr("f", p, off, V * 12)
    if off != len(p):
        raise ValueError("SAL1 size")
    o = {"aliases": [], "variants": []}
    for i in range(A):
        r = al[i * 6:i * 6 + 6]
        o["aliases"].append({"name": s(r[0], r[1]), "varFirst": r[2], "varCount": r[3], "secondary": r[4], "chain": r[5]})
    for i in range(V):
        r = va[i * 8:i * 8 + 8]
        o["variants"].append({"sound": r[0], "flags": r[1], "sequence": r[2], "falloff": r[3], "limitType": r[4],
                              "limitCount": r[5], "file": s(r[6], r[7]), "f": list(vf[i * 12:i * 12 + 12])})
    return o


def enc_cdum(o, name):
    dum, dumF, box, boxF = _i([]), _f([]), _i([]), _f([])
    for d in o["dummies"]:
        bo, bl = name(d["body"])
        ho, hl = name(d["head"])
        dum.extend([d["mesh"], d["boxFirst"], d["boxCount"], bo, bl, ho, hl, d["team"]])
        dumF.extend(list(d["mins"]) + list(d["maxs"]) + [d["eye"], 0.0])
    for b in o["boxes"]:
        no, nl = name(b["bone"])
        box.extend([b["loc"], no, nl, b["dummy"]])
        boxF.extend(list(b["c"]) + list(b["h"]) + list(b["q"]) + [0.0, 0.0])
    return b"".join(_b(a) for a in (_i([len(o["dummies"]), len(o["boxes"]), 0, 0]), dum, dumF, box, boxF))


def dec_cdum(p, s):
    h, off = _arr("i", p, 0, 4)
    D, B = h[0], h[1]
    dum, off = _arr("i", p, off, D * 8)
    dumF, off = _arr("f", p, off, D * 8)
    box, off = _arr("i", p, off, B * 4)
    boxF, off = _arr("f", p, off, B * 12)
    if off != len(p):
        raise ValueError("CDUM size")
    o = {"dummies": [], "boxes": []}
    for i in range(D):
        r, f = dum[i * 8:i * 8 + 8], dumF[i * 8:i * 8 + 8]
        if r[1] < 0 or r[1] + r[2] > B:
            raise ValueError("CDUM box range")
        o["dummies"].append({"mesh": r[0], "boxFirst": r[1], "boxCount": r[2], "body": s(r[3], r[4]), "head": s(r[5], r[6]),
                             "team": r[7], "mins": tuple(f[0:3]), "maxs": tuple(f[3:6]), "eye": f[6]})
    for i in range(B):
        r, f = box[i * 4:i * 4 + 4], boxF[i * 12:i * 12 + 12]
        if not 0 < r[0] < 19 or not 0 <= r[3] < D:
            raise ValueError("CDUM box values")
        o["boxes"].append({"loc": r[0], "bone": s(r[1], r[2]), "dummy": r[3], "c": tuple(f[0:3]), "h": tuple(f[3:6]),
                           "q": tuple(f[6:10])})
    return o


def enc_chud(o, name):
    tab, pix = bytearray(struct.pack("<2i", len(o["images"]), 0)), bytearray()
    for im in o["images"]:
        no, nl = name(im["name"])
        tab += struct.pack("<8i8f", no, nl, im["w"], im["h"], len(pix), 0, 0, 0, *im["draw"], 0.0, 0.0, 0.0)
        if len(im["rgba"]) != im["w"] * im["h"] * 4:
            raise ValueError("CHUD pixel size")
        pix += _pad4(bytes(im["rgba"]))
    return bytes(tab + pix)


def dec_chud(p, s):
    n = struct.unpack_from("<i", p, 0)[0]
    if not 0 <= n <= 64:
        raise ValueError("CHUD count")
    base = 8 + 64 * n
    o = {"images": []}
    for i in range(n):
        r = struct.unpack_from("<8i8f", p, 8 + 64 * i)
        no, nl, w, h, bo = r[:5]
        a = base + bo
        if w <= 0 or h <= 0 or a + w * h * 4 > len(p):
            raise ValueError("CHUD image range")
        o["images"].append({"name": s(no, nl), "w": w, "h": h, "draw": list(r[8:13]), "rgba": p[a:a + w * h * 4]})
    return o


def enc_cuim(o, name):
    """o = {"images": [{name, w, h, rgba}], "strings": [(key, value)]}; text is UTF-8 inside the chunk (not the ASCII names)."""
    blob, pix, itab, stab = bytearray(), bytearray(), bytearray(), bytearray()

    def put(t):
        b = t.encode("utf-8")
        off = len(blob)
        blob.extend(b)
        return off, len(b)
    for im in o["images"]:
        if len(im["rgba"]) != im["w"] * im["h"] * 4 or not 0 < im["w"] <= 2048 or not 0 < im["h"] <= 2048:
            raise ValueError("CUIM image size")
        no, nl = put(im["name"])
        itab += struct.pack("<6i", no, nl, im["w"], im["h"], len(pix), 0)
        pix += bytes(im["rgba"])
    for k, v in o["strings"]:
        ko, kl = put(k)
        vo, vl = put(v)
        stab += struct.pack("<4i", ko, kl, vo, vl)
    blob.extend(b"\0" * (-len(blob) % 4))
    return struct.pack("<4i", 1, len(o["images"]), len(o["strings"]), len(blob)) + bytes(itab + stab + blob + pix)


def dec_cuim(p, s):
    ver, ni, ns, nb = struct.unpack_from("<4i", p, 0)
    if ver != 1 or not 0 <= ni <= 256 or not 0 <= ns <= 4096 or nb < 0 or nb % 4 or 16 + 24 * ni + 16 * ns + nb > len(p):
        raise ValueError("CUIM header")
    b0 = 16 + 24 * ni + 16 * ns
    px0 = b0 + nb
    blob = p[b0:px0]

    def get(o, n):
        if o < 0 or n < 0 or o + n > nb:
            raise ValueError("CUIM text range")
        return bytes(blob[o:o + n]).decode("utf-8")
    o = {"images": [], "strings": []}
    for i in range(ni):
        no, nl, w, h, po, _z = struct.unpack_from("<6i", p, 16 + 24 * i)
        a = px0 + po
        if w <= 0 or h <= 0 or po < 0 or a + w * h * 4 > len(p):
            raise ValueError("CUIM image range")
        o["images"].append({"name": get(no, nl), "w": w, "h": h, "rgba": bytes(p[a:a + w * h * 4])})
    for i in range(ns):
        ko, kl, vo, vl = struct.unpack_from("<4i", p, 16 + 24 * ni + 16 * i)
        o["strings"].append((get(ko, kl), get(vo, vl)))
    if px0 + sum(im["w"] * im["h"] * 4 for im in o["images"]) != len(p):
        raise ValueError("CUIM size")
    return o


def ui_image(b, max_px):
    """IWI bytes -> (w, h, RGBA) with the largest side <= max_px: the stored mip of that size when the file has a full mip chain
    (a 1024 px DXT1 loadscreen decodes 16x faster at 256 px), else the top mip box-filtered."""
    hd = waw_iwd.iwi_header(b)
    fmt, w0, h0 = hd["format"], hd["width"], hd["height"]
    chain = sum(waw_iwd.mip_bytes(fmt, max(1, w0 >> k), max(1, h0 >> k)) for k in range(waw_tex.mip_count(w0, h0)))
    lv = waw_tex.level_for(hd, max_px)
    if lv > 0 and len(b) >= 28 + chain:
        _, w, h, rgba = waw_tex.decode_mip(b, lv)
        return w, h, rgba
    _, w, h, rgba = waw_iwd.decode_iwi(b)
    return box_down(rgba, w, h, max_px)


def ui_fit(ui, over):
    """CUIM over the VRChat pack limit by `over` bytes: halve the map previews (box filter) while they are larger than 64 px, then drop
    the images (texts stay; the world shows its own panel look)."""
    ims = [dict(im) for im in ui["images"]]
    while over > 0:
        big = [im for im in ims if im["name"].startswith("loadscreen_") and im["w"] > 64 and im["w"] % 2 == 0 and im["h"] % 2 == 0]
        if not big:
            return {"images": [], "strings": list(ui["strings"])}
        for im in big:
            before = len(im["rgba"])
            im["w"], im["h"], im["rgba"] = im["w"] // 2, im["h"] // 2, bytes(half_rgba(im["w"], im["h"], im["rgba"]))
            over -= before - len(im["rgba"])
    return {"images": ims, "strings": list(ui["strings"])}


def ui_table(st):
    """A StringTable asset ({columnCount, rowCount, values}) -> rows (lists of str); [] when it is not one."""
    if not isinstance(st, dict):
        return []
    try:
        nc, nr, v = int(st["columnCount"]), int(st["rowCount"]), st["values"]
    except (KeyError, TypeError, ValueError):
        return []
    if nc <= 0 or nr <= 0 or not isinstance(v, list) or len(v) < nc * nr:
        return []
    return [[str(x) if x is not None else "" for x in v[r * nc:(r + 1) * nc]] for r in range(nr)]


def ui_icon_plan(stats, rankicons, mat_image):
    """Team / class menu icons: stats = mp/statsTable.csv rows, rankicons = mp/rankIconTable.csv rows, mat_image(material) -> its image
    name (None = no such material / image). -> (images [(image, max_px)] deduplicated with the largest size asked for, strings
    [(key, value)]): "mat/<material>" for the rank icons + team flags, "icon/<ref>" for the weapons / perks."""
    want, strs = {}, []

    def add(img, px):
        want[img] = max(px, want.get(img, 0))
    for row in rankicons:
        if not row or not row[0].isdigit():                    # header (a0 ...) and the maxprestige row
            continue
        for mat in row[1:]:
            img = mat_image(mat) if mat else None
            if img:
                if ("mat/" + mat, img) not in strs:
                    strs.append(("mat/" + mat, img))
                add(img, UI_RANK_PX)
    for row in stats:
        if len(row) < 7 or not row[0].isdigit() or not row[4] or not row[6]:
            continue
        img = mat_image(row[6])
        if img:
            strs.append(("icon/" + row[4], img))
            add(img, UI_WEAPON_PX if row[2].startswith("weapon_") else UI_PERK_PX)
    for mat in UI_FLAGS:
        img = mat_image(mat)
        if img:
            strs.append(("mat/" + mat, img))
            add(img, UI_FLAG_PX)
    for nm, px in UI_EXTRA_IMAGES:
        add(nm, px)
    return sorted(want.items()), strs


def ui_strings(loc, maps=UI_MAPS, stats=()):
    """{LocalizeEntry name: text} of the install -> [(key, value)] for CUIM (missing names are simply left out). stats = the
    mp/statsTable.csv rows (the weapon / perk names "name/<ref>" of column 3)."""
    out = []
    for m in maps:
        u = m[3:].upper() if m.startswith("mp_") else m.upper()
        nm = loc.get("PATCH_" + u) or loc.get("MPUI_" + u)
        if nm:
            out.append(("map/" + m, nm))
        d = loc.get("MPUI_DESC_MAP_" + u)
        if d and not UI_PLACEHOLDER.search(d):
            out.append(("desc/" + m, d))
    for gt, names, objs in UI_MODES:
        n = next((loc[k] for k in names if loc.get(k)), None)
        if n:
            out.append(("mode/" + gt, n))
        t = next((loc[k] for k in objs if loc.get(k)), None)
        if t:
            out.append(("obj/" + gt, t))
    for nation, keys in UI_NATIONS:
        n = next((loc[k] for k in keys if loc.get(k)), None)
        if n:
            out.append(("nation/" + nation, n))
    for k in UI_TEXT_KEYS:
        if loc.get(k):
            out.append(("ui/" + k, loc[k]))
    seen = set()
    for row in stats:
        if len(row) < 5 or not row[0].isdigit() or not row[4] or not row[3] or row[4] in seen:
            continue
        if loc.get(row[3]):
            seen.add(row[4])
            out.append(("name/" + row[4], loc[row[3]]))
    return out


# ───────────── CMPH: the original MP HUD pieces (PACK_REV 12, codwaw-mphud; ONLY in the nation pack, docs/codwaw_mphud.md) ─────────────
# The obituary kill icons (every WeaponDef's killIcon material + its killIconRatio / flipKillIcon, the engine's killicon* materials), the
# killstreak (hardpoint) HUD images, the rank names + rank-up / score popup / killstreak texts of _rank.gsc / _hud_message.gsc /
# _hardpoints.gsc and the challenge tables of _missions.gsc (mp/challengeTable_tier<N>.csv), localized from the install's string tables.
# Same payload layout as CUIM (enc_cuim / dec_cuim); its own tag so a reader knows what it holds.
MPHUD_WEAPON_ZONES = ("common_mp.ff", "localized_common_mp.ff")      # every MP WeaponDef (tank weapons + the bomb in localized_common_mp)
MPHUD_MAT_ZONES = ("common_mp.ff", "localized_common_mp.ff", "code_post_gfx_mp.ff")
MPHUD_KILL_PX, MPHUD_SPECIAL_PX, MPHUD_HP_PX = 128, 64, 64
# the engine's own obituary materials (localized_common_mp.ff): headshot is drawn after the weapon icon, the others stand for a cause
MPHUD_SPECIAL = ("killiconheadshot", "killiconsuicide", "killiconmelee", "killiconcrush", "killiconfalling", "killicondied", "killiconimpact",
                 "killiconcar")
# _hardpoints.gsc: the three hardpoint items (giveHardpointItemForStreak); the HUD image = the item's killIcon (hud_icon_spyplane,
# hud_icon_artillery, compass_objpoint_dogs = hud_dogkill), else its hudIcon
MPHUD_HARDPOINTS = ("radar_mp", "artillery_mp", "dogs_mp")
MPHUD_TEXT_KEYS = ("RANK_PROMOTED", "RANK_ROMANI", "RANK_ROMANII", "RANK_ROMANIII", "RANK_PLAYER_WAS_PROMOTED", "RANK_PLAYER_WAS_PROMOTED_N",
                   "MP_PLUS", "MP_CHALLENGE_COMPLETED", "MP_KILLSTREAK_N", "RANK_KILL_STREAK_N", "MP_EARNED_RADAR", "MP_EARNED_ARTILLERY",
                   "MP_EARNED_DOGS", "MP_RADAR_NOT_AVAILABLE", "MP_ARTILLERY_NOT_AVAILABLE", "MP_DOGS_NOT_AVAILABLE", "MENU_CHALLENGES",
                   "MPUI_CHALLENGES")
MPHUD_TIERS = 12                    # _rank.gsc init: level.numChallengeTiers = 12 (tiers 13.. are not read by the game)
# the sounds of rank-up / challenge-complete (notifyData.sound) live in the localized map zone the nation pack reads its voices from
MPHUD_ALIASES = ("mp_level_up", "mp_challenge_complete")


def mphud_clean(s):
    """A text for the '|' separated CMPH values: no separators, no line breaks."""
    return (s or "").replace("|", "/").replace("\r", " ").replace("\n", " ")


def mphud_kill_rows(weapons, mat_image):
    """weapons = [(weapon file, killIcon material, killIconRatio, flipKillIcon)], mat_image(material) -> image or None.
    -> ([("kill/<weapon file>", "<image>|<ratio>|<flip>")], {image: max_px}). Ratio = the WeaponDef enum (0 = 1:1, 1 = 2:1, 2 = 4:1)."""
    strs, want = [], {}
    for wf, mat, ratio, flip in weapons:
        img = mat_image(mat) if mat else None
        if not img:
            continue
        r = int(ratio) if isinstance(ratio, (int, float)) and 0 <= int(ratio) <= 2 else 0
        strs.append(("kill/" + wf, f"{img}|{r}|{1 if flip else 0}"))
        want[img] = max(want.get(img, 0), MPHUD_KILL_PX)
    return strs, want


def mphud_rank_names(ranks, loc):
    """mp/rankTable.csv rows -> [("rank/<id>", full localized name)]: updateRankAnnounceHUD's notify text = column 16 (RANK_*_FULL /
    RANK_*_FULL_N), the sub rank (last character of column 1) 2 / 3 / 4 fills its &&1 with RANK_ROMANI / II / III."""
    out = []
    roman = {2: loc.get("RANK_ROMANI", "I"), 3: loc.get("RANK_ROMANII", "II"), 4: loc.get("RANK_ROMANIII", "III")}
    for row in ranks:
        if len(row) < 17 or not row[0].isdigit():
            continue
        txt = loc.get(row[16]) or loc.get(row[5])
        if not txt:
            continue
        code = row[1]
        sub = int(code[-1]) if code and code[-1].isdigit() else 1
        if "&&1" in txt:
            txt = txt.replace("&&1", roman.get(sub, ""))
        out.append(("rank/" + row[0], mphud_clean(txt.strip())))
    return out


def mphud_unlock_ranks(ranks, tiers):
    """rankTable column 10 (unlockChallenge) -> {first-level ref: lowest rank that unlocks it}: "ch_x" = that challenge, "tier_<n>[_<group>]"
    = every first-level challenge of tier n (of that group). tiers = {tier: rows of mp/challengetable_tier<n>.csv}."""
    out = {}

    def put(ref, rk):
        if ref not in out or rk < out[ref]:
            out[ref] = rk
    for row in ranks:
        if len(row) < 11 or not row[0].isdigit() or not row[10]:
            continue
        rk = int(row[0])
        for tok in row[10].split(";"):
            tok = tok.strip()
            if tok.startswith("ch_"):
                put(tok, rk)
            elif tok.startswith("tier_"):
                p = tok.split("_")
                if len(p) < 2 or not p[1].isdigit():
                    continue
                g = p[2] if len(p) > 2 else ""
                for r in tiers.get(int(p[1]), []):
                    if len(r) > 14 and r[0].isdigit() and r[2] and (not g or r[14] == g):
                        put(r[7], rk)
    return out


def mphud_challenges(tiers, ranks, loc):
    """buildChallegeInfo: every challenge row of tiers 1..MPHUD_TIERS -> [("ch/<ref>", "tier|stateid|statid|maxval|minval|levels|level|
    reward|unlockRank|base|name|desc")]. A row without a state id is the next level of the row before (same state id / stat id; maxval
    counts on from the earlier level). base = the processChallenge name ("ch_marksman_thompson_" for ch_marksman_thompson_1..3, the ref
    itself for a one-level challenge); unlockRank = the rank that unlocks the first level (-1: no rank does)."""
    unlock = mphud_unlock_ranks(ranks, tiers)
    out = []
    for t in range(1, MPHUD_TIERS + 1):
        first, state, rows = "", 0, []
        for r in tiers.get(t, []):
            if len(r) < 11 or not r[0].isdigit() or not r[7]:
                continue
            try:
                statid, maxval, minval, reward = int(r[3] or 0), int(r[4] or 0), int(r[5] or 0), int(r[10] or 0)
            except ValueError:
                continue
            if r[2]:
                first, state, level = r[7], int(r[2]), 1
            elif not first:
                continue                                             # a level row before any first level: not a challenge the game builds
            else:
                level = rows[-1]["level"] + 1
            rows.append({"ref": r[7], "first": first, "state": state, "statid": statid, "max": maxval, "min": minval, "level": level,
                         "reward": reward, "name": loc.get(r[8], r[8]), "desc": loc.get(r[9], r[9])})
        nlev = {}
        for e in rows:
            nlev[e["first"]] = max(nlev.get(e["first"], 0), e["level"])
        for e in rows:
            n = nlev[e["first"]]
            base = e["first"][:-1] if n > 1 and e["first"].endswith("1") else e["first"]
            out.append(("ch/" + e["ref"], "|".join(str(x) for x in (
                t, e["state"], e["statid"], e["max"], e["min"], n, e["level"], e["reward"], unlock.get(e["first"], -1), base,
                mphud_clean(e["name"]), mphud_clean(e["desc"])))))
    return out


def mphud_texts(loc):
    """The localized texts of MPHUD_TEXT_KEYS -> [("loc/<KEY>", text)] (missing keys left out)."""
    return [("loc/" + k, loc[k]) for k in MPHUD_TEXT_KEYS if loc.get(k)]


def enc_cns1(o, name):
    return waw_gfx.enc_cns1(o)


def dec_cns1(p, s):
    return waw_gfx.dec_cns1(p)


def enc_cveh(o, name):
    veh, vehF, tag, tagF, key, keyF = _i([]), _f([]), _i([]), _f([]), _i([]), _f([])
    for v in o["vehicles"]:
        to, tl = name(v["type"])
        mo, ml = name(v["model"])
        veh.extend([v["hull"], v["turret"], v["barrel"], v["tagFirst"], v["tagCount"], v["keyFirst"], v["keyCount"], to, tl, mo, ml, 0])
        vehF.extend(list(v["mins"]) + list(v["maxs"]) + [0.0, 0.0])
    for t in o["tags"]:
        no, nl = name(t["name"])
        tag.extend([t["vehicle"], no, nl, t["parent"]])
        tagF.extend(list(t["pos"]) + [0.0])
    for k in o["keys"]:
        ko, kl = name(k["key"])
        so, sl = name(k["str"])
        key.extend([k["vehicle"], ko, kl, so, sl])
        keyF.append(k["num"])
    hdr = _i([len(o["vehicles"]), len(o["tags"]), len(o["keys"]), 0])
    return b"".join(_b(a) for a in (hdr, veh, vehF, tag, tagF, key, keyF))


def dec_cveh(p, s):
    h, off = _arr("i", p, 0, 4)
    V, T, K = h[0], h[1], h[2]
    if not (0 <= V <= 16 and 0 <= T <= 4096 and 0 <= K <= 8192):
        raise ValueError("CVEH counts")
    veh, off = _arr("i", p, off, V * 12)
    vehF, off = _arr("f", p, off, V * 8)
    tag, off = _arr("i", p, off, T * 4)
    tagF, off = _arr("f", p, off, T * 4)
    key, off = _arr("i", p, off, K * 5)
    keyF, off = _arr("f", p, off, K)
    if off != len(p):
        raise ValueError("CVEH size")
    o = {"vehicles": [], "tags": [], "keys": []}
    for i in range(V):
        r, f = veh[i * 12:i * 12 + 12], vehF[i * 8:i * 8 + 8]
        if r[3] < 0 or r[3] + r[4] > T or r[5] < 0 or r[5] + r[6] > K:
            raise ValueError("CVEH tag / key range")
        o["vehicles"].append({"hull": r[0], "turret": r[1], "barrel": r[2], "tagFirst": r[3], "tagCount": r[4], "keyFirst": r[5],
                              "keyCount": r[6], "type": s(r[7], r[8]), "model": s(r[9], r[10]), "mins": tuple(f[0:3]),
                              "maxs": tuple(f[3:6])})
    for i in range(T):
        r, f = tag[i * 4:i * 4 + 4], tagF[i * 4:i * 4 + 4]
        if not 0 <= r[0] < V or r[3] < -1 or r[3] >= T:
            raise ValueError("CVEH tag values")
        o["tags"].append({"vehicle": r[0], "name": s(r[1], r[2]), "parent": r[3], "pos": tuple(f[0:3])})
    for i in range(K):
        r = key[i * 5:i * 5 + 5]
        if not 0 <= r[0] < V:
            raise ValueError("CVEH key vehicle")
        o["keys"].append({"vehicle": r[0], "key": s(r[1], r[2]), "str": s(r[3], r[4]), "num": keyF[i]})
    return o


def vehiclefile(data):
    """VEHICLEFILE rawfile bytes (backslash separated key / value pairs, like WEAPONFILE) -> [(key, value string)] in file order."""
    t = data.decode("latin1").rstrip("\x00").split("\\")
    if not t or t[0] != "VEHICLEFILE":
        raise ValueError("not a VEHICLEFILE")
    return [(t[i], t[i + 1]) for i in range(1, len(t) - 1, 2)]


def num_or_nan(v):
    try:
        f = float(v)
    except (TypeError, ValueError):
        return float("nan")
    return f if math.isfinite(f) else float("nan")


def enc_cfx1(o, name):
    return o["_exact"] if "_exact" in o else waw_fx.enc_cfx1(o)


def dec_cfx1(p, s):
    return waw_fx.dec_cfx1(p)


def enc_caud(o, name):
    b = json.dumps(o, separators=(",", ":"), sort_keys=True, ensure_ascii=True).encode("ascii")
    return struct.pack("<i", len(b)) + b + b"\0" * (-len(b) % 4)


def dec_caud(p, s):
    n = struct.unpack_from("<i", p, 0)[0]
    if n < 0 or 4 + n > len(p) or len(p) != 4 + n + (-n % 4):
        raise ValueError("CAUD size")
    return json.loads(p[4:4 + n].decode("ascii"))


CHUNKS = {"CFX1": (enc_cfx1, dec_cfx1), "CVEH": (enc_cveh, dec_cveh), "CAUD": (enc_caud, dec_caud), "CSK1": (enc_csk1, dec_csk1), "WDF1": (enc_wdf1, dec_wdf1), "WDJ1": (enc_wdj1, dec_wdj1),
          "SAL1": (enc_sal1, dec_sal1), "CHUD": (enc_chud, dec_chud), "CDUM": (enc_cdum, dec_cdum),
          "CUIM": (enc_cuim, dec_cuim), "CMPH": (enc_cuim, dec_cuim),
          "CNS1": (enc_cns1, dec_cns1), "CXAN": (waw_body.enc_cxan, waw_body.dec_cxan),
          "CZAN": (waw_body.enc_cxan, waw_body.dec_cxan), "CLRM": (waw_room.enc_clrm, waw_room.dec_clrm),
          "CGRP": (lambda o, name: waw_grip.enc_cgrp(o["rows"]), lambda p, s: {"rows": waw_grip.dec_cgrp(p)})}


def encode(pk):
    """pack dict (see decode) -> GSM1 bytes. Deterministic: names are appended in table order, never deduplicated, so
    encode(decode(b)) == b."""
    names = bytearray()

    def name(s):
        b = (s or "").encode("ascii", "replace")
        off = len(names)
        names.extend(b)
        return off, len(b)

    wint, wflt = _i([]), _f([])
    for w in pk["weapons"]:
        no, nl = name(w["name"])
        if len(w["sounds"]) != 10:
            raise ValueError("weapon sounds must have 10 kinds")
        wint.extend([w["id"], w["meshP"], w["meshW"], w["meshV"]] + list(w["sounds"]) +
                    [w["ev0"], w["nev"], no, nl, w["flags"], w["animClass"], w.get("wdfRow", -1), 0, 0, 0])
        wflt.extend(list(w["muzzleP"]) + list(w["muzzleV"]) + [w["reload_s"], w["draw_s"]])
    mtab, idx, uv, pos, nrm = _i([]), _i([]), _f([]), _f([]), _f([])
    for m in pk["meshes"]:
        v = len(m["uv"]) // 2
        mtab.extend([v, len(m["idx"]), len(m["poses"]), len(uv) // 2, len(idx), len(pos) // 3, m["kind"], m["wid"]])
        idx.extend(m["idx"])
        uv.extend(m["uv"])
        for p, n in m["poses"]:
            if len(p) != 3 * v or len(n) != 3 * v:
                raise ValueError("pose size != vertex count")
            pos.extend(p)
            nrm.extend(n)
    stab, samples = _i([]), _f([])
    for s in pk["sounds"]:
        no, nl = name(s["name"])
        stab.extend([s["rate"], len(s["samples"]), len(samples), 1, no, nl])
        samples.extend(s["samples"])
    etab = _i([])
    for e in pk["events"]:
        etab.extend(e)
    chunks = []
    for tag, obj in pk["chunks"]:
        payload = CHUNKS[tag][0](obj, name)
        if len(payload) % 4:
            raise ValueError(f"{tag} payload not 4-aligned")
        chunks.append(tag.encode() + struct.pack("<i", len(payload)) + payload)
    names.extend(b"\0" * (-len(names) % 4))
    if chunks:
        body = b"".join(chunks)
        names.extend(body + struct.pack("<i", len(body) + 8) + b"GSX1")
    grip = _f([])
    for w in pk["weapons"]:
        grip.extend(w["grip"])
    at = pk["atlas"]
    secs = [wint, wflt, mtab, stab, etab, idx, uv, pos, nrm, samples]
    hdr = MAGIC + struct.pack("<19i", HEADER, GSM_VERSION, len(pk["weapons"]), len(pk["meshes"]), len(pk["sounds"]),
                              len(pk["events"]), len(uv) // 2, len(idx), len(pos) // 3, len(samples), at["w"], at["h"],
                              at["mips"], len(names), pk.get("flags", 1), 0, 0, 0, 0)
    return b"".join([hdr] + [_b(a) for a in secs] + [bytes(at["data"]), bytes(names), _b(grip)])


def validate(data):
    """GSM1 header arithmetic (same as the half-life companion's validate_models / GsvrModelLoader) -> header tuple."""
    size = len(data)
    if size < HEADER or data[:4] != MAGIC:
        raise ValueError("not a GSM1 pack")
    if size > MAX_PACK:
        raise ValueError(f"pack too large for VRChat ({size} > {MAX_PACK})")
    hdr, ver, w, m, s, e, u, i, p, n, aw, ah, mips, nb, _fl = struct.unpack_from("<15i", data, 4)
    q, a, h, _r = struct.unpack_from("<4i", data, 64)
    if ((ver, hdr) not in ((1, 64), (2, 80)) or not 0 <= q <= 64 or not 0 <= a <= 65536 or not 0 <= h <= 1 << 20
            or not 0 < w <= 256 or not 0 < m <= 4096 or not 0 <= s <= 4096 or not 0 <= e <= 65536
            or u <= 0 or i <= 0 or i % 3 or p < u or n < 0 or not 8 <= aw <= 8192 or not 8 <= ah <= 8192
            or aw % 8 or ah % 8 or not 1 <= mips <= 4 or nb < 0 or nb % 4):
        raise ValueError("GSM1 header values out of range")
    atlas = sum((aw >> l) * (ah >> l) * 4 for l in range(mips))
    need = hdr + 4 * (w * 32 + m * 8 + s * 6 + e * 4 + i + u * 2 + p * 6 + n) + atlas + nb
    if ver == 2:
        need += 4 * (q * 8 + a * 8 + h * 8 + w * 4)
    if need != size:
        raise ValueError(f"GSM1 size mismatch: header needs {need} bytes, file has {size}")
    return hdr, ver, w, m, s, e, u, i, p, n, aw, ah, mips, nb, _fl, q, a, h


def gsx1_chunks(names):
    """names region -> [(tag, payload bytes)] of its GSX1 block ([] without one)."""
    if len(names) < 8 or names[-4:] != b"GSX1":
        return [], len(names)
    blk = struct.unpack_from("<i", names, len(names) - 8)[0]
    if blk < 8 or blk > len(names) or blk % 4:
        raise ValueError(f"bad GSX1 block size {blk}")
    p, stop, out = len(names) - blk, len(names) - 8, []
    start = p
    while p < stop:
        tag = names[p:p + 4].decode("ascii", "replace")
        sz = struct.unpack_from("<i", names, p + 4)[0]
        if sz < 0 or sz % 4 or p + 8 + sz > stop:
            raise ValueError(f"GSX1 chunk {tag} size invalid")
        out.append((tag, names[p + 8:p + 8 + sz]))
        p += 8 + sz
    return out, start


def decode(data):
    """GSM1 bytes -> pack dict {weapons, meshes, sounds, events, atlas, chunks [(tag, obj)], flags}. Unknown chunks are kept
    as raw bytes. Every table is range-checked; raises ValueError on anything malformed."""
    (hdr, ver, W, M, Sn, E, U, I, P, N, aw, ah, mips, nb, fl, Q, A, H) = validate(data)
    off = hdr
    wint, off = _arr("i", data, off, W * 24)
    wflt, off = _arr("f", data, off, W * 8)
    mtab, off = _arr("i", data, off, M * 8)
    stab, off = _arr("i", data, off, Sn * 6)
    etab, off = _arr("i", data, off, E * 4)
    idx, off = _arr("i", data, off, I)
    uv, off = _arr("f", data, off, U * 2)
    pos, off = _arr("f", data, off, P * 3)
    nrm, off = _arr("f", data, off, P * 3)
    samples, off = _arr("f", data, off, N)
    asz = sum((aw >> l) * (ah >> l) * 4 for l in range(mips))
    atlas = data[off:off + asz]
    off += asz
    names = data[off:off + nb]
    off += nb
    if Q or A or H:
        raise ValueError("player tables are not used in CoD packs")
    grip, off = _arr("f", data, off, W * 4)

    def s(o, n):
        if o < 0 or n < 0 or o + n > nb:
            raise ValueError("name out of range")
        return names[o:o + n].decode("ascii")

    pk = {"flags": fl, "atlas": {"w": aw, "h": ah, "mips": mips, "data": atlas}, "weapons": [], "meshes": [],
          "sounds": [], "events": [], "chunks": []}
    for k in range(W):
        r = wint[k * 24:k * 24 + 24]
        f = wflt[k * 8:k * 8 + 8]
        pk["weapons"].append({"id": r[0], "meshP": r[1], "meshW": r[2], "meshV": r[3], "sounds": list(r[4:14]),
                              "ev0": r[14], "nev": r[15], "name": s(r[16], r[17]), "flags": r[18], "animClass": r[19],
                              "wdfRow": r[20],
                              "muzzleP": tuple(f[0:3]), "muzzleV": tuple(f[3:6]), "reload_s": f[6], "draw_s": f[7],
                              "grip": tuple(grip[k * 4:k * 4 + 4])})
        for mi in r[1:4]:
            if not -1 <= mi < M:
                raise ValueError("weapon mesh index out of range")
    for k in range(M):
        v, ic, npo, uvb, ib, pb, kind, wid = mtab[k * 8:k * 8 + 8]
        if v <= 0 or v > 65000 or ic % 3 or npo <= 0 or uvb + v > U or ib + ic > I or pb + v * npo > P:
            raise ValueError(f"mesh {k} ranges")
        mi = idx[ib:ib + ic]
        if mi and (min(mi) < 0 or max(mi) >= v):
            raise ValueError(f"mesh {k} index out of range")
        poses = [(pos[3 * (pb + j * v):3 * (pb + (j + 1) * v)], nrm[3 * (pb + j * v):3 * (pb + (j + 1) * v)])
                 for j in range(npo)]
        pk["meshes"].append({"kind": kind, "wid": wid, "idx": mi, "uv": uv[2 * uvb:2 * (uvb + v)], "poses": poses})
    for k in range(Sn):
        rate, cnt, base, ch, no, nl = stab[k * 6:k * 6 + 6]
        if rate <= 0 or cnt < 0 or base < 0 or base + cnt > N or ch != 1:
            raise ValueError(f"sound {k} ranges")
        pk["sounds"].append({"name": s(no, nl), "rate": rate, "samples": samples[base:base + cnt]})
    for k in range(E):
        e = tuple(etab[k * 4:k * 4 + 4])
        if not -1 <= e[2] < Sn:
            raise ValueError("event sound out of range")
        pk["events"].append(e)
    chunks, _start = gsx1_chunks(names)
    for tag, payload in chunks:
        if tag in CHUNKS:
            pk["chunks"].append((tag, CHUNKS[tag][1](payload, s)))
        else:
            pk["chunks"].append((tag, payload))
    return pk


def chunk(pk, tag):
    for t, o in pk["chunks"]:
        if t == tag:
            return o
    return None


# ───────────────────────────── atlas ─────────────────────────────
def box_down(rgba, w, h, max_px):
    """RGBA bytes w x h -> the box-filtered image with the largest side <= max_px (power of two steps)."""
    while max(w, h) > max_px and w % 2 == 0 and h % 2 == 0:
        w, h, rgba = (w // 2, h // 2, half_rgba(w, h, rgba))
    return w, h, rgba


def half_rgba(w, h, data):
    """2x2 box filter of an RGBA32 image (w, h even) with big-int bit tricks (fast in CPython): avg(a, b) per byte =
    (a & b) + (((a ^ b) >> 1) & 0x7f..)."""
    nw, nh = w // 2, h // 2
    mask = int.from_bytes(b"\x7f" * (nw * 4), "little")
    out = bytearray()
    mv = memoryview(bytes(data)).cast("I")
    row = w
    for y in range(nh):
        r0 = mv[2 * y * row:(2 * y + 1) * row]
        r1 = mv[(2 * y + 1) * row:(2 * y + 2) * row]
        vals = []
        for r in (r0, r1):
            e = int.from_bytes(r[0::2].tobytes(), "little")
            o = int.from_bytes(r[1::2].tobytes(), "little")
            vals.append((e & o) + (((e ^ o) >> 1) & mask))
        a, b = vals
        out += ((a & b) + (((a ^ b) >> 1) & mask)).to_bytes(nw * 4, "little")
    return out


def pack_atlas(textures, gutter=GUTTER, mips=MIPS):
    """textures {key: (w, h, rgba)} -> (aw, ah, data with mips, rects {key: (x, y, w, h)}); shelf packing, tallest first,
    edge-extended gutter, sizes multiples of 8 (so 4 mip levels divide exactly)."""
    if not textures:
        return 8, 8, bytes(sum((8 >> l) * (8 >> l) * 4 for l in range(mips))), {}
    keys = sorted(textures, key=lambda k: (-textures[k][1], -textures[k][0], k))
    area = sum((textures[k][0] + 2 * gutter) * (textures[k][1] + 2 * gutter) for k in keys)
    widest = max(textures[k][0] + 2 * gutter for k in keys)
    aw = 256
    while aw < widest or aw * aw < area * 1.15:
        aw *= 2
    aw = min(aw, 8192)
    rects, x, y, shelf = {}, 0, 0, 0
    for k in keys:
        w, h, _ = textures[k]
        cw, ch = w + 2 * gutter, h + 2 * gutter
        if x + cw > aw:
            x, y, shelf = 0, y + shelf, 0
        rects[k] = (x + gutter, y + gutter, w, h)
        x += cw
        shelf = max(shelf, ch)
    ah = y + shelf
    ah += -ah % 8
    if ah > 8192:
        raise ValueError("atlas too large")
    img = bytearray(aw * ah * 4)
    for k in keys:
        w, h, rgba = textures[k]
        rx, ry, _, _ = rects[k]
        for yy in range(-gutter, h + gutter):
            sy = min(h - 1, max(0, yy))
            src = rgba[4 * w * sy:4 * w * (sy + 1)]
            line = bytes(src[0:4]) * gutter + bytes(src) + bytes(src[4 * (w - 1):4 * w]) * gutter
            o = 4 * ((ry + yy) * aw + rx - gutter)
            img[o:o + len(line)] = line
    levels, cur, cw, chh = [bytes(img)], img, aw, ah
    for _ in range(1, mips):
        cur = half_rgba(cw, chh, cur)
        cw, chh = cw // 2, chh // 2
        levels.append(bytes(cur))
    return aw, ah, b"".join(levels), rects


# ───────────────────────────── install ─────────────────────────────
def find_lang(game_root, want="auto"):
    zd = os.path.join(game_root, "zone")
    try:
        langs = sorted(d for d in os.listdir(zd) if os.path.isfile(os.path.join(zd, d, "common_mp.ff")))
    except OSError:
        langs = []
    if not langs:
        raise FileNotFoundError(f"no zone/<language>/common_mp.ff under {game_root}")
    if want and want != "auto":
        for d in langs:
            if d.lower() == want.lower():
                return d
        raise FileNotFoundError(f"language {want} not installed (have: {', '.join(langs)})")
    for pref in ("english", "german", "french", "italian", "spanish", "russian", "polish", "japanese"):
        for d in langs:
            if d.lower() == pref:
                return d
    return langs[0]


def open_walker(path):
    _, u = waw_ff.load_zone(path, cache="")
    w = waw_zone.Walker(u)
    w.walk()
    return w


def load_weapon_files(main_dir):
    """weapons/mp/<name> WEAPONFILEs of every iwd; a later iwd (sorted name order) overrides an earlier one."""
    out = {}
    for f in sorted(glob.glob(os.path.join(main_dir, "*.iwd"))):
        try:
            z = zipfile.ZipFile(f)
        except (OSError, zipfile.BadZipFile):
            continue
        for n in z.namelist():
            if n.lower().startswith(waw_weapon.MP_PREFIX) and not n.endswith("/"):
                try:
                    out[n[len(waw_weapon.MP_PREFIX):].lower()] = waw_weapon.parse_weaponfile(z.read(n))
                except ValueError:
                    pass
    return out


def weapon_table(files, enum_keys=ENUM_KEYS):
    rows = sorted(files)
    keys, seen = [], set()
    for r in rows:
        for k, v in files[r].items():
            if k in seen:
                continue
            if k in enum_keys or isinstance(v, (int, float)) and not isinstance(v, bool):
                seen.add(k)
                keys.append(k)
    # a column is numeric only if every set value of it is a number (else it is an enum when listed, or dropped)
    cols = []
    for k in keys:
        vals = [files[r].get(k) for r in rows]
        strs = sorted({v for v in vals if isinstance(v, str) and v != ""})
        if k in enum_keys:
            cols.append({"name": k, "enum": strs})
        elif not strs:
            cols.append({"name": k, "enum": []})
    val = _f([])
    nan = float("nan")
    for r in rows:
        for c in cols:
            v = files[r].get(c["name"])
            if c["enum"]:
                val.append(float(c["enum"].index(v)) if isinstance(v, str) and v in c["enum"] else nan)
            else:
                val.append(float(v) if isinstance(v, (int, float)) and v != "" else nan)
    return {"cols": cols, "rows": rows, "val": val}


# ───────────────────────────── builder ─────────────────────────────
def nation_builder(game_root, lang="auto", zone_dir=None, body_anims=True, fx=True, fx_blood_images=False, max_px=512):
    """The Builder of a nation pack (Builder.run_audio): no weapons / arms / impacts / vehicles, the DEFAULT_DUMMIES soldiers only for
    CXAN, every sound at 1 / AUDIO_RATE_DIV rate, streamed aliases read from the iwds."""
    return Builder(game_root, lang, zone_dir, (), (), max_px, AUDIO_MAX_CLIP_S, (), DEFAULT_DUMMIES if body_anims else (), (),
                   body_anims=body_anims, rate_div=AUDIO_RATE_DIV, streams=True, fx=fx, fx_blood_images=fx_blood_images)


def build_zmw(game_root, lang, zone_dir, zmap, out, impacts=("small", "large"), px_steps=ZMW_PX_STEPS, max_clip_s=6.0):
    """The ZOMBIE WEAPONS pack of one zombie map (models=codwaw.zmw_<map>, docs/zombie_pack.md "Zombie weapons pack"): a loadout pack of
    zmw_weapon_files (every MP-twin weapon the map hands out) on one arms rig, 1 V pose, sounds at 1 / ZMW_RATE_DIV, no killstreak
    sounds / dummies / tanks; the colour textures step down px_steps until it fits MAX_PACK. -> the build statistics (+ zombieMap,
    maxPx, arms, weaponFiles)."""
    probe = Builder(game_root, lang, zone_dir, (), ())
    rules, start = zmw_rules(probe.zone_dir, zmap)
    files = zmw_weapon_files(rules, start)
    log(f"zombie weapons pack {zmap}: start {start}, {len(files)} weapon records: {', '.join(files)}")
    arms_try = [ZOMBIE_ARMS[0], DEFAULT_ARMS[0]]
    last = None
    for i, px in enumerate(px_steps):
        for arm in list(arms_try):
            bd = Builder(game_root, lang, zone_dir, files, (arm,), px, max_clip_s, impacts, (), (), False, rate_div=ZMW_RATE_DIV, fx=False)
            bd.view_poses = ZMW_VIEW_POSES
            bd.streaks_on = False
            try:
                st = bd.run(out)
            except FileNotFoundError as ex:
                if "arms model" in str(ex) and arm != arms_try[-1]:
                    log(f"zombie weapons pack: {ex} - trying {arms_try[-1]}")
                    arms_try = [arms_try[-1]]
                    continue
                raise
            except ValueError as ex:
                if "pack too large" not in str(ex) or i == len(px_steps) - 1:
                    raise
                log(f"zombie weapons pack at {px} px: {ex} - stepping down")
                last = ex
                break
            st.update({"zombieMap": zmap, "maxPx": px, "arms": arm, "weaponFiles": files, "start": start})
            return st
    raise last or ValueError("zombie weapons pack: no build")


class _FxSubset:
    """the FX-relevant assets of a walker (by_name only: FxEffectDef / Material / WeaponDef), so the big walker can be freed"""

    def __init__(self, by_name):
        self.by_name = by_name


def fx_subset(w):
    return _FxSubset({k: o for k, o in w.by_name.items() if k[0] in ("FxEffectDef", "Material", "WeaponDef", "FxImpactTable")})


class Builder:
    def __init__(self, game_root, lang="auto", zone_dir=None, weapons=DEFAULT_WEAPONS, arms=DEFAULT_ARMS, max_px=512,
                 max_clip_s=6.0, impacts=("small", "large"), dummies=DEFAULT_DUMMIES, vehicles=DEFAULT_VEHICLES,
                 body_anims=True, rate_div=1, streams=False, fx=True, fx_blood_images=False):
        self.game_root = game_root
        self.main_dir = os.path.join(game_root, "main")
        self.lang = find_lang(game_root, lang) if not zone_dir else (lang if lang != "auto" else "custom")
        self.zone_dir = zone_dir or os.path.join(game_root, "zone", self.lang)
        self.weapon_names = list(weapons)
        if len(self.weapon_names) > MAX_WEAPONS:
            raise ValueError(f"{len(self.weapon_names)} weapons: the world's model loader has {MAX_WEAPONS} weapon ids")
        self.arms_names = list(arms)
        self.max_px = max_px
        self.max_clip_s = max_clip_s
        self.rate_div = max(1, int(rate_div))     # audio pack: 2 = every sound at half its rate (AUDIO_RATE_DIV)
        self.streams = streams      # audio pack: type 2 (streamed) aliases are read from the iwds
        self.snd_iwd = None         # streamed sounds: 'sound/...' iwd member index (sound_iwd_index), built on first use
        self.ls_data = {}           # LoadedSound name -> its RIFF blob (aliases that only back-reference an earlier written sound)
        self.alias_missing = []     # requested alias names the install does not have (audio pack report)
        self.impacts = tuple(impacts)
        self.dummy_names = list(dummies)
        self.body_anims = body_anims
        self.soldiers = []
        self.vehicle_names = list(vehicles)
        self.fx_on = fx
        self.fx_blood_images = fx_blood_images
        self.fx_zone = None           # FX subset of the vehicle map zone (tank explosions), nation pack (run_audio)
        self.mesh_tex = True          # False: add_mesh skips the textures (nation pack: CXAN only needs the dummies' vertices)
        self.equip_on = True          # nation / zombie pack: the equipment world models (EQUIP_WEAPONS, codwaw-u8)
        self.zombie_weapons_on = True  # zombie pack: the zombie weapons (codwaw-zweap: full records, box models, teddy bear, WDF1)
        self.mphud_on = True          # nation pack: CMPH, the original MP HUD pieces (PACK_REV 12, codwaw-mphud)
        self.room_on = True           # nation pack: CLRM, the load room props of mp_dome (codwaw-loadroom, tools/waw_room.py)
        self.dogs_on = True           # nation pack: the killstreak attack dogs (CZAN + meshes, codwaw-mpdogs, docs/nation_pack.md)
        self.dog_czan, self.dog_pending = None, []
        self.view_poses = 4           # V mesh poses (zombie weapons pack ZMW_VIEW_POSES: the world never draws poses 1-3)
        self.streaks_on = True        # weapon pack: the killstreak / dog sounds + leader dialog (zombie weapons pack: off)
        self.meshes = []            # pending: {kind, wid, texkeys, st, poses [(P, N)], tris}
        self.grips = []             # codwaw-gripfit: grip frames of the held (P) meshes, rows of the CGRP chunk (tools/waw_grip.py)
        self.textures = {}          # key -> (w, h, rgba)
        self.detail_src = {}        # colour key -> (normal map, specular map) of the first surface using it (CNS1)
        self.tex_missing = set()
        self.sounds = []            # {name, rate, samples}
        self.sound_of = {}          # LoadedSound name -> index (or -1)
        self.unsupported = {}       # LoadedSound name -> reason
        self.alias_rows = {}        # alias name (lower) -> row
        self.aliases, self.variants = [], []
        self.stats = {}

    # ---- textures
    def tex(self, name, max_px=None):
        if not name or not self.mesh_tex:
            return None
        k = name.lower()
        if k in self.textures:
            return k
        if k in self.tex_missing:
            return None
        if k not in self.iwi:
            self.tex_missing.add(k)
            return None
        try:
            b = waw_tex.read_iwi(self.iwi, k)
            hd = waw_iwd.iwi_header(b)
            lv = waw_tex.level_for(hd, max_px or self.max_px)
            _, w, h, rgba = waw_tex.decode_mip(b, lv)
        except Exception as ex:          # noqa: BLE001 - a broken / unsupported image only costs its texture
            log(f"texture {name}: {ex}")
            self.tex_missing.add(k)
            return None
        self.textures[k] = (w, h, bytes(rgba))
        progress("textures", len(self.textures), len(self.textures) + 2)
        return k

    # ---- meshes
    def add_mesh(self, kind, wid, surfs, max_px=None):
        """surfs: [(surface dict, P (WaW), N (WaW))] -> GSM1 mesh index (Unity axes, per-surface winding vote).
        max_px: texture size cap of this mesh (default --max-px)."""
        texkeys, st, Pu, Nu, idx = [], [], [], [], []
        flips = 0
        for s, P, N in surfs:
            base = len(Pu)
            pu = [u_pos(p) for p in P]
            nu = [u_dir(n) for n in N]
            tk = self.tex(s["images"].get("TS_COLOR_MAP"), max_px)
            if tk is not None:
                self.detail_src.setdefault(tk, (s["images"].get("TS_NORMAL_MAP"), s["images"].get("TS_SPECULAR_MAP")))
            tris, fl = winding(s["tris"], pu, nu)
            flips += fl
            for a, b, c in tris:
                idx.extend((base + a, base + b, base + c))
            Pu += pu
            Nu += nu
            for uu, vv in s["uv"]:
                texkeys.append(tk)
                st.append((min(1.0, max(0.0, uu)), min(1.0, max(0.0, vv))))
        if not Pu:
            return -1
        self.meshes.append({"kind": kind, "wid": wid, "texkeys": texkeys, "st": st, "idx": idx,
                            "poses": [(Pu, Nu)]})
        return len(self.meshes) - 1

    def add_pose(self, mi, surfs):
        Pu, Nu = [], []
        for _s, P, N in surfs:
            Pu += [u_pos(p) for p in P]
            Nu += [u_dir(n) for n in N]
        if len(Pu) != len(self.meshes[mi]["texkeys"]):
            raise ValueError("pose vertex count")
        self.meshes[mi]["poses"].append((Pu, Nu))

    # ---- sounds / aliases
    def loaded_sound(self, ls):
        nm = ls.get("name") if isinstance(ls, dict) else None
        if not isinstance(nm, str):
            return -1, ""
        nm = nm.lstrip(",")
        if nm in self.sound_of:
            return self.sound_of[nm], nm
        si = -1
        d = (ls.get("sound") or {}).get("data")
        if not isinstance(d, waw_zone.Blob):
            d = self.ls_data.get(nm)            # a back reference ("," name): the sound was written by an earlier alias of the zone
        if isinstance(d, waw_zone.Blob):
            b = d.bytes()
            try:
                si = self.decode_sound(nm, b)
            except Exception as ex:      # noqa: BLE001
                self.unsupported[nm] = str(ex)[:80]
        else:
            self.unsupported[nm] = "no data in the zone (streamed)"
        self.sound_of[nm] = si
        progress("sounds", len(self.sound_of), len(self.sound_of) + 4)
        return si, nm

    def decode_sound(self, nm, riff):
        if riff[:4] != b"RIFF" or riff[8:12] != b"WAVE":
            raise ValueError(f"not a WAVE RIFF ({riff[8:12]!r}, e.g. xWMA)")
        ch = waw_ff.riff_chunks(riff)
        tag, nch, rate = struct.unpack_from("<HHI", ch[b"fmt "], 0)
        if tag == 2:
            nch, rate, pcm, _ = waw_ff.msadpcm_decode(riff)
        elif tag == 1 and struct.unpack_from("<H", ch[b"fmt "], 14)[0] == 16:
            pcm = ch[b"data"]
        else:
            raise ValueError(f"codec 0x{tag:x} not supported")
        a = array("h")
        a.frombytes(pcm[:len(pcm) // 2 * 2])
        if sys.byteorder != "little":
            a.byteswap()
        cap = int(self.max_clip_s * rate) * nch
        if len(a) > cap:
            a = a[:cap]
            fade = min(len(a) // nch, int(0.05 * rate))
            for i in range(fade):
                g = i / fade
                for c in range(nch):
                    k = len(a) - (i + 1) * nch + c
                    a[k] = int(a[k] * g)
        if nch == 1:
            sm = array("f", [x / 32768.0 for x in a])
        else:
            sc = 1.0 / (32768.0 * nch)
            sm = array("f", [sum(a[i:i + nch]) * sc for i in range(0, len(a) - nch + 1, nch)])
        if self.rate_div > 1 and rate > 32000 and len(sm) > 1:
            for _k in range(self.rate_div // 2):
                sm = half_rate(sm)
                rate //= 2
        self.sounds.append({"name": nm, "rate": rate, "samples": sm})
        return len(self.sounds) - 1

    def streamed_sound(self, ss):
        """StreamedSound of a type 2 alias -> (GSM1 sound, 'sound/...' name): the wav is read from the install's iwds (sound/<dir>/<name>,
        the game's stream path), -1 when it is not there or its codec is not supported."""
        fn = (ss or {}).get("filename") or {}
        key = stream_key(fn.get("dir"), fn.get("name"))
        if key in self.sound_of:
            return self.sound_of[key], key
        if self.snd_iwd is None:
            self.snd_iwd = sound_iwd_index(self.main_dir)
        si = -1
        src = self.snd_iwd.get(key)
        if src is None:
            self.unsupported[key] = "streamed file not in the iwds"
        else:
            try:
                with zipfile.ZipFile(src[0]) as z:
                    si = self.decode_sound(key, z.read(src[1]))
            except Exception as ex:      # noqa: BLE001
                self.unsupported[key] = str(ex)[:80]
        self.sound_of[key] = si
        progress("sounds", len(self.sound_of), len(self.sound_of) + 4)
        return si, key

    def alias(self, name):
        """alias name -> SAL1 row (adds it, its variants, sounds and its secondary / chain layers), -1 if unknown."""
        if not name:
            return -1
        k = name.lower()
        if k in self.alias_rows:
            return self.alias_rows[k]
        al = self.alias_index.get(k)
        if al is None:
            self.alias_rows[k] = -1
            return -1
        cap = getattr(self, "alias_max_var", None)      # codwaw-zweap: the zombie weapons keep ZOMBIE_SOUND_VARIANTS variants
        row = len(self.aliases)
        self.alias_rows[k] = row
        ent = {"name": al["aliasName"], "varFirst": len(self.variants), "varCount": 0, "secondary": -1, "chain": -1}
        self.aliases.append(ent)
        sec, chn = [], []
        for v in (al.get("head") or []):
            if not isinstance(v, dict):
                continue
            if cap is not None and ent["varCount"] >= cap:
                break
            sf = v.get("soundFile") or {}
            si, fn = -1, ""
            if isinstance(sf, dict) and sf.get("type") == 1:
                si, fn = self.loaded_sound(((sf.get("u") or {}).get("loadSnd")))
            elif isinstance(sf, dict) and sf.get("type") == 2 and self.streams:
                si, fn = self.streamed_sound((sf.get("u") or {}).get("streamSnd"))
            elif isinstance(sf, dict) and sf.get("type") == 2:
                fn = "stream"                   # weapon packs: streamed layers stay out (size), the audio pack reads them
            self.variants.append({"sound": si, "flags": int(v.get("flags") or 0), "sequence": int(v.get("sequence") or 0),
                                  "falloff": int(v.get("volumeFalloffCurve") or 0),
                                  "limitType": int(v.get("limitType") or 0),
                                  "limitCount": int(v.get("entityLimitCount") or 0), "file": fn,
                                  "f": [float(v.get(f) or 0.0) for f in SAL_F[:-1]] + [float(v.get("startDelay") or 0)]})
            ent["varCount"] += 1
            if v.get("secondaryAliasName"):
                sec.append(v["secondaryAliasName"])
            if v.get("chainAliasName"):
                chn.append(v["chainAliasName"])
        if sec:
            ent["secondary"] = self.alias(sec[0])
        if chn:
            ent["chain"] = self.alias(chn[0])
        return row

    def first_sound(self, row):
        if row < 0:
            return -1
        a = self.aliases[row]
        for v in self.variants[a["varFirst"]:a["varFirst"] + a["varCount"]]:
            if v["sound"] >= 0:
                return v["sound"]
        return -1

    # ---- the run
    def ui_menu(self):
        """CUIM: map previews + menu images (main/*.iwd) and the localized names / descriptions (zone/<lang>) for the host panel.
        Anything missing is left out (the world falls back to its own look and English names)."""
        ui = {"images": [], "strings": []}
        # team / class menu icons (PACK_REV 9): the StringTables + 2d materials of the install's zones -> image names
        tabs, mats = {}, {}
        for zf in UI_ICON_ZONES:
            pth = os.path.join(self.zone_dir, zf)
            if not os.path.isfile(pth):
                continue
            try:
                w = open_walker(pth)
            except Exception as ex:      # noqa: BLE001 - icons are optional
                log(f"menu icons {zf}: {ex}")
                continue
            for (tn, nm), o in w.by_name.items():
                if tn == "StringTable":
                    tabs[str(nm).lower()] = ui_table(o)
                elif tn == "Material" and isinstance(o, dict):
                    ims = X.material_info(o)["images"]
                    if ims:
                        mats.setdefault(str(nm).lstrip(","), next(iter(ims.values())))
        stats = tabs.get("mp/statstable.csv", [])
        icons, icon_strs = ui_icon_plan(stats, tabs.get("mp/rankicontable.csv", []),
                                        lambda m: mats.get(m) if mats.get(m) in self.iwi else None)
        for nm, px in [("loadscreen_" + m, UI_PREVIEW_PX) for m in UI_MAPS] + list(UI_IMAGES) + icons:
            if any(im["name"] == nm for im in ui["images"]) or len(ui["images"]) >= UI_MAX_IMAGES:
                continue
            if nm not in self.iwi:
                log(f"menu image {nm} not found")
                continue
            try:
                w, h, rgba = ui_image(waw_tex.read_iwi(self.iwi, nm), px)
                ui["images"].append({"name": nm, "w": w, "h": h, "rgba": bytes(rgba)})
            except Exception as ex:      # noqa: BLE001 - a broken image only costs that picture
                log(f"menu image {nm}: {ex}")
        loc = {}
        dirs = [self.zone_dir]
        try:
            dirs.append(os.path.join(self.game_root, "zone", find_lang(self.game_root, "auto")))
        except Exception:                # noqa: BLE001 - a --zone-dir build without an install
            pass
        for zf in UI_LOC_ZONES:
            pth = next((os.path.join(d, zf) for d in dirs if os.path.isfile(os.path.join(d, zf))), None)
            if pth is None:
                continue
            try:
                w = open_walker(pth)
            except Exception as ex:      # noqa: BLE001 - texts are optional
                log(f"menu texts {zf}: {ex}")
                continue
            for (tn, nm), o in w.by_name.items():
                if tn == "LocalizeEntry" and isinstance(o, dict) and isinstance(o.get("value"), str) and nm:
                    loc[str(nm)] = o["value"]
        have = {im["name"] for im in ui["images"]}
        ui["strings"] = ui_strings(loc, stats=stats) + [(k, v) for k, v in icon_strs if v in have]
        log(f"menu: {len(ui['images'])} images ({len(icons)} team / class icons), {len(ui['strings'])} texts ({len(loc)} localized strings)")
        return ui

    def run(self, out):
        t0 = time.time()
        plan(**STAGES)
        progress("zone", 0, 3)
        common = os.path.join(self.zone_dir, "common_mp.ff")
        self.zw = open_walker(common)
        progress("zone", 1, 3)
        self.alias_index = {}
        for (tn, nm), o in self.zw.by_name.items():
            if tn == "snd_alias_list_t":
                self.alias_index.setdefault(nm.lower(), o)
        self.index_loaded(self.zw)
        self.iwi = waw_tex.iwi_index(self.main_dir)
        files = self.files = load_weapon_files(self.main_dir)
        if not files:
            raise FileNotFoundError(f"no weapons/mp/* weapon files in {self.main_dir}/*.iwd")
        wdf = weapon_table(files)
        progress("zone", 2, 3)
        arms = self.find_arms()
        progress("zone", 3, 3)
        log(f"install {self.game_root} lang {self.lang}: {len(files)} MP weapon files, {len(self.iwi)} images, "
            f"arms {', '.join(m['name'] for m in arms)} ({time.time() - t0:.1f} s)")
        weapons, events, csk = [], [], {"texW": TEX_W, "rigs": [], "bones": [], "clips": [], "notes": [], "skins": [],
                                        "vbone": _i([]), "vweight": _f([]), "tex": _f([])}
        arms_mesh = [None] * len(arms)
        for wi, wn in enumerate(self.weapon_names):
            progress("weapons", wi, len(self.weapon_names))
            weapons.append(self.weapon(wn, wi, wdf, arms, arms_mesh, events, csk))
        progress("weapons", len(self.weapon_names), len(self.weapon_names))
        for nm in EXTRA_ALIASES + (STREAK_ALIASES if self.streaks_on else ()):
            self.alias(nm)
        for vo in STREAK_VOICES if self.streaks_on else ():
            for dl in STREAK_DIALOG:
                self.alias(vo + dl)
        for kind in self.impacts:
            for k in sorted(self.alias_index):
                if k.startswith(f"bullet_{kind}_") and "_exit_" not in k:
                    self.alias(k)
        progress("sounds", 1, 1)
        self.soldiers = []
        cdum = self.dummies() if self.dummy_names else {"dummies": [], "boxes": []}
        cveh = self.vehicles() if self.vehicle_names else {"vehicles": [], "tags": [], "keys": []}
        hud = {"images": []}
        for nm, dw, dh, ox, oy, fade in HUD_IMAGES + STREAK_HUD:
            if nm in self.iwi:
                _, w, h, rgba = waw_iwd.decode_iwi(waw_tex.read_iwi(self.iwi, nm))
                hud["images"].append({"name": nm, "w": w, "h": h, "draw": [dw, dh, ox, oy, fade], "rgba": bytes(rgba)})
        for nm in sorted({files[w].get("adsOverlayShader") for w in self.weapon_names if files.get(w, {}).get("adsOverlayShader")}):
            if nm in self.iwi:
                try:
                    _, w, h, rgba = waw_iwd.decode_iwi(waw_tex.read_iwi(self.iwi, nm))
                    w, h, rgba = box_down(rgba, w, h, SCOPE_MAX_PX)
                    hud["images"].append({"name": nm, "w": w, "h": h, "draw": [SCOPE_DRAW, SCOPE_DRAW, -SCOPE_DRAW / 2, -SCOPE_DRAW / 2, 0.0],
                                          "rgba": bytes(rgba)})
                except Exception as ex:      # noqa: BLE001 - a broken overlay only costs the scope picture
                    log(f"scope overlay {nm}: {ex}")
            else:
                log(f"scope overlay image {nm} not found")
        ui = self.ui_menu()
        summ = {}
        for r in wdf["rows"]:
            try:
                summ[r] = waw_weapon.summary(files[r])
            except Exception as ex:      # noqa: BLE001 - a malformed file keeps its WDF1 numbers
                summ[r] = {"error": str(ex)[:120]}
        wdj = {"json": json.dumps({"version": 1, "weapons": summ}, separators=(",", ":"), sort_keys=True,
                                  ensure_ascii=True)}
        progress("textures", 1, 2)
        aw, ah, atlas, rects = pack_atlas(self.textures)
        cns = self.detail_atlas(rects, aw, ah)
        progress("textures", 2, 2)
        meshes = []
        for m in self.meshes:
            uv = []
            for tk, (s_, t_) in zip(m["texkeys"], m["st"]):
                if tk is None:
                    uv += [0.0, 0.0]
                    continue
                x, y, w, h = rects[tk]
                uv += [(x + s_ * w) / aw, (y + t_ * h) / ah]
            meshes.append({"kind": m["kind"], "wid": m["wid"], "idx": m["idx"], "uv": uv,
                           "poses": [([c for p in P for c in p], [c for n in N for c in n]) for P, N in m["poses"]]})
        pk = {"flags": 1, "atlas": {"w": aw, "h": ah, "mips": MIPS, "data": atlas}, "weapons": weapons,
              "meshes": meshes, "sounds": self.sounds, "events": events,
              "chunks": [("CSK1", csk), ("WDF1", wdf), ("WDJ1", wdj),
                         ("SAL1", {"aliases": self.aliases, "variants": self.variants}), ("CHUD", hud)]
              + ([("CDUM", cdum)] if cdum["dummies"] else []) + ([("CUIM", ui)] if ui["images"] or ui["strings"] else [])
              + ([("CNS1", cns)] if cns["normals"] else []) + ([("CVEH", cveh)] if cveh["vehicles"] else [])
              + ([("CGRP", {"rows": self.grips})] if self.grips else [])}
        # PACK_REV 11: CXAN (body anims) + CFX1 (effects) are NOT in a weapon / loadout pack any more, they travel in the nation pack
        # (run_audio, docs/nation_pack.md): together with them the weapon pack was over MAX_PACK
        progress("write", 0, 1)
        data = encode(pk)
        if len(data) > MAX_PACK and ui["images"]:
            ui = ui_fit(ui, len(data) - MAX_PACK)                    # the panel previews give way to the guns
            pk["chunks"] = [c for c in pk["chunks"] if c[0] != "CUIM"] + [("CUIM", ui)]
            log(f"menu images reduced to fit the pack: {len(ui['images'])} images, largest {max([im['w'] for im in ui['images']] or [0])} px")
            data = encode(pk)
        validate(data)
        tmp = out + ".part"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, out)
        progress("write", 1, 1)
        nsamp = sum(len(s["samples"]) for s in self.sounds)
        self.stats = {"bytes": len(data), "weapons": len(weapons), "meshes": len(meshes),
                      "verts": sum(len(m["uv"]) // 2 for m in meshes),
                      "poseVerts": sum(len(m["uv"]) // 2 * len(m["poses"]) for m in meshes),
                      "atlas": [aw, ah], "atlasBytes": len(atlas), "textures": len(self.textures),
                      "texMissing": sorted(self.tex_missing), "sounds": len(self.sounds), "samples": nsamp,
                      "soundBytes": nsamp * 4, "soundSeconds": round(sum(len(s["samples"]) / s["rate"] for s in self.sounds), 1),
                      "unsupportedSounds": len(self.unsupported), "aliases": len(self.aliases),
                      "variants": len(self.variants), "rigs": len(csk["rigs"]), "clips": len(csk["clips"]),
                      "boneTexels": len(csk["tex"]) // 4, "csk1Bytes": len(enc_csk1(csk, lambda s: (0, 0))),
                      "wdf1": [len(wdf["rows"]), len(wdf["cols"])], "wdj1Bytes": len(wdj["json"]),
                      "hud": [im["name"] for im in hud["images"]], "dummies": len(cdum["dummies"]),
                      "dummyBoxes": len(cdum["boxes"]), "detail": [cns["w"], cns["h"], cns["normals"], cns["speculars"]],
                      "detailBytes": sum(len(x) for x in cns["levels"]), "vehicles": [v["type"] for v in cveh["vehicles"]],
                      "seconds": round(time.time() - t0, 1)}
        log(f"{out}: {len(weapons)} weapons, {len(meshes)} meshes ({self.stats['verts']} verts, "
            f"{self.stats['poseVerts']} pose verts), atlas {aw}x{ah}x{MIPS} ({len(self.textures)} textures, "
            f"{len(atlas) / 1e6:.2f} MB), {len(self.sounds)} sounds ({self.stats['soundSeconds']} s, {nsamp * 4 / 1e6:.2f} MB), "
            f"{len(self.aliases)} aliases / {len(self.variants)} variants, {len(csk['rigs'])} rigs / {len(csk['clips'])} clips "
            f"({self.stats['csk1Bytes'] / 1e6:.2f} MB CSK1), WDF1 {len(wdf['rows'])}x{len(wdf['cols'])}, "
            f"{len(data)} bytes ({len(data) / 1e6:.2f} MB) in {self.stats['seconds']} s")
        if self.unsupported:
            log(f"sounds left out ({len(self.unsupported)}): " +
                ", ".join(f"{k} ({v})" for k, v in sorted(self.unsupported.items())[:8]))
        if self.tex_missing:
            log(f"textures not found: {', '.join(sorted(self.tex_missing))}")
        return self.stats

    def index_loaded(self, w):
        """LoadedSound name -> RIFF blob of a walked zone (for aliases whose sound file is a back reference)."""
        self.ls_data = {}
        for (tn, nm), o in w.by_name.items():
            if tn == "LoadedSound" and isinstance(o, dict):
                d = (o.get("sound") or {}).get("data")
                if isinstance(d, waw_zone.Blob):
                    self.ls_data.setdefault(str(nm).lstrip(","), d)

    def equipment(self):
        """codwaw-u8: the offhand gear's world models (EQUIP_WEAPONS) from the common_mp walker self.zw -> (weapon records, pending
        meshes). The meshes are built apart from self.meshes (the caller appends them with add_equipment, which shifts meshW); their
        textures (<= EQUIP_MAX_PX) go into self.textures, so they land in the pack atlas. A missing WeaponDef / model only costs that
        record (the world then draws its stand-in)."""
        if not self.equip_on or self.zw is None:
            return [], []
        if not getattr(self, "iwi", None):
            self.iwi = waw_tex.iwi_index(self.main_dir) if self.main_dir and os.path.isdir(self.main_dir) else {}
        keep, keep_tex = self.meshes, self.mesh_tex
        self.meshes, self.mesh_tex = [], True
        recs = []
        try:
            for wn in EQUIP_WEAPONS:
                wd = self.zw.by_name.get(("WeaponDef", wn))
                if wd is None:
                    log(f"equipment {wn}: no WeaponDef in the zone")
                    continue
                try:
                    info = waw_export.weapon_info(self.zw, wd)
                    if not info["worldModel"]:
                        log(f"equipment {wn}: no world model")
                        continue
                    world = X.model_from_zone(self.zw, info["worldModel"])
                    hid = set(waw_export.hidden_surfaces(world, set(info["hideTags"])))
                    mi = self.add_mesh(K_W, equip_wid(wn), [(s, s["pos"], s["nrm"]) for i, s in enumerate(world["lods"][0]["surfs"])
                                                            if i not in hid], EQUIP_MAX_PX)
                except Exception as ex:      # noqa: BLE001 - one broken model only costs its record
                    log(f"equipment {wn}: {type(ex).__name__}: {ex}")
                    continue
                if mi < 0:
                    continue
                recs.append({"id": equip_wid(wn), "name": wn, "meshP": -1, "meshW": mi, "meshV": -1, "sounds": [-1] * 10, "ev0": 0,
                             "nev": 0, "flags": 0, "animClass": 0, "wdfRow": -1, "muzzleP": (0.0, 0.0, 0.0),
                             "muzzleV": (0.0, 0.0, 0.0), "reload_s": 0.0, "draw_s": 0.0, "grip": (0.0, 0.0, 0.0, 1.0),
                             "model": info["worldModel"], "verts": len(self.meshes[mi]["texkeys"])})
            eq = self.meshes
        finally:
            self.meshes, self.mesh_tex = keep, keep_tex
        log(f"equipment models: {', '.join(r['name'] + ' (' + str(r['verts']) + ' v)' for r in recs) or 'none'}")
        return recs, eq

    def room(self):
        """codwaw-loadroom: CLRM = the load room's props (waw_room.ROOM_MODELS, static xmodels of mp_dome.ff with their colour maps from
        the iwds, tiled blocks in their own small atlas), or None (--room none / no mp_dome zone / no model)."""
        if not self.room_on:
            return None
        p = os.path.join(self.zone_dir, waw_room.ROOM_ZONE + ".ff")
        if not os.path.isfile(p):
            log(f"load room: no {waw_room.ROOM_ZONE}.ff in {self.zone_dir}")
            return None
        if not getattr(self, "iwi", None):
            self.iwi = waw_tex.iwi_index(self.main_dir) if self.main_dir and os.path.isdir(self.main_dir) else {}

        def read_tex(name, max_px):
            k = name.lower()
            if k not in self.iwi:
                return None
            try:
                b = waw_tex.read_iwi(self.iwi, k)
                lv = waw_tex.level_for(waw_iwd.iwi_header(b), max_px)
                _, w, h, rgba = waw_tex.decode_mip(b, lv)
            except Exception as ex:      # noqa: BLE001 - a broken image only costs its texture
                log(f"load room texture {name}: {ex}")
                return None
            return w, h, bytes(rgba)
        try:
            w = open_walker(p)
            raw = waw_room.build_props(w, read_tex, X.model_from_zone, u_pos, u_dir, winding, pack_atlas, log)
            o = waw_room.finish_clrm(raw, pack_atlas)
        except Exception as ex:          # noqa: BLE001 - the room then uses the world's stand-in geometry
            log(f"load room: {type(ex).__name__}: {ex}")
            return None
        if o is not None:
            log(f"load room props: {len(o['props'])} models, {sum(len(q['pos']) // 3 for q in o['props'])} verts, atlas {o['texW']}x{o['texH']}")
        return o

    def nation_props(self):
        """codwaw-watch: NATION_PROPS (static xmodels of the install, e.g. the binoculars) -> (weapon records, pending meshes) in the
        layout of equipment(): meshW indexes the returned mesh list (the caller shifts it). Each prop zone is walked once and freed."""
        if not self.equip_on:
            return [], []
        if not getattr(self, "iwi", None):
            self.iwi = waw_tex.iwi_index(self.main_dir) if self.main_dir and os.path.isdir(self.main_dir) else {}
        keep, keep_tex = self.meshes, self.mesh_tex
        self.meshes, self.mesh_tex = [], True
        recs = []
        try:
            for name, zf, xm, wid in NATION_PROPS:
                pth = os.path.join(self.zone_dir, zf)
                if not os.path.isfile(pth):
                    log(f"prop {name}: {zf} not found")
                    continue
                try:
                    w = open_walker(pth)
                    model = X.model_from_zone(w, xm)
                    del w
                    mi = self.add_mesh(K_W, wid, [(s, s["pos"], s["nrm"]) for s in model["lods"][0]["surfs"]], EQUIP_MAX_PX)
                except Exception as ex:      # noqa: BLE001 - one broken prop only costs its record
                    log(f"prop {name}: {type(ex).__name__}: {ex}")
                    continue
                if mi < 0:
                    continue
                recs.append({"id": wid, "name": "prop_" + name, "meshP": -1, "meshW": mi, "meshV": -1, "sounds": [-1] * 10, "ev0": 0,
                             "nev": 0, "flags": 0, "animClass": 0, "wdfRow": -1, "muzzleP": (0.0, 0.0, 0.0),
                             "muzzleV": (0.0, 0.0, 0.0), "reload_s": 0.0, "draw_s": 0.0, "grip": (0.0, 0.0, 0.0, 1.0),
                             "model": xm, "verts": len(self.meshes[mi]["texkeys"])})
            pm = self.meshes
        finally:
            self.meshes, self.mesh_tex = keep, keep_tex
        log(f"nation props: {', '.join(r['name'] + ' (' + str(r['verts']) + ' v)' for r in recs) or 'none'}")
        return recs, pm

    def finish_meshes(self):
        """Pending self.meshes -> (GSM1 atlas dict, meshes with atlas UVs) for the nation pack: the 8 x 8 white atlas when no mesh
        has a texture (--equipment none / no models), else pack_atlas of self.textures."""
        if not self.textures:
            atlas = {"w": 8, "h": 8, "mips": 1, "data": b"\xff" * 256}
            rects, aw, ah = {}, 8, 8
        else:
            aw, ah, data, rects = pack_atlas(self.textures)
            atlas = {"w": aw, "h": ah, "mips": MIPS, "data": data}
        meshes = []
        for m in self.meshes:
            uv = []
            for tk, (s_, t_) in zip(m["texkeys"], m["st"]):
                if tk is None:
                    uv += [0.0, 0.0]
                    continue
                x, y, ww, hh = rects[tk]
                uv += [(x + s_ * ww) / aw, (y + t_ * hh) / ah]
            meshes.append({"kind": m["kind"], "wid": m["wid"], "idx": m["idx"], "uv": uv,
                           "poses": [([c for p in P for c in p], [c for n in N for c in n]) for P, N in m["poses"]]})
        return atlas, meshes

    def add_equipment(self, recs, eq):
        """Appends the pending equipment meshes to self.meshes; -> the records with meshW pointing at them (+ CAUD check list)."""
        base = len(self.meshes)
        self.meshes += eq
        out, lst = [], []
        for r in recs:
            r = dict(r, meshW=r["meshW"] + base)
            lst.append({"id": r["id"], "weapon": r["name"], "model": r.pop("model"), "verts": r.pop("verts"), "mesh": r["meshW"]})
            out.append(r)
        return out, lst

    def use_zone(self, path):
        """Walk a zone and make its alias lists the ones alias() resolves (the previous zone's are dropped)."""
        self.zw = open_walker(path)
        self.alias_index = {}
        for (tn, nm), o in self.zw.by_name.items():
            if tn == "snd_alias_list_t":
                self.alias_index.setdefault(nm.lower(), o)
        self.index_loaded(self.zw)

    def nation_extras(self):
        """PACK_REV 11: the nation pack's CXAN + CFX1 (docs/nation_pack.md), built exactly as the weapon pack built them in PACK_REV 10.
        CXAN: the DEFAULT_DUMMIES soldiers are posed again (same models, same frame-0 pose, same surface / vertex order as the weapon
        pack's CDUM meshes; textures skipped, the meshes are dropped again) and skinned; sold.mesh = -1 (the nation pack has no
        soldier mesh: the world takes CDUM[sold.dummy].mesh of the weapon pack). CFX1: impact table + every MP WeaponDef's effects +
        EXTRA_ROOTS of the zones + the first VEHICLE_ZONES map zone. -> (cxan or None, cfx or None, CAUD dummies check list)."""
        cxan, cfx, dums = None, None, []
        if not ((self.body_anims and self.dummy_names) or self.fx_on):
            return cxan, cfx, dums
        progress("body", 0, 2)
        self.zw = open_walker(os.path.join(self.zone_dir, "common_mp.ff"))
        self.iwi = waw_tex.iwi_index(self.main_dir) if self.main_dir and os.path.isdir(self.main_dir) else {}
        if self.body_anims and self.dummy_names:
            self.soldiers, self.mesh_tex, keep = [], False, self.meshes
            self.meshes = []
            try:
                cdum = self.dummies()
                sold = [dict(sd, mesh=-1) for sd in self.soldiers]
                cxan = waw_body.build(self.zw, sold, log) if sold else None
                if cxan:
                    by = {sd["dummy"]: sd["vertCount"] for sd in self.soldiers}
                    dums = [{"row": i, "body": d["body"], "head": d["head"], "verts": by.get(i, 0)} for i, d in enumerate(cdum["dummies"])]
            except Exception as ex:      # noqa: BLE001 - a failure only costs the body anims (the world keeps its static dummies)
                log(f"body anims: CXAN left out ({type(ex).__name__}: {ex})")
                cxan = None
            finally:
                self.soldiers, self.mesh_tex, self.meshes = [], True, keep
            if self.dogs_on:
                self.dog_czan, self.dog_pending = self.nation_dogs()
        progress("body", 1, 2)
        if self.fx_on:
            for zn in VEHICLE_ZONES:
                pth = os.path.join(self.zone_dir, zn + ".ff")
                if os.path.isfile(pth):
                    self.fx_zone = fx_subset(open_walker(pth))     # the map zone's own effects (tank explosions)
                    break
            self.fx_more = [fx_subset(open_walker(p)) for p in getattr(self, "fx_extra_zones", ()) if os.path.isfile(p)]
            cfx = self.effects()
            if cfx is not None and not cfx["effects"]:
                cfx = None
        progress("body", 2, 2)
        self.zw = None
        return cxan, cfx, dums

    def nation_dogs(self):
        """codwaw-mpdogs: the killstreak attack dogs (maps/mp/_dogs.gsc friendlyDogModel / enemyDogModel) as skinned soldiers on the renamed
        dog skeleton (waw_dogs.DOG_PREFIX) in a CZAN chunk + the dog clips (waw_dogs.DOG_CLIPS). The meshes are added by run_audio (they
        need self.meshes to hold the placeholder first): -> (CZAN chunk dict with sold.mesh -1, pending [{model, team, surfs}])."""
        w = self.zw
        try:
            raw = waw_zombies.rawfiles_of(w.u, w)
            have = lambda n: ("XModel", n) in w.by_name or ("XModel", "," + n) in w.by_name   # noqa: E731
            soldiers, pending = [], []
            for team, dn in enumerate(waw_dogs.dog_models(raw)):
                try:
                    dm = X.model_from_zone(w, dn) if have(dn) else None
                except (KeyError, ValueError) as ex:
                    log(f"dog model {dn}: {ex}")
                    dm = None
                if not dm:
                    log(f"dog {dn}: not in common_mp, skipped")
                    continue
                dm = dict(dm)
                dm["bones"] = [dict(b, name=waw_dogs.DOG_PREFIX + b["name"]) for b in dm["bones"]]
                rig = waw_pose.build_rig([(dm, None)])
                rig["models"].append(({"name": "", "bones": [], "lods": [{"surfs": []}]}, len(rig["bones"])))   # part_of: all body
                world = waw_pose.pose(rig, None)
                mats = skin_mats(world, waw_pose.bind_world(rig))
                surfs = [(sf,) + skin_surface(sf, mats, 0) for sf in dm["lods"][0]["surfs"]]
                nv = sum(len(sf["uv"]) for sf, _p, _n in surfs)
                soldiers.append({"dummy": len(pending), "mesh": -1, "rig": rig, "world0": world, "vertCount": nv})
                pending.append({"model": dn, "team": team, "surfs": surfs, "verts": nv})
            if not soldiers:
                return None, []
            czan = waw_body.build(w, soldiers, log, clips=waw_dogs.DOG_CLIPS,
                                  speeds=lambda an: waw_zombies.root_speed(w.by_name[("XAnimParts", an)]) * waw_zombies.INCH,
                                  bone_prefix=waw_dogs.dog_clip)
            return czan, pending
        except Exception as ex:      # noqa: BLE001 - a failure only costs the dog bodies (the world keeps its stand-ins)
            log(f"attack dogs: CZAN left out ({type(ex).__name__}: {ex})")
            return None, []

    def add_dogs(self):
        """run_audio: the pending dog meshes (kind 9, textures <= waw_dogs.DOG_MAX_PX in the pack atlas) -> CAUD dog list; sets sold.mesh."""
        out = []
        if not self.dog_czan:
            return out
        try:
            for k, d in enumerate(self.dog_pending):
                mi = self.add_mesh(K_DUMMY, -1, d["surfs"], waw_dogs.DOG_MAX_PX)
                if mi < 0 or len(self.meshes[mi]["texkeys"]) != d["verts"]:
                    raise ValueError(f"dog {d['model']}: mesh vertices")
                self.dog_czan["soldiers"][k]["mesh"] = mi
                out.append({"model": d["model"], "team": d["team"], "soldier": k, "verts": d["verts"], "mesh": mi})
                log(f"attack dog {d['model']}: {d['verts']} verts, mesh {mi}")
        except Exception as ex:      # noqa: BLE001
            log(f"attack dogs left out ({type(ex).__name__}: {ex})")
            self.dog_czan = None
            out = []
        self.dog_pending = []
        return out

    def mphud(self):
        """CMPH (PACK_REV 12, docs/codwaw_mphud.md): kill icons, hardpoint images, rank names, popup / notify texts, challenge tables of the
        install. Anything missing is left out (the world keeps its fallbacks: class menu pictures, English labels, no challenges)."""
        iwi = getattr(self, "iwi", None) or (waw_tex.iwi_index(self.main_dir) if self.main_dir and os.path.isdir(self.main_dir) else {})
        mats, weapons, hp_mats, tabs, loc = {}, [], {}, {}, {}

        def mname(v):
            if isinstance(v, dict):
                n = v.get("info", {}).get("name") if isinstance(v.get("info"), dict) else v.get("name")
                return n.lstrip(",") if isinstance(n, str) else None
            return None
        dirs = [self.zone_dir]
        try:
            dirs.append(os.path.join(self.game_root, "zone", find_lang(self.game_root, "auto")))
        except Exception:                # noqa: BLE001 - a --zone-dir build without an install
            pass
        zones, seen = [], set()
        for zf in MPHUD_MAT_ZONES + ("localized_code_post_gfx_mp.ff",):
            if zf not in zones:
                zones.append(zf)
        for zf in zones:
            pth = next((os.path.join(d, zf) for d in dirs if os.path.isfile(os.path.join(d, zf))), None)
            if pth is None:
                log(f"mp hud: {zf} not found")
                continue
            try:
                w = open_walker(pth)
            except Exception as ex:      # noqa: BLE001 - the MP HUD pieces are optional
                log(f"mp hud {zf}: {ex}")
                continue
            for (tn, nm), o in w.by_name.items():
                if tn == "Material" and isinstance(o, dict) and zf in MPHUD_MAT_ZONES:
                    ims = X.material_info(o)["images"]
                    if ims:
                        mats.setdefault(str(nm).lstrip(","), next(iter(ims.values())))
                elif tn == "WeaponDef" and isinstance(o, dict) and zf in MPHUD_WEAPON_ZONES and str(nm) not in seen:
                    seen.add(str(nm))
                    weapons.append((str(nm), mname(o.get("killIcon")), o.get("killIconRatio"), o.get("flipKillIcon")))
                    if str(nm) in MPHUD_HARDPOINTS:
                        hp_mats[str(nm)] = (mname(o.get("killIcon")), mname(o.get("hudIcon")))
                elif tn == "StringTable" and zf == "code_post_gfx_mp.ff":
                    tabs[str(nm).lower()] = ui_table(o)
                elif tn == "LocalizeEntry" and isinstance(o, dict) and isinstance(o.get("value"), str) and nm:
                    loc[str(nm)] = o["value"]
            del w

        def img_of(mat):
            im = mats.get(mat) if mat else None
            return im if im and im in iwi else None
        strs, want = mphud_kill_rows(weapons, img_of)
        for m in MPHUD_SPECIAL:
            im = img_of(m)
            if im:
                strs.append(("kmat/" + m, im))
                want[im] = max(want.get(im, 0), MPHUD_SPECIAL_PX)
        for nm, px in MPHUD_PLAIN_IMAGES:               # codwaw-watch: plain install images (the binocular overlay)
            if nm in iwi:
                strs.append(("img/" + nm, nm))
                want[nm] = max(want.get(nm, 0), px)
        for hp in MPHUD_HARDPOINTS:
            ki, hi = hp_mats.get(hp, (None, None))
            im = img_of(ki) or img_of(hi)
            if im:
                strs.append(("hp/" + hp, im))
                want[im] = max(want.get(im, 0), MPHUD_HP_PX)
        ranks = tabs.get("mp/ranktable.csv", [])
        tiers = {t: tabs.get(f"mp/challengetable_tier{t}.csv", []) for t in range(1, MPHUD_TIERS + 1)}
        strs += mphud_texts(loc) + mphud_rank_names(ranks, loc) + mphud_challenges(tiers, ranks, loc)
        images = []
        for nm, px in sorted(want.items()):
            if len(images) >= UI_MAX_IMAGES:
                log(f"mp hud: more than {UI_MAX_IMAGES} images, {nm} left out")
                continue
            try:
                w_, h_, rgba = ui_image(waw_tex.read_iwi(iwi, nm), px)
                images.append({"name": nm, "w": w_, "h": h_, "rgba": bytes(rgba)})
            except Exception as ex:      # noqa: BLE001 - a broken image only costs that icon
                log(f"mp hud image {nm}: {ex}")
        have = {im["name"] for im in images}
        strs = [(k, v) for k, v in strs if not (k.startswith(("kill/", "kmat/", "hp/")) and v.split("|")[0] not in have)]
        nch = len([k for k, _ in strs if k.startswith("ch/")])
        self.stats_mphud = {"images": len(images), "kills": len([k for k, _ in strs if k.startswith("kill/")]), "challenges": nch,
                            "ranks": len([k for k, _ in strs if k.startswith("rank/")]), "strings": len(strs),
                            "bytes": len(enc_cuim({"images": images, "strings": strs}, None))}
        log(f"mp hud: {len(images)} images, {self.stats_mphud['kills']} kill icons, {nch} challenges, {len(strs)} texts "
            f"({self.stats_mphud['bytes'] / 1e6:.2f} MB)")
        return {"images": images, "strings": strs}

    def run_audio(self, out, nation, voices=AUDIO_VOICES):
        """The NATION pack of one nation (PACK_REV 11, docs/nation_pack.md; was the PACK_REV 10 audio pack): SAL1 + the sounds of
        AUDIO_NATIONS, + CXAN body anims + CFX1 effects (nation_extras), one placeholder weapon record / triangle (the GSM1 loader and
        the companion's validate_models want W, M > 0), empty CSK1 + WDF1 (GsvrCodPack.Parse wants both) and CAUD."""
        t0 = time.time()
        nation = audio_nation(nation)
        lead, bc, nvo, _sfx, _key, zones = AUDIO_NATIONS[nation]
        plan(zone=10, sounds=60, body=25, write=5)
        progress("zone", 0, 3)
        self.use_zone(os.path.join(self.zone_dir, "common_mp.ff"))
        eq_recs, eq_meshes = self.equipment()          # codwaw-u8: the gear's world models (EQUIP_WEAPONS)
        pr_recs, pr_meshes = self.nation_props()       # codwaw-watch: the binoculars (NATION_PROPS), after the gear's meshes
        eq_recs = eq_recs + [dict(r, meshW=r["meshW"] + len(eq_meshes)) for r in pr_recs]
        eq_meshes = eq_meshes + pr_meshes
        want_common = audio_common_aliases() + (list(waw_dogs.sound_aliases()) if self.dogs_on else [])      # codwaw-mpdogs: the dog sounds
        for nm in want_common:
            if self.alias(nm) < 0:
                self.alias_missing.append(nm)
        progress("zone", 1, 3)
        zone = None
        for z in zones:
            p = os.path.join(self.zone_dir, z + ".ff")
            if not os.path.isfile(p):
                continue
            self.use_zone(p)
            if (lead + "mission_success").lower() in self.alias_index:
                zone = z
                break
        if zone is None:
            raise FileNotFoundError(f"no localized map zone of {', '.join(zones)} with the {nation} voices in {self.zone_dir}")
        progress("zone", 2, 3)
        want_voice = audio_voice_aliases(nation, voices) + (list(MPHUD_ALIASES) if self.mphud_on else [])   # codwaw-mphud: rank-up + challenge sounds
        for nm in want_voice:
            if self.alias(nm) < 0:
                self.alias_missing.append(nm)
        self.zw, self.alias_index, self.ls_data = None, {}, {}
        progress("zone", 3, 3)
        progress("sounds", 1, 1)
        cxan, cfx, dums = self.nation_extras()
        clrm = self.room()                             # codwaw-loadroom: the load room's props (CLRM)
        mph = self.mphud() if self.mphud_on else None
        if mph is not None and not (mph["images"] or mph["strings"]):
            mph = None
        w = {"id": 1, "name": "gsvr_audio_" + nation, "meshP": 0, "meshW": -1, "meshV": -1, "sounds": [-1] * 10, "ev0": 0, "nev": 0,
             "flags": 0, "animClass": 0, "wdfRow": -1, "muzzleP": (0.0, 0.0, 0.0), "muzzleV": (0.0, 0.0, 0.0), "reload_s": 0.0,
             "draw_s": 0.0, "grip": (0.0, 0.0, 0.0, 1.0)}
        place = {"kind": K_P, "wid": 1, "texkeys": [None] * 3, "st": [(0.0, 0.0)] * 3, "idx": [0, 1, 2],
                 "poses": [([(0.0, 0.0, 0.0), (0.001, 0.0, 0.0), (0.0, 0.001, 0.0)], [(0.0, 0.0, 1.0)] * 3)]}
        self.meshes = [place]
        eq_recs, eq_list = self.add_equipment(eq_recs, eq_meshes)
        dog_list = self.add_dogs()
        atlas_pk, meshes = self.finish_meshes()
        csk = {"texW": TEX_W, "rigs": [], "bones": [], "clips": [], "notes": [], "skins": [], "vbone": _i([]), "vweight": _f([]),
               "tex": _f([])}
        caud = {"version": 1, "nation": nation, "voices": min(voices, nvo), "rateDiv": self.rate_div, "zone": zone,
                "surfaces": list(AUDIO_SURFACES), "pack": "nation", "packRev": PACK_REV,
                "sections": ["SAL1"] + (["CXAN"] if cxan else []) + (["CZAN"] if self.dog_czan else []) + (["CFX1"] if cfx else [])
                + (["CMPH"] if mph else []) + (["CLRM"] if clrm else []), "dummies": dums, "equipment": eq_list, "dogs": dog_list,
                "room": [{"model": q["name"], "verts": len(q["pos"]) // 3} for q in clrm["props"]] if clrm else []}
        pk = {"flags": 1, "atlas": atlas_pk, "weapons": [w] + eq_recs, "meshes": meshes,
              "sounds": self.sounds, "events": [],
              "chunks": [("CSK1", csk), ("WDF1", {"rows": [], "cols": [], "val": _f([])}),
                         ("SAL1", {"aliases": self.aliases, "variants": self.variants}), ("CAUD", caud)]
              + ([("CXAN", cxan)] if cxan else []) + ([("CZAN", self.dog_czan)] if self.dog_czan else [])
              + ([("CFX1", cfx)] if cfx else []) + ([("CMPH", mph)] if mph else []) + ([("CLRM", clrm)] if clrm else [])}
        progress("write", 0, 1)
        data = encode(pk)
        for fh_ in (512, 256):
            if len(data) <= MAX_PACK or not cfx:
                break
            cfx = self.effects(atlas_max_h=fh_)                      # the effect images give way first (atlas 2048 x fh_)
            pk["chunks"] = [c for c in pk["chunks"] if c[0] != "CFX1"] + ([("CFX1", cfx)] if cfx and cfx["effects"] else [])
            log(f"effect atlas reduced to fit the nation pack: 2048x{fh_}")
            data = encode(pk)
        validate(data)
        tmp = out + ".part"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, out)
        progress("write", 1, 1)
        nsamp = sum(len(s["samples"]) for s in self.sounds)
        found = [a["name"] for a in self.aliases]
        self.stats = {"bytes": len(data), "nation": nation, "zone": zone, "voices": caud["voices"], "aliases": len(self.aliases),
                      "variants": len(self.variants), "sounds": len(self.sounds), "samples": nsamp, "soundBytes": nsamp * 4,
                      "soundSeconds": round(sum(len(s["samples"]) / s["rate"] for s in self.sounds), 1),
                      "requested": len(want_common) + len(want_voice), "missing": len(self.alias_missing),
                      "missingVoice": [m for m in self.alias_missing if m in want_voice],
                      "unsupportedSounds": len(self.unsupported), "found": found,
                      "bodyClips": len([c for c in cxan["clips"] if c["frames"]]) if cxan else 0,
                      "bodyBones": len(cxan["bones"]) if cxan else 0,
                      "cxanBytes": len(waw_body.enc_cxan(cxan, lambda s: (0, 0))) if cxan else 0,
                      "fx": dict(getattr(self, "stats_fx", {}) or {}, bytes=len(waw_fx.enc_cfx1(cfx)) if cfx else 0),
                      "equipment": eq_list, "atlas": [atlas_pk["w"], atlas_pk["h"]], "atlasBytes": len(atlas_pk["data"]),
                      "mphud": dict(getattr(self, "stats_mphud", {}) or {}) if mph else {},
                      "room": {"props": len(clrm["props"]), "texW": clrm["texW"], "texH": clrm["texH"],
                               "bytes": len(waw_room.enc_clrm(clrm))} if clrm else {},
                      "dogs": dog_list, "dogClips": len([c for c in self.dog_czan["clips"] if c["frames"]]) if self.dog_czan else 0,
                      "dogBytes": len(waw_body.enc_cxan(self.dog_czan, lambda s_: (0, 0))) if self.dog_czan else 0,
                      "seconds": round(time.time() - t0, 1)}
        log(f"{out}: nation pack {nation}: CXAN {self.stats['cxanBytes'] / 1e6:.2f} MB ({self.stats['bodyClips']} clips), "
            f"CFX1 {self.stats['fx']['bytes'] / 1e6:.2f} MB; audio (voices of {zone}, {caud['voices']} chatter voices): {len(self.aliases)} aliases / "
            f"{len(self.variants)} variants, {len(self.sounds)} sounds ({self.stats['soundSeconds']} s at 1/{self.rate_div} rate, "
            f"{nsamp * 4 / 1e6:.2f} MB), {len(self.alias_missing)} of {self.stats['requested']} requested aliases not in the install, "
            f"{len(data)} bytes ({len(data) / 1e6:.2f} MB) in {self.stats['seconds']} s")
        if self.stats["missingVoice"]:
            log("voice / music aliases not in the install: " + ", ".join(self.stats["missingVoice"][:20]))
        if self.unsupported:
            log(f"sounds left out ({len(self.unsupported)}): " +
                ", ".join(f"{k} ({v})" for k, v in sorted(self.unsupported.items())[:8]))
        return self.stats

    def detail_atlas(self, rects, aw, ah):
        """CNS1: normal + specular maps of the atlas cells at half resolution (waw_gfx.model_detail_atlas)."""
        def read(name, w, h):
            k = (name or "").lower()
            if k not in self.iwi:
                return None
            try:
                b = waw_tex.read_iwi(self.iwi, k)
                _, sw, sh, rgba = waw_tex.decode_mip(b, waw_tex.level_for(waw_iwd.iwi_header(b), max(w, h)))
            except Exception as ex:      # noqa: BLE001 - a broken detail map only leaves that cell flat
                log(f"detail map {name}: {ex}")
                return None
            if (sw, sh) != (w, h):
                out = bytearray(w * h * 4)
                for y in range(h):
                    for x in range(w):
                        q = 4 * ((y * sh // h) * sw + x * sw // w)
                        out[4 * (y * w + x):4 * (y * w + x) + 4] = rgba[q:q + 4]
                rgba = out
            return rgba
        dw, dh, levels, nn, ns = waw_gfx.model_detail_atlas(read, self.textures, rects, aw, ah, self.detail_src)
        log(f"detail atlas {dw}x{dh}: {nn} normal / {ns} specular maps of {len(rects)} textures")
        return {"w": dw, "h": dh, "levels": levels, "normals": nn, "speculars": ns}

    def find_models(self, want):
        """xmodels by name from the localized MP zones of the install (localized_mp_dome first), then common_mp ->
        {name: (model dict, raw zone XModel)}; names not found are missing from the result."""
        found = {}
        cands = [os.path.join(self.zone_dir, "localized_mp_dome.ff")]
        cands += sorted(p for p in glob.glob(os.path.join(self.zone_dir, "localized_mp_*.ff")) if p not in cands)
        cands.append(os.path.join(self.zone_dir, "common_mp.ff"))
        for p in cands:
            if all(a in found for a in want):
                break
            if not os.path.isfile(p):
                continue
            w = self.zw if p.endswith(os.sep + "common_mp.ff") else open_walker(p)
            for a in want:
                raw = w.by_name.get(("XModel", a)) or w.by_name.get(("XModel", "," + a))
                if a not in found and raw is not None:
                    found[a] = (X.model_from_zone(w, a), raw)
        return found

    def find_arms(self):
        """arms models (default rus guard + ger waffen) from the localized MP zones of the install (localized_mp_dome first)."""
        want = list(self.arms_names)
        found = self.find_models(want)
        miss = [a for a in want if a not in found]
        if miss:
            raise FileNotFoundError(f"arms model(s) {', '.join(miss)} not found in {self.zone_dir}")
        return [found[a][0] for a in want]

    def run_zombies(self, out, zmap):
        """The NAZI ZOMBIES pack of one zombie map (docs/zombie_pack.md; models=codwaw.zm_<map>): the nation pack layout (GsvrCodAudio
        loads it in place of the nation pack while a zombie game runs) with
          SAL1  the map zone's zombie sounds (waw_zombies.SOUND_ALIASES: vox, round music, box, perks, power, barriers, power-ups) +
                the common_mp footsteps / landings / pain of the nation pack (the world's footsteps keep working)
          CZAN  the zombie body anims in the CXAN layout (waw_body.build): every variant of the map's zombie character scripts
                (body + head, waw_zombies.rig_variants) as a kind-9 mesh of THIS pack at its bind pose (sold.mesh = its GSM1 mesh),
                waw_zombies.BODY_CLIPS at 15 fps (float16 bone texture), clipF[3] = root speed m/s
          CFX1  the effects (as the nation pack: the weapon pack adopts them when it has none)
          CAUD  {pack: zombies, map, variants [{body, head, verts, mesh}], sections, aliases}
        + the zombie skins in the pack atlas, one placeholder weapon (validate_models wants W > 0), empty CSK1 / WDF1."""
        t0 = time.time()
        plan(zone=10, sounds=45, body=35, write=10)
        zpath = os.path.join(self.zone_dir, zmap + ".ff")
        if not os.path.isfile(zpath):
            raise FileNotFoundError(f"{zmap}.ff not in {self.zone_dir}")
        progress("zone", 0, 3)
        # effects + common sounds from common_mp (same as the nation pack)
        self.dummy_names = ()
        self.fx_extra_zones = [zpath]                  # codwaw-zweap: the zombie weapons' own effects (ray gun flash / impact ...)
        self.fx_roots = ZOMBIE_FX_ROOTS
        _cx, cfx, _d = self.nation_extras() if self.fx_on else (None, None, [])
        self.use_zone(os.path.join(self.zone_dir, "common_mp.ff"))
        eq_recs, eq_meshes = self.equipment()          # codwaw-u8: the gear's world models (EQUIP_WEAPONS)
        want_common = audio_common_aliases()
        for nm in want_common:
            if self.alias(nm) < 0:
                self.alias_missing.append(nm)
        progress("zone", 1, 3)
        self.use_zone(zpath)
        progress("zone", 2, 3)
        raw0 = waw_zombies.rawfiles_of(self.zw.u, self.zw)
        ppatch = os.path.join(self.zone_dir, zmap + "_patch.ff")          # _zombiemode_dogs.gsc of Shi No Numa lives in its _patch.ff
        if os.path.isfile(ppatch):
            try:
                pw = open_walker(ppatch)
                raw0.update(waw_zombies.rawfiles_of(pw.u, pw))
                pw = None
            except Exception as ex:      # noqa: BLE001 - only the dog rules depend on it
                log(f"{zmap}_patch.ff unreadable ({type(ex).__name__}: {ex}): no dog rounds")
        dogs_on = waw_zombies.dog_rules(raw0) is not None           # codwaw-zmaps: hellhounds (Shi No Numa)
        want_z = tuple(waw_zombies.SOUND_ALIASES) + (waw_zombies.DOG_SOUND_ALIASES if dogs_on else ())
        for nm in want_z:
            if self.alias(nm) < 0:
                self.alias_missing.append(nm)
        progress("zone", 3, 3)
        progress("sounds", 1, 1)
        # zombie bodies
        progress("body", 0, 2)
        w = self.zw
        self.iwi = waw_tex.iwi_index(self.main_dir) if self.main_dir and os.path.isdir(self.main_dir) else {}
        raw = waw_zombies.rawfiles_of(w.u, w)
        have = lambda n: ("XModel", n) in w.by_name or ("XModel", "," + n) in w.by_name   # noqa: E731
        pairs = waw_zombies.rig_variants(raw, have)
        place = {"kind": K_P, "wid": 1, "texkeys": [None] * 3, "st": [(0.0, 0.0)] * 3, "idx": [0, 1, 2],
                 "poses": [([(0.0, 0.0, 0.0), (0.001, 0.0, 0.0), (0.0, 0.001, 0.0)], [(0.0, 0.0, 1.0)] * 3)]}
        self.meshes = [place]
        self.soldiers = []
        models = {}
        variants = []
        for bn, hn in pairs:
            for n in (bn, hn):
                if n not in models:
                    try:
                        models[n] = X.model_from_zone(w, n) if have(n) else None
                    except (KeyError, ValueError) as ex:
                        log(f"zombie model {n}: {ex}")
                        models[n] = None
            body, head = models.get(bn), models.get(hn)
            if not body or not head:
                log(f"zombie {bn} + {hn}: not in {zmap}, skipped")
                continue
            rig = waw_body.soldier_rig(body, head)
            world = waw_pose.pose(rig, None)            # the rest pose (as dummies() poses the soldiers: same skinning path)
            mats = skin_mats(world, waw_pose.bind_world(rig))
            surfs = []
            for model, off in rig["models"]:
                for sf in model["lods"][0]["surfs"]:
                    surfs.append((sf,) + skin_surface(sf, mats, off))
            mi = self.add_mesh(K_DUMMY, -1, surfs, ZOMBIE_MAX_PX)
            nv = len(self.meshes[mi]["texkeys"])
            self.soldiers.append({"dummy": len(variants), "mesh": mi, "rig": rig, "world0": world, "vertCount": nv})
            variants.append({"body": bn, "head": hn, "verts": nv, "mesh": mi})
            log(f"zombie {bn} + {hn}: {nv} verts, mesh {mi}")
        # codwaw-zmaps: the hellhounds as soldiers after the 4 zombie variants (their skeleton renamed waw_zombies.DOG_PREFIX + name)
        dog_list = []
        if dogs_on and len(variants) == 4:
            for dn in waw_zombies.dog_models(raw0):
                try:
                    dm = X.model_from_zone(w, dn) if have(dn) else None
                except (KeyError, ValueError) as ex:
                    log(f"dog model {dn}: {ex}")
                    dm = None
                if not dm:
                    log(f"dog {dn}: not in {zmap}, skipped")
                    continue
                dm = dict(dm)
                dm["bones"] = [dict(b, name=waw_zombies.DOG_PREFIX + b["name"]) for b in dm["bones"]]
                rig = waw_pose.build_rig([(dm, None)])
                rig["models"].append(({"name": "", "bones": [], "lods": [{"surfs": []}]}, len(rig["bones"])))   # part_of: all body
                world = waw_pose.pose(rig, None)
                mats = skin_mats(world, waw_pose.bind_world(rig))
                surfs = [(sf,) + skin_surface(sf, mats, 0) for sf in dm["lods"][0]["surfs"]]
                mi = self.add_mesh(K_DUMMY, -1, surfs, ZOMBIE_MAX_PX)
                nv = len(self.meshes[mi]["texkeys"])
                self.soldiers.append({"dummy": len(variants), "mesh": mi, "rig": rig, "world0": world, "vertCount": nv})
                dog_list.append(len(variants))
                variants.append({"body": dn, "head": "", "verts": nv, "mesh": mi, "dog": 1})
                log(f"hellhound {dn}: {nv} verts, mesh {mi}")
        elif dogs_on:
            log(f"hellhounds left out: {len(variants)} zombie variants (the world wants the dogs after exactly 4)")
        progress("body", 1, 2)
        czan = None
        if self.soldiers:
            try:
                czan = waw_body.build(w, self.soldiers, log, clips=waw_zombies.BODY_CLIPS,
                                      root_motion=lambda n: n.startswith(waw_zombies.BODY_ROOT_MOTION),
                                      speeds=lambda an: waw_zombies.root_speed(w.by_name[("XAnimParts", an)]) * waw_zombies.INCH,
                                      bone_prefix=waw_zombies.dog_clip)
            except Exception as ex:      # noqa: BLE001 - a failure only costs the zombie body anims (the world keeps CZRG)
                log(f"zombie body anims: CZAN left out ({type(ex).__name__}: {ex})")
                czan = None
        progress("body", 2, 2)
        # codwaw-zweap: the zombie weapons (full records of the zombie-only box weapons, the box models, the teddy bear, WDF1)
        events = []
        csk = {"texW": TEX_W, "rigs": [], "bones": [], "clips": [], "notes": [], "skins": [], "vbone": _i([]), "vweight": _f([]),
               "tex": _f([])}
        zw_recs, zwdf, zw_list = [], {"rows": [], "cols": [], "val": _f([])}, []
        if self.zombie_weapons_on:
            try:
                self.alias_max_var = ZOMBIE_SOUND_VARIANTS
                zw_recs, zwdf, zw_list = self.zombie_weapons(w, raw, zmap, events, csk)
            except Exception as ex:      # noqa: BLE001 - a failure only costs the zombie weapons (the world keeps the MP twins)
                log(f"zombie weapons left out ({type(ex).__name__}: {ex})")
                zw_recs, zwdf, zw_list, events = [], {"rows": [], "cols": [], "val": _f([])}, [], []
                csk = {"texW": TEX_W, "rigs": [], "bones": [], "clips": [], "notes": [], "skins": [], "vbone": _i([]),
                       "vweight": _f([]), "tex": _f([])}
            finally:
                self.alias_max_var = None
        # codwaw-zmaps: zombie aliases this zone lacks, from the other zombie zones of the install (same alias name only)
        donated, dbytes = {}, {}
        for dz in waw_zombies.ALIAS_DONORS:
            miss = [nm for nm in want_z if self.alias_rows.get(nm.lower(), -1) < 0]
            dpath = os.path.join(self.zone_dir, dz + ".ff")
            if not miss or dz == zmap or not os.path.isfile(dpath):
                continue
            self.use_zone(dpath)
            got = []
            for nm in miss:
                if nm in waw_zombies.DONOR_SKIP:
                    continue
                self.alias_rows.pop(nm.lower(), None)
                n0 = sum(len(s_["samples"]) for s_ in self.sounds)
                if self.alias(nm) >= 0:
                    got.append(nm)
                    dbytes[nm] = (sum(len(s_["samples"]) for s_ in self.sounds) - n0) * 4
            for nm in got:
                while nm in self.alias_missing:
                    self.alias_missing.remove(nm)
            if got:
                donated[dz] = got
                log(f"zombie sounds: {len(got)} aliases {zmap} lacks taken from {dz}.ff (same names, "
                    f"{sum(dbytes.get(n, 0) for n in got) / 1e6:.2f} MB)")
                if os.environ.get("CODWAW_DONOR_LOG"):
                    log("  " + ", ".join(f"{n} {dbytes[n] / 1e6:.2f}" for n in sorted(got, key=lambda n: -dbytes[n])))
        self.zw, self.alias_index, self.ls_data = None, {}, {}
        eq_recs, eq_list = self.add_equipment(eq_recs, eq_meshes)
        aw, ah, atlas, rects = pack_atlas(self.textures)
        meshes = []
        for m in self.meshes:
            uv = []
            for tk, (s_, t_) in zip(m["texkeys"], m["st"]):
                if tk is None:
                    uv += [0.0, 0.0]
                    continue
                x, y, ww, hh = rects[tk]
                uv += [(x + s_ * ww) / aw, (y + t_ * hh) / ah]
            meshes.append({"kind": m["kind"], "wid": m["wid"], "idx": m["idx"], "uv": uv,
                           "poses": [([c for p in P for c in p], [c for n in N for c in n]) for P, N in m["poses"]]})
        wpn = {"id": 1, "name": "gsvr_zombies_" + zmap, "meshP": 0, "meshW": -1, "meshV": -1, "sounds": [-1] * 10, "ev0": 0, "nev": 0,
               "flags": 0, "animClass": 0, "wdfRow": -1, "muzzleP": (0.0, 0.0, 0.0), "muzzleV": (0.0, 0.0, 0.0), "reload_s": 0.0,
               "draw_s": 0.0, "grip": (0.0, 0.0, 0.0, 1.0)}
        caud = {"version": 1, "pack": "zombies", "map": zmap, "packRev": PACK_REV, "rateDiv": self.rate_div,
                "surfaces": list(AUDIO_SURFACES), "variants": variants,
                "sections": ["SAL1"] + (["CZAN"] if czan else []) + (["CFX1"] if cfx else []),
                "aliases": [a["name"] for a in self.aliases if a["name"].lower() in {x.lower() for x in want_z}],
                "dogs": dog_list, "donated": donated,
                "equipment": eq_list, "weapons": zw_list}
        pk = {"flags": 1, "atlas": {"w": aw, "h": ah, "mips": MIPS, "data": atlas}, "weapons": [wpn] + eq_recs + zw_recs, "meshes": meshes,
              "sounds": self.sounds, "events": events,
              "chunks": [("CSK1", csk), ("WDF1", zwdf),
                         ("SAL1", {"aliases": self.aliases, "variants": self.variants}), ("CAUD", caud)]
              + ([("CZAN", czan)] if czan else []) + ([("CFX1", cfx)] if cfx else [])
              + ([("CGRP", {"rows": self.grips})] if self.grips else [])}
        progress("write", 0, 1)
        data = encode(pk)
        for fh_ in (512, 256):
            if len(data) <= MAX_PACK or not cfx:
                break
            self.zw = open_walker(os.path.join(self.zone_dir, "common_mp.ff"))
            cfx = self.effects(atlas_max_h=fh_)
            self.zw = None
            pk["chunks"] = [c for c in pk["chunks"] if c[0] != "CFX1"] + ([("CFX1", cfx)] if cfx and cfx["effects"] else [])
            log(f"effect atlas reduced to fit the zombie pack: 2048x{fh_}")
            data = encode(pk)
        validate(data)
        tmp = out + ".part"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, out)
        progress("write", 1, 1)
        nsamp = sum(len(s_["samples"]) for s_ in self.sounds)
        self.stats = {"bytes": len(data), "map": zmap, "aliases": len(self.aliases), "variants": len(self.variants),
                      "sounds": len(self.sounds), "samples": nsamp, "soundBytes": nsamp * 4,
                      "soundSeconds": round(sum(len(s_["samples"]) / s_["rate"] for s_ in self.sounds), 1),
                      "zombieAliases": caud["aliases"],
                      "missingZombie": [m for m in self.alias_missing if m in waw_zombies.SOUND_ALIASES],
                      "unsupportedSounds": len(self.unsupported), "zombies": variants, "atlas": [aw, ah], "atlasBytes": len(atlas),
                      "bodyClips": len([c for c in czan["clips"] if c["frames"]]) if czan else 0,
                      "bodyClipsMissing": [c["xanim"] for c in czan["clips"] if not c["frames"]] if czan else [],
                      "bodyBones": len(czan["bones"]) if czan else 0,
                      "czanBytes": len(waw_body.enc_cxan(czan, lambda s_: (0, 0))) if czan else 0,
                      "speeds": {c["name"]: round(c["speed"], 3) for c in czan["clips"] if c["frames"]} if czan else {},
                      "fxBytes": len(waw_fx.enc_cfx1(cfx)) if cfx else 0, "equipment": eq_list, "weapons": zw_list,
                      "rigs": len(csk["rigs"]), "csk1Bytes": len(enc_csk1(csk, lambda s_: (0, 0))), "wdf1": [len(zwdf["rows"]), len(zwdf["cols"])],
                      "seconds": round(time.time() - t0, 1)}
        log(f"{out}: zombie pack {zmap}: {len(variants)} zombies, CZAN {self.stats['czanBytes'] / 1e6:.2f} MB "
            f"({self.stats['bodyClips']} clips), {len(caud['aliases'])} zombie aliases ({len(self.stats['missingZombie'])} missing), "
            f"{len(self.sounds)} sounds ({nsamp * 4 / 1e6:.2f} MB), atlas {aw}x{ah}, {len(data)} bytes ({len(data) / 1e6:.2f} MB) "
            f"in {self.stats['seconds']} s")
        return self.stats

    def zombie_weapons(self, w, raw, zmap, events, csk):
        """codwaw-zweap (docs/zombie_pack.md "Weapons"): the weapons of the zombie map zone walker w for the zombie pack ->
        (weapon records, WDF1, CAUD list).
          WDF1     one row per level.zombie_weapons weapon (waw_zombies.weapon_rules over the zone + <map>_patch.ff scripts): its SP
                   weapon file with the zone WeaponDef's numbers over it (zombie_weapon_file); the world reads the zombie weapons'
                   numbers there (damage, clip, explosion radius / inner / outer, projectile speed ...)
          full     the box weapons without an MP twin (zombie_weapon_plan: ray_gun, m2_flamethrower_zombie, panzerschrek_zombie): the
                   whole record like a weapon pack's (weapon(): CSK1 view rig on ZOMBIE_ARMS, P / W / V meshes, sounds + notetracks),
                   ids ZOMBIE_WEAPON_WID0.., + the projectile / flame sounds (ZOMBIE_WEAPON_SOUND_KEYS)
          box      every other box weapon: its world model only (meshW, BOX_MAX_PX) for the model floating in the box
          teddy    zombie_teddybear (the joker) at ZOMBIE_TEDDY_WID
        The world maps a record to its zombie weapon by the record's WDF1 row name (= the CZOM weapon name)."""
        patch = os.path.join(self.zone_dir, zmap + "_patch.ff")
        if os.path.isfile(patch):
            try:
                pw = open_walker(patch)
                raw = dict(raw)
                raw.update(waw_zombies.rawfiles_of(pw.u, pw))
                pw = None
            except Exception as ex:      # noqa: BLE001 - the map zone's own scripts are used then
                log(f"{zmap}_patch.ff unreadable ({ex})")
        zdefs = {k[1]: o for k, o in w.by_name.items() if k[0] == "WeaponDef" and isinstance(o, dict)}
        rules = waw_zombies.weapon_rules(raw, zmap, [], waw_zombies.weapon_defs(w))
        full, box = zombie_weapon_plan(rules, lambda n: n in zdefs)
        sp = load_sp_weapon_files(self.main_dir) if self.main_dir and os.path.isdir(self.main_dir) else {}
        files = {}
        for r in rules:
            f = zombie_weapon_file(r["name"], sp, zdefs.get(r["name"]))
            if f:
                files[r["name"]] = f
        self.files = files
        wdf = weapon_table(files, ENUM_KEYS + ZOMBIE_ENUM_KEYS) if files else {"rows": [], "cols": [], "val": _f([])}
        recs, lst = [], []
        # the teddy bear
        have = lambda n: ("XModel", n) in w.by_name or ("XModel", "," + n) in w.by_name    # noqa: E731
        if have("zombie_teddybear"):
            try:
                tm = X.model_from_zone(w, "zombie_teddybear")
                mi = self.add_mesh(K_W, ZOMBIE_TEDDY_WID, [(s_, s_["pos"], s_["nrm"]) for s_ in tm["lods"][0]["surfs"]], BOX_MAX_PX)
                if mi >= 0:
                    recs.append(self.model_record(ZOMBIE_TEDDY_WID, "zombie_teddybear", mi, -1))
                    lst.append({"id": ZOMBIE_TEDDY_WID, "weapon": "zombie_teddybear", "kind": "teddy", "row": -1, "mesh": mi})
            except Exception as ex:      # noqa: BLE001
                log(f"zombie_teddybear: {type(ex).__name__}: {ex}")
        # full records
        arms = []
        for an in ZOMBIE_ARMS:
            if have(an):
                try:
                    arms = [X.model_from_zone(w, an)]
                    break
                except (KeyError, ValueError) as ex:
                    log(f"zombie arms {an}: {ex}")
        nid = ZOMBIE_WEAPON_WID0
        arms_mesh = [None] * len(arms)
        for wn in full if arms else []:
            if nid > MAX_WEAPONS:
                break
            n_ev, n_rig, n_grip = len(events), len(csk["rigs"]), len(self.grips)
            try:
                rec = self.weapon(wn, nid - 1, wdf, arms, arms_mesh, events, csk)
            except Exception as ex:      # noqa: BLE001 - one broken weapon only costs its record (the box leaves it out)
                log(f"zombie weapon {wn}: {type(ex).__name__}: {ex}")
                del events[n_ev:]
                del self.grips[n_grip:]
                if len(csk["rigs"]) > n_rig:
                    raise                # a half-written rig would break CSK1: the caller leaves every zombie weapon out
                continue
            for k in ZOMBIE_WEAPON_SOUND_KEYS:
                v = files.get(wn, {}).get(k)
                if isinstance(v, str) and v:
                    self.alias(v)
            recs.append(rec)
            lst.append({"id": nid, "weapon": wn, "kind": "full", "row": rec["wdfRow"], "mesh": rec["meshW"],
                        "type": files.get(wn, {}).get("weaponType", "")})
            nid += 1
        if full and not arms:
            log(f"zombie weapons: no arms model ({', '.join(ZOMBIE_ARMS)}) in {zmap}: {', '.join(full)} left out")
        # box models
        done = {x["weapon"] for x in lst}
        for wn in full + box:
            if wn in done or nid > MAX_WEAPONS:
                continue
            try:
                info = waw_export.weapon_info(w, zdefs[wn])
                if not info["worldModel"]:
                    continue
                world = X.model_from_zone(w, info["worldModel"])
                hid = set(waw_export.hidden_surfaces(world, set(info["hideTags"])))
                mi = self.add_mesh(K_W, nid, [(s_, s_["pos"], s_["nrm"]) for i, s_ in enumerate(world["lods"][0]["surfs"]) if i not in hid],
                                   BOX_MAX_PX)
            except Exception as ex:      # noqa: BLE001 - one broken model only costs its box picture (the world shows the name)
                log(f"box model {wn}: {type(ex).__name__}: {ex}")
                continue
            if mi < 0:
                continue
            row = wdf["rows"].index(wn) if wn in wdf["rows"] else -1
            recs.append(self.model_record(nid, wn, mi, row))
            lst.append({"id": nid, "weapon": wn, "kind": "box", "row": row, "mesh": mi})
            nid += 1
        log(f"zombie weapons: WDF1 {len(wdf['rows'])} rows, full {', '.join(x['weapon'] for x in lst if x['kind'] == 'full') or 'none'}, "
            f"{sum(1 for x in lst if x['kind'] == 'box')} box models{', teddy' if any(x['kind'] == 'teddy' for x in lst) else ''}")
        return recs, wdf, lst

    @staticmethod
    def model_record(wid, name, mesh_w, row):
        """a world-model-only weapon record (box model / teddy bear / equipment)"""
        return {"id": wid, "name": name, "meshP": -1, "meshW": mesh_w, "meshV": -1, "sounds": [-1] * 10, "ev0": 0, "nev": 0, "flags": 0,
                "animClass": 0, "wdfRow": row, "muzzleP": (0.0, 0.0, 0.0), "muzzleV": (0.0, 0.0, 0.0), "reload_s": 0.0, "draw_s": 0.0,
                "grip": (0.0, 0.0, 0.0, 1.0)}

    def dummies(self):
        """CDUM: the MP soldier models (body + head) posed at frame 0 of DUMMY_ANIM as kind-9 meshes + their hit boxes
        (XBoneInfo bounds of every bone with a partClassification). Missing models are skipped (logged)."""
        want = sorted({n for b, h, _t in self.dummy_names for n in (b, h)})
        found = self.find_models(want)
        anim = None
        if ("XAnimParts", DUMMY_ANIM) in self.zw.by_name:
            anim = waw_xanim.decode(self.zw, DUMMY_ANIM)
        out = {"dummies": [], "boxes": []}
        for body_n, head_n, team in self.dummy_names:
            if body_n not in found or head_n not in found:
                log(f"dummy {body_n} + {head_n}: not in the zones, skipped")
                continue
            (body, braw), (head, hraw) = found[body_n], found[head_n]
            rig = waw_pose.build_rig([(body, None), (head, head["bones"][0]["name"])])
            world = waw_pose.pose(rig, waw_xanim.sample(anim, 0) if anim else None)
            mats = skin_mats(world, waw_pose.bind_world(rig))
            surfs = []
            for model, off in rig["models"]:
                for sf in model["lods"][0]["surfs"]:
                    surfs.append((sf,) + skin_surface(sf, mats, off))
            mi = self.add_mesh(K_DUMMY, -1, surfs, DUMMY_MAX_PX)
            P = self.meshes[mi]["poses"][0][0]
            lo = tuple(min(p[k] for p in P) for k in range(3))
            hi = tuple(max(p[k] for p in P) for k in range(3))
            eb = rig["byname"].get("tag_eye")
            eye = u_pos(world[eb][1])[1] if eb is not None else hi[1] * 0.93
            d = {"mesh": mi, "boxFirst": len(out["boxes"]), "boxCount": 0, "body": body_n, "head": head_n, "team": team,
                 "mins": lo, "maxs": hi, "eye": eye}
            for (model, off), raw in zip(rig["models"], (braw, hraw)):
                pc = raw.get("partClassification")
                bi = raw.get("boneInfo")
                pcv = pc.values() if isinstance(pc, waw_zone.Blob) else (pc or [])
                biv = bi.values() if isinstance(bi, waw_zone.Blob) else (bi or [])
                for b, (cls, inf) in enumerate(zip(pcv, biv)):
                    if not cls or not inf or float(inf.get("radiusSquared") or 0.0) <= 0.0:
                        continue
                    blo, bhi = inf["bounds"][0]["v"], inf["bounds"][1]["v"]
                    cl = tuple((blo[k] + bhi[k]) * 0.5 for k in range(3))
                    hw = tuple((bhi[k] - blo[k]) * 0.5 for k in range(3))
                    q, t = world[off + b]
                    r = X.qrot(X.qnorm(q), cl)
                    out["boxes"].append({"loc": int(cls), "bone": model["bones"][b]["name"], "dummy": len(out["dummies"]),
                                         "c": u_pos((t[0] + r[0], t[1] + r[1], t[2] + r[2])),
                                         # box local axes under the reflection: WaW local (x, y, z) -> Unity local (-y, z, x)
                                         "h": (abs(hw[1]) * INCH, abs(hw[2]) * INCH, abs(hw[0]) * INCH), "q": u_quat(q)})
                    d["boxCount"] += 1
            log(f"dummy {body_n} + {head_n}: {len(P)} verts, {d['boxCount']} hit boxes, height {hi[1] - lo[1]:.2f} m, "
                f"eye {eye:.2f} m{'' if anim else ' (bind pose: ' + DUMMY_ANIM + ' not in common_mp)'}")
            out["dummies"].append(d)
            self.soldiers.append({"dummy": len(out["dummies"]) - 1, "mesh": mi, "rig": rig, "world0": world, "vertCount": len(P)})
        return out

    def effects(self, atlas_max_h=1024):
        """CFX1 (tools/waw_fx.py): the zones' FX (impact table, every MP WeaponDef's flash / explosion effect, EXTRA_ROOTS) with the
        install's images in one DXT5 atlas. A failure only costs the effects (the world keeps its own simple ones)."""
        try:
            ws = [self.zw]
            for z in waw_fx.ZONES:
                if z == "common_mp.ff":
                    continue
                pth = os.path.join(self.zone_dir, z)
                if os.path.isfile(pth):
                    ws.insert(0 if z.startswith("localized_code") else len(ws), fx_subset(open_walker(pth)))
            if self.fx_zone is not None:
                ws.append(self.fx_zone)
            ws += list(getattr(self, "fx_more", ()))           # codwaw-zweap: the zombie map zone (its weapons' flashes / explosions)
            b = waw_fx.FxBuilder(ws, self.iwi, log=log, blood_images=self.fx_blood_images, atlas_max_h=atlas_max_h)
            table = next((o for w in ws for (tn, _n), o in w.by_name.items() if tn == "FxImpactTable" and isinstance(o, dict)), None)
            weapons = [o for w in ws for (tn, _n), o in w.by_name.items() if tn == "WeaponDef" and isinstance(o, dict)]
            obj = b.build(table, weapons, extra=tuple(waw_fx.EXTRA_ROOTS) + tuple(getattr(self, "fx_roots", ())))
            self.stats_fx = b.stats
            log(f"effects: {b.stats['effects']} effects, {b.stats['elems']} elems ({b.stats['particleElems']} particle), "
                f"{b.stats['materials']} materials, atlas {b.stats['atlas'][0]}x{b.stats['atlas'][1]}, skipped {b.stats['skipped']}")
            return obj
        except Exception as ex:          # noqa: BLE001
            log(f"effects: CFX1 left out ({type(ex).__name__}: {ex})")
            return None

    def vehicles(self):
        """CVEH: the MP tanks (DEFAULT_VEHICLES) from the first map zone of VEHICLE_ZONES that has the xmodel + vehicles/<type> rawfile:
        LOD0 at the bind pose split into hull / turret / barrel meshes (kinds 10 / 11 / 12) by the bone of each vertex (tag_barrel subtree,
        tag_turret subtree, rest), every bone's bind position as a tag, every VEHICLEFILE key. Vehicles not found are skipped (logged)."""
        out = {"vehicles": [], "tags": [], "keys": []}
        todo = list(self.vehicle_names)
        for zn in VEHICLE_ZONES:
            if not todo:
                break
            path = os.path.join(self.zone_dir, zn + ".ff")
            if not os.path.isfile(path):
                continue
            w = open_walker(path)
            for vt, mn in list(todo):
                raw = w.by_name.get(("XModel", mn)) or w.by_name.get(("XModel", "," + mn))
                vf = w.by_name.get(("RawFile", "vehicles/" + vt))
                if raw is None or vf is None:
                    continue
                buf = vf.get("buffer") if isinstance(vf, dict) else None
                data = w.u[buf.pos:buf.pos + buf.count] if isinstance(buf, waw_zone.Blob) and buf.pos is not None else b""
                try:
                    kv = vehiclefile(bytes(data))
                except ValueError as ex:
                    log(f"vehicle {vt}: vehicles/{vt} in {zn}: {ex}")
                    continue
                self.vehicle(out, vt, X.model_from_zone(w, mn), kv, zn)
                todo.remove((vt, mn))
            del w
        for vt, mn in todo:
            log(f"vehicle {vt} ({mn}): not in the map zones {', '.join(VEHICLE_ZONES)}, skipped")
        return out

    def vehicle(self, out, vt, model, kv, zn):
        bones = model["bones"]
        part = []                       # 0 hull, 1 turret, 2 barrel per bone
        for b in bones:
            k, j = 0, len(part)
            while j >= 0:
                nm = bones[j]["name"]
                if nm == "tag_barrel":
                    k = 2
                    break
                if nm == "tag_turret":
                    k = max(k, 1)
                j = bones[j]["parent"]
            part.append(k)
        rig = waw_pose.build_rig([(model, None)])
        world = waw_pose.pose(rig, None)
        mats = skin_mats(world, waw_pose.bind_world(rig))
        surfs = ([], [], [])
        for sf in model["lods"][0]["surfs"]:
            P, N = skin_surface(sf, mats, 0)
            vp = [part[max(wl, key=lambda x: x[1])[0]] if wl else 0 for wl in sf["weights"]]
            for k in range(3):
                tris = [t for t in sf["tris"] if sorted((vp[t[0]], vp[t[1]], vp[t[2]]))[1] == k]
                if not tris:
                    continue
                used = sorted({i for t in tris for i in t})
                re_ = {o: n for n, o in enumerate(used)}
                sub = dict(sf)
                sub["tris"] = [(re_[a], re_[b], re_[c]) for a, b, c in tris]
                sub["uv"] = [sf["uv"][i] for i in used]
                surfs[k].append((sub, [P[i] for i in used], [N[i] for i in used]))
        mi = [self.add_mesh(K_VEH_HULL + k, -1, surfs[k], VEHICLE_MAX_PX) if surfs[k] else -1 for k in range(3)]
        pts = [p for k in range(3) if mi[k] >= 0 for p in self.meshes[mi[k]]["poses"][0][0]]
        lo = tuple(min(p[k] for p in pts) for k in range(3)) if pts else (0.0, 0.0, 0.0)
        hi = tuple(max(p[k] for p in pts) for k in range(3)) if pts else (0.0, 0.0, 0.0)
        v = len(out["vehicles"])
        tf = len(out["tags"])
        for bi, b in enumerate(bones):
            out["tags"].append({"vehicle": v, "name": b["name"], "parent": tf + b["parent"] if b["parent"] >= 0 else -1,
                                "pos": u_pos(world[bi][1])})
        kf = len(out["keys"])
        for k, val in kv:
            out["keys"].append({"vehicle": v, "key": k, "str": val, "num": num_or_nan(val)})
        out["vehicles"].append({"hull": mi[0], "turret": mi[1], "barrel": mi[2], "tagFirst": tf, "tagCount": len(bones), "keyFirst": kf,
                                "keyCount": len(kv), "type": vt, "model": model["name"], "mins": lo, "maxs": hi})
        nv = [len(self.meshes[m]["poses"][0][0]) if m >= 0 else 0 for m in mi]
        log(f"vehicle {vt} ({model['name']}, {zn}): hull / turret / barrel {nv[0]} / {nv[1]} / {nv[2]} verts, {len(bones)} tags, "
            f"{len(kv)} VEHICLEFILE keys, {hi[2] - lo[2]:.2f} x {hi[0] - lo[0]:.2f} x {hi[1] - lo[1]:.2f} m")

    def weapon(self, wn, wi, wdf, arms, arms_mesh, events, csk):
        zw = self.zw
        wd = zw.by_name.get(("WeaponDef", wn))
        if wd is None:
            raise KeyError(f"weapon {wn} not in common_mp")
        info = waw_export.weapon_info(zw, wd)
        hide = set(info["hideTags"])
        gun = X.model_from_zone(zw, info["viewModel"])
        world = X.model_from_zone(zw, info["worldModel"]) if info["worldModel"] else None
        hid_g = set(waw_export.hidden_surfaces(gun, hide))
        wdf_row = wdf["rows"].index(wn) if wn in wdf["rows"] else -1
        wid = wi + 1
        gsurfs = [s for i, s in enumerate(gun["lods"][0]["surfs"]) if i not in hid_g]
        meshW = -1
        if world:
            hid_w = set(waw_export.hidden_surfaces(world, hide))
            meshW = self.add_mesh(K_W, wid, [(s, s["pos"], s["nrm"]) for i, s in enumerate(world["lods"][0]["surfs"])
                                             if i not in hid_w])
        gbn = {b["name"]: i for i, b in enumerate(gun["bones"])}
        # anims (decoded once, shared by the rigs of every arms model)
        anims, slot_anim = {}, {}
        for slot, an in info["anims"].items():
            if slot not in SLOT_OF or ("XAnimParts", an) not in zw.by_name:
                continue
            if an not in anims:
                anims[an] = waw_xanim.decode(zw, an)
            slot_anim[SLOT_OF[slot]] = an
        ntmap = {k.lower(): v for k, v in info["notetrackSoundMap"].items()}

        def note_alias(n):
            a = ntmap.get(n.lower(), n)
            return self.alias(a) if a else -1

        sounds_by_field = {k: self.alias(v) for k, v in info["sounds"].items()}
        if (getattr(self, "files", {}).get(wn) or {}).get("weaponType") == "grenade":
            for a in GRENADE_ALIASES:
                self.alias(a)
            for k in ("pullbackSoundPlayer", "bounceSound", "projExplosionSound", "projDudSound"):
                v = self.files[wn].get(k)
                if isinstance(v, str) and v:
                    self.alias(v)
        clip_notes = {}
        for an, a in anims.items():
            notes = []
            for n, t in a["notes"]:
                sec = t * a["duration"]
                notes.append((n, sec, note_alias(n) if n != "end" else -1))
            clip_notes[an] = notes
        # rigs: one per arms model; the first one also gives the GSM1 V mesh
        meshV, muzzleV = -1, (0.0, 0.0, 0.0)
        gun_skin_mesh = None
        for ai, am in enumerate(arms):
            rig = waw_pose.build_rig([(am, None), (gun, "tag_weapon")])
            bind = waw_pose.bind_world(rig)
            na = len(am["bones"])
            r = {"weapon": wi, "arms": ai, "boneFirst": len(csk["bones"]), "boneCount": len(rig["bones"]),
                 "clipFirst": len(csk["clips"]), "clipCount": 0, "armsName": am["name"],
                 "tags": [rig["byname"].get(t, -1) for t in ("tag_flash", "j_gun", "tag_brass", "tag_view")],
                 "slots": [-1] * NUM_SLOTS}
            if len(rig["bones"]) > 255:
                raise ValueError("rig has more than 255 bones")
            hidden_bones = set()
            for bi, b in enumerate(rig["bones"]):
                p, chain = bi, []
                while p >= 0:
                    chain.append(rig["bones"][p]["name"])
                    p = rig["bones"][p]["parent"]
                if bi >= na and any(c in hide for c in chain):
                    hidden_bones.add(bi)
                bq, bt = bind[bi]
                csk["bones"].append({"parent": b["parent"], "name": b["name"],
                                     "flags": (1 if bi < na else 2) | (4 if bi in hidden_bones else 0),
                                     "q": u_quat(bq), "t": u_pos(bt)})
            clip_of = {}
            for an, a in anims.items():
                frames = waw_xanim.bake(a, FPS) if a["framerate"] else [waw_xanim.sample(a, 0)]
                c = {"rig": len(csk["rigs"]), "frames": len(frames), "texelFirst": len(csk["tex"]) // 4,
                     "noteFirst": len(csk["notes"]), "noteCount": 0, "name": a["name"], "flags": 1 if a["loop"] else 0,
                     "fps": FPS, "seconds": a["duration"], "srcFps": a["framerate"]}
                for fr in frames:
                    for q, t in waw_pose.pose(rig, fr):
                        uq, ut = u_quat(q), u_pos(t)
                        csk["tex"].extend(uq)
                        csk["tex"].extend((ut[0], ut[1], ut[2], 0.0))
                for n, sec, arow in clip_notes[an]:
                    csk["notes"].append({"clip": len(csk["clips"]), "alias": arow, "name": n, "seconds": sec,
                                         "frame": sec * FPS})
                    c["noteCount"] += 1
                clip_of[an] = len(csk["clips"])
                csk["clips"].append(c)
                r["clipCount"] += 1
            for sl, an in slot_anim.items():
                r["slots"][sl] = clip_of[an]
            # skinned meshes: arms part once per arms model, the gun part once per weapon (both bind pose)
            if arms_mesh[ai] is None:
                arms_mesh[ai] = self.add_mesh(K_SKIN_ARMS, -1, [(s, s["pos"], s["nrm"]) for s in am["lods"][0]["surfs"]])
            if gun_skin_mesh is None:
                gun_skin_mesh = self.add_mesh(K_SKIN_GUN, wid, [(s, s["pos"], s["nrm"]) for s in gsurfs])
            for mesh, surfs, off in ((arms_mesh[ai], am["lods"][0]["surfs"], 0), (gun_skin_mesh, gsurfs, na)):
                vf = len(csk["vbone"])
                for s in surfs:
                    for wl in s["weights"]:
                        wl = sorted(wl, key=lambda x: -x[1])[:4]
                        tot = sum(x[1] for x in wl) or 1.0
                        bs = [off + b for b, _ in wl] + [0] * (4 - len(wl))
                        ws = [x[1] / tot for x in wl] + [0.0] * (4 - len(wl))
                        csk["vbone"].append(bs[0] | bs[1] << 8 | bs[2] << 16 | bs[3] << 24)
                        csk["vweight"].extend(ws)
                csk["skins"].append({"mesh": mesh, "rig": len(csk["rigs"]), "vertFirst": vf,
                                     "vertCount": len(csk["vbone"]) - vf})
            csk["rigs"].append(r)
            if ai == 0:
                meshV, muzzleV, idle = self.view_mesh(rig, am, gun, gsurfs, wid, anims, slot_anim, clip_notes)
                alt = [(k, end_pose(rig, anims[slot_anim[SLOT_OF[k]]])) for k in GRIP_ALT_SLOTS
                       if SLOT_OF.get(k) in slot_anim and slot_anim[SLOT_OF[k]] in anims]
                meshP, muzzleP = self.held_mesh(rig, na, gun, gsurfs, wid, idle, wn, alt_poses=alt)
        # weapon record
        reload_an, raise_an, fire_an = (slot_anim.get(SLOT_OF[k]) for k in ("reload", "raise", "fire"))
        reload_sounds = [self.first_sound(r) for _n, _s, r in clip_notes.get(reload_an, []) if r >= 0]
        reload_sounds = [s for s in reload_sounds if s >= 0][:3]
        rech = [self.first_sound(r) for _n, _s, r in clip_notes.get(slot_anim.get(SLOT_OF["rechamber"]), []) if r >= 0]
        fs = lambda k: self.first_sound(sounds_by_field.get(k, -1))     # noqa: E731
        kinds = [fs("fireSoundPlayer"), fs("fireLastSoundPlayer"), fs("emptyFireSoundPlayer"), fs("raiseSoundPlayer")]
        kinds += (reload_sounds + [-1, -1, -1])[:3]
        kinds += [next((s for s in rech if s >= 0), -1), fs("meleeSwipeSoundPlayer"), fs("meleeHitSound")]
        ev0 = len(events)
        for code, an in ((0, reload_an), (1, raise_an), (2, fire_an)):
            for _n, sec, r in clip_notes.get(an, []):
                snd = self.first_sound(r)
                if snd >= 0:
                    events.append((code, int(round(sec * 1000)), snd, int(round(sec * FPS))))
        sec_of = lambda an: anims[an]["duration"] if an in anims else 0.0      # noqa: E731
        log(f"{wn}: P {len(self.meshes[meshP]['texkeys']) if meshP >= 0 else 0} v, V {len(self.meshes[meshV]['texkeys'])} v "
            f"x {len(self.meshes[meshV]['poses'])} poses, {len(anims)} clips x {len(arms)} rigs, hidden surfaces {sorted(hid_g)}")
        return {"id": wid, "wdfRow": wdf_row, "meshP": meshP, "meshW": meshW, "meshV": meshV, "sounds": kinds, "ev0": ev0,
                "nev": len(events) - ev0, "name": wn, "flags": (1 if "tag_flash" in gbn else 0) | 2,
                "animClass": -1, "muzzleP": muzzleP, "muzzleV": muzzleV, "reload_s": sec_of(reload_an),
                "draw_s": sec_of(raise_an), "grip": (0.0, 0.0, 0.0, 1.0)}

    def view_mesh(self, rig, am, gun, gsurfs, wid, anims, slot_anim, clip_notes):
        """GSM1 kind-2 V mesh: arms + gun, 4 poses (idle, fire frame 1, reload first / last sound note)."""
        bind = waw_pose.bind_world(rig)
        na = len(am["bones"])
        parts = [(s, 0) for s in am["lods"][0]["surfs"]] + [(s, na) for s in gsurfs]

        def at(an, sec):
            if an is None or an not in anims:
                return waw_pose.pose(rig, None)
            a = anims[an]
            f = min(a["numframes"], sec * a["framerate"]) if a["framerate"] else 0
            return waw_pose.pose(rig, waw_xanim.sample(a, f))

        rel = slot_anim.get(SLOT_OF["reload"])
        snd = [sec for _n, sec, r in clip_notes.get(rel, []) if r >= 0]
        rdur = anims[rel]["duration"] if rel in anims else 0.0
        poses = [at(slot_anim.get(SLOT_OF["idle"]), 0.0), at(slot_anim.get(SLOT_OF["fire"]), 1.0 / FPS),
                 at(rel, snd[0] if snd else rdur * 0.35), at(rel, snd[-1] if snd else rdur * 0.7)]
        mi = -1
        for k, world in enumerate(poses[:max(1, self.view_poses)]):     # zombie weapons pack: 1 (the world never draws V poses 1-3)
            mats = skin_mats(world, bind)
            surfs = [(s,) + skin_surface(s, mats, off) for s, off in parts]
            if k == 0:
                mi = self.add_mesh(K_V, wid, surfs)
            else:
                self.add_pose(mi, surfs)
        fl = rig["byname"].get("tag_flash")
        muzzle = u_pos(poses[0][fl][1]) if fl is not None else (0.0, 0.0, 0.0)
        return mi, muzzle, poses[0]

    def held_mesh(self, rig, na, gun, gsurfs, wid, idle, wn, park=8.0, alt_poses=None):
        """GSM1 kind-0 P mesh (VR held gun): gun only, posed like the idle frame, in the j_gun frame (origin j_gun, barrel
        +Z). Parts the idle pose parks away from the gun (the Kar98k stripper clip waits 37 in to the left, outside the view)
        are left out: a surface whose centre is more than `park` inches outside the box of the j_gun-only surfaces.
        codwaw-gripfit: also the GRIP FRAME of the gun (tools/waw_grip.py, CGRP chunk) from the idle pose's hands -> self.grips."""
        rel, keep, dropped = held_pose(rig, na, gsurfs, idle, park)
        if dropped:
            log(f"{wn}: P mesh leaves out {len(dropped)} parked surface(s) ({', '.join(sorted(set(map(str, dropped))))})")
        fl = rig["byname"].get("tag_flash")
        muzzle = u_pos(rel[fl][1]) if fl is not None else (0.0, 0.0, 0.0)
        tris = grip_tris(keep)
        sets = [("idle", grip_bones(rig, rel))] + [(lb, grip_bones(rig, pose_rel(rig, na, p))) for lb, p in (alt_poses or [])]
        g = waw_grip.derive(sets, tris, (getattr(self, "files", None) or {}).get(wn))
        if g is not None:
            self.grips.append(dict(g, wid=wid))
            bad = waw_grip.sanity(g, tris)
            log(f"{wn}: grip {waw_grip.fmt(g['grip'])} cm [{g['pose']}], fwd ({g['fwd'][0]:+.3f}, {g['fwd'][1]:+.3f}, {g['fwd'][2]:+.3f}), "
                f"fore {waw_grip.fmt(g['fore']) if g['fore'] is not None else '-'}, old hold off by {waw_grip.legacy_error(g) * 100:.1f} cm"
                + ("" if not bad else ", NOT SANE: " + "; ".join(bad)))
        else:
            log(f"{wn}: no grip frame (no pose holds the gun, the class template misses it) - the world keeps its default hold")
        return self.add_mesh(K_P, wid, keep), muzzle


def pose_rel(rig, na, pose):
    """A rig pose relative to j_gun: per rig bone (q, t), WaW axes, inches (the P mesh frame before the Unity axis swap)."""
    jg = rig["byname"]["j_gun"] if "j_gun" in rig["byname"] else na
    iq = X.qconj(X.qnorm(pose[jg][0]))
    it = pose[jg][1]
    rel = []
    for q, t in pose:
        d = (t[0] - it[0], t[1] - it[1], t[2] - it[2])
        rel.append((X.qnorm(X.qmul(iq, q)), X.qrot(iq, d)))
    return rel


def grip_bones(rig, rel):
    """name -> (pos, xdir, zdir) in the P frame (Unity axes, m) for tools/waw_grip.py."""
    return waw_grip.bones_from_rel(rig, rel, u_pos, u_dir, X.qrot)


def grip_tris(keep):
    """The kept held-mesh surfaces as Unity-axes triangles [(a, b, c)] (P frame, m)."""
    out = []
    for s, P, _N in keep:
        pu = [u_pos(p) for p in P]
        out.extend((pu[a], pu[b], pu[c]) for a, b, c in s["tris"])
    return out


def end_pose(rig, a):
    """The last frame of a decoded xanim (the pullout's end = the gun raised in the hands)."""
    return waw_pose.pose(rig, waw_xanim.sample(a, a["numframes"]) if a["framerate"] else waw_xanim.sample(a, 0))


def grip_of_view(zw, am, gun, gsurfs, anim_names, wfile=None):
    """Offline (tools/waw_grip.py table, tests): the grip frame of one view model with arms model am -> (grip dict or None, kept
    surfaces, P-frame triangles). Same candidate poses as Builder.weapon: idle frame 0, then the raise / first raise end frames."""
    rig = waw_pose.build_rig([(am, None), (gun, "tag_weapon")])
    na = len(am["bones"])
    dec = {}

    def anim(key):
        an = anim_names.get(key)
        if not an or ("XAnimParts", an) not in zw.by_name:
            return None
        if an not in dec:
            dec[an] = waw_xanim.decode(zw, an)
        return dec[an]
    ai = anim("idle")
    idle = waw_pose.pose(rig, waw_xanim.sample(ai, 0)) if ai else waw_pose.pose(rig, None)
    rel, keep, _dropped = held_pose(rig, na, gsurfs, idle)
    tris = grip_tris(keep)
    sets = [("idle", grip_bones(rig, rel))]
    for key in GRIP_ALT_SLOTS:
        a = anim(key)
        if a:
            sets.append((key, grip_bones(rig, pose_rel(rig, na, end_pose(rig, a)))))
    return waw_grip.derive(sets, tris, wfile), keep, tris


GRIP_ALT_SLOTS = ("raise", "first_raise")     # codwaw-gripfit: poses tried after idle when the idle hand is off the gun


def held_pose(rig, na, gsurfs, idle, park=8.0):
    """The idle pose relative to j_gun (rel: per rig bone (q, t), WaW axes, inches) + the gun surfaces posed in that frame, split into
    kept [(s, P, N)] and dropped (texture names of parked parts, see Builder.held_mesh)."""
    bind = waw_pose.bind_world(rig)
    rel = pose_rel(rig, na, idle)
    mats = skin_mats(rel, bind)
    posed = [(s,) + skin_surface(s, mats, na) for s in gsurfs]
    core = [p for s, P, _N in posed if {b for wl in s["weights"] for b, _ in wl} <= {0} for p in P]
    lo = [min(p[k] for p in core) for k in range(3)] if core else None
    hi = [max(p[k] for p in core) for k in range(3)] if core else None
    keep, dropped = [], []
    for s, P, N in posed:
        c = [sum(p[k] for p in P) / len(P) for k in range(3)]
        out = max(max(lo[k] - c[k], c[k] - hi[k], 0.0) for k in range(3)) if core else 0.0
        if out > park:
            dropped.append(s["images"].get("TS_COLOR_MAP"))
        else:
            keep.append((s, P, N))
    return rel, keep, dropped


# ───────────────────────────── CLI ─────────────────────────────
def summarize(pk):
    csk, sal, wdf, hud = (chunk(pk, t) for t in ("CSK1", "SAL1", "WDF1", "CHUD"))
    out = {"weapons": [{k: w[k] for k in ("id", "name", "meshP", "meshW", "meshV", "sounds", "nev", "reload_s", "draw_s")}
                       for w in pk["weapons"]],
           "meshes": [{"kind": m["kind"], "wid": m["wid"], "verts": len(m["uv"]) // 2, "tris": len(m["idx"]) // 3,
                       "poses": len(m["poses"])} for m in pk["meshes"]],
           "sounds": len(pk["sounds"]), "samples": sum(len(s["samples"]) for s in pk["sounds"]),
           "events": len(pk["events"]), "atlas": [pk["atlas"]["w"], pk["atlas"]["h"], pk["atlas"]["mips"]],
           "chunks": [t for t, _ in pk["chunks"]]}
    if csk:
        out["rigs"] = [{"weapon": r["weapon"], "arms": r["armsName"], "bones": r["boneCount"],
                        "clips": {csk["clips"][c]["name"]: csk["clips"][c]["frames"]
                                  for c in range(r["clipFirst"], r["clipFirst"] + r["clipCount"])}}
                       for r in csk["rigs"]]
    if sal:
        out["aliases"] = len(sal["aliases"])
        out["variants"] = len(sal["variants"])
    if wdf:
        out["wdf1"] = [len(wdf["rows"]), len(wdf["cols"])]
    if hud:
        out["hud"] = [(im["name"], im["w"], im["h"]) for im in hud["images"]]
    caud = chunk(pk, "CAUD")
    if caud:
        out["audio"] = caud
    cdum = chunk(pk, "CDUM")
    if cdum:
        out["dummies"] = [{"body": d["body"], "head": d["head"], "team": d["team"], "boxes": d["boxCount"],
                           "height": round(d["maxs"][1] - d["mins"][1], 3), "eye": round(d["eye"], 3)} for d in cdum["dummies"]]
    cfx = chunk(pk, "CFX1")
    if cfx:
        out["fx"] = waw_fx.summary(cfx)
    cxan = chunk(pk, "CXAN")
    if cxan:
        out["body"] = {"soldiers": [[sd["dummy"], sd["mesh"], sd["vertCount"]] for sd in cxan["soldiers"]], "bones": len(cxan["bones"]),
                       "clips": len([c for c in cxan["clips"] if c["frames"]]), "texels": len(cxan["tex"]) // 4}
    cmph = chunk(pk, "CMPH")
    if cmph:
        ks = [k for k, _ in cmph["strings"]]
        out["mphud"] = {"images": len(cmph["images"]), "kills": len([k for k in ks if k.startswith("kill/")]),
                        "special": [k[5:] for k in ks if k.startswith("kmat/")], "hardpoints": [k[3:] for k in ks if k.startswith("hp/")],
                        "ranks": len([k for k in ks if k.startswith("rank/")]), "challenges": len([k for k in ks if k.startswith("ch/")]),
                        "texts": [k[4:] for k in ks if k.startswith("loc/")]}
    cveh = chunk(pk, "CVEH")
    if cveh:
        out["vehicles"] = [{"type": v["type"], "model": v["model"], "meshes": [v["hull"], v["turret"], v["barrel"]], "tags": v["tagCount"],
                            "keys": v["keyCount"]} for v in cveh["vehicles"]]
    return out


def check(path):
    with open(path, "rb") as fh:
        data = fh.read()
    pk = decode(data)
    csk = chunk(pk, "CSK1")
    if csk is None or chunk(pk, "WDF1") is None or chunk(pk, "SAL1") is None:
        raise ValueError("CoD chunks CSK1 / WDF1 / SAL1 missing")
    M = len(pk["meshes"])
    for k in csk["skins"]:
        if not 0 <= k["mesh"] < M or len(pk["meshes"][k["mesh"]]["uv"]) // 2 != k["vertCount"]:
            raise ValueError("CSK1 skin row does not match its mesh")
        if k["vertFirst"] + k["vertCount"] > len(csk["vbone"]):
            raise ValueError("CSK1 skin weights out of range")
        nb = csk["rigs"][k["rig"]]["boneCount"]
        for v in csk["vbone"][k["vertFirst"]:k["vertFirst"] + k["vertCount"]]:
            if max(v & 255, v >> 8 & 255, v >> 16 & 255, v >> 24 & 255) >= nb:
                raise ValueError("CSK1 bone index out of range")
    T = len(csk["tex"]) // 4
    for c in csk["clips"]:
        nb = csk["rigs"][c["rig"]]["boneCount"]
        if c["texelFirst"] + c["frames"] * 2 * nb > T or c["noteFirst"] + c["noteCount"] > len(csk["notes"]):
            raise ValueError(f"CSK1 clip {c['name']} out of range")
    if encode(pk) != data:
        raise ValueError("re-encode differs from the file (round trip)")
    return pk


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    if argv[:1] == ["--version"]:
        print(f"{VERSION}-r{PACK_REV}")
        return 0
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    b = sp.add_parser("build")
    b.add_argument("--game-root", required=True)
    b.add_argument("--lang", default="auto")
    b.add_argument("--zone-dir", help="read the .ff files from here instead of <game-root>/zone/<lang>")
    b.add_argument("--weapons", default=",".join(DEFAULT_WEAPONS))
    b.add_argument("--loadout", help="catalogue codes / weapon files joined by '.' ('tom.colt.frag', LMGs get their bipod twin); "
                                     "replaces --weapons. The companion builds the loadout the world asks for (models=codwaw.<loadout>)")
    b.add_argument("--arms", default=",".join(DEFAULT_ARMS))
    b.add_argument("--max-px", type=int, default=512)
    b.add_argument("--max-clip-s", type=float, default=6.0)
    b.add_argument("--impacts", default="small,large", help="bullet impact alias sets: small,large or none")
    b.add_argument("--dummies", default="default", help="target dummies: default (rus guard, ger honour guard, usa raider, jap imperial infantry rifle soldiers) or none")
    b.add_argument("--vehicles", default="default", help="MP tanks (CVEH): default (t34_mp, panzer4_mp from the tank maps' zones) or none")
    b.add_argument("--body-anims", default="default", help="nation pack: CXAN MP soldier body animations (skinned dummies): default or none")
    b.add_argument("--audio", help="build the NATION pack of one nation instead (russian, german, marines, japanese): footsteps, leader "
                                   "dialog, battle chatter, music, pain / death + CXAN body anims + CFX1 effects; also the loadout code "
                                   "snd_<nation>")
    b.add_argument("--zombies", help="build the NAZI ZOMBIES pack of one zombie map instead (asylum / nazi_zombie_asylum, sumpf): zombie "
                                     "sounds + body anims (CZAN) + footsteps + CFX1; also the loadout code zm_<map>")
    b.add_argument("--zombie-weapons", help="build the ZOMBIE WEAPONS pack of one zombie map instead (asylum, sumpf): every weapon with an "
                                            "MP twin the map hands out, in one pack (docs/zombie_pack.md); also the loadout code zmw_<map>")
    b.add_argument("--voices", type=int, default=AUDIO_VOICES, help="audio pack: battle chatter voices of the nation")
    b.add_argument("--fx", default="all", help="nation pack: the game's own effects (CFX1): all or none")
    b.add_argument("--fx-blood-images", action="store_true",
                   help="CFX1: a blood material whose image is the install's transparent placeholder (German retail) takes the iwd image of "
                        "its own name instead (default off: the install's look)")
    b.add_argument("--equipment", default="all", help="nation / zombie pack: the offhand gear's world models (EQUIP_WEAPONS at the "
                                                       "fixed ids 2..9): all or none")
    b.add_argument("--mphud", default="all", help="nation pack: CMPH, the original MP HUD pieces (kill icons, hardpoint images, rank names, "
                                                 "score popup / rank-up / killstreak texts, challenge tables): all or none")
    b.add_argument("--room", default="all", help="nation pack: CLRM, the load room props (original mp_dome xmodels: map table, sandbags, "
                                                "crates, radio, lantern, lamp; tools/waw_room.py): all or none")
    b.add_argument("--dogs", default="all", help="nation pack: the killstreak attack dogs (CZAN + meshes + sounds, codwaw-mpdogs): all or none")
    b.add_argument("--stats", help="write the build statistics as JSON here")
    b.add_argument("out")
    sp.add_parser("catalog", help="print the weapon catalogue (codes, classes, families, bipod twins) as JSON")
    c = sp.add_parser("check")
    c.add_argument("pack")
    i = sp.add_parser("info")
    i.add_argument("pack")
    a = ap.parse_args(argv)
    if a.cmd == "catalog":
        print(json.dumps({"classes": list(CLASSES), "default": list(DEFAULT_WEAPONS), "loadoutMax": LOADOUT_MAX, "weapons": catalog()},
                         indent=1))
        return 0
    if a.cmd == "build":
        zmap = a.zombies or (zombie_of_loadout(a.loadout) if a.loadout else None)
        if zmap:
            zmap = ZOMBIE_PACK_MAPS.get(zmap, zmap)
            bd = nation_builder(a.game_root, a.lang, a.zone_dir, body_anims=False, fx=a.fx != "none", fx_blood_images=a.fx_blood_images)
            bd.equip_on = a.equipment != "none"
            st = bd.run_zombies(a.out, zmap)
            if a.stats:
                with open(a.stats, "w") as fh:
                    json.dump(st, fh, indent=1)
            return 0
        zwm = a.zombie_weapons or (zmw_of_loadout(a.loadout) if a.loadout else None)
        if zwm:
            imp = () if a.impacts in ("", "none") else tuple(x for x in a.impacts.split(",") if x)
            st = build_zmw(a.game_root, a.lang, a.zone_dir, ZOMBIE_PACK_MAPS.get(zwm, zwm), a.out, imp, max_clip_s=a.max_clip_s)
            if a.stats:
                with open(a.stats, "w") as fh:
                    json.dump(st, fh, indent=1)
            return 0
        nation = a.audio or (audio_of_loadout(a.loadout) if a.loadout else None)
        if nation:
            bd = nation_builder(a.game_root, a.lang, a.zone_dir, body_anims=a.body_anims != "none" and a.dummies != "none",
                                fx=a.fx != "none", fx_blood_images=a.fx_blood_images)
            bd.equip_on = a.equipment != "none"
            bd.mphud_on = a.mphud != "none"
            bd.room_on = a.room != "none"
            bd.dogs_on = a.dogs != "none"
            st = bd.run_audio(a.out, nation, a.voices)
            if a.stats:
                with open(a.stats, "w") as fh:
                    json.dump(st, fh, indent=1)
            return 0
        if a.loadout:
            a.weapons = ",".join(loadout_weapons(a.loadout))
        imp = () if a.impacts in ("", "none") else tuple(x for x in a.impacts.split(",") if x)
        bd = Builder(a.game_root, a.lang, a.zone_dir, [x for x in a.weapons.split(",") if x],
                     [x for x in a.arms.split(",") if x], a.max_px, a.max_clip_s, imp,
                     () if a.dummies == "none" else DEFAULT_DUMMIES, () if a.vehicles == "none" else DEFAULT_VEHICLES,
                     a.body_anims != "none",
                     fx=a.fx != "none", fx_blood_images=a.fx_blood_images)
        st = bd.run(a.out)
        if a.stats:
            with open(a.stats, "w") as fh:
                json.dump(st, fh, indent=1)
        return 0
    if a.cmd == "check":
        try:
            pk = check(a.pack)
        except (ValueError, OSError) as ex:
            print(f"FAIL {a.pack}: {ex}")
            return 1
        print(json.dumps(summarize(pk), indent=1))
        print(f"OK {a.pack}: {os.path.getsize(a.pack)} bytes, round trip exact")
        return 0
    with open(a.pack, "rb") as fh:
        print(json.dumps(summarize(decode(fh.read())), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
