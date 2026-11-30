"""ROSE w38 LOOK (companion-owned, like rose_skillvis.py: the vendored rose_effects.py stays byte-identical to rose-vrchat).

Effect blend "screen" (docs/design/rose_effects.md 7.2, rose_w20_optics_audit.md item 6): a part whose destination factor is InvSrcColor (D3D blend code 4; 12 retail parts)
drew additive. rose_effects.blend_mode(src, dst) now returns SCREEN_MODE + src x 3 for it. The mode is 0..14 for every other blend, so 15..29 is free: the GsvrRoseFx /
GsvrRoseFxMesh shaders split at 14.5 and draw colour + dst x (1 - min(r, g, b)) - screen is colour + dst x (1 - colour) per channel; the premultiplied blend has ONE factor,
so the grey part of the colour is used (exact for grey light, additive for a pure colour). Old runtimes see a mode >= 15 only in a pack built by this version (PACK_REV avatar 6).
No number or text of the game is committed.
"""
import rose_effects as E

SCREEN_MODE = 15
DST_INVSRCCOLOR = 4
_orig = {}


def screen_blend_mode(src, dst):
    """blend_mode for the modes of rose_effects plus screen: dst code 4 (InvSrcColor) -> SCREEN_MODE + src x 3 + One (the source factors stay the original's)"""
    if dst == DST_INVSRCCOLOR:
        return SCREEN_MODE + E.blend_mode(src, 2) - E.DST_ONE
    return _orig['blend_mode'](src, dst)


def install():
    """replaces rose_effects.blend_mode once (idempotent); every caller inside rose_effects looks the name up in the module at call time"""
    if _orig:
        return
    _orig['blend_mode'] = E.blend_mode
    E.blend_mode = screen_blend_mode
    E.SCREEN_MODE = SCREEN_MODE
