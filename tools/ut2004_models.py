"""UT2004 deathmatch model + sound library for the pack (M5.2): original weapon / pickup / projectile / character meshes and weapon sounds as PREFABS (PREF / PNOD, the world instantiates
them by name) + AUDI clips, driven by rules["visual"] (tools/ut2004_uc.py visual_rules; asset NAMES + numbers from the user's own UnrealScript export).
Skeletal meshes (.ukx) go through UE Viewer (psk / psa, MIT) and bake every original sequence to budgeted VAT clips.
Udon has no BoneWeight[]; pose snapshots remain the fallback when VAT is unavailable.
Static meshes (pickups, projectiles) use the own reader. Sounds: ut2004_sound.py. Without rules["visual"] or without umodel the library is skipped (the runtime keeps its placeholders).
Prefab names: ut2/w1/<Weapon> (first person poses), ut2/w3/<Weapon> (attachment), ut2/pk/<Class> (pickup), ut2/pj/<Class> (projectile), ut2/ch/<n> (character poses).
Meta (UTGP "models"): per weapon / projectile / pickup / character: prefab names, pose names, view offset / scale in Unity metres, clip names."""
import glob, math, os, re, subprocess

import ut2004_assets as ua
import ut2004_skel as sk
import ut2004_sound as us

CONV = (False, True)                      # (root conjugated, other bones conjugated): found by comparing baked standing poses (see ut2004_skel.py)
FIRE_FRAC = 0.25                          # a fire pose is taken this far into the fire animation (recoil peak)
RUN_FRAMES = 4
TEX_CAP = 512
UU = 0.02
VAT_TOOLS = os.environ.get("GSVR_VAT_TOOLS", os.path.dirname(os.path.abspath(__file__)))   # vat_baker.py + vat_adapters.py are vendored next to this file (copy of gsvr-frameworks common/vat-animation/tools); missing = pose snapshots as before
VAT_ON = os.environ.get("GSVR_UT2_VAT", "1") != "0"
FX_ON = os.environ.get("GSVR_UT2_PEFX", "1") != "0"
VAT_WEAPONS = os.environ.get("GSVR_UT2_VAT_WEAPONS", "0") == "1"   # ut2004pack-12: first-person weapons as pose snapshots (static meshes, the path of packs 1-6); the VAT viewmodels arrived EXPLODED / shredded in the real VRChat client
                                                                   # (Stefan 2026-12-08, parts displaced, slivers) while the Mac ClientSim proof looked right. Bots keep VAT. =1 brings the VAT weapons back for the runtime fix.


# Per asset: two RGBA32 textures, at most 2048 x 4096 and 16 MiB combined.
VAT_MAX_BYTES = 16 * 1024 * 1024
VAT_MAX_HEIGHT = 4096


def animation_role(name, character=False):
    n = name.lower()
    if character:
        if 'taunt' in n or n.startswith('gesture') or n in ('asssmack', 'pthrust', 'throatcut', 'specific_1'):
            return 'taunt'
        if 'land' in n: return 'land'
        if 'jump' in n or 'dodge' in n: return 'jump'
        if n.startswith('crouch'): return 'crouch'
        if n.startswith('hit'): return 'hit'
        if n.startswith('death'): return 'death'
        if n == 'runb': return 'back_run'
        if n == 'runl': return 'strafe_l'
        if n == 'runr': return 'strafe_r'
        if n.startswith('run'): return 'run'
        if n.startswith('walk'): return 'walk'
        if 'burst' in n or n == 'fire': return 'fire'
        if n.startswith('idle') or 'aimed' in n: return 'idle'
        return 'loop'
    if n in ('select', 'pickup'): return 'draw'
    if n in ('putdown', 'putaway'): return 'holster'
    if n in ('load', 'reload'): return 'reload'
    if n in ('charge', 'charged', 'hold'): return 'charge'
    if n in ('altfire', 'shield'): return 'altfire'
    if n.endswith('fireend'): return 'loop_end'
    if n.endswith('fireloop'): return 'loop'
    if n.endswith('firestart'): return 'loop_start'
    if n == 'fire': return 'fire'
    if n in ('run', 'spin', 'spinner'): return 'loop'
    return 'idle'


def animation_clips(anim, preferred, character=False, weapon=''):
    """One bake per source sequence; retain legacy clip aliases and explicit roles."""
    cm = {}
    for alias, seq in preferred.items():
        if seq and seq not in cm.values(): cm[alias] = seq
    for seq in (anim or {}).get('seqs', {}):
        if seq not in cm.values(): cm[seq] = seq
    records, loops = [], {}
    for clip, seq in cm.items():
        role = animation_role(seq, character)
        roles = [role]
        if weapon == 'Minigun' and seq.lower() == 'fire': roles += ['loop_start', 'altfire']
        if weapon == 'Minigun' and role in ('loop', 'loop_end'): roles += ['altfire']
        lp = role in ('idle', 'run', 'walk', 'strafe_l', 'strafe_r', 'back_run', 'loop')
        lp = lp or seq.lower() in ('charged', 'hold', 'shield', 'crouch', 'crouchf', 'crouchb', 'crouchl', 'crouchr')
        loops[clip] = lp
        records.append(dict(clip=clip, sequence=seq, role=role, roles=roles, loop=lp))
    return cm, loops, records


def _vat_mods():
    """(vat_baker, vat_adapters) or None when the module is not on disk (the pose path stays the fallback)"""
    if not VAT_ON:
        return None
    try:
        import sys
        if VAT_TOOLS not in sys.path:
            sys.path.insert(0, VAT_TOOLS)
        import vat_baker, vat_adapters
        return vat_baker, vat_adapters
    except ImportError:
        return None


def _u(v):
    """UE (x, y, z) -> Unity (y, z, x) metres"""
    return (v[1] * UU, v[2] * UU, v[0] * UU)


def _vec(d, default=(0.0, 0.0, 0.0)):
    if not isinstance(d, dict):
        return default
    return (float(d.get("X", default[0])), float(d.get("Y", default[1])), float(d.get("Z", default[2])))   # omitted components keep the class default (DrawScale3D 1)


def _rot_quat(d):
    """UE rotator dict (Pitch / Yaw / Roll int) -> Unity quaternion xyzw (via the converter's rot_matrix / unity_matrix / quat)"""
    import ut2004_pack as up
    r = (int(d.get("Pitch", 0)), int(d.get("Yaw", 0)), int(d.get("Roll", 0))) if isinstance(d, dict) else (0, 0, 0)
    return up.quat(up.unity_matrix(up.rot_matrix(r)))


def weapon_pivot(wp):
    """PlayerViewPivot (rotator of the first-person mesh in view space) -> Unity quaternion xyzw; identity when the class has none.
    The first-person meshes are NOT all authored barrel-forward (Flak_1st has Yaw 16884 = 93 deg, Rocket Roll 1000, Shock Pitch -1000): the engine turns the mesh by this pivot."""
    return [round(c, 5) for c in _rot_quat(wp.get("PlayerViewPivot"))]


def parse_upl(path):
    """System/*.upl -> [dict(name, mesh, body, face, botuse)] (one Player=(...) per line)"""
    out = []
    try:
        txt = open(path, encoding="latin-1").read()
    except OSError:
        return out
    for line in txt.splitlines():
        if not line.startswith("Player=("):
            continue
        kv = dict(re.findall(r'(\w+)=("[^"]*"|[^,)]*)', line[len("Player=("):]))
        if kv.get("Mesh") and kv.get("BodySkin"):
            out.append(dict(name=kv.get("DefaultName", "").strip('"'), mesh=kv["Mesh"], body=kv["BodySkin"], face=kv.get("FaceSkin", ""), botuse=kv.get("BotUse", "0")))
    return out


class ModelLib:
    def __init__(self, cv, game_root, umodel, log=print):
        self.cv, self.root, self.umodel, self.log = cv, game_root, umodel, log
        self.pb, self.inst = cv.pb, cv.inst
        self.ukx = {}                     # package -> export dir (or None)
        self.psa = {}                     # file -> parsed psa
        self.clips = {}                   # asset path -> clip name | None
        self.meta = dict(weapons={}, proj={}, pickups={}, chars=[])
        self.stat = dict(prefabs=0, meshes=0, skel_poses=0, clips=0, skipped=[], vat=0, vat_bytes=0, fx=0)
        self.vatm = _vat_mods()

    # ---- helpers
    def ukx_dir(self, pkg):
        """umodel export of one .ukx (psk / psa) cached below the converter cache; None without umodel / package"""
        k = pkg.lower()
        if k in self.ukx:
            return self.ukx[k]
        f = self.inst.files.get(k)
        self.ukx[k] = None
        if not f or not f.lower().endswith(".ukx") or not self.umodel:
            return None
        d = os.path.join(self.cv.mesh_export_dir(), "ukx-" + ua.sha12(ua.file_key(f), self.umodel, "ukx1"))
        marker = os.path.join(d, ".done")
        if not os.path.isfile(marker):
            os.makedirs(d, exist_ok=True)
            r = subprocess.run([self.umodel, "-path=" + os.path.dirname(f), "-game=ut2", "-export", "-out=" + os.path.abspath(d), os.path.basename(f)], stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=600)
            if r.returncode != 0:
                self.log("ut2004 models: umodel failed for %s" % os.path.basename(f))
                return None
            open(marker, "w").close()
        self.ukx[k] = os.path.join(d, os.path.splitext(os.path.basename(f))[0])
        return self.ukx[k]

    def mat(self, path, key="lib", mode="plain"):
        """'Package.Group.Name' -> pack material index (flat grey for an unresolvable one)"""
        r = us.lookup(self.inst, path) if path else None
        if r is None:
            return self.cv.material(self.cv.p, 0, key, "plain")
        return self.cv.material(r[0], r[1], key, mode)

    def clip(self, path):
        """'Package.Group.Name' of a sound -> clip name in the pack (None when it cannot be read)"""
        if not path:
            return None
        if path in self.clips:
            return self.clips[path]
        res = None
        try:
            r = us.resolve_sound(self.inst, path)
        except (OSError, ValueError, IndexError, KeyError):
            r = None
        if r is not None and len(r[1]) > 0:
            rate, pcm = r
            self.pb.audio.append(dict(rate=int(rate), pcm=pcm.tobytes(), name=self.pb.name(path)))
            res = path; self.stat["clips"] += 1
        self.clips[path] = res
        return res

    def skel_mesh(self, path):
        """'Pkg.Name' of a SkeletalMesh -> (psk dict, psa dict | None, texture refs [path], mesh scale) or None"""
        pkg, _, name = path.partition(".")
        d = self.ukx_dir(pkg)
        if d is None:
            return None
        f = os.path.join(d, "SkeletalMesh", name + ".psk")
        if not os.path.isfile(f):
            return None
        psk = sk.read_psk(f)
        anim = None
        anim_name = {"FatLinkGun": "LinkGun"}.get(name, name)
        cand = [os.path.join(d, "MeshAnimation", anim_name + ".psa")] + sorted(glob.glob(os.path.join(d, "MeshAnimation", "*.psa")), key=lambda p: -os.path.getsize(p))
        names = {b[0] for b in psk["bones"]}
        for c in cand:
            if not os.path.isfile(c):
                continue
            if c not in self.psa:
                try:
                    self.psa[c] = sk.read_psa(c)
                except (ValueError, OSError):
                    self.psa[c] = None
            a = self.psa[c]
            # FatLinkGun adds Dummy02, an unanimated helper absent from LinkGun.psa.
            # Only this known association may omit it; the adapter keeps bind locals.
            required = names - {"Dummy02"} if name == "FatLinkGun" and os.path.basename(c) == "LinkGun.psa" else names
            if a is not None and required <= set(a["bones"]):
                anim = a; break
        if anim is None:
            anim = self.partial_anim(psk, cand)
        texs, scale = [], 1.0
        r = us.lookup_cls(self.inst, path, "SkeletalMesh")
        if r is not None:
            texs, scale = self.mesh_header(*r)
        return psk, anim, texs, scale

    def partial_anim(self, psk, cand):
        """ut2004pack-12: no animation file covers EVERY bone of the mesh (FatLinkGun has an extra 'Dummy02' that LinkGun.psa lacks -> the first-person Link Gun was baked in its REST pose:
        1-2 m below the view, no idle / fire). Take the file that covers the root bone and the most bones (>= 60 %, the mesh's own name first, then the larger file); bones without a track
        keep their rest transform (frame_locals)."""
        names = [b[0] for b in psk["bones"]]
        best = None
        for c in cand:
            a = self.psa.get(c)
            if a is None:
                continue
            have = set(a["bones"])
            cov = sum(1 for n in names if n in have) / max(1, len(names))
            if names[0] not in have or cov < 0.6:
                continue
            key = (cov, 1 if os.path.basename(c)[:-4].lower() == os.path.basename(cand[0])[:-4].lower() else 0, os.path.getsize(c))
            if best is None or key > best[0]:
                best = (key, a)
        return best[1] if best else None

    def mesh_header(self, p, i):
        """SkeletalMesh export -> (Textures [Package.Group.Name], MeshScale x) (ULodMesh: after the bounds: version, vertex count, Verts[], Textures[], MeshScale xyz)"""
        import struct
        import ut2004_pkg as pk
        e = p.exports[i - 1]
        r = pk.R(p.b, e["off"]); p.props(r, e["off"] + e["size"]); r.o += 41
        try:
            r.i32(); r.i32(); r.cidx()
            n = r.cidx(); refs = []
            for _ in range(n):
                t = self.inst.resolve(p, r.cidx())
                refs.append((t[0].name + "." + t[0].full(t[1])) if t else "")
            sc = struct.unpack_from("<3f", p.b, r.o)[0]
        except (struct.error, IndexError):
            return [], 1.0
        return refs, (sc if 0.01 < sc < 100 else 1.0)

    def add_pose_mesh(self, key, psk, anim, seq, frame, scale):
        pts = sk.bake(psk, anim, seq, frame, CONV)
        m, slots = sk.to_mesh(psk, pts, lambda v: (v[1] * UU, v[2] * UU, v[0] * UU), scale)
        self.stat["skel_poses"] += 1
        return self.pb.add_mesh(key, lambda: m), slots

    def add_prefab(self, name, nodes):
        """nodes = [(mesh | -1, mats, local name, parent (index in nodes | -1), pos, quat, scale, flags)] -> prefab index"""
        first = len(self.pb.pnodes)
        for k, (mesh, mats, nm, par, pos, q, s, fl) in enumerate(nodes):
            self.pb.add_prefab_node(mesh, mats, nm, (first + par) if par >= 0 else -1, pos, q, s, fl, None)
        self.pb.add_prefab(name, "ut2004", len(self.pb.prefabs) + 1, first, len(nodes))
        self.stat["prefabs"] += 1
        return len(self.pb.prefabs) - 1

    def vat_prefab(self, pname, key, psk, anim, clipmap, loops, scale, skins, texs, matkey, step=1, node_flags=0):
        """bakes the skeletal clips of a mesh into a VAT asset (one prefab node 'vat' + VATX record named pname). clipmap {out clip: psa sequence}. -> list of clip names or None (pose path stays the fallback)"""
        if self.vatm is None or not clipmap:
            return None
        vb, ad = self.vatm
        try:
            rig = ad.ut2004_rig(sk, psk, anim, clipmap, conv=CONV, uu=UU, scale=scale, loop=loops)
            bk = vb.bake_rig(rig, "packed", step=step, max_height=VAT_MAX_HEIGHT, max_bytes=VAT_MAX_BYTES)
        except (ValueError, KeyError, IndexError) as ex:
            self.log("ut2004 vat %s skipped: %s" % (pname, ex)); return None
        mats = [self.mat(skins.get(s) or (texs[s] if s < len(texs) else None), "%s_%d" % (matkey, k)) for k, s in enumerate(rig["slots"])]   # one material per submesh even when two slots share a texture
        # ut2004pack-12: ALWAYS clone. Converter.material() dedupes by texture (the 'wpnvat:..' key is not part of the identity), so a single-material weapon (AssaultRifle, ShieldGun, Minigun, Rocket)
        # shared its record with the attachment / pickup / map meshes of the same texture; the loader swaps the VAT template into the asset's record range and binds the VAT textures there ->
        # every other user of that record drew with the VAT shader and the wrong vertex data (shredded / exploded parts). Multi-material weapons were cloned only by accident (non consecutive range).
        import copy
        mats = [self.pb.add_material(("vatclone", matkey, k), lambda m=self.pb.mats[m]: copy.deepcopy(m)) for k, m in enumerate(mats)]
        if mats != list(range(mats[0], mats[0] + len(mats))):
            self.log("ut2004 vat %s: materials not consecutive %s, pose path" % (pname, mats)); return None
        mid = self.pb.add_mesh(("lib", "vat", key), lambda: bk["mesh"])
        self.pb.add_vat(pname, mid, mats[0], bk, key=key, material_count=len(mats))
        self.add_prefab(pname, [(-1, [], "root", -1, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0), 0),
                                (mid, mats, "vat", 0, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0), node_flags)])
        self.stat["vat"] += 1; self.stat["vat_bytes"] += bk["meta"]["bytes"]
        self.vat_budget = {k: bk["meta"][k] for k in ("width", "height", "bytes", "total_frames", "step")}
        self.vat_budget["clips"] = len(bk["meta"]["clips"])
        return [c["name"] for c in bk["meta"]["clips"]]

    def pick_anim(self, anim, *names):
        if anim is None:
            return None
        low = {n.lower(): n for n in anim["seqs"]}
        for n in names:
            if n and n.lower() in low:
                return low[n.lower()]
        return None

    # ---- static (pickups / projectiles)
    def static_prefab(self, pname, smpath, skins, drawscale, d3=(1.0, 1.0, 1.0), spin=False):
        """StaticMesh asset path -> one-node prefab (own reader, Skins[k] override or the mesh's material)"""
        r = us.lookup(self.inst, smpath) if smpath else None
        if r is None:
            self.stat["skipped"].append(pname); return False
        P, i = r
        mesh = self.cv.load_mesh(P, i)
        if mesh is None:
            self.stat["skipped"].append(pname); return False
        m = self.cv.pack_static_mesh(mesh)[0]
        slots = self.cv.slots_of(mesh)[1]
        mid = self.pb.add_mesh(("lib", "sm", P.path, i), lambda: m)
        mats = []
        for s in slots:
            sp = skins.get(s)
            if sp:
                mats.append(self.mat(sp, "lib"))
            elif mesh["mats"].get(s):
                mats.append(self.cv.material(P, mesh["mats"][s], "lib", "plain"))
            else:
                mats.append(self.mat(None))
        sc = (drawscale * d3[1], drawscale * d3[2], drawscale * d3[0])
        self.add_prefab(pname, [(mid, mats, "mesh", -1, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), sc, 0)])
        self.stat["meshes"] += 1
        return True

    @staticmethod
    def skins_of(v):
        out = {}
        for k, val in (v or {}).items():
            mm = re.match(r"Skins\[(\d+)\]$", k)
            if mm and isinstance(val, str):
                out[int(mm.group(1))] = val
        return out

    # ---- weapons
    def weapon(self, w, v):
        wp = v.get("weapon", {})
        meta = dict(offset=[round(c, 4) for c in _u(_vec(wp.get("PlayerViewOffset")))], fov=float(wp.get("DisplayFOV", 90.0)), snd={})
        meta["pivot"] = weapon_pivot(wp)
        mesh = wp.get("Mesh")
        modes = v.get("modes") or []
        if mesh:
            sm = self.skel_mesh(mesh)
            if sm is not None:
                psk, anim, texs, msc = sm
                ds = float(wp.get("DrawScale", 1.0)) * msc
                poses = [("idle", self.pick_anim(anim, "Idle"), 0)]
                cm = {"idle": poses[0][1]} if poses[0][1] else {}
                for k in (0, 1):
                    fa = (modes[k] or {}).get("FireAnim") if k < len(modes) and modes[k] else None
                    sq = self.pick_anim(anim, fa, "Fire" if k == 0 else "AltFire", "Fire")
                    poses.append(("fire%d" % k, sq, int((anim["seqs"][sq]["frames"] if sq else 0) * FIRE_FRAC)))
                    if sq and sq not in cm.values():
                        cm["fire%d" % k] = sq
                cm, loops, animations = animation_clips(anim, cm, weapon=w)
                vclips = self.vat_prefab("ut2/w1/" + w, ("w1", mesh), psk, anim, cm, loops, ds, self.skins_of(wp), texs, "wpnvat:" + w, step=2) if cm and VAT_WEAPONS else None
                if vclips:
                    meta["w1"] = "ut2/w1/" + w; meta["poses"] = []; meta["vat"] = vclips
                    meta["animations"] = animations; meta["vat_budget"] = self.vat_budget
                else:
                    nodes = [(-1, [], "root", -1, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0), 0)]
                    for pn, sq, fr in poses:
                        key = ("lib", "w1", mesh, sq, fr)
                        mid, slots = self.add_pose_mesh(key, psk, anim, sq, fr, ds)
                        skins = self.skins_of(wp)
                        mats = [self.mat(skins.get(s) or (texs[s] if s < len(texs) else None), "wpn") for s in slots]
                        nodes.append((mid, mats, pn, 0, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0), 0 if pn == "idle" else 2))
                    self.add_prefab("ut2/w1/" + w, nodes)
                    meta["w1"] = "ut2/w1/" + w; meta["poses"] = [p[0] for p in poses]
        at = v.get("attach") or {}
        if at.get("Mesh"):
            sm = self.skel_mesh(at["Mesh"])
            if sm is not None:
                psk, anim, texs, msc = sm
                mid, slots = self.add_pose_mesh(("lib", "w3", at["Mesh"]), psk, anim, self.pick_anim(anim, "Idle"), 0, float(at.get("DrawScale", 1.0)) * msc)
                skins = self.skins_of(at)
                mats = [self.mat(skins.get(s) or (texs[s] if s < len(texs) else None), "wpn3") for s in slots]
                self.add_prefab("ut2/w3/" + w, [(mid, mats, "mesh", -1, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0), 0)])
                meta["w3"] = "ut2/w3/" + w
                meta["w3pos"] = [round(c, 4) for c in _u(_vec(at.get("RelativeLocation")))]
                meta["w3rot"] = [round(c, 5) for c in _rot_quat(at.get("RelativeRotation"))]
        for k in (0, 1):
            fl = (modes[k] or {}).get("flash") if k < len(modes) and modes[k] else None
            if fl:
                fm = self.flash_prefab("ut2/fx/%s%d" % (w, k), fl)
                if fm:
                    meta.setdefault("flash", {})[str(k)] = fm
        pk = v.get("pickup") or {}
        if pk.get("StaticMesh") and self.static_prefab("ut2/pk/" + w, pk["StaticMesh"], self.skins_of(pk), float(pk.get("DrawScale", 1.0)), _vec(pk.get("DrawScale3D"), (1.0, 1.0, 1.0))):
            meta["pk"] = "ut2/pk/" + w
        for k in (0, 1):
            c = self.clip((modes[k] or {}).get("FireSound")) if k < len(modes) and modes[k] else None
            if c:
                meta["snd"]["fire%d" % k] = c
        c = self.clip(wp.get("SelectSound"))
        if c:
            meta["snd"]["select"] = c
        c = self.clip(pk.get("PickupSound"))
        if c:
            meta["snd"]["pickup"] = c
        self.meta["weapons"][w] = meta

    def projectile(self, name, v):
        meta = dict(snd={}, hue=int(v.get("LightHue", 0)), sat=int(v.get("LightSaturation", 255)), scale=float(v.get("DrawScale", 1.0)), type=v.get("DrawType", ""))
        if v.get("StaticMesh") and self.static_prefab("ut2/pj/" + name, v["StaticMesh"], self.skins_of(v), float(v.get("DrawScale", 1.0)), _vec(v.get("DrawScale3D"), (1.0, 1.0, 1.0))):
            meta["prefab"] = "ut2/pj/" + name
        for key, tag in (("ImpactSound", "impact"), ("ExplosionSound", "impact"), ("ComboSound", "combo"), ("AmbientSound", "ambient")):
            c = self.clip(v.get(key)) if tag != "ambient" else None
            if c:
                meta["snd"][tag] = c
        self.meta["proj"][name] = meta

    def pickup(self, name, v):
        meta = dict(snd={})
        if v.get("StaticMesh") and self.static_prefab("ut2/pk/" + name, v["StaticMesh"], self.skins_of(v), float(v.get("DrawScale", 1.0)), _vec(v.get("DrawScale3D"), (1.0, 1.0, 1.0))):
            meta["prefab"] = "ut2/pk/" + name
        c = self.clip(v.get("PickupSound"))
        if c:
            meta["snd"]["pickup"] = c
        self.meta["pickups"][name] = meta

    def flash_prefab(self, name, fl):
        """original muzzle-flash emitter values -> additive camera-facing quad prefab (the sprite = the emitter's own skin, first tile cell) + size (m, sprite diameter) and life (s)"""
        cols, rows = max(1, int(fl.get("mNumTileColumns", 1))), max(1, int(fl.get("mNumTileRows", 1)))
        mat = self.mat(fl.get("Skins[0]"), "fx", "fx")
        mk = ("lib", "fxquad", cols, rows)
        quad = dict(v=[(-0.5, -0.5, 0.0), (0.5, -0.5, 0.0), (0.5, 0.5, 0.0), (-0.5, 0.5, 0.0)], n=[(0.0, 0.0, -1.0)] * 4,
                    uv=[(0.0, 1.0 / rows * 0.0), (1.0 / cols, 0.0), (1.0 / cols, 1.0 / rows), (0.0, 1.0 / rows)], col=None, subs=[[0, 2, 1, 0, 3, 2]])
        mid = self.pb.add_mesh(mk, lambda: quad)
        self.add_prefab(name, [(mid, [mat], "quad", -1, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0), 0)])
        sz = (float(fl.get("mSizeRange[0]", 0.5)) + float(fl.get("mSizeRange[1]", fl.get("mSizeRange[0]", 0.5)))) * 0.5 * float(fl.get("DrawScale", 1.0))
        life = (float(fl.get("mLifeRange[0]", 0.1)) + float(fl.get("mLifeRange[1]", fl.get("mLifeRange[0]", 0.1)))) * 0.5
        meta = dict(prefab=name, size=round(min(0.30, max(0.10, sz * 0.18)), 3), life=round(min(0.075, life), 3), src_size=round(sz, 3), src_life=round(life, 3))
        if FX_ON and self.flash_effect(name, fl, mat, meta["size"], meta["life"]):
            meta["fx"] = name
        return meta

    def flash_effect(self, name, fl, mat, size_m, life):
        """the flash emitter's original values as a UE2 ParticleEmitter property set -> particle_translators.ue2_emitter -> PEFX effect template (pooled by GsvrUnityParticles.SpawnFxByName).
        Size / life keep the caps the sprite quad used (a muzzle flash must stay small in VR); the tile grid + random start cell, additive draw style, colour and fade come from the emitter."""
        try:
            import particle_translators as pt
        except ImportError:
            return False
        cols, rows = max(1, int(fl.get("mNumTileColumns", 1))), max(1, int(fl.get("mNumTileRows", 1)))
        add = True                                   # muzzle / impact flashes are additive in the original (STY_Additive); the material is the additive "fx" one
        props = {"LifetimeRange": {"Min": max(life * 0.8, 0.02), "Max": life}, "StartSizeRange": {"X": {"Min": size_m / UU * 0.85, "Max": size_m / UU}},
                 "ParticlesPerSecond": 0, "InitialParticlesPerSecond": 1.0, "AutomaticInitialSpawning": True, "MaxParticles": 2, "RespawnDeadParticles": False,
                 "DrawStyle": "PTDS_Brighten" if add else "PTDS_Regular", "Texture": fl.get("Skins[0]"), "TextureUSubdivisions": cols, "TextureVSubdivisions": rows,
                 "UseRandomSubdivision": cols * rows > 1, "FadeOutStartTime": 0.5, "UseSizeScale": True,
                 "SizeScale": [{"RelativeTime": 0.0, "RelativeSize": 1.0}, {"RelativeTime": 1.0, "RelativeSize": 0.4}]}
        rec, blend, tex, un = pt.ue2_emitter(props)
        rec["material"] = mat
        pt.add_effect(self.pb, name, [rec], pool=4)
        self.stat["fx"] += 1
        return True

    # ---- characters
    def characters(self, n=4):
        chars = []
        seen = set()
        for f in sorted(glob.glob(os.path.join(self.root, "System", "*.upl"))) if os.path.isdir(os.path.join(self.root, "System")) else []:
            for c in parse_upl(f):
                if c["botuse"].strip() == "1" and c["mesh"] not in seen and c["mesh"].split(".")[0].lower().startswith("human"):
                    seen.add(c["mesh"]); chars.append(c)
        out = 0
        for c in chars:
            if out >= n:
                break
            sm = self.skel_mesh(c["mesh"])
            if sm is None:
                continue
            psk, anim, texs, msc = sm
            if anim is None:
                continue
            skins = {0: c["body"], 1: c["face"]}
            idle_q, run_q = self.pick_anim(anim, "Idle_Rest", "Idle_Rifle"), self.pick_anim(anim, "RunF", "WalkF")
            death_q, fire_q = self.pick_anim(anim, "DeathF", "DeathB"), self.pick_anim(anim, "Biggun_Burst", "Rifle_Burst", "Fire")
            cm = {k: q for k, q in (("idle", idle_q), ("run", run_q), ("fire", fire_q), ("death", death_q)) if q}
            cm, loops, animations = animation_clips(anim, cm, character=True)
            vclips = self.vat_prefab("ut2/ch/%d" % out, ("ch", c["mesh"]), psk, anim, cm, loops, msc, skins, texs, "chvat%d" % out) if cm else None
            if vclips:
                self.meta["chars"].append(dict(name=c["name"], prefab="ut2/ch/%d" % out, poses=[], run=0, vat=vclips, animations=animations, vat_budget=self.vat_budget))
                out += 1
                continue
            pose_spec = [("idle", self.pick_anim(anim, "Idle_Rest", "Idle_Rifle"), 0, 0)]
            run = self.pick_anim(anim, "RunF", "WalkF")
            for k in range(RUN_FRAMES):
                pose_spec.append(("run%d" % k, run, int(anim["seqs"][run]["frames"] * k / RUN_FRAMES) if run else 0, 0))
            death = self.pick_anim(anim, "DeathF", "DeathB")
            pose_spec.append(("death", death, (anim["seqs"][death]["frames"] - 1) if death else 0, 0))
            skins = {0: c["body"], 1: c["face"]}
            nodes = [(-1, [], "root", -1, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0), 0)]
            for pn, sq, fr, _x in pose_spec:
                mid, slots = self.add_pose_mesh(("lib", "ch", c["mesh"], sq, fr), psk, anim, sq, fr, msc)
                mats = [self.mat(skins.get(s) or (texs[s] if s < len(texs) else None), "char") for s in slots]
                nodes.append((mid, mats, pn, 0, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0, 1.0), (1.0, 1.0, 1.0), 0 if pn == "idle" else 2))
            self.add_prefab("ut2/ch/%d" % out, nodes)
            self.meta["chars"].append(dict(name=c["name"], prefab="ut2/ch/%d" % out, poses=[p[0] for p in pose_spec], run=RUN_FRAMES))
            out += 1

    def degraded(self):
        """'' = full library; else why the skeletal part (first-person weapon models, bot characters) is missing"""
        if not self.umodel:
            return "UE Viewer (umodel) not found: no skeletal meshes (weapon viewmodels, bot characters); install umodel / set UMODEL / bundle tools/umodel"
        miss = []
        if not self.meta.get("chars"):
            miss.append("no bot characters")
        if not any(w.get("w1") for w in self.meta.get("weapons", {}).values()):
            miss.append("no weapon viewmodels")
        return ("skeletal export produced nothing: " + ", ".join(miss)) if miss else ""

    def run(self, visual):
        cap = self.cv.tex_cap
        self.cv.tex_cap = min(cap, TEX_CAP)                # weapon / character skins are small on screen: 512 px keeps the pack well under the size guard
        try:
            return self._run(visual)
        finally:
            self.cv.tex_cap = cap

    def _run(self, visual):
        for w, v in (visual.get("weapons") or {}).items():
            self.weapon(w, v)
        for n, v in (visual.get("projectiles") or {}).items():
            self.projectile(n, v)
        for n, v in (visual.get("pickups") or {}).items():
            self.pickup(n, v)
        self.characters()
        dg = self.degraded()
        if dg:
            self.meta["degraded"] = dg
            self.log("ut2004 models: DEGRADED: " + dg)      # never silent: the companion log (and the world's [UT2004] GFX DEGRADED line) say it
        self.log("ut2004 models: %d prefabs, %d baked poses, %d clips, skipped %s" % (self.stat["prefabs"], self.stat["skel_poses"], self.stat["clips"], self.stat["skipped"][:6]))
        return self.meta
