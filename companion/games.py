"""GAME-FOLDERS: per game, where the companion found it and how (status.json "games", GUI table).

games_section() is the single source of truth: the running companion calls it with its own ownership (status.json),
the GUI calls local_view() (same detection functions) only while the companion is not running.
Entry: {"id","name","found","root","source","mods","setting","hint"[,"version","maps_root"]}
source: steam-manifest | manual | registry | install-folder | non-steam-scan | none
"""
import os

import i18n
import steam
import codwaw
import war3

SETTING_HL, SETTING_W3 = "hl_root", "war3_root"


def _same(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _as_list(v):
    return [v] if isinstance(v, str) else list(v or [])


def games_section(own, war3_manual=None, war3_maps=None, nonsteam=None):
    """own: ownership dict (steam.ownership_* + war3.ownership). nonsteam: steam.detect_non_steam() candidates."""
    out = []
    for appid, (name, mod) in steam.KNOWN_APPS.items():
        e = own.get(mod) or {}
        g = {"id": mod, "name": name, "found": bool(e.get("allowed")), "root": "", "source": "none", "mods": [],
             "setting": SETTING_HL, "hint": ""}
        if g["found"]:
            g["root"] = e.get("game_root") or ""
            g["source"] = "manual" if e.get("source") == "manual-override" else "steam-manifest"
            g["mods"] = steam.mods_in_root(g["root"]) if g["root"] else []
        else:
            cand = next((c for c in (nonsteam or []) if mod in c.get("mods", [])), None)
            if cand:
                g.update(root=cand["root"], source="non-steam-scan", mods=list(cand.get("mods", [])),
                         hint=i18n.tr("g.hint_unconfirmed"))
            else:
                g["hint"] = i18n.tr("g.hint_hl")
        out.append(g)
    e = own.get(war3.MOD)
    if e is not None:
        g = {"id": war3.MOD, "name": "Warcraft III", "found": bool(e.get("allowed")), "root": "", "source": "none",
             "mods": [], "setting": SETTING_W3, "hint": ""}
        if g["found"]:
            g["root"] = e.get("game_root") or ""
            inst = (e.get("installs") or [{}])[0]
            g["version"] = str(inst.get("version", ""))
            if any(_same(m, g["root"]) for m in _as_list(war3_manual) if m):
                g["source"] = "manual"
            elif any(_same(p, g["root"]) for p in war3._registry_paths() if p):
                g["source"] = "registry"
            else:
                g["source"] = "install-folder"
            maps = _as_list(war3_maps)
            if maps:
                g["maps_root"] = maps[0]
        else:
            g["hint"] = i18n.tr("g.hint_w3")
        out.append(g)
    return out


def local_view(game_root=None, war3_root=None, war3_maps=None, scan=True, codwaw_root=None):
    """Same detection as the companion's rescan(), for the GUI while the companion is not running."""
    if game_root:
        own = steam.ownership_manual(game_root)
    else:
        own = steam.ownership_from_steam(steam.find_steam_root())
    try:
        own.update(war3.ownership(war3_root or None))
    except Exception:                                         # noqa: BLE001 - a broken install must not break the GUI
        pass
    try:                                                      # Call of Duty: World at War (own install check, codwaw.py)
        own.update(codwaw.ownership([codwaw_root] if codwaw_root else None))
    except Exception:                                         # noqa: BLE001
        pass
    ns = []
    if scan and not own.get("cstrike", {}).get("allowed"):
        try:
            ns = steam.detect_non_steam()
        except Exception:                                     # noqa: BLE001
            ns = []
    games = games_section(own, war3_root or None, [war3_maps] if war3_maps else None, ns)
    cg = codwaw.game_entry(own)
    if cg is not None:
        games.append(cg)
    return games
