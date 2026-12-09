"""Source MDL (v48/49) animation reader: sequences, one frame of an animation, and CPU skinning of a parsed mesh into
that pose.
Only what the 3D viewer needs: animations stored inside the .mdl (animblock 0), all value encodings
(RAWROT/RAWROT2/RAWPOS/ANIMROT/ANIMPOS), no IK, no delta layers.
Format: Source SDK studio.h (mstudiobone_t 216 B, mstudioanimdesc_t 100 B, mstudioseqdesc_t 212 B, mstudioanim_t,
mstudioanimvalue_t, Quaternion48/64, Vector48).
"""

import struct
import numpy as np


def _i(b, o, n=1):
    return struct.unpack_from('<%di' % n, b, o)


def _cstr(b, o):
    return b[o : o + 128].split(b'\0')[0].decode('latin1')


def bones(mdl):
    nb, bi = _i(mdl, 156, 2)
    out = []
    for k in range(nb):
        o = bi + k * 216
        ni, parent = _i(mdl, o, 2)
        f = struct.unpack_from('<3f4f3f3f3f12f', mdl, o + 32)
        out.append(
            dict(
                name=_cstr(mdl, o + ni),
                parent=parent,
                pos=np.array(f[0:3]),
                quat=np.array(f[3:7]),
                rot=np.array(f[7:10]),
                posscale=np.array(f[10:13]),
                rotscale=np.array(f[13:16]),
                p2b=np.array(f[16:28]).reshape(3, 4),
            )
        )
    return out


def sequences(mdl):
    """{label: dict(anims=[anim indices], groupsize=(gx, gy))}"""
    ns, si = _i(mdl, 188, 2)
    out = {}
    for k in range(ns):
        o = si + k * 212
        lab = _cstr(mdl, o + _i(mdl, o + 4)[0])
        aii = _i(mdl, o + 60)[0]
        gx, gy = _i(mdl, o + 68, 2)
        anims = list(struct.unpack_from('<%dh' % (gx * gy), mdl, o + aii))
        out[lab] = dict(anims=anims, groupsize=(gx, gy))
    return out


def anim_info(mdl, ai):
    na, aidx = _i(mdl, 180, 2)
    o = aidx + ai * 100
    return dict(
        o=o,
        name=_cstr(mdl, o + _i(mdl, o + 4)[0]),
        fps=struct.unpack_from('<f', mdl, o + 8)[0],
        flags=_i(mdl, o + 12)[0],
        frames=_i(mdl, o + 16)[0],
        animblock=_i(mdl, o + 52)[0],
        animindex=_i(mdl, o + 56)[0],
        sectionindex=_i(mdl, o + 80)[0],
        sectionframes=_i(mdl, o + 84)[0],
    )


def euler_quat(a):
    sr, cr = np.sin(a[0] * 0.5), np.cos(a[0] * 0.5)
    sp, cp = np.sin(a[1] * 0.5), np.cos(a[1] * 0.5)
    sy, cy = np.sin(a[2] * 0.5), np.cos(a[2] * 0.5)
    return np.array(
        [
            sr * cp * cy - cr * sp * sy,
            cr * sp * cy + sr * cp * sy,
            cr * cp * sy - sr * sp * cy,
            cr * cp * cy + sr * sp * sy,
        ]
    )


def _q48(b, o):
    x, y, zw = struct.unpack_from('<3H', b, o)
    q = np.array([(x - 32768) / 32768.0, (y - 32768) / 32768.0, ((zw & 0x7FFF) - 16384) / 16384.0])
    w = np.sqrt(max(0.0, 1 - (q**2).sum())) * (-1 if zw >> 15 else 1)
    return np.array([*q, w])


def _q64(b, o):
    v = struct.unpack_from('<Q', b, o)[0]
    x, y, z = v & 0x1FFFFF, (v >> 21) & 0x1FFFFF, (v >> 42) & 0x1FFFFF
    q = np.array([(x - 1048576) / 1048576.5, (y - 1048576) / 1048576.5, (z - 1048576) / 1048576.5])
    w = np.sqrt(max(0.0, 1 - (q**2).sum())) * (-1 if v >> 63 else 1)
    return np.array([*q, w])


def _animvalue(b, o, frame):
    """mstudioanimvalue_t run-length stream at o: the value at `frame`"""
    k = frame
    while True:
        valid, total = b[o], b[o + 1]
        if total == 0:
            return 0
        if k < total:
            return struct.unpack_from('<h', b, o + 2 * (1 + min(k, valid - 1)))[0]
        k -= total
        o += 2 * (valid + 1)


def frame_pose(mdl, ai, frame, B=None):
    """local (pos, quat) per bone for frame `frame` of local animation ai; bones without data keep their default
    pos/quat"""
    B = B or bones(mdl)
    A = anim_info(mdl, ai)
    if A['animblock'] != 0:
        raise ValueError('animation %s is in an external .ani block' % A['name'])
    frame = max(0, min(A['frames'] - 1, frame))
    base = A['o'] + A['animindex']
    if A['sectionframes']:
        sec = frame // A['sectionframes']
        blk, idx = _i(mdl, A['o'] + A['sectionindex'] + sec * 8, 2)
        base = A['o'] + idx
        frame -= sec * A['sectionframes']
    pos = [b['pos'].copy() for b in B]
    quat = [b['quat'].copy() for b in B]
    o = base
    while True:
        bone, flags = mdl[o], mdl[o + 1]
        nxt = struct.unpack_from('<h', mdl, o + 2)[0]
        d = o + 4
        bb = B[bone]
        if flags & 0x02:  # RAWROT  Quaternion48
            quat[bone] = _q48(mdl, d)
        elif flags & 0x20:  # RAWROT2 Quaternion64
            quat[bone] = _q64(mdl, d)
        elif flags & 0x08:  # ANIMROT
            offs = struct.unpack_from('<3h', mdl, d)
            e = np.array(
                [(_animvalue(mdl, d + offs[j], frame) * bb['rotscale'][j] if offs[j] else 0.0) for j in range(3)]
            )
            if not flags & 0x10:
                e = e + bb['rot']
            quat[bone] = euler_quat(e)
        if flags & 0x01:  # RAWPOS  Vector48
            pd = d + (6 if flags & 0x02 else 0) + (8 if flags & 0x20 else 0)
            pos[bone] = np.frombuffer(mdl[pd : pd + 6], '<f2').astype(np.float64)
        elif flags & 0x04:  # ANIMPOS
            pd = d + (6 if flags & 0x08 else 0)
            offs = struct.unpack_from('<3h', mdl, pd)
            v = np.array(
                [(_animvalue(mdl, pd + offs[j], frame) * bb['posscale'][j] if offs[j] else 0.0) for j in range(3)]
            )
            pos[bone] = v if flags & 0x10 else v + bb['pos']
        if nxt == 0:
            break
        o += nxt
    return pos, quat


def qmat(q):
    x, y, z, w = q
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
    )


def world(B, pos, quat):
    """bone -> model 3x4 matrices"""
    W = []
    for k, b in enumerate(B):
        M = np.eye(4)
        M[:3, :3] = qmat(quat[k])
        M[:3, 3] = pos[k]
        W.append(W[b['parent']] @ M if b['parent'] >= 0 else M)
    return W


def skin(r, B, W):
    """pose the parsed mesh r (tools.mdl.parse) with bone->model matrices W: v' = sum_k w_k * W_k * poseToBone_k * v"""
    P = np.concatenate([r['pos'], np.ones((len(r['pos']), 1), np.float32)], 1)
    N = r['nrm']
    out = np.zeros((len(P), 3))
    on = np.zeros((len(P), 3))
    for k in range(4):
        w = r['skin_weight'][:, k]
        bi = r['skin_index'][:, k]
        for b in np.unique(bi[w > 0]):
            m = (bi == b) & (w > 0)
            M = W[b] @ np.vstack([B[b]['p2b'], [0, 0, 0, 1]])
            out[m] += w[m, None] * (P[m] @ M[:3].T)
            on[m] += w[m, None] * (N[m] @ M[:3, :3].T)
    on /= np.maximum(np.linalg.norm(on, axis=1, keepdims=True), 1e-9)
    return out.astype(np.float32), on.astype(np.float32)
