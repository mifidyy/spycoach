"""Weapon world models for the 3D viewer, extracted on demand from the game's VPKs (read-only) and cached (gitignored):
assets/models/w/<model>.bin = [u32 header_len][json {nv, nt, bone, bind}][f32 pos][f32 nrm][u32 idx], game axes like
extract_models.
'bone' is the bone most of the weapon's vertices hang on (usually weapon_bone); 'bind' its bind-pose world matrix (16
floats, row-major, converted axes).
The viewer bone-merges the weapon: it hangs the mesh under the player's bone of the same name with the inverse of 'bind'
(what the engine does with
c_models: the player's bone drives the weapon's bone of the same name)."""

import json, os, re, struct
import numpy as np
from scipy.spatial.transform import Rotation as R
from tools import items
from tools import mdl
from tools.vpk import tf2_misc
from tools.extract_models import OUT, MM, to_game

CACHE = os.path.join(OUT, 'w')
SCHEMA_CLS = {'demo': 'demoman'}
_vpk = None


def _world_bind(bones):
    W = []
    for b in bones:
        M = np.eye(4)
        M[:3, :3] = R.from_quat(b['quat']).as_matrix()
        M[:3, 3] = b['pos']
        W.append(W[b['parent']] @ M if b['parent'] >= 0 else M)
    return W


def get(cls_file, defindex):
    """bytes of the weapon mesh for this class + item, or b'' when the item has no model in the schema / VPKs"""
    global _vpk
    try:
        path = items.model(int(defindex), SCHEMA_CLS.get(cls_file, cls_file))
    except Exception:
        return b''
    if not path:
        return b''
    key = re.sub(r'[^a-z0-9_]+', '_', path.lower().replace('.mdl', ''))[-120:]
    fp = os.path.join(CACHE, key + '.bin')
    if os.path.exists(fp):
        return open(fp, 'rb').read()
    _vpk = _vpk or tf2_misc()
    base = path[:-4]
    try:
        r = mdl.parse(_vpk.read(base + '.mdl'), _vpk.read(base + '.vvd'), _vpk.read(base + '.dx90.vtx'))
    except Exception:
        return b''
    if not len(r['idx']):
        return b''
    bi = int(np.bincount(r['skin_index'][:, 0].astype(int), weights=r['skin_weight'][:, 0]).argmax())
    W = _world_bind(r['bones'])[bi]
    G = np.eye(4)
    G[:3, :3] = MM @ W[:3, :3] @ MM.T
    G[:3, 3] = MM @ W[:3, 3]  # converted like the player bones (conjugation)
    g, gn = to_game(r['pos']).astype(np.float32), to_game(r['nrm']).astype(np.float32)
    head = json.dumps(
        dict(
            nv=int(len(g)),
            nt=int(len(r['idx'])),
            bone=r['bones'][bi]['name'],
            bind=G.round(5).flatten().tolist(),
            model=path,
        )
    ).encode()
    out = struct.pack('<I', len(head)) + head + g.tobytes() + gn.tobytes() + r['idx'].astype(np.uint32).tobytes()
    os.makedirs(CACHE, exist_ok=True)
    open(fp, 'wb').write(out)
    return out
