"""Source MDL (v48) animation reader: bones, pose parameters, sequences (label, activity, blend grid, per-bone weights)
and per-frame local bone transforms decoded from mstudioanim_t (RAWROT / RAWROT2 / ANIMROT / RAWPOS / ANIMPOS / DELTA).
Read-only on Valve's files.
Format: Source SDK 2013 public/studio.h (mstudioanimdesc_t, mstudioanim_t, mstudioanimvalue_t, Quaternion48/64,
Vector48) and mathlib AngleQuaternion; ExtractAnimValue follows bone_setup.cpp."""

import struct
import numpy as np

F_RAWPOS, F_RAWROT, F_ANIMPOS, F_ANIMROT, F_DELTA, F_RAWROT2 = 0x01, 0x02, 0x04, 0x08, 0x10, 0x20
SEQ_LOOPING, SEQ_DELTA = 0x1, 0x4


class MDL:
    def __init__(self, b):
        assert b[:4] == b'IDST'
        self.b = b
        self.version = self.i(4)
        nb, bi = self.i(156, 2)
        self.bones = []
        for k in range(nb):
            o = bi + k * 216
            self.bones.append(
                dict(
                    name=self.s(o + self.i(o)),
                    parent=self.i(o + 4),
                    pos=np.array(self.f(o + 32, 3)),
                    quat=np.array(self.f(o + 44, 4)),
                    rot=np.array(self.f(o + 60, 3)),
                    posscale=np.array(self.f(o + 72, 3)),
                    rotscale=np.array(self.f(o + 84, 3)),
                )
            )
        npp, ppi = self.i(300, 2)
        self.poseparams = []
        for k in range(npp):
            o = ppi + k * 20
            self.poseparams.append(dict(name=self.s(o + self.i(o)), start=self.f(o + 8), end=self.f(o + 12)))
        self.na, self.ai = self.i(180, 2)
        ns, si = self.i(188, 2)
        self.seqs = {}
        for k in range(ns):
            o = si + k * 212
            g = self.i(o + 68, 2)
            anims = struct.unpack_from('<%dh' % (g[0] * g[1]), b, o + self.i(o + 60)) if g[0] * g[1] else ()
            wl = self.i(o + 156)
            self.seqs[self.s(o + self.i(o + 4))] = dict(
                index=k,
                activity=self.s(o + self.i(o + 8)),
                flags=self.i(o + 12),
                group=g,
                params=self.i(o + 76, 2),
                pstart=self.f(o + 84, 2),
                pend=self.f(o + 92, 2),
                anims=list(anims),
                weights=np.array(self.f(o + wl, nb)) if wl else np.ones(nb),
                fadein=self.f(o + 104),
                fadeout=self.f(o + 108),
            )

    def i(self, o, n=1):
        v = struct.unpack_from('<%di' % n, self.b, o)
        return v[0] if n == 1 else v

    def f(self, o, n=1):
        v = struct.unpack_from('<%df' % n, self.b, o)
        return v[0] if n == 1 else v

    def s(self, o):
        return self.b[o : self.b.index(b'\0', o)].decode('latin1')

    def animdesc(self, k):
        o = self.ai + k * 100
        return dict(
            o=o,
            name=self.s(o + self.i(o + 4)),
            fps=self.f(o + 8),
            flags=self.i(o + 12),
            frames=self.i(o + 16),
            nmove=self.i(o + 20),
            moveidx=self.i(o + 24),
            block=self.i(o + 52),
            index=self.i(o + 56),
            secidx=self.i(o + 80),
            secframes=self.i(o + 84),
        )

    def movement(self, k):
        """total linear motion over one cycle (game units, mesh axes) from the piecewise movement blocks
        (mstudiomovement_t, 44 bytes)"""
        A = self.animdesc(k)
        if not A['nmove']:
            return np.zeros(3)
        o = A['o'] + A['moveidx'] + (A['nmove'] - 1) * 44
        return np.array(self.f(o + 32, 3))

    def _value(self, o, frame, scale):
        """ExtractAnimValue: RLE run of mstudioanimvalue_t (byte valid, byte total | short value) starting at o"""
        b = self.b
        k = frame
        while True:
            valid, total = b[o], b[o + 1]
            if total == 0:
                return 0.0
            if total > k:
                break
            k -= total
            o += (valid + 1) * 2
        idx = k + 1 if valid > k else valid
        return struct.unpack_from('<h', b, o + idx * 2)[0] * scale

    def frame(self, k, f):
        """local (pos, quat xyzw) per bone of animation k at integer frame f; bones without data keep the bind pose (or
        identity for delta anims)"""
        A = self.animdesc(k)
        assert A['block'] == 0, 'external .ani blocks are not supported'
        delta = bool(A['flags'] & F_DELTA)
        nb = len(self.bones)
        P = np.array([[0.0, 0, 0] if delta else bn['pos'] for bn in self.bones])
        Q = np.array([[0.0, 0, 0, 1] if delta else bn['quat'] for bn in self.bones])
        base = A['o'] + A['index']
        if A['secframes']:
            sec = f // A['secframes']
            blk, idx = struct.unpack_from('<ii', self.b, A['o'] + A['secidx'] + sec * 8)
            base = A['o'] + idx
            f -= sec * A['secframes']
        o = base
        while True:
            bone, fl, nxt = self.b[o], self.b[o + 1], struct.unpack_from('<h', self.b, o + 2)[0]
            bn = self.bones[bone]
            d = o + 4
            if fl & F_RAWROT2:
                Q[bone] = q64(self.b, d)
                d += 8
            if fl & F_RAWROT:
                Q[bone] = q48(self.b, d)
                d += 6
            if fl & F_ANIMROT:
                offs = struct.unpack_from('<3h', self.b, d)
                e = np.array([self._value(d + offs[j], f, bn['rotscale'][j]) if offs[j] else 0.0 for j in range(3)])
                if not delta:
                    e = e + bn['rot']
                Q[bone] = angle_quat(e)
                d += 6
            if fl & F_RAWPOS:
                P[bone] = v48(self.b, d)
                d += 6
            if fl & F_ANIMPOS:
                offs = struct.unpack_from('<3h', self.b, d)
                v = np.array([self._value(d + offs[j], f, bn['posscale'][j]) if offs[j] else 0.0 for j in range(3)])
                P[bone] = v if delta else v + bn['pos']
            if nxt == 0:
                break
            o += nxt
        return P, Q

    def clip(self, k, max_frames=None):
        A = self.animdesc(k)
        n = A['frames'] if not max_frames else min(A['frames'], max_frames)
        fr = [self.frame(k, f) for f in range(n)]
        return np.stack([p for p, _ in fr]), np.stack([q for _, q in fr]), A


def q48(b, o):
    x, y, zw = struct.unpack_from('<3H', b, o)
    q = np.array([(x - 32768) / 32768.0, (y - 32768) / 32768.0, ((zw & 0x7FFF) - 16384) / 16384.0, 0.0])
    q[3] = np.sqrt(max(0.0, 1 - q[0] ** 2 - q[1] ** 2 - q[2] ** 2)) * (-1 if zw >> 15 else 1)
    return q


def q64(b, o):
    v = struct.unpack_from('<Q', b, o)[0]
    x, y, z, wn = v & 0x1FFFFF, (v >> 21) & 0x1FFFFF, (v >> 42) & 0x1FFFFF, v >> 63
    q = np.array([(x - 1048576) / 1048576.5, (y - 1048576) / 1048576.5, (z - 1048576) / 1048576.5, 0.0])
    q[3] = np.sqrt(max(0.0, 1 - q[0] ** 2 - q[1] ** 2 - q[2] ** 2)) * (-1 if wn else 1)
    return q


def v48(b, o):
    return np.frombuffer(b[o : o + 6], dtype='<f2').astype(np.float64)


def angle_quat(a):
    """mathlib AngleQuaternion(RadianEuler) -> xyzw"""
    sr, cr = np.sin(a[0] * 0.5), np.cos(a[0] * 0.5)
    sp, cp = np.sin(a[1] * 0.5), np.cos(a[1] * 0.5)
    sy, cy = np.sin(a[2] * 0.5), np.cos(a[2] * 0.5)
    srXcp, crXsp, crXcp, srXsp = sr * cp, cr * sp, cr * cp, sr * sp
    return np.array(
        [srXcp * cy - crXsp * sy, crXsp * cy + srXcp * sy, crXcp * sy - srXsp * cy, crXcp * cy + srXsp * sy]
    )
