"""Save export / import bridge (docs/save_import_export.md of the world repo, step 0).

World -> companion (export): the world logs chunks, one Debug.Log line each
    [GSVR-SAVEIO] x1 <id> <i> <n> <crc> <tc> <game> <kind> <slot> <prov> <data>
id = 1..16 [0-9a-z], i/n = chunk index / count (0-based, n <= MAX_CHUNKS), crc = CRC-32 (8 hex) of <data>, tc = CRC-32 of all <data> joined,
game / kind / slot / prov = the metadata (see valid_meta), data = URL-safe base64 (no padding) of the UTF-8 payload text.
Assembler: chunks may repeat or come out of order, a bad crc drops the chunk, a set older than SET_TTL s is dropped.
A finished set is written as an envelope file `<save dir>/<game>/<game>_<kind>_s<slot>_<UTC>_<id>.gsvrsave` (JSON, never overwrites).
The world only names game / kind / slot: the file path is built here from a whitelist (no path ever comes from the world).

Companion -> world (import): the user picks an envelope (or a plain payload text) in the GUI / CLI; it is parsed, bounded and served as
    GET /save/inbox.txt     text/plain: "GSVRSAVE1\\ngame=..\\nkind=..\\nslot=..\\nprov=..\\ncrc=<crc32 of payload>\\nlen=<chars>\\n---\\n<payload>"
The world pulls it with a string download on a button press and re-validates it with its own rules (GsvrSaveIo).

Provenance can only get stricter: g (own, never left our worlds) < x (our export re-imported) < o (original-import) < e (edited / unknown).
Nothing is uploaded anywhere; the files stay on this PC.
"""
import base64, binascii, datetime, hashlib, json, os, re, threading, time, zlib

MAGIC = "x1"
MAX_CHUNKS = 200
MAX_DATA = 1200                 # characters of one chunk's data
MAX_PAYLOAD = 120 * 1024        # bytes of the decoded payload (PlayerData budget is 100 KB per world)
SET_TTL = 60.0
MAX_SETS = 4
GAMES = ("hl", "of", "bs", "svencoop", "valve", "gearbox", "bshift", "w3", "nfsu2", "codwaw", "cs", "dmc", "ricochet", "rose", "ro")
KINDS = ("slot", "codes", "career", "progress")
RANK = {"g": 0, "x": 1, "o": 2, "e": 3}
SOURCE = {"g": "gsvr-export", "x": "gsvr-export", "o": "original-import", "e": "edited-unknown"}
ID_RE = re.compile(r"^[0-9a-z]{1,16}$")
PROV_RE = re.compile(r"^[gxoe](?:[0-9a-f]{8}[0-9]{6})?$")
B64_RE = re.compile(r"^[A-Za-z0-9_-]*$")
LINE_RE = re.compile(r"^x1 (\S+) (\d+) (\d+) ([0-9a-f]{8}) ([0-9a-f]{8}) (\S+) (\S+) (\S+) (\S+) (\S*)$")


def crc32_hex(data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    return "%08x" % (zlib.crc32(data) & 0xFFFFFFFF)


def b64u_encode(text):
    return base64.urlsafe_b64encode(text.encode("utf-8")).decode("ascii").rstrip("=")


def b64u_decode(data):
    if not B64_RE.match(data) or len(data) % 4 == 1:
        raise ValueError("bad base64")
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8")


def valid_meta(game, kind, slot, prov):
    return game in GAMES and kind in KINDS and (slot == "-" or (slot.isdigit() and len(slot) == 1)) and bool(PROV_RE.match(prov))


# ---- provenance: can only get stricter -------------------------------------------------------------------------------------------

def prov_rank(p):
    return RANK.get(p[:1], 3) if p else 3          # unknown / empty = edited-unknown, never clean


def prov_merge(a, b):
    """The stricter of two prov tokens (higher rank wins; on a tie the earlier `a` keeps its hash / date). Never returns a cleaner one."""
    if not PROV_RE.match(a or ""):
        a = "e"
    if not PROV_RE.match(b or ""):
        b = "e"
    return b if prov_rank(b) > prov_rank(a) else a


def prov_token(source, origin_sha256=None, day=None):
    """prov token for an import: o<8 hex of the origin sha256><yymmdd>; edited-unknown 'e' keeps the same shape."""
    s = {"original-import": "o", "edited-unknown": "e", "gsvr-export": "x"}[source]
    if s == "x" or not origin_sha256:
        return s
    day = day or datetime.datetime.utcnow()
    return s + origin_sha256[:8] + day.strftime("%y%m%d")


# ---- export: chunk assembler -----------------------------------------------------------------------------------------------------

def parse_chunk(text):
    """The text after '[GSVR-SAVEIO] ' -> dict or None (any irregularity = None, the line is ignored)."""
    m = LINE_RE.match(text.strip())
    if not m:
        return None
    sid, i, n, crc, tc, game, kind, slot, prov, data = m.groups()
    i, n = int(i), int(n)
    if not ID_RE.match(sid) or not (1 <= n <= MAX_CHUNKS) or i >= n or len(data) > MAX_DATA or not B64_RE.match(data):
        return None
    if not valid_meta(game, kind, slot, prov) or crc32_hex(data) != crc:
        return None
    return dict(id=sid, i=i, n=n, tc=tc, game=game, kind=kind, slot=slot, prov=prov, data=data)


def build_envelope(game, kind, slot, prov, payload, now=None, converter="gsvr-companion saveio 1"):
    now = now or datetime.datetime.utcnow()
    chain = ["gsvr-export"] if prov_rank(prov) == 0 else [SOURCE[prov[0]], "gsvr-export"]
    return {
        "gsvr_save": 1, "game": game, "kind": kind, "slot": slot,
        "payload": payload,
        "payload_sha256": hashlib.sha256(payload.encode("utf-8")).hexdigest(),
        "provenance": {"source": "gsvr-export" if prov_rank(prov) == 0 else SOURCE[prov[0]], "world_prov": prov,
                       "origin_file": None, "converter": converter,
                       "created": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "imported": None, "chain": chain},
        "sig": None,                       # per-install Ed25519 signature: not built yet (weak anyway, see the design doc)
    }


class Assembler:
    def __init__(self, save_dir, log=print, clock=time.time):
        self.dir, self.log, self.clock = save_dir, log, clock
        self.sets = {}                     # id -> dict(t, n, tc, meta, parts{i: data})
        self.lock = threading.Lock()
        self.last = None                   # public summary of the last written file (no path)

    def feed(self, text):
        """One '[GSVR-SAVEIO]' line payload. Returns the written file path when this chunk completed a set, else None."""
        c = parse_chunk(text)
        if not c:
            return None
        now = self.clock()
        with self.lock:
            for k in [k for k, s in self.sets.items() if now - s["t"] > SET_TTL]:
                del self.sets[k]
            s = self.sets.get(c["id"])
            meta = (c["game"], c["kind"], c["slot"], c["prov"])
            if s and (s["n"] != c["n"] or s["tc"] != c["tc"] or s["meta"] != meta):
                s = None                   # the id was reused for another export: start over
            if not s:
                if len(self.sets) >= MAX_SETS:
                    oldest = min(self.sets, key=lambda k: self.sets[k]["t"])
                    del self.sets[oldest]
                s = self.sets[c["id"]] = dict(t=now, n=c["n"], tc=c["tc"], meta=meta, parts={})
            s["parts"][c["i"]] = c["data"]
            if len(s["parts"]) < s["n"]:
                return None
            del self.sets[c["id"]]
        blob = "".join(s["parts"][i] for i in range(s["n"]))
        if crc32_hex(blob) != s["tc"] or len(blob) > MAX_PAYLOAD * 4 // 3 + 4:
            self.log("saveio: export %s dropped (total crc / size)" % c["id"])
            return None
        try:
            payload = b64u_decode(blob)
        except (ValueError, binascii.Error, UnicodeDecodeError):
            self.log("saveio: export %s dropped (payload not base64 / UTF-8)" % c["id"])
            return None
        game, kind, slot, prov = s["meta"]
        return self._write(c["id"], build_envelope(game, kind, slot, prov, payload))

    def _write(self, sid, env):
        d = os.path.join(self.dir, env["game"])
        os.makedirs(d, exist_ok=True)
        stamp = datetime.datetime.utcnow().strftime("%Y%m%d-%H%M%S")
        base = "%s_%s_s%s_%s_%s" % (env["game"], env["kind"], env["slot"] if env["slot"] != "-" else "x", stamp, sid)
        path = os.path.join(d, base + ".gsvrsave")
        n = 1
        while os.path.exists(path):                       # never overwrite
            path = os.path.join(d, "%s_%d.gsvrsave" % (base, n))
            n += 1
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(env, fh, ensure_ascii=False, indent=1)
        self.last = dict(game=env["game"], kind=env["kind"], slot=env["slot"], bytes=len(env["payload"]), at=stamp, name=os.path.basename(path))
        self.log("saveio: wrote %s (%d chars)" % (os.path.basename(path), len(env["payload"])))
        return path


# ---- import ----------------------------------------------------------------------------------------------------------------------

def load_envelope(path, max_bytes=MAX_PAYLOAD * 2):
    """Parse + validate a .gsvrsave file; returns the envelope dict or raises ValueError. Tampering (sha mismatch, bad fields) -> source
    becomes edited-unknown (never silently clean); the caller shows the preview before anything is sent."""
    if os.path.getsize(path) > max_bytes:
        raise ValueError("file too large")
    with open(path, "r", encoding="utf-8") as fh:
        env = json.load(fh)
    if not isinstance(env, dict) or env.get("gsvr_save") != 1 or not isinstance(env.get("payload"), str):
        raise ValueError("not a gsvr save envelope")
    if env.get("game") not in GAMES or env.get("kind") not in KINDS:
        raise ValueError("unknown game / kind")
    if len(env["payload"].encode("utf-8")) > MAX_PAYLOAD:
        raise ValueError("payload too large")
    slot = str(env.get("slot", "-"))
    if not (slot == "-" or (slot.isdigit() and len(slot) == 1)):
        raise ValueError("bad slot")
    env["slot"] = slot
    pv = env.get("provenance") if isinstance(env.get("provenance"), dict) else {}
    env["provenance"] = pv
    wp = pv.get("world_prov") if isinstance(pv.get("world_prov"), str) else ""
    ok_sha = env.get("payload_sha256") == hashlib.sha256(env["payload"].encode("utf-8")).hexdigest()
    pv["intact"] = bool(ok_sha and PROV_RE.match(wp))
    if not pv["intact"]:
        wp = prov_merge(wp if PROV_RE.match(wp) else "e", "e")   # stricter only
    pv["world_prov"] = wp
    return env


def import_prov(env, origin_name=None, now=None):
    """prov token for a file that comes back into a world: at least 'x' (our export re-imported); a damaged one is 'e'."""
    now = now or datetime.datetime.utcnow()
    pv = env["provenance"]
    base = pv["world_prov"] if pv.get("intact") else "e"
    h = hashlib.sha256(env["payload"].encode("utf-8")).hexdigest()
    return prov_merge("x" + h[:8] + now.strftime("%y%m%d"), base)      # the stricter of "re-imported export" and what the file says


def from_original(game, kind, slot, payload, origin_bytes, origin_name, now=None):
    """Envelope for a payload converted from an ORIGINAL game file (converter output); prov o<hash><date>. Converters (HL .sav, ...) come later."""
    now = now or datetime.datetime.utcnow()
    h = hashlib.sha256(origin_bytes).hexdigest()
    env = build_envelope(game, kind, slot, "o", payload, now, "gsvr-companion saveio 1 (original)")
    env["provenance"].update(source="original-import", world_prov=prov_token("original-import", h, now),
                             origin_file={"name": os.path.basename(origin_name)[:64], "sha256": h, "size": len(origin_bytes)},
                             imported=now.strftime("%Y-%m-%dT%H:%M:%SZ"), chain=["original-import"])
    return env


def ulen(text):
    """Length in UTF-16 code units (what a C# / Udon string reports)."""
    return len(text.encode("utf-16-le")) // 2


def from_sav(path, slot="1", now=None):
    """An original GoldSrc .sav (Half-Life / Opposing Force / Blue Shift) -> envelope with a gs1 slot record, prov o<hash><date>. Raises ValueError."""
    import hl_sav
    now = now or datetime.datetime.utcnow()
    if os.path.getsize(path) > hl_sav.MAX_FILE:
        raise ValueError("file too large")
    with open(path, "rb") as fh:
        raw = fh.read()
    try:
        info = hl_sav.read(raw)
        minute = int((now - datetime.datetime(1970, 1, 1)).total_seconds() // 60)
        rec, mod, notes = hl_sav.to_record(info, minute)
    except hl_sav.SavError as e:
        raise ValueError(str(e))
    env = from_original(mod, "slot", slot if slot.isdigit() and len(slot) == 1 else "1", rec, raw, path, now)
    env["provenance"]["intact"] = True
    env["provenance"]["notes"] = notes[:20]
    return env


def inbox_text(env, prov, slot=None):
    p = env["payload"]
    return ("GSVRSAVE1\ngame=%s\nkind=%s\nslot=%s\nprov=%s\ncrc=%s\nlen=%d\n---\n%s"
            % (env["game"], env["kind"], slot if slot is not None else env["slot"], prov, crc32_hex(p), ulen(p), p))


def parse_inbox(text):
    """Reference parser of the inbox text (the world's GsvrSaveIo.ParseInbox must agree; golden vectors in test_saveio.py).
    -> dict(game, kind, slot, prov, payload) or None."""
    if not text.startswith("GSVRSAVE1\n"):
        return None
    head, sep, payload = text.partition("\n---\n")
    if not sep:
        return None
    f = {}
    for ln in head.split("\n")[1:]:
        k, _, v = ln.partition("=")
        f[k] = v
    if not (f.get("len", "").isdigit() and int(f["len"]) == ulen(payload) and f.get("crc") == crc32_hex(payload)):
        return None
    if not valid_meta(f.get("game", ""), f.get("kind", ""), f.get("slot", ""), f.get("prov", "")):
        return None
    return dict(game=f["game"], kind=f["kind"], slot=f["slot"], prov=f["prov"], payload=payload)


class Inbox:
    """The one pending import (served as /save/inbox.txt until the world fetched it or a new one replaces it)."""

    def __init__(self):
        self.text, self.meta, self.lock = "", None, threading.Lock()

    def set_from_file(self, path, slot=None, now=None):
        if path.lower().endswith(".sav"):               # an original game save: converted here, never uploaded
            env = from_sav(path, slot or "1", now)
            prov = env["provenance"]["world_prov"]
        else:
            env = load_envelope(path)
            prov = import_prov(env, now=now)
        txt = inbox_text(env, prov, slot)
        with self.lock:
            self.text = txt
            self.meta = dict(game=env["game"], kind=env["kind"], slot=slot if slot is not None else env["slot"], prov=prov,
                             len=len(env["payload"]), intact=env["provenance"]["intact"])
        return self.meta

    def clear(self):
        with self.lock:
            self.text, self.meta = "", None

    def get(self):
        with self.lock:
            return self.text

    def public(self):
        with self.lock:
            return dict(self.meta) if self.meta else None
