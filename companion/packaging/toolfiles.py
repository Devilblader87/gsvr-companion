"""The converter scripts the frozen build bundles into _internal/tools (gsvr.spec) — one list, checked.

BUGS C-SYNC (warcraft3/docs/BUGS.md): gsvr.spec and tools/sync_war3.sh each had their own file list; w3spellart.py
was in neither, so every frozen companion skipped the spell art, and w3missileart.py would have crashed w3pack.
tool_files() returns the entry scripts plus everything they import from tools/ (transitively); missing_imports()
is what the selftest checks for any explicit list.
"""
import os
import re

ENTRIES = ["pack.py", "modelpack.py", "w3pack.py", "previewpack.py",       # what --run-converter starts (builder.py)
           "nfsu2_pack.py", "shared_atlas.py", "nfsu2_sound.py", "nfsu2_art.py", "nfsu2_feng.py", "nfsu2_music.py", "nfsu2_career.py", "nfsu2_vphy.py", "nfsu2_ui_pack.py", "nfsu2_feng_manifest.py", "ut2004_pack.py", "gtavc_pack.py", "gtavc_loot_pack.py",                                   # Need for Speed Underground 2 (companion/nfsu2.py): packs, sound packs
           "w3info.py", "war3fs.py", "w3mapfolders.py",                      # imported by companion/war3.py (lobby map info)
           "zfix_pack.py"]                                                      # z-fighting pass after every GSV3 / GSN1 build (builder.zfix_postpass)
_IMPORT = re.compile(r'^\s*(?:import|from)\s+([A-Za-z_]\w*)(?:\s+as\s+\w+)?', re.M)
_IMPORT_LIST = re.compile(r'^\s*import\s+([A-Za-z_][\w ,.]*?)\s*(?:#.*)?$', re.M)      # "import navgen, nodegraph": every name of the list


def _imports(path):
    """module names a script imports (also each name of a comma list: pack.py's `import navgen, nodegraph` bundled
    navgen only, so the frozen companion 0.9.31 failed every map with ModuleNotFoundError 'nodegraph')."""
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    out = set(_IMPORT.findall(text))
    for line in _IMPORT_LIST.findall(text):
        for part in line.split(","):
            name = part.split(" as ")[0].strip().split(".")[0]
            if name.isidentifier():
                out.add(name)
    return out


def missing_imports(tools, files):
    """-> sorted 'mod.py (imported by x.py)' for local tools modules that files import but do not contain."""
    have = set(files)
    out = set()
    for f in files:
        for mod in _imports(os.path.join(tools, f)):
            if os.path.isfile(os.path.join(tools, mod + ".py")) and mod + ".py" not in have:
                out.add("%s (imported by %s)" % (mod + ".py", f))
    return sorted(out)


def tool_files(tools):
    """the entries + their transitive tools/ imports, in a stable order."""
    files, todo = [], list(ENTRIES)
    while todo:
        f = todo.pop(0)
        if f in files or not os.path.isfile(os.path.join(tools, f)):
            continue
        files.append(f)
        for mod in sorted(_imports(os.path.join(tools, f))):
            if os.path.isfile(os.path.join(tools, mod + ".py")):
                todo.append(mod + ".py")
    return files
