"""Deterministic GUP1/GSN1 framing and validated shared extension layouts.

fmt=2 selects GUP1 revision 4 or GSN1 revision 2, not a new magic.
Unknown sections are preserved. Validation is not a game renderer validator.
"""
from dataclasses import dataclass
import json
import math
import struct
from . import layouts, nfs
from .layouts import particle_section, pefx_section, vatx_section

MAX_PACK = 100 * 1024 * 1024
ERROR_CODES = frozenset(('SIZE', 'MAGIC', 'VERSION', 'HEADER', 'DIRECTORY',
                         'DUPLICATE', 'OVERLAP', 'COUNT', 'MISSING', 'SECTION', 'FORMAT'))

class PackError(ValueError):
    def __init__(self, code, detail):
        self.code = code
        super().__init__(code + ': ' + detail)

def fail(code, detail):
    raise PackError(code, detail)

@dataclass(frozen=True)
class Section:
    tag: str
    data: bytes
    count: int

@dataclass(frozen=True)
class Pack:
    magic: bytes
    version: int
    kind: int
    flags: tuple
    sections: tuple

    def mapping(self):
        return {s.tag: (s.data, s.count) for s in self.sections}

@dataclass(frozen=True)
class SectionSpec:
    words: int = 0
    requires: tuple = ()
    description: str = ''

# GUP1 registry. Unknown tags are opaque optional extensions, never discarded.
REGISTRY = {
    'TEXI': SectionSpec(8, ('TEXD', 'STRS'), 'width,height,mips,offset,format,flags,name,reserved'),
    'VATX': SectionSpec(0, ('MESH', 'MATS', 'TEXI', 'STRS'), '4-word header; 20-word assets; 5-word clips'),
    'VBON': SectionSpec(8, ('VATX',), '4 f32 bone ids followed by 4 f32 weights'),
    'PART': SectionSpec(0, ('STRS', 'MATS'), '8-word header; 80-word emitters; 8-word colors; 4-word sizes'),
    'PEFX': SectionSpec(0, ('PART', 'STRS'), '4-word header; 4-word template ranges'),
    'MESH': SectionSpec(8), 'MATS': SectionSpec(24),
    'UTGP': SectionSpec(0, (), 'UTF-8 JSON gameplay object, v=1, game=ut2004'),
}

NFS_REQUIRED = frozenset(('NAME', 'MESH', 'VPOS', 'VUV0', 'VREC', 'VCOL', 'IDX '))
NFS_KIND_REQUIRED = {1: ('PHYS',), 2: (), 3: ('PATH', 'TRAK'), 4: ('TUNE', 'TMNT')}

def negotiate(fmt=None, supported=(1, 2)):
    """Strict client negotiation. Omitted fmt keeps legacy RGBA; no silent upgrade."""
    value = '1' if fmt is None else str(fmt)
    if value not in ('1', '2') or int(value) not in supported:
        fail('FORMAT', 'unsupported fmt=' + value)
    return int(value)

def negotiate_spec(spec, fmt=None):
    """Source-compatible server routing (invalid fmt falls back, >=2 selects v2)."""
    try:
        v2 = int(str(fmt)[:3] or 1) >= 2
    except (ValueError, TypeError):
        v2 = False
    return spec.split('@', 1)[0] + ('@v2' if v2 else '')

def read(data, limit=MAX_PACK):
    data = bytes(data)
    if len(data) < 32 or len(data) > limit:
        fail('SIZE', 'header truncated or pack exceeds limit')
    magic, version, kind, count, off, a, b, c = struct.unpack_from('<4s7i', data)
    if magic not in (b'GUP1', b'GSN1'):
        fail('MAGIC', repr(magic))
    if version not in (range(1, 5) if magic == b'GUP1' else (1, 2)):
        fail('VERSION', str(version))
    if kind not in ((20, 21, 22) if magic == b'GUP1' else (1, 2, 3, 4)):
        fail('HEADER', 'kind')
    if off != 32 or not 1 <= count <= 64 or 32 + 16 * count > len(data):
        fail('HEADER', 'directory')
    sections, seen, end = [], set(), 32 + 16 * count
    for i in range(count):
        tag, pos, size, n = struct.unpack_from('<4s3i', data, 32 + 16 * i)
        try:
            tag = tag.decode('ascii')
        except UnicodeError:
            fail('DIRECTORY', 'non-ASCII tag')
        if tag in seen:
            fail('DUPLICATE', tag)
        if n < 0:
            fail('COUNT', tag)
        if pos % 4 or pos < 32 + 16 * count or size < 0 or pos + size > len(data):
            fail('DIRECTORY', tag)
        if pos < end:
            fail('OVERLAP', tag)
        seen.add(tag)
        end = pos + size
        sections.append(Section(tag, data[pos:end], n))
    return Pack(magic, version, kind, (a, b, c), tuple(sections))

def write(sections, magic=b'GUP1', kind=20, fmt=None, version=None, flags=None, limit=MAX_PACK):
    """Write sections in caller order, padding each payload with zeroes to 4 bytes.

    Use explicit version/flags when round-tripping historical packs. No checksum
    exists in these directory envelopes; NFS art/UI/bundles have separate codecs.
    """
    fmt = negotiate(fmt)
    if magic not in (b'GUP1', b'GSN1'):
        fail('MAGIC', repr(magic))
    if version is None:
        version = (4 if fmt == 2 else 3) if magic == b'GUP1' else fmt
    if flags is None:
        flags = (1 if magic == b'GSN1' and version == 2 else 0, 0, 0)
    rows = [s if isinstance(s, Section) else Section(*s) for s in sections]
    if not 1 <= len(rows) <= 64:
        fail('COUNT', 'section count')
    total = 32 + 16 * len(rows) + sum((len(s.data) + 3) & ~3 for s in rows)
    if total > min(limit, 0x7fffffff):
        fail('SIZE', 'pack exceeds limit')
    try:
        out = bytearray(struct.pack('<4s7i', magic, version, kind, len(rows), 32, *flags))
        out += bytes(16 * len(rows))
        for i, s in enumerate(rows):
            tag = s.tag.encode('ascii')
            if len(tag) != 4:
                fail('DIRECTORY', 'tag must be four ASCII bytes')
            struct.pack_into('<4s3i', out, 32 + i * 16, tag, len(out), len(s.data), s.count)
            out += s.data
            out += bytes(-len(out) % 4)
    except (struct.error, UnicodeError, OverflowError) as ex:
        fail('DIRECTORY', str(ex))
    read(out, limit)
    return bytes(out)

def texi_section(textures):
    """Texture dictionaries: w,h,mips,data,fmt,flags,name; returns TEXI and TEXD."""
    table, pixels = bytearray(), bytearray()
    for t in textures:
        table += struct.pack('<8i', t['w'], t['h'], t['mips'], len(pixels),
                             t.get('fmt', 0), t.get('flags', 0), t.get('name', 0), 0)
        pixels += t['data']
    return Section('TEXI', bytes(table), len(textures)), Section('TEXD', bytes(pixels), len(pixels))

def vbon_section(vertices):
    return Section('VBON', b''.join(struct.pack('<8f', *v) for v in vertices), len(vertices))

def utgp_section(gameplay):
    return Section('UTGP', json.dumps(gameplay, separators=(',', ':'), sort_keys=True).encode('utf-8'), 1)

def validate(data, required=(), limit=MAX_PACK):
    """Validate framing, requested requirements and registered shared layouts.

    GUP1 game-specific sections stay opaque; this is intentionally not a complete
    scene validator. NFS v2 also validates its texture envelopes and CRCs.
    """
    if bytes(data[:4]) in (b'GSNA', b'GSNU', b'GSB2'):
        if len(data) < 8 or len(data) > limit:
            fail('SIZE', 'header truncated or pack exceeds limit')
        if struct.unpack_from('<I', data, 4)[0] != 2:
            fail('VERSION', 'NFS auxiliary envelope requires revision 2')
        try:
            nfs.validate(data)
        except (ValueError, struct.error, IndexError, OverflowError) as ex:
            fail('SECTION', str(ex))
        return len(data)
    pack = read(data, limit)
    s = pack.mapping()
    for tag in required:
        if tag not in s:
            fail('MISSING', tag)
    if pack.magic == b'GSN1':
        for tag in sorted(NFS_REQUIRED | set(NFS_KIND_REQUIRED[pack.kind])):
            if tag not in s:
                fail('MISSING', tag)
        try:
            nfs.sections(data)
            if pack.version == 2:
                nfs.validate(data)
        except (ValueError, struct.error) as ex:
            fail('SECTION', str(ex))
        return len(data)
    for tag, (payload, count) in s.items():
        spec = REGISTRY.get(tag)
        if spec is None:
            continue
        for dep in spec.requires:
            if dep not in s:
                fail('MISSING', tag + ' requires ' + dep)
        if spec.words and len(payload) != count * spec.words * 4:
            fail('COUNT', tag)
    try:
        nstr, nmat, ntex = (s.get(t, (b'', 0))[1] for t in ('STRS', 'MATS', 'TEXI'))
        if 'TEXI' in s:
            for w, h, mips, off, fmt, flags, name, _ in struct.iter_unpack('<8i', s['TEXI'][0]):
                if not (1 <= w <= 16384 and 1 <= h <= 16384 and 1 <= mips <= 15 and fmt in (0, 1, 2, 3) and off >= 0 and 0 <= name < nstr):
                    fail('SECTION', 'TEXI fields')
                if fmt in (1, 2) and pack.version < 4:
                    fail('FORMAT', 'DXT requires GUP1 revision 4')
                size = sum((max(1, (max(1, w >> m) + 3) // 4) * max(1, (max(1, h >> m) + 3) // 4) * (8 if fmt == 1 else 16))
                           if fmt in (1, 2) else max(1, w >> m) * max(1, h >> m) * (8 if fmt == 3 else 4) for m in range(mips))
                if not flags & (128 | 256) and off + size > len(s['TEXD'][0]):
                    fail('SECTION', 'TEXD range')
        for tag in ('PART', 'VATX', 'PEFX'):
            if tag in s:
                if len(s[tag][0]) < 8 or struct.unpack_from('<i', s[tag][0], 4)[0] != s[tag][1]:
                    fail('COUNT', tag)
        layouts._validate_particles(s, nstr, nmat)
        layouts._validate_vatx(s, nstr, nmat, ntex)
        layouts._validate_pefx(s, nstr, s.get('PART', (b'', 0))[1])
        if 'VBON' in s:
            for row in struct.iter_unpack('<8f', s['VBON'][0]):
                if not all(math.isfinite(x) for x in row) or any(x < 0 or x != int(x) for x in row[:4]) or any(x < 0 for x in row[4:]):
                    fail('SECTION', 'VBON values')
        if 'VATX' in s:
            b = s['VATX'][0]
            na, nc = struct.unpack_from('<2i', b, 4)
            for i in range(nc):
                if not math.isfinite(struct.unpack_from('<f', b, 16 + na * 80 + i * 20 + 12)[0]):
                    fail('SECTION', 'VATX fps')
        if 'UTGP' in s:
            g = json.loads(s['UTGP'][0])
            if s['UTGP'][1] != 1 or not isinstance(g, dict) or g.get('v') != 1 or g.get('game') != 'ut2004':
                fail('SECTION', 'UTGP schema')
    except PackError:
        raise
    except (ValueError, struct.error, KeyError, IndexError, OverflowError) as ex:
        fail('SECTION', str(ex))
    return len(data)
