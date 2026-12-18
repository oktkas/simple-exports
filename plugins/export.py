"""Export front.png, back.png and schematic.png for a KiCad project.

Kept free of pcbnew so it can be run and tested outside the PCB editor:
    python export.py BOARD.kicad_pcb
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading

import wx

try:
    from . import options
except ImportError:        # run as a script: python export.py BOARD
    import options

RENDER_SIZE = (2400, 1800)
PADDING = 16            # px of transparent border kept around the trimmed board
ZOOM_STEP = 0.75        # zoom-out factor per retry when a part is cut off at the edge
ZOOM_TRIES = 3
# Side lights only. The top and camera lights reflect off the flat mask
# straight into the orthographic camera: the top one leaves a bright spot in
# the middle, the camera one bleaches the whole mask (a yellow one turns pale
# lemon and hides the copper under it). Side lights reach the camera only as
# diffuse light, keeping the mask colour saturated; strong enough that bare
# copper looks orange rather than brown, weak enough that metal parts such as
# a battery holder stay grey instead of white.
LIGHTS = ['--light-top', '0', '--light-side', '0.35', '--light-camera', '0']
PRESET = 'Simple Exports'
# Bare copper; under LIGHTS it renders about rgb(254, 139, 60), the orange
# kicad-cli gives pads with solder paste. KiCad's own copper colour comes out brown.
COPPER = 'rgb(218, 113, 37)'
SCHEMATIC_WIDTH = 2400
INKSCAPE_CANDIDATES = [
    os.path.join(os.environ.get('ProgramFiles', r'C:\Program Files'), 'Inkscape', 'bin', 'inkscape.com'),
    os.path.join(os.environ.get('ProgramFiles', r'C:\Program Files'), 'Inkscape', 'bin', 'inkscape.exe'),
    '/Applications/Inkscape.app/Contents/MacOS/inkscape',
]


def _tool(name, candidates=()):
    exe = name + ('.exe' if os.name == 'nt' else '')
    for path in [os.path.join(os.path.dirname(sys.executable), exe), *candidates]:
        if os.path.isfile(path):
            return path
    return shutil.which(name)


class Cancelled(Exception):
    pass


def _run(args, cancel, env=None):
    """Run a tool to completion, or kill it (and its children) once cancel is set."""
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          encoding='utf-8', errors='replace', creationflags=flags,
                          env=env) as proc:
        output = []
        reader = threading.Thread(target=lambda: output.append(proc.stdout.read()), daemon=True)
        reader.start()
        while proc.poll() is None:
            if cancel.wait(0.1):
                if os.name == 'nt':
                    subprocess.run(['taskkill', '/T', '/F', '/PID', str(proc.pid)],
                                   capture_output=True, creationflags=flags)
                else:
                    proc.kill()
                proc.wait()
                raise Cancelled()
        reader.join()
    if proc.returncode != 0:
        raise RuntimeError(f'{os.path.basename(args[0])} failed:\n{"".join(output)}')


def _settings_dir(kicad_cli):
    """The running KiCad's settings folder, such as .../kicad/10.0."""
    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0
    version = subprocess.run([kicad_cli, '--version'], capture_output=True, text=True,
                             creationflags=flags).stdout.strip()
    return os.path.join(options.config_home(), '.'.join(version.split('.')[:2]))   # '10.0.6' -> '10.0'


def _schematic_theme(kicad_cli):
    """The colour theme selected in the schematic editor, or None.

    kicad-cli's --theme claims to default to the schematic settings, but
    (KiCad 10.0) it exports in the default theme unless the name is passed.
    """
    try:
        with open(os.path.join(_settings_dir(kicad_cli), 'eeschema.json'), encoding='utf-8') as f:
            return json.load(f).get('appearance', {}).get('color_theme') or None
    except (OSError, ValueError):
        return None


def _preset():
    """The 3D viewer preset the renders use, together with the board's stackup
    colours: solder paste hidden, since kicad-cli draws it in a flat orange
    that differs from the copper of pads without paste (touch electrodes, big
    contacts), and a copper colour that looks like copper under LIGHTS."""
    return {
        'name': PRESET,
        'layers': ['fp_text', 'fp_values', 'fp_references', 'board', 'copper', 'copper_bottom',
                   'silkscreen_bottom', 'silkscreen_top', 'soldermask_bottom', 'soldermask_top',
                   'th_models', 'smd_models', 'virtual_models', 'plated_barrels'],
        'colors': [{'layer': layer, 'color': COPPER} for layer in ('copper', 'copper_bottom')],
    }


def _render_env(kicad_cli, tmp, style):
    """Environment pointing kicad-cli at a copy of the user's KiCad settings
    with PRESET added. For '--quality user', unshaded turns shadows,
    reflections and post-processing off, so renders look like the 3D viewer's
    unshaded view; shaded turns them on. The floor is always off, keeping the
    background transparent.
    """
    src = _settings_dir(kicad_cli)
    dst = os.path.join(tmp, os.path.basename(src))
    if os.path.isdir(src):
        shutil.copytree(src, dst, ignore=shutil.ignore_patterns('3rdparty', 'scripting', 'backups'))
    os.makedirs(dst, exist_ok=True)
    viewer = os.path.join(dst, '3d_viewer.json')
    try:
        with open(viewer, encoding='utf-8') as f:
            settings = json.load(f)
    except (OSError, ValueError):
        settings = {}
    if style != 'basic':
        render = settings.setdefault('render', {})
        for key in ('raytrace_shadows', 'raytrace_reflections', 'raytrace_post_processing'):
            render[key] = style == 'shaded'
        render['raytrace_backfloor'] = False
    presets = [p for p in settings.get('layer_presets', []) if p.get('name') != PRESET]
    settings['layer_presets'] = presets + [_preset()]
    with open(viewer, 'w', encoding='utf-8') as f:
        json.dump(settings, f, indent=2)
    return {**os.environ, 'KICAD_CONFIG_HOME': tmp}


TOKENS = re.compile(r'"(?:[^"\\]|\\.)*"|[()]')
MODEL_PATH = re.compile(r'(\(model\s+")((?:[^"\\]|\\.)*)"')


def _without_far_models(text, far_layer, project_dir):
    """Board text with the 3D models removed from footprints on far_layer.

    The result is rendered from another folder, so ${KIPRJMOD} and relative
    model paths are made to point back at the project.
    """
    name_at = lambda start: re.match(r'\(([^\s()"]*)', text[start:start + 64]).group(1)
    stack, children, cut = [], [], []
    for m in TOKENS.finditer(text):
        if m.group() == '(':
            stack.append(m.start())
        elif m.group() == ')' and stack:
            start = stack.pop()
            depth = len(stack)                  # 0 = kicad_pcb, 1 = footprint, 2 = its fields
            if depth == 2:
                children.append((start, m.end()))
            elif depth == 1:
                if name_at(start) == 'footprint':
                    layer = next((re.search(r'"([^"]+)"', text[s:e]) for s, e in children
                                  if name_at(s) == 'layer'), None)
                    if layer and layer.group(1) == far_layer:
                        cut += [(s, e) for s, e in children if name_at(s) == 'model']
                children = []
    pieces, last = [], 0
    for s, e in sorted(cut):
        pieces.append(text[last:s])
        last = e
    text = ''.join(pieces) + text[last:]

    project = project_dir.replace('\\', '/')

    def absolute(m):
        path = m.group(2).replace('${KIPRJMOD}', project).replace('$(KIPRJMOD)', project)
        if not (path.startswith('${') or path.startswith('$(') or os.path.isabs(path)):
            path = project + '/' + path
        return m.group(1) + path + '"'
    return MODEL_PATH.sub(absolute, text)


BARE_COPPER = re.compile(r'\s*\(copper_finish\s+"(?:OSP|HT_OSP|None|User defined)"\)')


def _bare_copper_finish(text):
    """Board text without a copper finish that leaves the copper bare, so
    --use-board-stackup-colors keeps PRESET's copper (it would paint OSP in
    a brown that does not look like copper). Finishes with a colour of their
    own, such as ENIG gold or HASL silver, stay."""
    return BARE_COPPER.sub('', text)


def _board_copy(board, side, tmp, other_side):
    """Copy of the board (and its project file) in tmp to render: without the
    other side's 3D models unless other_side, and with a bare-copper finish
    left out."""
    with open(board, encoding='utf-8') as f:
        text = f.read()
    far = None if other_side else ('B.Cu' if side == 'top' else 'F.Cu')
    folder = os.path.join(tmp, side)
    os.makedirs(folder)
    copy = os.path.join(folder, os.path.basename(board))
    with open(copy, 'w', encoding='utf-8') as f:
        f.write(_bare_copper_finish(_without_far_models(text, far, os.path.dirname(os.path.abspath(board)))))
    project = os.path.splitext(board)[0] + '.kicad_pro'
    if os.path.isfile(project):                 # text variables live here
        shutil.copy(project, folder)
    return copy


def _opaque_box(alpha, w, h):
    """(left, top, right, bottom) of the non-transparent pixels, right and
    bottom exclusive, or None for a fully transparent image."""
    top = bottom = None
    left, right = w, 0
    for y in range(h):
        row = alpha[y * w:(y + 1) * w]
        if row.count(0) == w:
            continue
        top = y if top is None else top
        bottom = y + 1
        left = min(left, w - len(row.lstrip(b'\0')))
        right = max(right, len(row.rstrip(b'\0')))
    return None if top is None else (left, top, right, bottom)


def _clipped(box, w, h):
    """Whether something drawn reaches the image edge, so it may be cut off."""
    return box is not None and (box[0] == 0 or box[1] == 0 or box[2] == w or box[3] == h)


def _alpha(png):
    image = wx.Image(png, wx.BITMAP_TYPE_PNG)
    if not image.HasAlpha():
        return image, None
    return image, bytes(image.GetAlpha())


def _trim(png):
    """Crop a transparent PNG to its opaque pixels plus PADDING."""
    image, alpha = _alpha(png)
    if alpha is None:
        return
    w, h = image.GetWidth(), image.GetHeight()
    box = _opaque_box(alpha, w, h)
    if box is None:
        return
    x0, y0 = max(box[0] - PADDING, 0), max(box[1] - PADDING, 0)
    x1, y1 = min(box[2] + PADDING, w), min(box[3] + PADDING, h)
    image.GetSubImage(wx.Rect(x0, y0, x1 - x0, y1 - y0)).SaveFile(png, wx.BITMAP_TYPE_PNG)


def _zooms():
    """Camera zoom and image size for each try. kicad-cli frames the board
    outline, so a part sticking out past it (a buzzer on the edge) is cut off;
    each try zooms out and enlarges the image so the board keeps its size."""
    zoom = 1.0
    for _ in range(ZOOM_TRIES):
        yield zoom, tuple(round(s / zoom) for s in RENDER_SIZE)
        zoom *= ZOOM_STEP


def _render(kicad_cli, source, png, side, quality, cancel, env):
    """Render one side, zooming out while something touches the image edge, then trim."""
    for zoom, (width, height) in _zooms():
        _run([kicad_cli, 'pcb', 'render', source, '-o', png, '--side', side,
              '--width', str(width), '--height', str(height), '--zoom', f'{zoom:g}',
              '--quality', quality, '--preset', PRESET, '--use-board-stackup-colors',
              '--background', 'transparent', *LIGHTS], cancel, env)
        image, alpha = _alpha(png)
        if alpha is None or not _clipped(_opaque_box(alpha, width, height), width, height):
            break
    _trim(png)


def _svg_to_png(svg, png, cancel):
    inkscape = _tool('inkscape', INKSCAPE_CANDIDATES)
    if inkscape:
        _run([inkscape, svg, '--export-type=png', f'--export-filename={png}',
              f'--export-width={SCHEMATIC_WIDTH}'], cancel)
        return
    # wx's built-in SVG rasteriser; it skips embedded bitmaps such as logos.
    with open(svg, encoding='utf-8') as f:
        box = [float(v) for v in re.search(r'viewBox="([^"]+)"', f.read()).group(1).split()]
    size = wx.Size(SCHEMATIC_WIDTH, round(SCHEMATIC_WIDTH * box[3] / box[2]))
    bitmap = wx.BitmapBundle.FromSVGFile(svg, size).GetBitmap(size)
    bitmap.ConvertToImage().SaveFile(png, wx.BITMAP_TYPE_PNG)


PARTS = options.PARTS
STYLES = options.STYLES


def export(board, progress=lambda step: None, cancel=None,
           parts=PARTS, style='unshaded', other_side=False, default_colors=False):
    """Write img/front.png, back.png and schematic.png next to the board.

    parts picks which of the three to write. style 'unshaded' renders with the
    3D viewer's settings minus shadows, reflections, post-processing and floor;
    'shaded' keeps those on (floor still off); 'basic' uses kicad-cli's basic
    quality. other_side=False leaves out the 3D
    models of parts on the far side of the board. The schematic uses the
    schematic editor's colour theme, or KiCad's default with default_colors.

    Calls progress(text) before each step and returns the written paths.
    Setting the cancel event stops the running tool and raises Cancelled;
    images finished before that are kept.
    """
    if style not in STYLES:
        raise ValueError(f'style must be one of {STYLES}')
    cancel = cancel or threading.Event()
    kicad_cli = _tool('kicad-cli')
    if not kicad_cli:
        raise RuntimeError('kicad-cli was not found next to KiCad or on PATH.')
    project_dir = os.path.dirname(os.path.abspath(board))
    out_dir = os.path.join(project_dir, 'img')
    os.makedirs(out_dir, exist_ok=True)
    written = []

    sides = [(s, n) for s, n in (('top', 'front'), ('bottom', 'back')) if n in parts]
    if sides:
        with tempfile.TemporaryDirectory() as tmp:
            # 'user' takes the 3D viewer's render settings; 'basic' and 'high'
            # draw copper under the mask in bare-copper orange, tinting a
            # white mask peach.
            env = _render_env(kicad_cli, tmp, style)
            quality = 'basic' if style == 'basic' else 'user'
            for side, name in sides:
                progress(f'Rendering {name}')
                png = os.path.join(out_dir, name + '.png')
                source = _board_copy(board, side, tmp, other_side)
                _render(kicad_cli, source, png, side, quality, cancel, env)
                written.append(png)

    schematic = os.path.splitext(board)[0] + '.kicad_sch'
    if 'schematic' in parts and os.path.isfile(schematic):
        progress('Exporting schematic')
        with tempfile.TemporaryDirectory() as tmp:
            theme = None if default_colors else _schematic_theme(kicad_cli)
            _run([kicad_cli, 'sch', 'export', 'svg', '-o', tmp, schematic,
                  *(['--theme', theme] if theme else [])], cancel)
            # A hierarchical design gives one SVG per sheet; the root sheet
            # carries the project name.
            root = os.path.join(tmp, os.path.splitext(os.path.basename(schematic))[0] + '.svg')
            png = os.path.join(out_dir, 'schematic.png')
            _svg_to_png(root, png, cancel)
            written.append(png)
    return written


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Export board and schematic images.')
    parser.add_argument('board')
    parser.add_argument('--only', nargs='+', choices=PARTS, default=list(PARTS))
    parser.add_argument('--style', choices=STYLES, default='unshaded')
    parser.add_argument('--other-side', action='store_true',
                        help="also show the far side's parts")
    parser.add_argument('--default-colors', action='store_true',
                        help="schematic in KiCad's default colours instead of the editor's theme")
    args = parser.parse_args()
    app = wx.App(False)
    for path in export(os.path.abspath(args.board), print, None,
                       args.only, args.style, args.other_side, args.default_colors):
        print(path)
