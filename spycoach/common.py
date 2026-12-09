import glob, os, pickle, subprocess
import numpy as np
from demo.index_demos import SPYDUMP, SOURCES
from spycore.paths import DATA
from demo.fulldata import FULL

REPORTS = os.path.join(DATA, 'reports')


def find_dem(arg):
    """arg: path to a .dem or a demo stem (e.g. 2026-07-09_21-16-33) -> (stem, path)"""
    if os.path.exists(arg) and arg.endswith('.dem'):
        return os.path.splitext(os.path.basename(arg))[0], os.path.abspath(arg)
    stem = os.path.splitext(os.path.basename(arg))[0]
    for pattern in SOURCES:
        path = os.path.join(os.path.dirname(pattern), stem + '.dem')
        if os.path.exists(path):
            return stem, path
    raise SystemExit(f'cannot find demo {arg!r} (give a .dem path or a stem found in the usual demo folders)')


def ensure_dump(arg):
    """make sure the full binary dump exists (runs the Rust parser if not); returns the demo stem"""
    stem, path = find_dem(arg)
    out = os.path.join(FULL, stem)
    if not os.path.exists(os.path.join(out, 'players.bin')):
        if not os.path.exists(SPYDUMP):
            raise SystemExit('parser not built: cd demo/parser_rs && cargo build --release')
        os.makedirs(out, exist_ok=True)
        parsed = subprocess.run([SPYDUMP, path, out, '--bin'], capture_output=True, text=True)
        if parsed.returncode != 0:
            raise SystemExit('parser failed: ' + parsed.stderr[-300:])
    return stem


_VALUE = {}


def value_models():
    if 'm' not in _VALUE:
        _VALUE['m'] = pickle.load(open(os.path.join(DATA, 'value_models.pkl'), 'rb'))
    return _VALUE['m']
