#!/usr/bin/env python3
"""Compile local FEng sources to a reusable FGUI pack; never modify the install.

python tools/nfsu2_ui_pack.py manifest.json /tmp/feng-preview
Manifest paths are relative to the manifest. Required: packages[], textures[],
languages {EN,DE,JA: {strings, encoding, fonts[]}}. Optional screens[] filter,
annotations {screen: {elements: {guid: overrides}, navigation, allow_overlap}}.
Outputs every screen/language PNG + diagnostics. Failed layouts produce no pack.
--require-navigation additionally rejects undecoded flow (production gate).
"""
import argparse
import copy
import json
from pathlib import Path
import sys
import struct
import tempfile
import shutil

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nfsu2_feng as F
import nfsu2_feng_nav as NAV
sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'common'/'ui'))
import feng_ui as UI
LayoutError = UI.LayoutError


def resolve_spec(root):
    """-> (spec, base dir, local manifest path or None). The owner's GSVR/feng-manifest.json wins; without one the
    bindings are generated from the install itself (tools/nfsu2_feng_manifest.py, hashes only, nothing is written)."""
    root = Path(root).resolve()
    local = (root/'GSVR'/'feng-manifest.json').resolve()
    if local.exists():
        if not local.is_relative_to(root):
            raise UI.LayoutError('FEng manifest must remain inside the owned install')
        return json.loads(local.read_text(encoding='utf8')), local.parent, local
    import nfsu2_feng_manifest as M
    spec, _report = M.build(root)
    return spec, root/'GSVR', None


def manifest_inputs(root):
    """Controller/state bindings and every input file. Never write into the owner's install."""
    root = Path(root).resolve()
    spec, base, local = resolve_spec(root)
    paths = [local] if local else []
    for path in spec['packages'] + spec['textures']:
        paths.append((base/path).resolve())
    for lang in spec['languages'].values():
        paths.extend((base/path).resolve() for path in [lang['strings']]+lang['fonts'])
    for path in paths:
        if not path.is_relative_to(root):
            raise UI.LayoutError('companion FEng inputs must remain inside the owned install')
    return local, sorted(set(paths))


def validate_header(path):
    raw = Path(path).read_bytes()
    decoded = UI.decode_pack(raw)
    if decoded['version'] != 2:
        raise UI.LayoutError('companion requires an interactive FGUI v2 pack')
    # EN and DE are required; a language whose table is empty in the owner's install (the US/EU install ships an
    # empty Japanese.bin) is simply absent and the host keeps the existing menus for it.
    for lang in range(2):
        for role in range(1, 7):
            if not any(row[3] == role and row[4] == lang for row in decoded['screens']):
                raise UI.LayoutError('missing required screen role/language')
    return len(raw)


def build_install(root, destination):
    destination = Path(destination)
    destination.unlink(missing_ok=True)
    spec, base, _local = resolve_spec(root)
    manifest_inputs(root)           # path containment check
    # Diagnostics live in the companion cache alongside the destination, never the install.
    tmp = tempfile.mkdtemp(prefix='feng-', dir=destination.parent)
    try:
        build(None, tmp, require_navigation=True, spec=spec, base=base)
        candidate = Path(tmp)/'menus.fgui'
        validate_header(candidate)
        destination.write_bytes(candidate.read_bytes())
    except Exception:
        print('FEng diagnostics: '+tmp, file=sys.stderr)
        raise
    else:
        shutil.rmtree(tmp)


def derive_texture(tex, key, a, b):
    """Texture copy for a 90-degree/transposed quad: screen x takes local y (sign a), screen y local x (sign b).
    FGUI quads are axis aligned and only carry uv, so the rotation is baked into a new texture (identical to the
    native renderer's result for 'signed permutation' transforms, which is all the original menus use)."""
    new = '%s~%s%s' % (key, 'p' if a > 0 else 'n', 'p' if b > 0 else 'n')
    if new not in tex:
        t = tex[key]
        W, H = t['w'], t['h']          # derived width = H, height = W
        src = t['rgba']
        out = bytearray(W*H*4)
        for Y in range(W):
            ix = Y if b > 0 else W-1-Y
            for X in range(H):
                iy = X if a > 0 else H-1-X
                s0 = (iy*W+ix)*4
                d0 = (Y*H+X)*4
                out[d0:d0+4] = src[s0:s0+4]
        tex[new] = dict(w=H, h=W, rgba=bytes(out))
    return new


def sgn(v):
    return 1 if v > 0 else -1


def label_text(strings, value):
    h = int(value, 16) if isinstance(value, str) else int(value)
    if h not in strings or not strings[h]:
        raise UI.LayoutError('label %08x missing in language table' % h)
    return strings[h]


def convert_package(pk, strings, language, annotation, tex):
    lay = F.layout(pk, strings)
    fr = F.frames(pk)
    decoded = NAV.decode(pk)
    screen = dict(name=lay['name'], language=language, size=lay['screen'], elements=[],
                  navigation=copy.deepcopy(annotation.get('navigation', decoded)), source_navigation=decoded,
                  role=annotation.get('role', 'none'), allow_overlap=annotation.get('allow_overlap', []))
    originals = {str(o['guid']): o for o in pk['objects'] if 'guid' in o}
    for e in lay['elements']:
        if e['type'] == 'group':
            continue
        ident = str(e['guid'])
        el = dict(id=ident, type='text' if e['type'] == 'string' else e['type'], z=e['z'],
                  visible=not e['hidden_offscreen'] and e['alpha_effective'] > 0,
                  rgba=e['rgba'][:3]+[round(255*e['alpha_effective'])],
                  control=bool(int(e['flags'], 16) & 0x10000000))
        source = originals[ident]
        state = F.init_state(source)
        M = fr[e['guid']]['chain']
        cx, cy = fr[e['guid']]['pos']
        problem = None
        if not F._signed_perm(M):
            problem = 'unresolved rotation/pivot'
        if any(abs(v) > 1e-5 for v in source.get('data', {}).get('pivot', [0, 0, 0])):
            problem = 'unresolved rotation/pivot'
        if e['type'] == 'string':
            if M[0][1] or M[1][0] or M[0][0] <= 0 or M[1][1] <= 0:
                problem = 'unresolved rotation/pivot'
            for k in ('font', 'leading', 'max_width', 'justify', 'text'):
                el[k] = e[k]
            el['scale'] = round(e['scale']*(M[0][0] if M[0][0] > 0 else 1), 4)
            el['center'] = [round(cx, 2), round(cy, 2)]
            found = e['label_hash'] != '00000000' and int(e['label_hash'], 16) in lay_strings(strings)
            el['text_resolved'] = bool(found)
            el['label_hash'] = e['label_hash']
        elif e['type'] == 'image':
            size = state.get('size', [0, 0, 0])
            res = pk['resources'][source['res']] if source.get('res', 0) < len(pk['resources']) else None
            texkey = str(int(e['tex_key'], 16)) if e['tex_key'] and res and res['type'] != 'untextured' else None
            uv = list(e['uv'])
            w, h = size[0], size[1]
            if not problem:
                if M[0][0]:      # axis aligned: flips only
                    W, H = abs(M[0][0])*w, abs(M[1][1])*h
                    if M[0][0] < 0: uv[0], uv[2] = uv[2], uv[0]
                    if M[1][1] < 0: uv[1], uv[3] = uv[3], uv[1]
                else:            # quarter turn / transpose: bake into a derived texture
                    W, H = abs(M[0][1])*h, abs(M[1][0])*w
                    a, b = sgn(M[0][1]), sgn(M[1][0])
                    if texkey is not None and texkey in tex and el['visible']:
                        du, dv = uv[2]-uv[0], uv[3]-uv[1]
                        uc, vc = uv[0]+du/2, uv[1]+dv/2
                        Uc, Vc = .5+a*(vc-.5), .5+b*(uc-.5)
                        texkey = derive_texture(tex, texkey, a, b)
                        uv = [Uc-dv/2, Vc-du/2, Uc+dv/2, Vc+du/2]
                el.update(rect=[round(cx-W/2, 3), round(cy-H/2, 3), round(W, 3), round(H, 3)], texture=texkey, uv=[round(v, 6) for v in uv])
            else:
                el.update(rect=e['rect'], texture=texkey, uv=uv)
        el['source_hash'] = e['hash']
        el['source_scripts'] = source.get('scripts', [])
        if el['visible'] and problem:
            el['type'] = problem
        if el['visible'] and int(e['flags'], 16) & 0x100000:
            el['type'] = 'unresolved library instance'
        ov = copy.deepcopy(annotation.get('elements', {}).get(ident, {}))
        if 'label' in ov:
            el['text'] = label_text(strings, ov.pop('label'))
            el['text_resolved'] = True
        if 'literal' in ov:      # fixed, non-localised content the original draws (numbers, separators)
            el['text'] = ov.pop('literal')
            el['text_resolved'] = True
        if 'texture_hash' in ov:
            raw = ov.pop('texture_hash')
            key = str(int(raw, 16) if isinstance(raw, str) else raw)
            if key not in tex:
                raise UI.LayoutError('missing texture override '+key)
            el['texture'] = key
            if el['type'].startswith('unresolved'):
                el['type'] = 'image'
        if 'resolved' in ov:
            el['text_resolved'] = bool(ov.pop('resolved'))
        el.update(ov)
        if el['visible'] and el['type'] == 'text' and not el.get('text_resolved', True):
            el['type'] = 'unresolved placeholder text'
        screen['elements'].append(el)
    return screen


def lay_strings(strings):
    return strings


def build(manifest, out, require_navigation=False, spec=None, base=None):
    out = Path(out)
    (out/'menus.fgui').unlink(missing_ok=True)
    if spec is None:
        manifest = Path(manifest)
        spec = json.loads(manifest.read_text(encoding='utf8'))
        base = manifest.parent
    def path(p):
        return str((Path(base)/p).resolve())
    if not {'EN', 'DE'} <= set(spec['languages']):
        raise UI.LayoutError('EN and DE language inputs are required; no English fallback')
    pkgs = {}
    for p in spec['packages']:
        for name, raw in F.packages(Path(path(p)).read_bytes()):
            if name in pkgs and pkgs[name] != raw:
                raise UI.LayoutError('conflicting package '+name)
            pkgs[name] = raw
    wanted = spec.get('screens', sorted(pkgs))
    if not wanted or len(set(wanted)) != len(wanted):
        raise UI.LayoutError('empty or duplicate screen selection')
    states = spec.get('states', [])
    names = wanted + [s['name'] for s in states]
    if len(set(names)) != len(names):
        raise UI.LayoutError('duplicate screen/state name')
    textures = F.load_textures([path(p) for p in spec['textures']])
    tex = {str(k): dict(w=t['w'], h=t['h'], rgba=bytes(F._rgba(t))) for k, t in textures.items()}
    screens, fonts, font_errors = [], {}, []
    for language, lang in sorted(spec['languages'].items()):
        strings = F.string_table(Path(path(lang['strings'])).read_bytes(), encoding=lang['encoding'])
        fonts[language] = {}
        for p in lang['fonts']:
            data = Path(path(p)).read_bytes()
            for _depth, offset, cid, size, _kind in F.walk(data):
                if cid != 0x30201:
                    continue
                try:
                    f = F.parse_font(data[offset+8:offset+8+size])
                    if f['header_u16'][0] != 414:
                        raise ValueError('font format line height unresolved: '+f['name'])
                    fonts[language][f['name'].lower()] = f
                except (ValueError, struct.error, AssertionError) as exc:
                    font_errors.append(dict(language=language, source=p, offset=offset, error=str(exc)))
        for state in [dict(name=name, package=name) for name in wanted] + states:
            name, package = state['name'], state['package']
            annotation = copy.deepcopy(spec.get('annotations', {}).get(name, {}))
            # Localised dynamic strings/slots must be authored and audited in each language.
            local = lang.get('annotations', {}).get(name, {})
            if state in states and 'navigation' not in annotation:
                annotation['navigation'] = dict(evidence='focus/transition snapshot of '+package, nodes={}, unresolved=[], surface=0)
            annotation.setdefault('elements', {}).update(local.get('elements', {}))
            for key, value in local.items():
                if key != 'elements': annotation[key] = value
            screen = convert_package(F.parse_package(pkgs[package]), strings, language, annotation, tex)
            screen['name'] = name
            screens.append(screen)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    # Never leave a stale passing pack after a failed re-audit.
    (out/'menus.fgui').unlink(missing_ok=True)
    compiled = UI.audit(screens, fonts, tex, out)
    navigation_errors = UI.validate_navigation(screens)
    metadata = dict(version=2, screens=screens, navigation_errors=navigation_errors, font_errors=font_errors,
                    limitations=['INIT snapshots; animated states require audited snapshot bindings',
                                 'runtime-filled content must be supplied as verified annotations'])
    (out/'menus.json').write_text(json.dumps(metadata, ensure_ascii=False, indent=2), encoding='utf8')
    if any(s['errors'] for s in compiled) or (require_navigation and navigation_errors):
        raise UI.LayoutError('UI audit failed; inspect report.json and menus.json')
    used = {q['texture'] for s in compiled for q in s['quads'] if q['texture'] is not None}
    encode = UI.encode_interactive(compiled, screens, {k: tex[k] for k in used}) if require_navigation else UI.encode(compiled, {k: tex[k] for k in used})
    (out/'menus.fgui').write_bytes(encode)
    return len(compiled)


def main():
    if len(sys.argv) > 1 and sys.argv[1] == 'build':
        parser = argparse.ArgumentParser(description=__doc__)
        parser.add_argument('command', choices=['build'])
        parser.add_argument('ident', choices=['all'])
        parser.add_argument('--game-root', required=True)
        parser.add_argument('--out', required=True)
        args = parser.parse_args()
        try:
            build_install(args.game_root, args.out)
        except (UI.LayoutError, KeyError, ValueError, OSError, struct.error) as exc:
            parser.exit(1, str(exc)+'\n')
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest')
    parser.add_argument('out')
    parser.add_argument('--require-navigation', action='store_true')
    args = parser.parse_args()
    try:
        print('Compiled %d screen/language snapshots' % build(args.manifest, args.out, args.require_navigation))
    except (UI.LayoutError, KeyError, ValueError, OSError, struct.error) as exc:
        parser.exit(1, str(exc)+'\n')


if __name__ == '__main__':
    main()
