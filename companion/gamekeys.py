"""Per-game converter cache keys (comp-scheduler, the ROSE pattern): the key of a game's packs is a hash of ONLY that game's converter modules,
its pack format version and (per pack, in the builders) the game files. A companion update that changes another game's converter - or none -
keeps every pack of this game valid.

  closure(tools_dir, entry)      the converter modules of a script: entry + every module of tools_dir it imports, transitively
                                 (static import scan, lazy imports inside functions included; stdlib / third party are not modules of tools_dir)
  converter_hash(tools_dir, entry)   sha1 over the closure's (name, content)
  converter_key(game, tools_dir)  '<game>-<hash12>-f<format>'  (what status / tests show; the builders' cache keys build on the same pieces)

builder.Converter._version used to hash EVERY tools/*.py when the converter has no --version (pack.py): editing nfsu2_pack.py then rebuilt every
Half-Life / Counter-Strike map pack. It now hashes closure('pack.py'). NFSU2 (nfsu2.source_version) and plug-in games already hash
only their own *_SOURCE.txt / module files; ROSE / RO use their vendored VERSION + per-pack PACK_REV; modelpack uses '<VERSION>-<mod>-r<PACK_REV>'.
Stdlib only."""
import ast, hashlib, os, warnings

# game -> (entry script of the converter in tools/, pack format version). The format is a number the converter family bumps when the pack layout
# changes (GSV3 = 3, GSN1 = 1 ...); the content hash covers every converter edit, the format makes a layout change explicit in the key.
GAMES = {
    "hl": ("pack.py", 3),             # Half-Life family + Counter-Strike maps (GSV3)
    "war3": ("w3pack.py", 1),         # Warcraft III maps (W3P1)
    "nfsu2": ("nfsu2_pack.py", 1),    # NFSU2 GSN1
    "holo": ("previewpack.py", 1),    # hologram bundles
}


def _imports(path):
    """module names imported anywhere in a python file (top level or inside functions)"""
    try:
        with open(path, "rb") as fh, warnings.catch_warnings():
            warnings.simplefilter("ignore")                  # a converter docstring with a stray backslash must not spam the log
            tree = ast.parse(fh.read(), filename=path)
    except (OSError, SyntaxError, ValueError):
        return set()
    out = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            out.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.level == 0 and n.module:
            out.add(n.module.split(".")[0])
    return out


def closure(tools_dir, entry):
    """sorted file names of `entry` and every module of tools_dir it imports (transitively); [] when entry is missing"""
    if not os.path.isfile(os.path.join(tools_dir, entry)):
        return []
    seen, todo = set(), [entry]
    while todo:
        fn = todo.pop()
        if fn in seen:
            continue
        seen.add(fn)
        for m in _imports(os.path.join(tools_dir, fn)):
            cand = m + ".py"
            if cand not in seen and os.path.isfile(os.path.join(tools_dir, cand)):
                todo.append(cand)
    return sorted(seen)


def converter_hash(tools_dir, entry):
    """sha1 hex over the closure's names + contents; '' when the entry script is missing"""
    names = closure(tools_dir, entry)
    if not names:
        return ""
    h = hashlib.sha1()
    for fn in names:
        try:
            with open(os.path.join(tools_dir, fn), "rb") as fh:
                h.update(fn.encode() + b"\0" + fh.read() + b"\0")
        except OSError:
            return ""
    return h.hexdigest()


def converter_key(game, tools_dir):
    """'<game>-<12 hex>-f<format>' of a game's converter (hl / war3 / nfsu2 / holo); 'rose' / 'ro' use their vendored VERSION"""
    if game in ("rose", "ro"):
        import importlib
        mod = importlib.import_module("rose_conv" if game == "rose" else "ro_conv")
        return "%s-%s" % (game, getattr(mod, "VERSION", "?"))
    entry, fmt = GAMES[game]
    h = converter_hash(tools_dir, entry)
    return "%s-%s-f%d" % (game, h[:12] or "unknown", fmt)
