"""Weapon/pickup pack extension; imported lazily by gtavc_pack."""
import json
from gta_rw import loot, text, world_formats


def definitions(inst):
    result = {}
    for dat in ('default.dat', 'gta_vc.dat'):
        for d in world_formats.dat(inst.text('data', dat)):
            if d['command'] == 'IDE':
                for obj in text.ide(inst.text(d['path']))['objects']:
                    result[obj['id']] = obj
    return result


def build(api, inst, kind, ident, out):
    if ident != 'a':
        raise ValueError('weapons/pickups only support region a')
    table = loot.weapons(inst.text('data', 'weapon.dat'))
    defs = definitions(inst)
    pk = api.Pack(api.KIND_TILE, 'gtavc.' + kind + '.a')
    if kind == 'pickups':
        payload = loot.extract(inst.read('data', 'main.scm'), defs, table)
        pk.section(b'PICK', json.dumps(payload, allow_nan=False, separators=(',', ':')).encode(), len(payload['pickups']))
    else:
        models, textures, atlas = {}, api.TxdCache(inst), api.Atlas()
        for mid in sorted({w[k] for w in table for k in ('model', 'model2') if w[k] >= 0}):
            d = defs.get(mid)
            if d is None:
                raise ValueError('missing weapon IDE model %d' % mid)
            raw = inst.entry(d['model'] + '.dff')
            if raw is None:
                raise ValueError('missing weapon DFF ' + d['model'])
            m = api.flatten(d['model'], raw)
            if not m.tris:
                raise ValueError('empty weapon DFF ' + d['model'])
            tx = textures.get(d['txd'])
            for name, _ in m.mats:
                if name:
                    if name not in tx:
                        raise ValueError('missing weapon texture ' + name)
                    atlas.add(str(mid) + ':' + name, api.tex_pixels(tx[name], 128))
            models[mid] = m
        if not atlas.pack():
            raise ValueError('weapon atlas exceeds size limit')
        levels = atlas.build()
        pk.section(b'ATLS', api.atlas_section(levels, *atlas.size), 1)
        for mid, m in models.items():
            v, uv, rect, colors, flags, tris = [], [], [], [], [], []
            for a, b, c, mi in m.tris:
                name, color = m.mats[mi]
                key = str(mid) + ':' + name
                base = len(v)
                for idx in (a, c, b):
                    x, y, z = m.verts[idx]
                    v.append((x, z, y)); uv.append(m.uvs[idx])
                    rect.append(atlas.rects.get(key, (0., 0., 0., 0.)))
                    colors.append(color)
                    flags.append(1 if key in atlas.items and atlas.items[key][3] else 0)
                tris.append((base, base + 1, base + 2))
            pk.add_mesh(api.ROLE_BODY, v, uv, rect, colors, flags, tris, tag=mid,
                        normals=api.vertex_normals(v, tris))
        payload = dict(schema='gtavc-weapons', version=1, weapons=table,
                       models=[dict(id=k, model=defs[k]['model'], txd=defs[k]['txd']) for k in models])
        pk.section(b'WEAP', json.dumps(payload, allow_nan=False, separators=(',', ':')).encode(), len(table))
    data = pk.to_bytes()
    with open(out, 'wb') as fh:
        fh.write(data)
    return dict(size=len(data), kind=kind)
