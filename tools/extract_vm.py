"""The spy's first-person view model: the real arms (models/weapons/c_models/c_spy_arms.mdl), the knife / kunai
bone-merged onto them
(the engine copies the arms' bone transforms onto the weapon's bones of the same name), and the knife animations from
c_spy_animations.mdl.
Output (gitignored, like the other meshes): assets/models/vm_spy.bin (arms, skinned, with bones), vm_knife.bin /
vm_kunai.bin (skin indices already
remapped to the arms' bones), vm_spy_anim.bin (clips: knife_idle, knife_stab_a, knife_stab_b, knife_backstab,
knife_backstab_up, knife_backstab_idle,
knife_backstab_down, knife_draw). Axes as extract_models (game axes relative to the eye: x forward, y left, z up).
usage: python -m tools.extract_vm
"""

import json, os, struct
import numpy as np
from tools.vpk import tf2_misc
from tools import mdl
from tools.anim import MDL, SEQ_LOOPING
from tools.extract_models import OUT, write
from tools.extract_anims import to_game_anim

WEAPONS = {
    'knife': 'models/weapons/c_models/c_knife/c_knife',
    'kunai': 'models/weapons/c_models/c_shogun_kunai/c_shogun_kunai',
}
CLIPS = [
    'knife_idle',
    'knife_stab_a',
    'knife_stab_b',
    'knife_backstab',
    'knife_backstab_up',
    'knife_backstab_idle',
    'knife_backstab_down',
    'knife_draw',
]


def world_bind(bones):
    """bind-pose world matrices (4x4, mesh axes) from the bone chain"""
    from scipy.spatial.transform import Rotation as R

    W = []
    for b in bones:
        M = np.eye(4)
        M[:3, :3] = R.from_quat(b['quat']).as_matrix()
        M[:3, 3] = b['pos']
        W.append(W[b['parent']] @ M if b['parent'] >= 0 else M)
    return W


def main():
    v = tf2_misc()
    nm = 'models/weapons/c_models/c_spy_arms'
    arms = mdl.parse(v.read(nm + '.mdl'), v.read(nm + '.vvd'), v.read(nm + '.dx90.vtx'))
    names = [b['name'] for b in arms['bones']]
    print(
        'arms',
        write('vm_spy', arms['pos'], arms['nrm'], arms['idx'], arms['bones'], arms['skin_index'], arms['skin_weight'])[
            :100
        ],
    )
    for k, p in WEAPONS.items():
        w = mdl.parse(v.read(p + '.mdl'), v.read(p + '.vvd'), v.read(p + '.dx90.vtx'))
        wn = [b['name'] for b in w['bones']]
        fallback = names.index('weapon_bone') if 'weapon_bone' in names else 0
        remap = np.array([names.index(n) if n in names else fallback for n in wn], np.uint8)
        si = remap[w['skin_index']]
        # move the weapon's vertices from ITS bind pose into the arms' bind pose (bone merge = the arms' bone drives the
        # weapon's bone of the same name)
        Wa, Ww = world_bind(arms['bones']), world_bind(w['bones'])
        pos, nrm = np.zeros_like(w['pos']), np.zeros_like(w['nrm'])
        for k2 in range(4):
            wk = w['skin_weight'][:, k2]
            for wb in np.unique(w['skin_index'][wk > 0, k2]):
                T = Wa[remap[wb]] @ np.linalg.inv(Ww[wb])
                m = (w['skin_index'][:, k2] == wb) & (wk > 0)
                pos[m] += wk[m, None] * (w['pos'][m] @ T[:3, :3].T + T[:3, 3])
                nrm[m] += wk[m, None] * (w['nrm'][m] @ T[:3, :3].T)
        w['pos'], w['nrm'] = pos.astype(np.float32), nrm.astype(np.float32)
        # write() with the arms' bone list so the viewer binds the weapon to the arms' skeleton
        print(
            k,
            write('vm_' + k, w['pos'], w['nrm'], w['idx'], arms['bones'], si, w['skin_weight'])[:100],
            'unmatched bones',
            [n for n in wn if n not in names],
        )
    A = MDL(v.read('models/weapons/c_models/c_spy_animations.mdl'))
    amap = {b['name']: i for i, b in enumerate(A.bones)}
    idx = np.array([amap.get(n, -1) for n in names])
    bind = {b['name']: b for b in arms['bones']}
    clips, blobs, off = {}, [], 0
    for lab in CLIPS:
        s = A.seqs.get(lab)
        if not s:
            continue
        P, Q, ad = A.clip(s['anims'][0])
        P2 = np.array([[bind[n]['pos'] for n in names]] * len(P), float)
        Q2 = np.array([[bind[n]['quat'] for n in names]] * len(P), float)
        ok = idx >= 0
        P2[:, ok] = P[:, idx[ok]]
        Q2[:, ok] = Q[:, idx[ok]]
        p, q = to_game_anim(P2, Q2, [b['parent'] for b in arms['bones']])
        q = q * np.sign(q[..., 3:4] + 1e-9)
        qi = np.round(np.clip(q, -1, 1) * 32767).astype('<i2')
        pi = np.round(np.clip(p * 16, -32767, 32767)).astype('<i2')
        blobs.extend([qi.tobytes(), pi.tobytes()])
        clips[lab] = dict(
            frames=int(len(P)), fps=float(ad['fps']), loop=bool(s['flags'] & SEQ_LOOPING), q=off, p=off + qi.nbytes
        )
        off += qi.nbytes + pi.nbytes
    head = json.dumps(dict(bones=names, clips=clips, grids={}, gun='MELEE')).encode()
    with open(os.path.join(OUT, 'vm_spy_anim.bin'), 'wb') as f:
        f.write(struct.pack('<I', len(head)))
        f.write(head)
        f.write(b''.join(blobs))
    print('clips', {k: c['frames'] for k, c in clips.items()})


if __name__ == '__main__':
    main()
