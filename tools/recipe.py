#!/usr/bin/env python3
"""GRC1 conversion-recipe codec, validator and BYOG lint (design: docs/conversion_recipes.md, T1).

A recipe is *our* metadata, never game content.  It is zlib-compressed JSON behind a
``GRC1`` magic line.  A recipe is keyed by three things:

* ``conv``      - the converter source version (``n-<12 hex>``; companion/nfsu2.py source_version()).
* ``pack_rev``  - the GSN1 revision it was recorded against (tools/nfsu2_pack.py PACK_REV).
* ``gamekey``   - sha256 over the sorted ``(relpath, size, sha256)`` of the game files that
                  define the version (see ``gamekey()`` / ``hash_files()``).

The reader checks the magic line, the zlib stream (including truncation and trailing bytes), the
JSON, the required keys, every index/rectangle/enum bound, and (by default) that ``gamekey`` really
is the hash of the recipe's ``files`` table.  Anything wrong raises ``RecipeError``.

``lint()`` is the mechanical "no game content" gate.  It allows only the schema in
docs/conversion_recipes.md: indices, enums, atlas rectangles, hashes, file names and the few
explicitly allowed packed varint arrays.  Free strings, byte blobs, coordinates/floats outside the
small whitelist (``s_line`` / the minimap affine map) and unknown keys are rejected.

The module only reads game files when ``hash_files()`` / ``verify_files()`` is asked to; it never
writes to a game install.

CLI::

    python3 tools/recipe.py lint <file.grc>
    python3 tools/recipe.py show <file.grc>
    python3 tools/recipe.py key  <file.grc>

Test: python3 -I tools/test_recipe.py
"""
import argparse
import base64
import binascii
import hashlib
import json
import math
import os
import re
import sys
import zlib

MAGIC = b"GRC1"
MAGIC_LINE = MAGIC + b"\n"
FORMAT = 1
FORMAT_VERSION = FORMAT

MAX_INDEX = (1 << 32) - 1          # all stored table indices are u32
MAX_FILE_SIZE = (1 << 63) - 1
MAX_DIM = 1 << 20                  # atlas / rectangle sanity bound
MAX_UNCOMPRESSED = 16 << 20        # a recipe is <= ~1 MB by the design estimate
MAX_PACKED_INTS = 1 << 20          # 5-16 KB real zlogs; this is a corruption guard
MAX_FLOAT_ARRAY = 16               # docs/conversion_recipes.md section 2
MAX_PATH = 512
MAX_VARINT = (1 << 64) - 1

HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
GAME_RE = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")
CONV_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.+-]{0,63}$")
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,31}$")
TEXKEY_RE = re.compile(r"^[0-9]{1,10}$")
DRIVE_RE = re.compile(r"^[A-Za-z]:")

TEX_MODES = frozenset({"copy", "mip", "resize", "skip"})
ALPHA_CLASSES = frozenset({"none", "opaque", "alpha", "mask", "blend", "cutout", "binary"})
KINDS = frozenset({"tile", "track"})

# Schema whitelist.  Unknown keys are a lint failure at every level.
TOP_KEYS = frozenset({"format", "game", "conv", "pack_rev", "gamekey", "files", "region", "tracks"})
FILE_KEYS = frozenset({"size", "sha256"})
REGION_KEYS = frozenset({"plan", "tiles"})
TILE_KEYS = frozenset({"kind", "edges", "inst", "coll", "zq", "tex", "atlas", "params"})
TRACK_KEYS = TILE_KEYS | frozenset({"zlog", "collision_regions", "s_line", "map", "lvl"})
TEX_KEYS = frozenset({"mode", "mip", "w", "h", "alpha", "alpha_class"})
ATLAS_KEYS = frozenset({"w", "h", "W", "H", "shrink", "rects"})
RECT_KEYS = frozenset({"x", "y", "w", "h"})
PARAM_KEYS = frozenset({"detail", "max_px", "far", "far_radius", "lod", "tier"})
MAP_KEYS = frozenset({"affine", "score"})
INST_KEYS = frozenset({"ids", "tier", "tiers"})

# Integer lists are only allowed under these keys (or inside the map affine).
LIST_KEYS = frozenset({"edges", "coll", "zq", "zlog", "collision_regions", "rects",
                       "affine", "map", "inst", "ids", "tier", "tiers"})
# Keys whose string value is a base64(delta+varint) integer array.  The design only needs packed
# strings for the z replay log and the instance id/tier arrays; the other arrays are plain lists.
PACKED_KEYS = frozenset({"zlog", "inst", "ids", "tier", "tiers"})
# Plain string values that are schema tokens/hashes, not free text.
STRING_KEYS = frozenset({"game", "conv", "gamekey", "sha256", "plan", "kind", "mode"})


class RecipeError(ValueError):
    """A recipe is malformed, out of range, corrupt, or fails the content lint."""


def _require(ok, msg):
    if not ok:
        raise RecipeError(msg)


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value):
    return _is_int(value) or (isinstance(value, float) and math.isfinite(value))


def _check_int(value, where, lo=0, hi=MAX_INDEX):
    _require(_is_int(value), "%s: expected an integer" % where)
    _require(lo <= value <= hi, "%s: %d out of range (%d..%d)" % (where, value, lo, hi))


def _check_hash(value, where):
    _require(isinstance(value, str) and HEX64_RE.match(value) is not None,
             "%s: expected 64 lowercase hex characters" % where)


def _check_relpath(rel, where="file"):
    _require(isinstance(rel, str), "%s: path must be a string" % where)
    _require(0 < len(rel) <= MAX_PATH, "%s: bad path length" % where)
    _require(not any(ord(ch) < 32 for ch in rel), "%s: control character in path" % where)
    _require("\\" not in rel, "%s: use '/' in recipe paths" % where)
    _require(not rel.startswith("/") and not DRIVE_RE.match(rel), "%s: absolute path %r" % (where, rel))
    parts = rel.split("/")
    _require(all(part not in ("", ".", "..") for part in parts),
             "%s: unsafe path %r" % (where, rel))


def _check_id(value, where):
    _require(isinstance(value, str) and ID_RE.match(value) is not None,
             "%s: bad identifier %r" % (where, value))


def _check_texkey(value, where):
    _require(isinstance(value, str) and TEXKEY_RE.match(value) is not None
             and int(value) <= MAX_INDEX,
             "%s: texture key must be a decimal u32, got %r" % (where, value))


# --------------------------------------------------------------------------------------- varints
def encode_varint(value):
    """Unsigned LEB128.  Values are limited to 64 bits so corrupt streams cannot grow without bound."""
    _require(_is_int(value), "varint: expected an integer")
    _require(0 <= value <= MAX_VARINT, "varint: %r out of range" % (value,))
    out = bytearray()
    while value > 0x7F:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def decode_varint(data, pos=0):
    """Return ``(value, next_pos)``; malformed/truncated input raises ``RecipeError``."""
    _require(isinstance(data, (bytes, bytearray, memoryview)), "varint: expected bytes")
    size = len(data)
    value = 0
    shift = 0
    for i in range(10):
        _require(pos < size, "varint: truncated stream")
        byte = data[pos]
        pos += 1
        if i == 9:
            _require(byte <= 1, "varint: overflows 64 bits")
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
    raise RecipeError("varint: stream is too long")


def _zigzag(value):
    return value << 1 if value >= 0 else ((-value) << 1) - 1


def _unzigzag(value):
    return value >> 1 if not value & 1 else -((value + 1) >> 1)


def encode_ints(values, delta=True):
    """Pack a signed integer list as raw bytes (varint, optionally delta+zigzag)."""
    out = bytearray()
    prev = 0
    for value in values:
        _require(_is_int(value), "integer array: expected integers")
        _require(-(1 << 63) <= value <= (1 << 63) - 1, "integer array: %r out of range" % (value,))
        number = value - prev if delta else value
        if delta:
            number = _zigzag(number)
        else:
            _require(number >= 0, "integer array: negative value in a raw array")
        out += encode_varint(number)
        prev = value
    return bytes(out)


def decode_ints(data, delta=True, count=None):
    """Inverse of ``encode_ints``.  ``count`` also rejects trailing values."""
    out = []
    pos = 0
    prev = 0
    size = len(data)
    while pos < size:
        number, pos = decode_varint(data, pos)
        value = _unzigzag(number) if delta else number
        if delta:
            value += prev
            prev = value
        out.append(value)
        if count is not None and len(out) > count:
            raise RecipeError("integer array: trailing values after %d entries" % count)
    if count is not None and len(out) != count:
        raise RecipeError("integer array: expected %d entries, got %d" % (count, len(out)))
    return out


def _b64decode(text):
    _require(isinstance(text, str), "packed integers: expected a base64 string")
    try:
        raw = text.encode("ascii")
    except UnicodeEncodeError:
        raise RecipeError("packed integers: non-ASCII base64 text")
    try:
        return base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        # Accept the URL-safe alphabet too; the content is still varint bytes, not game data.
        try:
            raw = raw.translate(bytes.maketrans(b"-_", b"+/"))
            return base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise RecipeError("packed integers: invalid base64 (%s)" % exc)


def pack_ints(values, delta=True):
    """Delta+varint integer list -> base64 text (used for zlog / instance ids)."""
    return base64.b64encode(encode_ints(values, delta=delta)).decode("ascii")


def unpack_ints(text, delta=True, count=None):
    """Base64 text -> integer list (inverse of ``pack_ints``)."""
    return decode_ints(_b64decode(text), delta=delta, count=count)


# Short names used by the recorder/replay code and in the design doc.
put_varint = encode_varint
get_varint = decode_varint
encode_delta = encode_ints
decode_delta = decode_ints
varint_encode = encode_varint
varint_decode = decode_varint
delta_encode = encode_ints
delta_decode = decode_ints
pack_delta = pack_ints
unpack_delta = unpack_ints


# ----------------------------------------------------------------------------------- file hashing
def hash_file(path):
    """Return ``(size, sha256_hex)`` for one file.  Read-only."""
    digest = hashlib.sha256()
    size = 0
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            size += len(chunk)
            digest.update(chunk)
    return size, digest.hexdigest()


def file_entry(path):
    """``{"size": ..., "sha256": ...}`` for one file (a recipe's ``files`` value)."""
    size, digest = hash_file(path)
    return {"size": size, "sha256": digest}


def hash_files(game_root, relpaths):
    """Hash a list of install-relative paths under ``game_root`` -> ``{relpath: file_entry}``."""
    out = {}
    for rel in relpaths:
        _check_relpath(rel)
        out[rel] = file_entry(os.path.join(game_root, *rel.split("/")))
    return out


def _file_fields(entry, where):
    if isinstance(entry, dict):
        _require("size" in entry and "sha256" in entry,
                 "%s: expected size and sha256" % where)
        size, digest = entry["size"], entry["sha256"]
    elif isinstance(entry, (tuple, list)) and len(entry) == 2:
        size, digest = entry
    else:
        raise RecipeError("%s: expected {size, sha256}" % where)
    _check_int(size, where + ".size", 0, MAX_FILE_SIZE)
    _check_hash(digest, where + ".sha256")
    return size, digest


def _gamekey(files):
    """sha256 over sorted ``(relpath, size, sha256)`` entries, NUL-separated and newline-ended."""
    _require(isinstance(files, dict), "files: expected an object")
    for rel in files:
        _check_relpath(rel, "files key")
    chunks = []
    for rel in sorted(files):
        size, digest = _file_fields(files[rel], "files[%r]" % rel)
        chunks.append(rel.encode("utf-8") + b"\0" + str(size).encode("ascii") + b"\0"
                      + digest.encode("ascii") + b"\n")
    return hashlib.sha256(b"".join(chunks)).hexdigest()


gamekey = _gamekey
files_key = _gamekey
game_key = _gamekey


def recipe_key(recipe):
    """The three-part lookup key: ``(conv, pack_rev, gamekey)``."""
    _require(isinstance(recipe, dict), "recipe: expected an object")
    return recipe.get("conv"), recipe.get("pack_rev"), recipe.get("gamekey")


def key_matches(recipe, *, conv, pack_rev, files=None, gamekey=None):
    """True when the recipe is valid *and* belongs to this converter/install."""
    try:
        validate(recipe, conv=conv, pack_rev=pack_rev, files=files, gamekey=gamekey)
        return True
    except (RecipeError, TypeError, ValueError):
        return False


matches = key_matches


def verify_files(recipe, game_root, relpaths=None):
    """Re-hash the player's files and compare them with the recipe.

    With ``relpaths=None`` every file in the recipe is checked; with a subset only those are
    checked.  A size/hash difference raises ``RecipeError`` (the caller falls back to a full
    convert).  The game directory is only read.
    """
    _require(isinstance(recipe, dict) and isinstance(recipe.get("files"), dict),
             "recipe: no files table")
    files = recipe["files"]
    names = sorted(files) if relpaths is None else list(relpaths)
    for rel in names:
        _check_relpath(rel, "files key")
        _require(rel in files, "recipe: file %r is not in the recipe" % rel)
        size, digest = _file_fields(files[rel], "files[%r]" % rel)
        actual_size, actual_digest = hash_file(os.path.join(game_root, *rel.split("/")))
        if (actual_size, actual_digest) != (size, digest):
            raise RecipeError("game file differs from recipe: %s" % rel)
    if relpaths is None and _gamekey(files) != recipe.get("gamekey"):
        raise RecipeError("recipe: gamekey does not match the files table")
    return True


def recipe_filename(recipe):
    """The published file name for a recipe: ``<gamekey>.grc``."""
    _require(isinstance(recipe, dict), "recipe: expected an object")
    _check_hash(recipe.get("gamekey"), "gamekey")
    return recipe["gamekey"] + ".grc"


# ------------------------------------------------------------------------------------ validation
def _check_index_array(value, where, packed_delta=False):
    if isinstance(value, str):
        _check_packed(value, where, delta=packed_delta)
        return
    _require(isinstance(value, (list, tuple)), "%s: expected an integer array" % where)
    for i, item in enumerate(value):
        _check_int(item, "%s[%d]" % (where, i), 0, MAX_INDEX)


def _check_packed(text, where, delta=False):
    """Validate a base64 varint array and its resolved u32 indices.

    ``delta`` selects the canonical encoding used for zlog / instance ids (zigzag deltas);
    otherwise the values are raw varints.  Either way every resolved entry must be a u32 index.
    """
    raw = _b64decode(text)
    values = decode_ints(raw, delta=delta)
    _require(len(values) <= MAX_PACKED_INTS, "%s: packed array too long" % where)
    for i, item in enumerate(values):
        _check_int(item, "%s[%d]" % (where, i), 0, MAX_INDEX)


def _check_index_array_count(value, where, packed_delta=False):
    """Validate an index array and return its entry count (packed arrays are decoded)."""
    if isinstance(value, str):
        raw = _b64decode(value)
        values = decode_ints(raw, delta=packed_delta)
        _require(len(values) <= MAX_PACKED_INTS, "%s: packed array too long" % where)
        for i, item in enumerate(values):
            _check_int(item, "%s[%d]" % (where, i), 0, MAX_INDEX)
        return len(values)
    _check_index_array(value, where)
    return len(value)


def _check_file_entry(entry, where):
    _require(isinstance(entry, dict), "%s: expected {size, sha256}" % where)
    _require("size" in entry, "%s: missing size" % where)
    _require("sha256" in entry, "%s: missing sha256" % where)
    _check_int(entry["size"], where + ".size", 0, MAX_FILE_SIZE)
    _check_hash(entry["sha256"], where + ".sha256")


def _check_tex(tex, where):
    _require(isinstance(tex, dict), "%s: expected a texture table" % where)
    for key, entry in tex.items():
        w = "%s[%r]" % (where, key)
        _check_texkey(key, where)
        _require(isinstance(entry, dict), "%s: expected an object" % w)
        _require(entry.get("mode") in TEX_MODES, "%s.mode: expected one of %s" %
                 (w, ", ".join(sorted(TEX_MODES))))
        if "mip" in entry:
            _check_int(entry["mip"], w + ".mip", 0, 31)
        if entry.get("mode") == "mip":
            _require("mip" in entry, "%s: mode mip needs a mip level" % w)
        for field in ("w", "h"):
            if field in entry:
                _check_int(entry[field], "%s.%s" % (w, field), 1, MAX_DIM)
        if entry.get("mode") == "resize":
            _require("w" in entry and "h" in entry, "%s: mode resize needs w and h" % w)
        for field in ("alpha", "alpha_class"):
            if field in entry:
                alpha = entry[field]
                if isinstance(alpha, str):
                    _require(alpha in ALPHA_CLASSES, "%s.%s: unknown alpha class %r" %
                             (w, field, alpha))
                else:
                    _check_int(alpha, "%s.%s" % (w, field), 0, 15)


def _check_rect(rect, where, width=None, height=None):
    if isinstance(rect, (tuple, list)):
        _require(len(rect) == 4, "%s: rectangle needs x, y, w, h" % where)
        x, y, rw, rh = rect
    elif isinstance(rect, dict):
        _require(all(k in rect for k in ("x", "y", "w", "h")),
                 "%s: rectangle needs x, y, w, h" % where)
        x, y, rw, rh = rect["x"], rect["y"], rect["w"], rect["h"]
    else:
        raise RecipeError("%s: expected a rectangle" % where)
    _check_int(x, where + ".x", 0, MAX_DIM)
    _check_int(y, where + ".y", 0, MAX_DIM)
    _check_int(rw, where + ".w", 1, MAX_DIM)
    _check_int(rh, where + ".h", 1, MAX_DIM)
    if width is not None:
        _require(x + rw <= width, "%s: rectangle exceeds atlas width" % where)
    if height is not None:
        _require(y + rh <= height, "%s: rectangle exceeds atlas height" % where)


def _check_atlas(atlas, where):
    _require(isinstance(atlas, dict), "%s: expected an atlas object" % where)
    width = atlas.get("w", atlas.get("W"))
    height = atlas.get("h", atlas.get("H"))
    _require(width is not None, "%s: missing atlas width" % where)
    _require(height is not None, "%s: missing atlas height" % where)
    _check_int(width, where + ".w", 1, MAX_DIM)
    _check_int(height, where + ".h", 1, MAX_DIM)
    if "shrink" in atlas:
        _check_int(atlas["shrink"], where + ".shrink", 0, MAX_DIM)
    rects = atlas.get("rects", [])
    _require(isinstance(rects, (list, dict)), "%s.rects: expected a list or table" % where)
    if isinstance(rects, dict):
        for key, rect in rects.items():
            _check_texkey(key, where + ".rects")
            _check_rect(rect, "%s.rects[%r]" % (where, key), width, height)
    else:
        for i, rect in enumerate(rects):
            _check_rect(rect, "%s.rects[%d]" % (where, i), width, height)


def _check_params(params, where):
    _require(isinstance(params, dict), "%s: expected a parameter object" % where)
    for key, value in params.items():
        _check_int(value, "%s.%s" % (where, key), 0, MAX_INDEX)


def _check_inst(inst, where):
    if isinstance(inst, dict):
        _require("ids" in inst or "tier" in inst or "tiers" in inst,
                 "%s: expected ids/tier" % where)
        ids = inst.get("ids")
        tier = inst.get("tier", inst.get("tiers"))
        count = (_check_index_array_count(ids, where + ".ids", packed_delta=True)
                 if ids is not None else None)
        if tier is not None:
            tier_count = _check_index_array_count(tier, where + ".tier", packed_delta=False)
            if count is not None:
                _require(count == tier_count, "%s: ids/tier lengths differ" % where)
    else:
        _check_index_array(inst, where, packed_delta=True)


def _check_map(value, where):
    if isinstance(value, (list, tuple)):
        _require(6 <= len(value) <= MAX_FLOAT_ARRAY,
                 "%s: expected 6..%d affine numbers" % (where, MAX_FLOAT_ARRAY))
        for i, item in enumerate(value):
            _require(_is_number(item), "%s[%d]: expected a number" % (where, i))
        return
    _require(isinstance(value, dict), "%s: expected an affine object" % where)
    if "affine" in value:
        affine = value["affine"]
        _require(isinstance(affine, (list, tuple)) and 6 <= len(affine) <= MAX_FLOAT_ARRAY,
                 "%s.affine: expected 6..%d numbers" % (where, MAX_FLOAT_ARRAY))
        for i, item in enumerate(affine):
            _require(_is_number(item), "%s.affine[%d]: expected a number" % (where, i))
    if "score" in value:
        _require(_is_number(value["score"]), "%s.score: expected a number" % where)


def _check_entry(entry, kind, where):
    _require(isinstance(entry, dict), "%s: expected an object" % where)
    if "kind" in entry:
        _require(entry["kind"] in KINDS, "%s.kind: unknown kind %r" % (where, entry["kind"]))
        _require(entry["kind"] == kind, "%s.kind: expected %r" % (where, kind))
    for field in ("edges", "coll", "zq"):
        if field in entry:
            _check_index_array(entry[field], "%s.%s" % (where, field))
    if "inst" in entry:
        _check_inst(entry["inst"], where + ".inst")
    if "tex" in entry:
        _check_tex(entry["tex"], where + ".tex")
    if "atlas" in entry:
        _check_atlas(entry["atlas"], where + ".atlas")
    if "params" in entry:
        _check_params(entry["params"], where + ".params")
    if kind == "track":
        if "zlog" in entry:
            _check_index_array(entry["zlog"], "%s.zlog" % where, packed_delta=True)
        if "collision_regions" in entry:
            _check_index_array(entry["collision_regions"], "%s.collision_regions" % where)
        if "s_line" in entry:
            _require(_is_number(entry["s_line"]), "%s.s_line: expected a number" % where)
        if "map" in entry:
            _check_map(entry["map"], where + ".map")
        if "lvl" in entry:
            _check_int(entry["lvl"], where + ".lvl", 0, MAX_INDEX)


def validate(recipe, *, conv=None, pack_rev=None, gamekey=None, files=None, check_gamekey=True):
    """Structural + bounds validation.

    ``conv``/``pack_rev``/``gamekey``/``files`` are optional *expectations* for this install; a
    mismatch raises ``RecipeError``.  ``check_gamekey`` also verifies the recipe's own ``files``
    table (default on).  Returns the recipe for convenient chaining.
    """
    _require(isinstance(recipe, dict), "recipe: expected a JSON object")
    for field in ("format", "game", "conv", "pack_rev", "gamekey", "files"):
        _require(field in recipe, "recipe: missing %r" % field)

    _require(_is_int(recipe["format"]) and recipe["format"] == FORMAT,
             "recipe.format: unsupported format %r (expected %d)" % (recipe["format"], FORMAT))
    _require(isinstance(recipe["game"], str) and GAME_RE.match(recipe["game"]) is not None,
             "recipe.game: bad game key %r" % (recipe["game"],))
    _require(isinstance(recipe["conv"], str) and CONV_RE.match(recipe["conv"]) is not None,
             "recipe.conv: bad converter version %r" % (recipe["conv"],))
    _check_int(recipe["pack_rev"], "recipe.pack_rev", 0, MAX_INDEX)
    _check_hash(recipe["gamekey"], "recipe.gamekey")

    files_table = recipe["files"]
    _require(isinstance(files_table, dict), "recipe.files: expected an object")
    for rel, entry in files_table.items():
        _check_relpath(rel, "files key")
        _check_file_entry(entry, "files[%r]" % rel)

    if files is not None:
        expected = _gamekey(files)
        _require(gamekey is None or gamekey == expected,
                 "expected gamekey argument disagrees with the supplied file set")
        expected_gamekey = expected
    else:
        expected_gamekey = gamekey
    if check_gamekey:
        actual = _gamekey(files_table)
        _require(recipe["gamekey"] == actual,
                 "recipe.gamekey does not match its files table")
    if expected_gamekey is not None:
        _require(recipe["gamekey"] == expected_gamekey,
                 "recipe.gamekey does not match the expected game files")

    if conv is not None:
        _require(recipe["conv"] == conv, "recipe.conv: expected %r, got %r" %
                 (conv, recipe["conv"]))
    if pack_rev is not None:
        _require(recipe["pack_rev"] == pack_rev, "recipe.pack_rev: expected %r, got %r" %
                 (pack_rev, recipe["pack_rev"]))

    region = recipe.get("region", {})
    _require(isinstance(region, dict), "recipe.region: expected an object")
    for region_id, rentry in region.items():
        _check_id(region_id, "region key")
        _require(isinstance(rentry, dict), "region[%r]: expected an object" % region_id)
        if "plan" in rentry:
            _check_hash(rentry["plan"], "region[%r].plan" % region_id)
        tiles = rentry.get("tiles", {})
        _require(isinstance(tiles, dict), "region[%r].tiles: expected an object" % region_id)
        for tile_id, tile in tiles.items():
            _check_id(tile_id, "tile key")
            _check_entry(tile, "tile", "region[%r].tiles[%r]" % (region_id, tile_id))

    tracks = recipe.get("tracks", {})
    _require(isinstance(tracks, dict), "recipe.tracks: expected an object")
    for track_id, track in tracks.items():
        _check_id(track_id, "track key")
        _check_entry(track, "track", "tracks[%r]" % track_id)
    return recipe


# ------------------------------------------------------------------------------------- linting
def _where(path):
    text = ""
    for seg in path:
        if isinstance(seg, int) and not isinstance(seg, bool):
            text += "[%d]" % seg
        elif text:
            text += "." + str(seg)
        else:
            text = str(seg)
    return text or "recipe"


def _key_at(path):
    for seg in reversed(path):
        if isinstance(seg, str):
            return seg
    return None


def _float_allowed(path):
    key = _key_at(path)
    if key in ("s_line", "map"):
        return True
    return key in ("affine", "score") and "map" in path


def _check_string(value, path, problems):
    key = _key_at(path)
    where = _where(path)
    if key in STRING_KEYS:
        return
    if key == "alpha" and value in ALPHA_CLASSES:
        return
    if key in PACKED_KEYS:
        try:
            _check_packed(value, where, delta=key in ("zlog", "inst", "ids"))
        except RecipeError as exc:
            problems.append("%s: %s" % (where, exc))
        return
    problems.append("%s: string content is not allowed (key %r)" % (where, key))


def _walk(value, path, problems):
    if isinstance(value, bool):
        problems.append("%s: boolean is not a recipe value" % _where(path))
    elif isinstance(value, (bytes, bytearray, memoryview)):
        problems.append("%s: byte blob is not allowed (%d bytes)" % (_where(path), len(value)))
    elif isinstance(value, int):
        return
    elif isinstance(value, float):
        if not math.isfinite(value):
            problems.append("%s: non-finite float" % _where(path))
        elif not _float_allowed(path):
            problems.append("%s: float/coordinate is not allowed" % _where(path))
    elif isinstance(value, str):
        _check_string(value, path, problems)
    elif isinstance(value, (list, tuple)):
        key = _key_at(path)
        # atlas.rects is a list OR a table keyed by texture u32 (validator accepts both); a table
        # entry is a [x, y, w, h] integer array whose key is the texture id, not "rects".
        rect_table = len(path) >= 2 and path[-2] == "rects" and "atlas" in path
        if key not in LIST_KEYS and not rect_table:
            problems.append("%s: integer array under a non-whitelisted key %r" %
                            (_where(path), key))
        if len(value) > MAX_FLOAT_ARRAY and any(isinstance(x, float) for x in value):
            problems.append("%s: float array longer than %d entries" %
                            (_where(path), MAX_FLOAT_ARRAY))
        for i, item in enumerate(value):
            _walk(item, path + (i,), problems)
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                problems.append("%s: non-string key %r" % (_where(path), key))
            _walk(item, path + (key,), problems)
    else:
        problems.append("%s: unsupported value type %s" % (_where(path), type(value).__name__))


def _unknown(mapping, allowed, path, problems):
    if not isinstance(mapping, dict):
        return
    for key in mapping:
        if not isinstance(key, str):
            problems.append("%s: non-string key %r" % (_where(path), key))
        elif key not in allowed:
            problems.append("%s: unknown key %r" % (_where(path + (key,)), key))


def _lint_entry_keys(entry, allowed, path, problems):
    _unknown(entry, allowed, path, problems)
    if not isinstance(entry, dict):
        return
    tex = entry.get("tex")
    if isinstance(tex, dict):
        for key, item in tex.items():
            where = path + ("tex", key)
            if not (isinstance(key, str) and TEXKEY_RE.match(key) and int(key) <= MAX_INDEX):
                problems.append("%s: texture key must be a decimal u32" % _where(where))
            _unknown(item, TEX_KEYS, where, problems)
    atlas = entry.get("atlas")
    if isinstance(atlas, dict):
        _unknown(atlas, ATLAS_KEYS, path + ("atlas",), problems)
        rects = atlas.get("rects")
        if isinstance(rects, dict):
            for key, rect in rects.items():
                if not (isinstance(key, str) and TEXKEY_RE.match(key) and int(key) <= MAX_INDEX):
                    problems.append("%s: rectangle key must be a texture u32" %
                                    _where(path + ("atlas", "rects", key)))
                _unknown(rect, RECT_KEYS, path + ("atlas", "rects", key), problems)
        elif isinstance(rects, list):
            for i, rect in enumerate(rects):
                if isinstance(rect, dict):
                    _unknown(rect, RECT_KEYS, path + ("atlas", "rects", i), problems)
    _unknown(entry.get("params"), PARAM_KEYS, path + ("params",), problems)
    _unknown(entry.get("map"), MAP_KEYS, path + ("map",), problems)
    _unknown(entry.get("inst"), INST_KEYS, path + ("inst",), problems)


def _lint_keys(recipe, problems):
    if not isinstance(recipe, dict):
        return
    _unknown(recipe, TOP_KEYS, (), problems)

    files = recipe.get("files")
    if isinstance(files, dict):
        for rel, entry in files.items():
            try:
                _check_relpath(rel, "files key")
            except RecipeError as exc:
                problems.append(str(exc))
            _unknown(entry, FILE_KEYS, ("files", rel), problems)

    region = recipe.get("region")
    if isinstance(region, dict):
        for region_id, rentry in region.items():
            path = ("region", region_id)
            if not (isinstance(region_id, str) and ID_RE.match(region_id)):
                problems.append("%s: bad region id" % _where(path))
            _unknown(rentry, REGION_KEYS, path, problems)
            tiles = rentry.get("tiles") if isinstance(rentry, dict) else None
            if isinstance(tiles, dict):
                for tile_id, tile in tiles.items():
                    tpath = path + ("tiles", tile_id)
                    if not (isinstance(tile_id, str) and ID_RE.match(tile_id)):
                        problems.append("%s: bad tile id" % _where(tpath))
                    _lint_entry_keys(tile, TILE_KEYS, tpath, problems)

    tracks = recipe.get("tracks")
    if isinstance(tracks, dict):
        for track_id, track in tracks.items():
            tpath = ("tracks", track_id)
            if not (isinstance(track_id, str) and ID_RE.match(track_id)):
                problems.append("%s: bad track id" % _where(tpath))
            _lint_entry_keys(track, TRACK_KEYS, tpath, problems)


def lint_problems(recipe):
    """Return every content/schema problem (empty list for a publishable recipe)."""
    if not isinstance(recipe, dict):
        return ["recipe: expected a JSON object"]
    problems = []
    _walk(recipe, (), problems)
    _lint_keys(recipe, problems)
    try:
        validate(recipe)
    except RecipeError as exc:
        message = str(exc)
        if message not in problems:
            problems.append(message)
    return problems


def lint(recipe, *, raise_errors=True):
    """Enforce the no-game-content schema.

    By default the first batch of problems is raised as ``RecipeError`` (a recipe that fails the
    lint must not be published).  ``raise_errors=False`` returns the problem list instead.
    """
    problems = lint_problems(recipe)
    if problems and raise_errors:
        head = "; ".join(problems[:8])
        if len(problems) > 8:
            head += "; ... (%d more)" % (len(problems) - 8)
        raise RecipeError("recipe lint failed: " + head)
    return problems


# -------------------------------------------------------------------------------------- codec
def _reject_constant(name):
    raise RecipeError("JSON constant %s is not allowed" % name)


def _object_no_duplicates(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise RecipeError("duplicate JSON key %r" % key)
        out[key] = value
    return out


def dumps(recipe, *, validate_recipe=True, lint_recipe=False):
    """Encode a recipe as ``GRC1\\n`` + zlib(canonical JSON)."""
    if lint_recipe:
        lint(recipe)
    elif validate_recipe:
        validate(recipe)
    try:
        text = json.dumps(recipe, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                          allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise RecipeError("recipe is not JSON-serialisable: %s" % exc)
    return MAGIC_LINE + zlib.compress(text.encode("utf-8"), 9)


def loads(blob, *, validate_recipe=True, lint_recipe=False, conv=None, pack_rev=None,
          gamekey=None, files=None):
    """Decode and validate a GRC1 blob.  Corrupt/truncated/out-of-range input -> ``RecipeError``."""
    _require(isinstance(blob, (bytes, bytearray, memoryview)), "GRC1: expected bytes")
    blob = bytes(blob)
    _require(blob.startswith(MAGIC), "GRC1: bad magic line")
    body = blob[len(MAGIC):]
    if body.startswith(b"\r\n"):
        body = body[2:]
    elif body.startswith(b"\n"):
        body = body[1:]

    try:
        stream = zlib.decompressobj()
        raw = stream.decompress(body)
        raw += stream.flush()
    except zlib.error as exc:
        raise RecipeError("GRC1: corrupt zlib stream: %s" % exc)
    if not stream.eof:
        raise RecipeError("GRC1: truncated zlib stream")
    if stream.unused_data or stream.unconsumed_tail:
        raise RecipeError("GRC1: trailing bytes after zlib stream")
    if len(raw) > MAX_UNCOMPRESSED:
        raise RecipeError("GRC1: uncompressed recipe too large")

    try:
        text = raw.decode("utf-8")
        recipe = json.loads(text, object_pairs_hook=_object_no_duplicates,
                            parse_constant=_reject_constant)
    except RecipeError:
        raise
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RecipeError("GRC1: invalid JSON: %s" % exc)

    if validate_recipe:
        validate(recipe, conv=conv, pack_rev=pack_rev, gamekey=gamekey, files=files)
    if lint_recipe:
        lint(recipe)
    return recipe


def write(recipe, path=None, *, validate_recipe=True, lint_recipe=False):
    """Write a recipe to ``path`` (creating parent directories); return the path.

    With no ``path``, return the encoded bytes instead (same as ``dumps``).
    """
    blob = dumps(recipe, validate_recipe=validate_recipe, lint_recipe=lint_recipe)
    if path is None:
        return blob
    path = os.fspath(path)
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(blob)
    return path


def load(path, *, validate_recipe=True, lint_recipe=False, conv=None, pack_rev=None,
         gamekey=None, files=None):
    """Read and decode a recipe from ``path``."""
    with open(path, "rb") as fh:
        blob = fh.read()
    return loads(blob, validate_recipe=validate_recipe, lint_recipe=lint_recipe, conv=conv,
                 pack_rev=pack_rev, gamekey=gamekey, files=files)


def read(source, **kwargs):
    """Read from a path or decode a GRC1 byte string (convenience wrapper)."""
    if isinstance(source, (bytes, bytearray, memoryview)):
        return loads(source, **kwargs)
    return load(source, **kwargs)


# Friendly aliases used by the builder/companion code.
encode = dumps
decode = loads
save = write
dumps_recipe = dumps
loads_recipe = loads
read_recipe = read
write_recipe = write
load_recipe = load
save_recipe = write
validate_recipe = validate
lint_recipe = lint


# ------------------------------------------------------------------------------------------ cli
def _main(argv=None):
    parser = argparse.ArgumentParser(description="GRC1 recipe codec / lint")
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("lint", "show", "key"):
        cmd = sub.add_parser(name)
        cmd.add_argument("path")
    args = parser.parse_args(argv)
    try:
        recipe = load(args.path)
        if args.cmd == "lint":
            problems = lint(recipe, raise_errors=False)
            if problems:
                for problem in problems:
                    print("FAIL " + problem, file=sys.stderr)
                return 2
            print("ok %s" % args.path)
        elif args.cmd == "show":
            print(json.dumps(recipe, indent=2, sort_keys=True))
        else:
            print(recipe["gamekey"])
        return 0
    except (OSError, RecipeError) as exc:
        print("recipe: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(_main())
