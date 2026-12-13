"""Owner-supplied Wave B tables. No change to a legacy map or its cache key."""
import hashlib
import json
import os
from pathlib import Path
from .wave_b_data import NAMES


def load(folder=None):
    folder = folder or os.environ.get('GSVR_RO_WAVE_B_DATA')
    if not folder:
        raise ValueError('Prepare Wave B with tools/ro_wave_b_content.py and set GSVR_RO_WAVE_B_DATA')
    data = (Path(folder) / 'sprites.json').read_bytes()
    table = json.loads(data)
    if table.get('schema') != 1 or not isinstance(table.get('sprites'), dict) or not isinstance(table.get('drops'), dict):
        raise ValueError('invalid Wave B sprite manifest')
    if (set(table['sprites']) | set(table['drops'])) - set(NAMES):
        raise ValueError('Wave B manifest may not change legacy maps')
    aliases = table.get('aliases', {})
    if not isinstance(aliases, dict): raise ValueError('invalid sprite aliases')
    expected = set(NAMES) - {'moc_fild22b'}
    if not expected <= table['sprites'].keys() or not expected <= table['drops'].keys():
        raise ValueError('incomplete Wave B sprite/drop manifest')
    for names in list(table['sprites'].values()) + [list(aliases), list(aliases.values())]:
        if not isinstance(names, list) or any(not isinstance(n, str) or not n or '/' in n or '\\' in n or '..' in n for n in names):
            raise ValueError('invalid monster sprite name')
    for ids in table['drops'].values():
        if not isinstance(ids, list) or any(type(i) is not int or i <= 0 for i in ids):
            raise ValueError('invalid drop item id')
    return table, hashlib.sha256(data).hexdigest()[:16]


def version(name):
    if name not in NAMES: return ''
    if not os.environ.get('GSVR_RO_WAVE_B_DATA'): return '-wave-b-unprepared'
    return '-wave-b-' + load()[1]


def unprepared(name):
    """True for a Wave B map while its content is not installed (the companion then neither prebuilds nor retries it)."""
    return name in NAMES and not os.environ.get('GSVR_RO_WAVE_B_DATA')
