"""status.json "hub" (comp-status): ONE small, honest per game summary for the hub world's board (GsvrHubWorld).

Why: the world used to derive "100 %" itself from rose_build / ro_build "packs" (fresh / all packs) and a plug-in pre-build (ready / total).
Ragnarok showed 73 % for ever: 42 of its 161 packs (dungeons, job maps, extra towns) are NO_PREBUILD - built only when the world asks -
so "fresh / all" can never reach 100 % from the background pre-build, and a finished pre-build looked like a hang (2026-11-30).
The companion knows the difference, so it says it:

  "hub": {"rev": 1, "up": <companion uptime s>, "g": {"ro": G, "rose": G, "<plug-in game>": G, "nfsu2": G}}   ("g", not "games": the world finds the top-level "games" list by key search)
  G = {"st": state, "ready": n, "total": n, "stale": n, "missing": n, "err": n, "od": n, "od_ready": n, "stall_s": n, "age": n}
    ready / total = the BACKGROUND set only (NO_PREBUILD packs excluded); a pack counts as ready only when it is fresh (same converter
      version + same install fingerprint + same size as the build recorded), so a converter / PACK_REV bump drops it back to stale;
    od / od_ready = on-demand packs (built when the world asks) and how many of them exist - never part of the percent;
    st: noinst (no install / converter) | off (pre-build switched off) | ready (whole background set fresh) | building | stuck (a build
        without progress for STALL_S) | paused (waiting: player is in another game's world / live request) | error (a pack failed, cool-down)
        | idle (packs missing, nothing running - the autorebuild tick starts them within ~15 s);
    stall_s = longest "no progress" of a running build; age = seconds since the per pack rows were scanned (-1 never).
Pure functions, stdlib only (tests: test_hubstatus.py)."""

STALL_S = 300.0
ROWS_STALE_S = 60


def game(st, no_prebuild=(), stall_s=STALL_S, pause=None):
    """a rosebuild.Manager.state() dict -> G (see module doc). pause = "world" | "live" | None (why the background is held)."""
    if not isinstance(st, dict):
        return {"st": "noinst", "ready": 0, "total": 0, "stale": 0, "missing": 0, "err": 0, "od": 0, "od_ready": 0, "stall_s": 0, "age": -1}
    packs = st.get("packs") or {}
    nop = set(no_prebuild or ())
    ready = stale = missing = err = od = od_ready = total = 0
    for n, p in packs.items():
        fresh = p.get("state") == "fresh"
        if n in nop:
            od += 1
            od_ready += 1 if fresh else 0
            continue
        total += 1
        if fresh:
            ready += 1
        elif p.get("state") == "stale":
            stale += 1
        else:
            missing += 1
        if p.get("error"):
            err += 1
    running = st.get("running") or []
    stalled = max([int(r.get("stalled_s") or 0) for r in running] or [0])
    busy = bool(running) or bool(st.get("queue"))
    if not st.get("install_ok") or not packs:
        state = "noinst"
    elif stalled >= stall_s:
        state = "stuck"
    elif busy:
        state = "building"
    elif total > 0 and ready >= total:
        state = "ready"
    elif err or st.get("failed_n"):
        state = "error"
    elif pause:
        state = "paused"
    else:
        state = "idle"
    return {"st": state, "ready": ready, "total": total, "stale": stale, "missing": missing, "err": err,
            "od": od, "od_ready": od_ready, "stall_s": stalled, "age": int(st.get("rows_age_s", -1))}


def prebuild(pub):
    """a background pre-build's public() dict (nfsprebuild.Prebuilder / a plug-in game) -> G (od = 0: no on-demand set in the plan; stale = packs of an
    older converter version that the update made outdated, missing = never built)"""
    if not isinstance(pub, dict):
        return {"st": "noinst", "ready": 0, "total": 0, "stale": 0, "missing": 0, "err": 0, "od": 0, "od_ready": 0, "stall_s": 0, "age": 0}
    ready, total = int(pub.get("ready") or 0), int(pub.get("total") or 0)
    stale = max(0, min(int(pub.get("stale") or 0), total - ready))      # comp-conv: had a pack of an older converter (an update), not built again yet
    return {"st": pub.get("state") or ("ready" if pub.get("done") else "idle"), "ready": ready, "total": total, "stale": stale,
            "missing": max(0, total - ready - stale), "err": int(pub.get("failed") or 0), "od": 0, "od_ready": 0,
            "stall_s": int(pub.get("stalled_s") or 0), "age": 0}


def build(ro=None, rose=None, extra=None, up=0, nfsu2=None):
    games = {}
    if ro is not None:
        games["ro"] = ro
    if rose is not None:
        games["rose"] = rose
    for k, v in (extra or {}).items():            # plug-in games (plugins.py): one G each
        if v is not None:
            games[k] = v
    if nfsu2 is not None:
        games["nfsu2"] = nfsu2
    return {"rev": 1, "up": int(up), "g": games}
