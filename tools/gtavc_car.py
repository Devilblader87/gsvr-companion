"""Additive gtavc.car2 packs. Uses the existing GSN mesh/atlas/physics writer."""
import json
import math
import os
import struct
from gta_rw import carfx
from gta_rw.binary import FormatError

# Class-level audition starting points, not a recovered VC per-model audio table.
# Optional BYOG data/gsvr_car_audio.json replaces these by class or model.
# Engines use the bank's sustained vehicle loops; horns use its first eight loops.
PROFILES = {
    'normal': dict(engine=268, horn=1, skid=24, crash=100),
    'poorfamily': dict(engine=269, horn=3, skid=24, crash=100),
    'richfamily': dict(engine=270, horn=4, skid=24, crash=100),
    'executive': dict(engine=271, horn=7, skid=24, crash=100),
    'worker': dict(engine=274, horn=5, skid=24, crash=100),
    'big': dict(engine=275, horn=2, skid=24, crash=100),
    'taxi': dict(engine=270, horn=4, skid=24, crash=100),
    'moped': dict(engine=268, horn=0, skid=24, crash=100),
}


def audio(inst, row, handling=None):
    profile_class = row['vehicle_class']
    if profile_class not in PROFILES:
        h = handling or {}
        # IDE "ignore" denotes traffic eligibility, not an engine family.
        profile_class = ('big' if h.get('mass_kg', 0) >= 3500 else
                         'worker' if h.get('engine') == 'D' else
                         'executive' if h.get('max_speed_kmh', 0) >= 200 else 'normal')
    profile = dict(PROFILES[profile_class])
    provenance = 'provisional-class-profile'
    override = inst.path('data', 'gsvr_car_audio.json')
    if os.path.isfile(override):
        doc = json.loads(inst.text('data', 'gsvr_car_audio.json'))
        custom = doc.get('models', {}).get(row['model'], doc.get('classes', {}).get(row['vehicle_class']))
        if custom is not None:
            if set(custom) != set(profile):
                raise FormatError('audio override requires engine/horn/skid/crash')
            profile = custom
            provenance = 'install-override'
    path = inst.path('audio', 'sfx.RAW')
    table = carfx.sdt(inst.read('audio', 'sfx.SDT'), os.path.getsize(path))
    payload = bytearray()
    refs = []
    with open(path, 'rb') as raw:
        for role in ('engine', 'horn', 'skid', 'crash'):
            sample = profile[role]
            if type(sample) is not int or not 0 <= sample < len(table):
                raise FormatError('audio sample ID outside SDT')
            rec = table[sample]
            if rec['size'] > rec['rate'] * 2 * 10:
                raise FormatError('car sample exceeds 10 seconds')
            raw.seek(rec['offset'])
            pcm = raw.read(rec['size'])
            if len(pcm) != rec['size']:
                raise FormatError('RAW sample truncated')
            # Loop-only clips avoid replaying the attack each engine cycle.
            loop = rec['loop'] if role != 'crash' else None
            if loop:
                pcm = pcm[loop[0]*2:loop[1]*2]
            refs.append(dict(role=role, sample=sample, bank='sfx', source_offset=rec['offset'],
                             source_size=rec['size'], source_loop=rec['loop'], loop_repaired=rec['loop_repaired'],
                             offset=len(payload), frames=len(pcm)//2, rate=rec['rate'], loop=role != 'crash'))
            payload.extend(pcm)
    return dict(class_name=row['vehicle_class'], profile_class=profile_class, provenance=provenance, encoding='pcm_s16le_mono', refs=refs), bytes(payload)


def build(inst, name, out):
    import gtavc_pack as G
    name = {'phoenix': 'pheonix'}.get(name, name)
    ide = inst.text('data', 'default.ide')
    row = G.rwveh.vehicles(ide).get(name)
    if row is None:
        raise FormatError('unknown automobile ' + name)
    h = G.rwveh.handling(inst.text('data', 'handling.cfg'))[row['handling'].upper()]
    data = inst.entry(name + '.dff')
    if data is None:
        raise FormatError('missing car DFF')
    spec = G.rwveh.decode(row, h, data, padded=True, repair_uv=True)
    nodes = spec['nodes']
    scene = G.rwdff.parse(data, padded=True, repair_uv=True)[0]
    named = {n['name'].lower(): n for n in nodes}
    hubs = [named[k]['position_m'] for k in ('wheel_lf_dummy', 'wheel_rf_dummy', 'wheel_lb_dummy', 'wheel_rb_dummy')]
    palette, pairs = carfx.carcols(inst.text('data', 'carcols.dat'))
    # Some special vehicles have no paint row: explicit source-neutral fallback.
    paint_pairs = pairs.get(name, [[0, 0]])
    groups = carfx.panels(nodes)
    owned = {fi for _, group in groups for fi in group.values()}
    parts = []
    base = G.flatten(name, data, repair_uv=True, frames_filter=lambda fi: fi not in owned and
        not nodes[fi]['name'].lower().startswith('wheel') and
        not any(t in nodes[fi]['name'].lower() for t in ('_dam', '_vlo', '_l1', '_l2')))
    models = [(base, -1, 0)]
    for i, (part, states) in enumerate(groups):
        p = nodes[states['ok']]['position_m']
        parts.append(dict(name=part, position=list(p), ok=[], dam=[]))
        for state, fi in states.items():
            mesh = G.flatten(part, data, rendered_only=False, repair_uv=True, frames_filter=lambda f, fi=fi: f == fi)
            if mesh.tris:
                models.append((mesh, i, 1 if state == 'dam' else 0))
    # IDE IDs (237, 250, ...) resolve to a named wheel hierarchy, never a geometry index.
    wheel = carfx.wheel_name(ide, row['wheel_model'])
    wdata = inst.read('models', 'generic', 'wheels.dff')
    wn = G.rwveh.hierarchy(wdata, True)
    roots = [n for n in wn if n['name'] == wheel]
    select = {n['index'] for n in wn if n['name'] == wheel + '_l0'}
    if len(roots) != 1 or not select:
        raise FormatError('missing high-detail wheel ' + wheel)
    wm = G.flatten(wheel, wdata, rendered_only=False, frames_filter=lambda fi: fi in select)
    # Remove the wheel library's display-grid placement; retain child rotation.
    center = roots[0]['position_m']
    scale = row['wheel_scale']
    wm.verts = [((v[0]-center[0])*scale, (v[1]-center[2])*scale, (v[2]-center[1])*scale) for v in wm.verts]
    if not wm.verts:
        raise FormatError('empty wheel')
    radius = max(math.hypot(v[1], v[2]) for v in wm.verts)
    width = max(v[0] for v in wm.verts)-min(v[0] for v in wm.verts)
    ground = min(p[1] for p in hubs)-radius
    for part in parts:
        part['position'][1] -= ground
    txd = G.TxdCache(inst).get(row['txd'])
    wtx = {t['name'].lower(): t for t in G.rwtxd.parse(inst.read('models','generic','wheels.txd'), padded=True)}
    used = sorted({t for m, _, _ in models for t, _ in m.mats if t})
    wused = sorted({t for t, _ in wm.mats if t})
    for cap in (256,128,64):
        atlas = G.Atlas()
        for t in used:
            if t in txd:
                atlas.add(t, G.tex_pixels(txd[t], cap))
        for t in wused:
            if t in wtx:
                atlas.add('w:'+t, G.tex_pixels(wtx[t],64))
        if not atlas.items or atlas.pack():
            break
    else:
        raise FormatError('car atlas does not fit')
    levels = atlas.build() if atlas.items else None
    pk = G.Pack(G.KIND_CAR, 'gtavc.car2.%s\n%s' % (name,row['game_name']))
    for model, panel, damaged in models:
        for glass in (False, True):
            V,U,R,C,F,T = [],[],[],[],[],[]
            remap = {}
            for a,b,c,mi in model.tris:
                tex,color = model.mats[mi]
                if bool('glass' in tex or 'window' in tex or color[3] < 255) != glass:
                    continue
                channel = carfx.PAINT_KEYS.index(tuple(color[:3]))+1 if tuple(color[:3]) in carfx.PAINT_KEYS else 0
                tri=[]
                for v in (a,c,b):
                    if (v,mi) not in remap:
                        remap[v,mi]=len(V)
                        x,y,z = model.verts[v]
                        V.append((x,z-ground,y)); U.append(model.uvs[v])
                        rect=atlas.rects.get(tex) if levels else None
                        # Keep the atlas rectangle: paint modulates textured panels too.
                        R.append(rect or (0,0,0,0))
                        C.append((255,255,255,color[3]) if rect or channel else color)
                        F.append(channel)
                    tri.append(remap[v,mi])
                T.append(tuple(tri))
            first=len(pk.mesh)
            pk.add_mesh(1 if glass else 0,V,U,R,C,F,T,tag=(panel+1)*2+damaged,
                        normals=G.vertex_normals(V,T),max_verts=2048)
            if panel >= 0:
                parts[panel]['dam' if damaged else 'ok'].extend(range(first,len(pk.mesh)))
    for i,hub in enumerate(hubs):
        sign = -1 if i in (0,2) else 1
        V,U,R,C,F,T=[],[],[],[],[],[]
        for a,b,c,mi in wm.tris:
            tex,color=wm.mats[mi]; tri=[]
            for v in ((a,c,b) if sign > 0 else (a,b,c)):
                x,y,z=wm.verts[v];tri.append(len(V));V.append((x*sign,z,y));U.append(wm.uvs[v])
                rect=atlas.rects.get('w:'+tex) if levels else None
                R.append(rect or (0,0,0,0));C.append((255,255,255,255) if rect else color);F.append(0)
            T.append(tuple(tri))
        # car2 wheel winding is outward; v1's inside-out workaround is not used.
        pk.add_mesh(2,V,U,R,C,F,T,origin=(hub[0],hub[1]-ground,hub[2]),tag=i,
                    normals=G.vertex_normals(V,T),max_verts=2048)
    if levels:
        pk.section(b'CATL',G.atlas_section(levels,*atlas.size),len(levels))
    phys=G.car_phys(h,row,hubs,ground,radius,width)
    pk.section(b'PHYS',struct.pack('<72f',*phys),72)
    lights=[]
    for key,kind,color,reach in (('headlights',0,[255,244,215,255],22),('taillights',1,[255,24,8,255],4)):
        if key in named:
            x,y,z=named[key]['position_m']
            for sx in ((-1,1) if abs(x)>0.01 else (1,)):
                lights.append(dict(kind=kind,position=[sx*abs(x),y-ground,z],rgba=color,range=reach,source='dummy'))
    fx=carfx.ide_lights(ide,row['id'])
    for at in scene['atomics']:
        g=scene['geometries'][at['geometry']]
        for ext in g['chunk'].all(3):
            for plugin in ext.all(0x253f2f8):
                for light in carfx.light_plugin(plugin.data):
                    light['position']=G.frame_world(scene['frames'],at['frame'])(light['position'])
                    fx.append(light)
    for light in fx:
        x,y,z=light['position']
        lights.append(dict(kind=2,position=[x,z-ground,y],rgba=light['rgba'],range=light['range'],source='2dfx'))
    exhaust=[list(n['position_m']) for n in nodes if n['name'].lower().startswith('exhaust')]
    for p in exhaust:
        p[1]-=ground
    sounds,pcm=audio(inst,row,h)
    doc=dict(format='gtavc-car',version=2,id=name,palette=palette,paint_pairs=paint_pairs,
             paint_fallback=name not in pairs,panels=parts,lights=lights,exhaust=exhaust,
             wheels=[[p[0],p[1]-ground,p[2]] for p in hubs],wheel_model=wheel,tyre_radius=radius,
             tyre_width=width,audio=sounds,mesh_count=len(pk.mesh),max_record_vertices=2048,
             rpm_idle=phys[8],rpm_redline=phys[9],collision_damage=h['collision_damage'])
    if len(lights)>32 or len(exhaust)>8 or len(pk.mesh)>128:
        raise FormatError('car exceeds world pool capacity')
    js=json.dumps(doc,separators=(',',':'),allow_nan=False).encode()
    pk.section(b'GTC2',js,len(js));pk.section(b'PCMS',pcm,len(pcm)//2)
    blob=pk.to_bytes()
    validate(blob)
    with open(out,'wb') as fh:
        fh.write(blob)
    return dict(size=len(blob),panels=len(parts),lights=len(lights),wheel=wheel,samples=len(sounds['refs']))


def validate(blob):
    """Strict car2 validation before caching/serving, including references and PCM."""
    def require(ok,message):
        if not ok:
            raise FormatError('car2: '+message)
    def integer(v,lo,hi):
        return type(v) is int and lo <= v <= hi
    def vector(v,n,lo=-10000,hi=10000):
        return isinstance(v,list) and len(v)==n and all(type(x) in (int,float) and math.isfinite(x) and lo<=x<=hi for x in v)
    try:
        require(len(blob)<=24000000,'world download budget')
        require(blob[:4]==b'GSN1' and struct.unpack_from('<2i',blob,4)==(1,1),'header')
        n,doff=struct.unpack_from('<2i',blob,12)
        require(1<=n<=64 and doff==32,'directory')
        sec={};ends=[]
        for i in range(n):
            tag,off,size,count=struct.unpack_from('<4s3i',blob,32+i*16)
            require(tag not in sec and off%4==0 and off>=32+n*16 and size>=0 and count>=0 and off+size<=len(blob),'section bounds/duplicate')
            sec[tag]=(blob[off:off+size],count);ends.append((off,off+size))
        require(all(a[1]<=b[0] for a,b in zip(sorted(ends),sorted(ends)[1:])),'overlapping sections')
        for tag in (b'NAME',b'GTC2',b'PCMS',b'PHYS',b'MESH',b'VPOS',b'VUV0',b'VREC',b'VCOL',b'VFLG',b'VNRM',b'IDX '):
            require(tag in sec,'missing '+repr(tag))
        doc=json.loads(sec[b'GTC2'][0])
        require(doc['format']=='gtavc-car' and type(doc['version']) is int and doc['version']==2,'schema')
        require(sec[b'NAME'][0].decode().split('\n')[0]=='gtavc.car2.'+doc['id'],'NAME')
        palette=doc['palette']; pairs=doc['paint_pairs']
        require(isinstance(palette,list) and 1<=len(palette)<=256 and all(vector(c,3,0,255) and all(type(x) is int for x in c) for c in palette),'palette')
        require(isinstance(pairs,list) and 1<=len(pairs)<=32 and all(isinstance(p,list) and len(p)==2 and all(integer(x,0,len(palette)-1) for x in p) for p in pairs),'paint pairs')
        nv=sec[b'VPOS'][1]; ni=sec[b'IDX '][1]; nm=sec[b'MESH'][1]
        require(0<nv<=262144 and 0<ni<=1500000 and 1<=nm<=128 and doc['mesh_count']==nm,'counts')
        for tag,stride,count in ((b'MESH',48,nm),(b'VPOS',12,nv),(b'VNRM',12,nv),(b'VUV0',8,nv),(b'VREC',16,nv),(b'VCOL',4,nv),(b'VFLG',4,nv),(b'IDX ',4,ni),(b'PHYS',4,72)):
            require(len(sec[tag][0])==stride*count and sec[tag][1]==count,'section stride '+repr(tag))
        for tag in (b'VPOS',b'VNRM',b'VUV0',b'VREC',b'PHYS'):
            require(all(math.isfinite(x[0]) for x in struct.iter_unpack('<f',sec[tag][0])),'nonfinite geometry/physics')
        phys=struct.unpack('<72f',sec[b'PHYS'][0])
        require(all(phys[i]>0 for i in (1,2,3,4,8,9)) and phys[9]>phys[8],'physical dimensions/RPM')
        require(all(phys[41+4*i]>0 for i in range(4)),'physical tyre radii')
        require(all(x<=2 for x in sec[b'VFLG'][0][::4]),'paint channel')
        records=list(struct.iter_unpack('<6i3f3i',sec[b'MESH'][0])); wheels=set(); covered=set()
        for m in records:
            fv,vc,fi,ic,role=m[:5]
            require(0<=fv and 0<vc<=2048 and fv+vc<=nv and 0<=fi and 0<ic<=30000 and ic%3==0 and fi+ic<=ni and role in (0,1,2),'mesh ranges')
            indices=struct.unpack_from('<%di'%ic,sec[b'IDX '][0],fi*4)
            require(min(indices)>=0 and max(indices)<vc,'mesh indices')
            require(all(math.isfinite(v) for v in m[6:9]),'origin')
            if role==2:
                require(0<=m[9]<4,'wheel tag');wheels.add(m[9])
        require(wheels=={0,1,2,3},'four wheels')
        parts=doc['panels'];require(isinstance(parts,list) and len(parts)<=24,'panel count')
        for i,p in enumerate(parts):
            require(vector(p['position'],3) and p['ok'],'panel position/ok')
            for state in ('ok','dam'):
                require(isinstance(p[state],list),'panel records')
                for r in p[state]:
                    require(integer(r,0,nm-1) and r not in covered,'panel reference')
                    require(records[r][4] in (0,1) and records[r][9]==(i+1)*2+(state=='dam'),'panel tag')
                    covered.add(r)
        require(all(m[4]==2 or m[9]==0 or i in covered for i,m in enumerate(records)),'unmapped panel')
        require(isinstance(doc['lights'],list) and len(doc['lights'])<=32,'light count')
        for light in doc['lights']:
            require(integer(light['kind'],0,2) and vector(light['position'],3) and vector(light['rgba'],4,0,255) and vector([light['range']],1,0,1000),'light')
        require(len(doc['exhaust'])<=8 and all(vector(p,3) for p in doc['exhaust']),'exhaust')
        require(len(doc['wheels'])==4 and all(vector(p,3) for p in doc['wheels']),'wheel mounts')
        require(vector([doc['tyre_radius'],doc['tyre_width']],2,0.001,10),'tyre dimensions')
        require(vector([doc['rpm_idle'],doc['rpm_redline']],2,1,30000) and doc['rpm_redline']>doc['rpm_idle'],'RPM')
        require(vector([doc['collision_damage']],1,0,100),'damage multiplier')
        refs=doc['audio']['refs'];pcm=sec[b'PCMS'][0]
        require(doc['audio']['encoding']=='pcm_s16le_mono' and len(refs)==4 and len(pcm)==sec[b'PCMS'][1]*2,'PCM')
        cursor=0
        for r,role in zip(refs,('engine','horn','skid','crash')):
            require(r['role']==role and integer(r['sample'],0,100000) and integer(r['rate'],1000,96000) and integer(r['frames'],1,r['rate']*10),'sample')
            require(type(r['loop']) is bool and integer(r['offset'],0,len(pcm)) and r['offset']==cursor,'sample offset/loop')
            cursor+=r['frames']*2
        require(cursor==len(pcm),'PCM bounds')
        if b'CATL' in sec:
            atlas,count=sec[b'CATL'];w,h,mips=struct.unpack_from('<3i',atlas)
            require(w>=4 and h>=4 and w<=2048 and h<=2048 and w&(w-1)==0 and h&(h-1)==0 and 1<=mips<=max(w,h).bit_length() and count==mips,'atlas header')
            require(len(atlas)==12+sum(max(1,w>>i)*max(1,h>>i)*4 for i in range(mips)),'atlas bytes')
        return doc
    except (KeyError,ValueError,TypeError,IndexError,AttributeError,struct.error,UnicodeError,OverflowError) as exc:
        if isinstance(exc,FormatError):
            raise
        raise FormatError('malformed car2 pack: '+str(exc)) from exc
