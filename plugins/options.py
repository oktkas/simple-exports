"""The window's choices, remembered per project and as the last ones used anywhere.

The project's copy is img/simple-exports.json beside the images it made; a
project without one starts from the user's simple-exports.json in KiCad's
settings folder, then from the defaults. Each value is checked on reading, so
a damaged, older or newer file never stops the window: what does not fit is
the default.

Kept free of wx and pcbnew so it can be tested with plain Python.
"""
import json
import os
import sys

FILE = 'simple-exports.json'
VERSION = 1
PARTS = ('front', 'back', 'schematic')
STYLES = ('unshaded', 'shaded', 'basic')
DEFAULTS = {'parts': list(PARTS), 'style': 'unshaded', 'other_side': False, 'default_colors': False}


def config_home():
    """KiCad's user settings root, such as %APPDATA%/kicad."""
    if os.environ.get('KICAD_CONFIG_HOME'):
        return os.environ['KICAD_CONFIG_HOME']
    if os.name == 'nt':
        return os.path.join(os.environ['APPDATA'], 'kicad')
    if sys.platform == 'darwin':
        return os.path.expanduser('~/Library/Preferences/kicad')
    return os.path.join(os.environ.get('XDG_CONFIG_HOME', os.path.expanduser('~/.config')), 'kicad')


def clean(data):
    """The options in data that fit, the defaults for the rest."""
    data = data if isinstance(data, dict) else {}
    out = dict(DEFAULTS, parts=list(DEFAULTS['parts']))
    parts = data.get('parts')
    if isinstance(parts, list) and all(isinstance(p, str) for p in parts):
        known = [p for p in PARTS if p in parts]
        if known:
            out['parts'] = known
    if data.get('style') in STYLES:
        out['style'] = data['style']
    for key in ('other_side', 'default_colors'):
        if isinstance(data.get(key), bool):
            out[key] = data[key]
    return out


def _read(path):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def load(folders):
    """The options from the first of folders holding a readable file, else the defaults."""
    for folder in folders:
        if folder:
            data = _read(os.path.join(folder, FILE))
            if isinstance(data, dict):
                return clean(data)
    return clean(None)


def save(folders, options):
    """Write options into each of folders; a folder that cannot be written is skipped."""
    data = dict(clean(options), version=VERSION)
    for folder in folders:
        if not folder:
            continue
        try:
            os.makedirs(folder, exist_ok=True)
            with open(os.path.join(folder, FILE), 'w', encoding='utf-8') as f:
                json.dump(data, f, indent=2)
                f.write('\n')
        except OSError:
            pass
