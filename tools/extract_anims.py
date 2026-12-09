"""Bake TF2's own player animations for the 3D viewer
(read from models/player/<class>_animations.mdl; Valve's files are only read).
Output: spycoach/app/assets/models/<class>_anim.bin = [u32 header_len][json][int16 data], gitignored like the meshes.
  header: bones (the class model's bone order), clips {name: {frames, fps, loop, q, p, weights?}}, grids {name: {anims
  (3x3, row = move_x -1..1,
          col = move_y -1..1), stride (u per cycle of the forward run)}}
  data:   per clip, quaternions int16 (x 32767) [frames, bones, 4] then positions int16 (x 16 u^-1) [frames, bones, 3];
  GAME axes like the meshes
Clips per weapon slot S (MELEE, and the class's gun slot): stand_S, crouch_S, a_jumpfloat_S / airwalk_S, run_S (3x3
move_x / move_y blend),
crouch_walk_S (3x3); melee only: armslayer_melee_swing (a swing; per-bone weights = arms) and, for the spy,
armslayer_melee_Overhand_swing
(the backstab: CTFKnife sends ACT_MP_ATTACK_STAND_SECONDARYFIRE -> ACT_MP_ATTACK_STAND_MELEE_SECONDARY =
Melee_Overhand_Swing, tf_weapon_knife.cpp);
primary_death_backstab (the victim of a backstab) where the class has it.
usage: python -m tools.extract_anims
"""

import json, os, struct
import numpy as np
from scipy.spatial.transform import Rotation as R
from tools.vpk import tf2_misc
from tools import mdl
from tools.anim import MDL, SEQ_LOOPING
from tools.extract_models import OUT, CLASSES, MM

GUN = {'spy': 'SECONDARY'}  # the spy has no PRIMARY slot: the revolver is SECONDARY
MAXF = 64  # frames kept per clip (30 fps): loops are 1-2 s; the jump float is cut


def to_game(P, Q):
    """local bone transforms (mesh axes) -> game axes, the same similarity transform as extract_models.game_bones"""
    sh = Q.shape[:-1]
    m = R.from_quat(Q.reshape(-1, 4)).as_matrix()
    g = np.einsum('ij,njk,lk->nil', MM, m, MM)
    q = R.from_matrix(g).as_quat().reshape(sh + (4,))
    p = np.einsum('ij,...j->...i', MM, P)
    return p, q


def to_game_anim(P, Q, parents):
    """animation frames -> the viewer's frame. The meshes and the bind chain were converted by conjugation with MM
    (extract_models), so every
    non-root bone's local transform is conjugated too; a ROOT bone's parent is model space (z up, x forward, the frame
    the animation is authored in),
    so its local transform only gets MM^T on the right: World' = World_anim . MM^T maps the converted bone-local
    coordinates to the game frame."""
    p, q = to_game(P, Q)
    for b, par in enumerate(parents):
        if par < 0:
            m = R.from_quat(Q[:, b]).as_matrix() @ MM.T
            q[:, b] = R.from_matrix(m).as_quat()
            p[:, b] = P[:, b]
    return p, q


def main():
    v = tf2_misc()
    for c in CLASSES:
        base = mdl.parse(
            v.read('models/player/%s.mdl' % c),
            v.read('models/player/%s.vvd' % c),
            v.read('models/player/%s.dx90.vtx' % c),
        )
        names = [b['name'] for b in base['bones']]
        parents = [b['parent'] for b in base['bones']]
        bind = {b['name']: b for b in base['bones']}
        A = MDL(v.read('models/player/%s_animations.mdl' % c))
        amap = {b['name']: i for i, b in enumerate(A.bones)}
        idx = np.array([amap.get(n, -1) for n in names])
        clips, grids, blobs, off = {}, {}, [], 0

        def add(name, k, loop, weights=None):
            nonlocal off
            P, Q, ad = A.clip(k, MAXF)
            P2 = np.array([[bind[n]['pos'] for n in names]] * len(P), float)
            Q2 = np.array([[bind[n]['quat'] for n in names]] * len(P), float)
            ok = idx >= 0
            P2[:, ok] = P[:, idx[ok]]
            Q2[:, ok] = Q[:, idx[ok]]
            p, q = to_game_anim(P2, Q2, parents)
            q = q * np.sign(q[..., 3:4] + 1e-9)  # w >= 0 so int16 lerp in the viewer does not flip
            qi = np.round(np.clip(q, -1, 1) * 32767).astype('<i2')
            pi = np.round(np.clip(p * 16, -32767, 32767)).astype('<i2')
            blobs.extend([qi.tobytes(), pi.tobytes()])
            e = dict(frames=int(len(P)), fps=float(ad['fps']), loop=bool(loop), q=off, p=off + qi.nbytes)
            if weights is not None:
                w = np.array([weights[amap[n]] if n in amap else 0.0 for n in names])
                e['weights'] = [round(float(x), 3) for x in w]
            off += qi.nbytes + pi.nbytes
            clips[name] = e

        for slot in ('MELEE', GUN.get(c, 'PRIMARY')):
            for lab in ('stand_', 'crouch_', 'a_jumpfloat_', 'airwalk_'):
                s = A.seqs.get(lab + slot)
                if s and s['anims']:
                    add(lab + slot, s['anims'][0], s['flags'] & SEQ_LOOPING)
            for lab in ('run_', 'crouch_walk_'):
                s = A.seqs.get(lab + slot)
                if not s or s['group'] != (3, 3):
                    continue
                g = []
                # anims[i + 3 j]: i over params[0], j over params[1]; store as rows of move_x, columns of move_y
                px = [A.poseparams[p]['name'] for p in s['params']]
                for jx in range(3):
                    row = []
                    for jy in range(3):
                        i_, j_ = (jy, jx) if px == ['move_y', 'move_x'] else (jx, jy)
                        k = s['anims'][i_ + 3 * j_]
                        nm = '%s%s_%d%d' % (lab, slot, jx, jy)
                        add(nm, k, True)
                        row.append(nm)
                    g.append(row)
                kN = s['anims'][(1 + 3 * 2) if px == ['move_y', 'move_x'] else (2 + 3 * 1)]
                stride = float(np.linalg.norm(A.movement(kN))) or 90.0
                grids[lab + slot] = dict(anims=g, stride=round(stride, 1))
        for lab in ('armslayer_melee_swing', 'armslayer_melee_Overhand_swing', 'primary_death_backstab'):
            s = A.seqs.get(lab)
            if s and s['anims']:
                add(lab, s['anims'][0], False, s['weights'] if lab.startswith('armslayer') else None)
        head = json.dumps(dict(bones=names, clips=clips, grids=grids, gun=GUN.get(c, 'PRIMARY'))).encode()
        with open(os.path.join(OUT, c + '_anim.bin'), 'wb') as f:
            f.write(struct.pack('<I', len(head)))
            f.write(head)
            f.write(b''.join(blobs))
        print(
            c,
            len(clips),
            'clips',
            round((len(head) + off) / 1e6, 2),
            'MB',
            'grids',
            {k: g['stride'] for k, g in grids.items()},
        )


if __name__ == '__main__':
    main()
