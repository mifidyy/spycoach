"""Extract the player models, the knife and the kunai from the local TF2 install into simple binary meshes
for the 3D viewer.
Players: bind pose + bones (the viewer poses them). Colours: one RGB per vertex sampled from Valve's texture at its UV
(set 0 = RED skin, set 1 = BLU skin).
View models vm_knife / vm_kunai: the real spy arms (c_spy_arms) posed with frame 0 of the real 'knife_idle' animation
(c_spy_animations), the weapon bone-merged onto the arms' weapon bone; positions relative to the EYE in game axes
(x forward, y left, z up), as the engine draws a view model.
Output: spycoach/app/assets/models/<name>.bin = [u32 header_len][json {nv, nt, bbox, skin, colors}][f32 pos nv*3][f32
normal nv*3][u32 idx nt*3][skin: u8 idx nv*4, f32 w nv*4][u8 rgb nv*3 per colour set], positions in GAME axes
(x forward at yaw 0, y left, z up; units = game units, feet at z = 0). Valve's assets are read, never modified; the
output is gitignored and rebuilt with this tool.
usage: python -m tools.extract_models
"""

import json, os, struct
import numpy as np
from tools.vpk import tf2_misc, tf2_textures
from tools import mdl, vtf, mdlanim

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'spycoach', 'app', 'assets', 'models')
CLASSES = ['scout', 'soldier', 'pyro', 'demo', 'medic', 'heavy', 'engineer', 'sniper', 'spy']
WEAPONS = {
    'knife': 'models/weapons/c_models/c_knife/c_knife',
    'kunai': 'models/weapons/c_models/c_shogun_kunai/c_shogun_kunai',
}


def to_game(p):
    """mesh axes -> game axes. The compiled meshes are stored with up = +Y and forward = +Z (checked against the model
    hull: 83 u tall, 24 u half width, toes forward): game = (z, x, y), a cyclic permutation (no mirror)."""
    return np.stack([p[:, 2], p[:, 0], p[:, 1]], 1)


def qmat(q):
    x, y, z, w = q
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
    )


def mquat(R):
    t = np.trace(R)
    if t > 0:
        s = np.sqrt(t + 1) * 2
        return [(R[2, 1] - R[1, 2]) / s, (R[0, 2] - R[2, 0]) / s, (R[1, 0] - R[0, 1]) / s, 0.25 * s]
    i = int(np.argmax(np.diag(R)))
    j, k = (i + 1) % 3, (i + 2) % 3
    s = np.sqrt(R[i, i] - R[j, j] - R[k, k] + 1) * 2
    q = [0, 0, 0, 0]
    q[i] = 0.25 * s
    q[j] = (R[j, i] + R[i, j]) / s
    q[k] = (R[k, i] + R[i, k]) / s
    q[3] = (R[k, j] - R[j, k]) / s
    return q


MM = np.array([[0, 0, 1], [1, 0, 0], [0, 1, 0]], float)  # mesh axes -> game axes (cyclic permutation, no mirror)


def game_bones(bones):
    out = []
    for b in bones:
        R = MM @ qmat(b['quat']) @ MM.T
        out.append(
            dict(
                name=b['name'],
                parent=int(b['parent']),
                pos=(MM @ np.array(b['pos'])).round(4).tolist(),
                quat=[round(float(v), 6) for v in mquat(R)],
            )
        )
    return out


def write(name, pos, nrm, idx, bones=None, sidx=None, sw=None, colors=(), game=False):
    os.makedirs(OUT, exist_ok=True)
    g, gn = (pos, nrm) if game else (to_game(pos), to_game(nrm))
    g, gn = g.astype(np.float32), gn.astype(np.float32)
    skin = sidx is not None
    head = json.dumps(
        dict(
            nv=int(len(g)),
            nt=int(len(idx)),
            skin=skin,
            colors=len(colors),
            bones=game_bones(bones) if skin else None,
            bbox=[g.min(0).round(2).tolist(), g.max(0).round(2).tolist()],
        )
    ).encode()
    with open(os.path.join(OUT, name + '.bin'), 'wb') as f:
        f.write(struct.pack('<I', len(head)))
        f.write(head)
        f.write(g.tobytes())
        f.write(gn.tobytes())
        f.write(idx.astype(np.uint32).tobytes())
        if skin:
            f.write(sidx.astype(np.uint8).tobytes())
            f.write(sw.astype(np.float32).tobytes())
        for c in colors:
            f.write(np.asarray(c, np.uint8).tobytes())
    return head.decode()


_TEX = {}


def texture(v, t, name, cdpaths):
    """the base texture of a model material: the VMT's $basetexture (misc VPK), else a VTF of the same name (textures
    VPK); None if not found"""
    import re

    for cd in [''] + list(cdpaths):
        base = (cd + name).replace('\\', '/').lower().lstrip('/')
        bt = None
        try:
            m = re.search(rb'"?\$basetexture"?\s+"([^"]+)"', v.read('materials/' + base + '.vmt'), re.I)
            bt = m.group(1).decode('latin1').replace('\\', '/').lower() if m else None
        except KeyError:
            pass
        for cand in ([bt] if bt else []) + [base]:
            key = 'materials/' + cand + '.vtf'
            if key in _TEX:
                return _TEX[key]
            try:
                _TEX[key] = vtf.read(t.read(key))
                return _TEX[key]
            except (KeyError, ValueError):
                continue
    return None


def vertex_colors(v, t, r, family=0):
    """RGB per vertex: the texture of the vertex's material (skin family `family`) sampled at its UV; grey where no
    texture is found"""
    nv = len(r['pos'])
    vm = np.zeros(nv, np.int64)
    for k in range(3):
        vm[r['idx'][:, k]] = r['tri_material']
    fam = r['skinfam']
    out = np.full((nv, 3), 140, np.uint8)
    for m in np.unique(vm):
        ti = int(fam[min(family, len(fam) - 1), m]) if fam is not None and m < fam.shape[1] else int(m)
        img = texture(v, t, r['textures'][ti], r['cdpaths']) if ti < len(r['textures']) else None
        if img is not None:
            sel = vm == m
            out[sel] = vtf.sample(img, r['uv'][sel])
    return out


def merged_world(B, pos, quat, Bw, W):
    """bone->model matrices of a bone-merged weapon: bones that the arms also have follow the arms, the others hang off
    their parent"""
    names = {b['name']: i for i, b in enumerate(B)}
    out = []
    for k, b in enumerate(Bw):
        if b['name'] in names:
            out.append(W[names[b['name']]])
        else:
            M = np.eye(4)
            M[:3, :3] = mdlanim.qmat(b['quat'])
            M[:3, 3] = b['pos']
            out.append(out[b['parent']] @ M if b['parent'] >= 0 else M)
    return out


def viewmodel(v, t, weapon, seq='knife_idle', frame=0):
    nm = 'models/weapons/c_models/c_spy_arms'
    M = v.read(nm + '.mdl')
    r = mdl.parse(M, v.read(nm + '.vvd'), v.read(nm + '.dx90.vtx'))
    B = mdlanim.bones(M)
    A = v.read('models/weapons/c_models/c_spy_animations.mdl')
    BA = mdlanim.bones(A)
    ia = {b['name']: i for i, b in enumerate(BA)}
    pa, qa = mdlanim.frame_pose(A, mdlanim.sequences(A)[seq]['anims'][0], frame, BA)
    pos = [pa[ia[b['name']]] if b['name'] in ia else b['pos'] for b in B]
    quat = [qa[ia[b['name']]] if b['name'] in ia else b['quat'] for b in B]
    W = mdlanim.world(B, pos, quat)
    p1, n1 = mdlanim.skin(r, B, W)
    wn = WEAPONS[weapon]
    Mw = v.read(wn + '.mdl')
    rw = mdl.parse(Mw, v.read(wn + '.vvd'), v.read(wn + '.dx90.vtx'))
    Bw = mdlanim.bones(Mw)
    p2, n2 = mdlanim.skin(rw, Bw, merged_world(B, pos, quat, Bw, W))
    keep = p1[:, 2] > -40  # the left arm hangs far below the screen in the knife pose: drop it
    tri = r['idx'][keep[r['idx']].all(1)]
    used = np.unique(tri)
    remap = np.full(len(p1), -1)
    remap[used] = np.arange(len(used))
    pos_ = np.concatenate([p1[used], p2])
    nrm_ = np.concatenate([n1[used], n2])
    idx_ = np.concatenate([remap[tri], rw['idx'] + len(used)])
    cols = [np.concatenate([vertex_colors(v, t, r, fam)[used], vertex_colors(v, t, rw, 0)]) for fam in (0, 1)]
    return pos_, nrm_, idx_, cols


def main():
    v = tf2_misc()
    t = tf2_textures()
    for c in CLASSES:
        nm = 'models/player/' + c
        r = mdl.parse(v.read(nm + '.mdl'), v.read(nm + '.vvd'), v.read(nm + '.dx90.vtx'))
        cols = [vertex_colors(v, t, r, 0), vertex_colors(v, t, r, 1)]
        print(
            c, write(c, r['pos'], r['nrm'], r['idx'], r['bones'], r['skin_index'], r['skin_weight'], colors=cols)[:90]
        )
    for k, nm in WEAPONS.items():
        r = mdl.parse(v.read(nm + '.mdl'), v.read(nm + '.vvd'), v.read(nm + '.dx90.vtx'))
        print(k, write(k, r['pos'], r['nrm'], r['idx'], colors=[vertex_colors(v, t, r, 0)])[:90])
        p, n, i, cols = viewmodel(v, t, k)
        print('vm_' + k, write('vm_' + k, p, n, i, colors=cols, game=True)[:120])


if __name__ == '__main__':
    main()
