"""Minimal Source engine MDL (v44-49) + VVD + VTX reader: LOD 0 triangle mesh in the BIND pose (no animation), plus the
bone tree and per-vertex dominant bone.
Enough to draw a player model and a weapon as a static mesh. Format notes: Valve Developer Community 'MDL', 'VVD',
'VTX'."""

import struct
import numpy as np


def _i(b, o, n=1):
    return struct.unpack_from('<%di' % n, b, o)


def parse(mdl, vvd, vtx):
    assert mdl[:4] == b'IDST', 'not an MDL'
    ver = _i(mdl, 4)[0]
    name = mdl[12:76].split(b'\0')[0].decode('latin1')
    hull_min = struct.unpack_from('<3f', mdl, 104)
    hull_max = struct.unpack_from('<3f', mdl, 116)
    (numbones, boneindex) = _i(mdl, 156, 2)
    nb_off = (
        204  # after bones(156), bonecontrollers, hitboxsets, localanim, localseq, activitylistversion+eventsindexed
    )
    (numtextures, textureindex) = _i(mdl, nb_off, 2)
    (numcd, cdindex) = _i(mdl, nb_off + 8, 2)
    (numskinref, numskinfam, skinindex) = _i(mdl, nb_off + 16, 3)
    (numbodyparts, bodypartindex) = _i(mdl, nb_off + 28, 2)
    # bones
    bones = []
    for k in range(numbones):
        o = boneindex + k * 216
        nameidx, parent = _i(mdl, o, 2)
        pos = struct.unpack_from('<3f', mdl, o + 32)
        quat = struct.unpack_from('<4f', mdl, o + 44)
        bname = mdl[o + nameidx : o + nameidx + 64].split(b'\0')[0].decode('latin1')
        bones.append(dict(name=bname, parent=parent, pos=pos, quat=quat))
    # VVD
    assert vvd[:4] == b'IDSV'
    numLODs = _i(vvd, 12)[0]
    numLODVerts = _i(vvd, 16, 8)
    numFixups, fixStart, vStart, tStart = _i(vvd, 48, 4)
    nv0 = numLODVerts[0]
    V = np.frombuffer(
        vvd,
        dtype=np.dtype(
            [('w', '<f4', 3), ('b', 'u1', 3), ('nb', 'u1'), ('pos', '<f4', 3), ('nrm', '<f4', 3), ('uv', '<f4', 2)]
        ),
        count=(len(vvd) - vStart) // 48,
        offset=vStart,
    )
    if numFixups:
        idx = []
        for k in range(numFixups):
            lod, src, n = _i(vvd, fixStart + k * 12, 3)
            if lod >= 0:
                idx.extend(range(src, src + n))
        V = V[np.array(idx)]
    V = V[:nv0] if len(V) >= nv0 else V
    # VTX
    (vtxver, cache, maxs, maxt, maxv, chk, nlod, mrep, nbp, bpoff) = struct.unpack_from('<iiHHiiiiii', vtx, 0)
    tris, mesh_of_vertex_base = [], 0
    # MDL side: model -> mesh vertex offsets
    verts_out, idx_out, mat_out = [], [], []
    vbase_total = 0
    for bp in range(numbodyparts):
        (bn, nmodels, base, modelindex) = _i(mdl, bodypartindex + bp * 16, 4)
        (vnm, vmo) = struct.unpack_from('<ii', vtx, bpoff + bp * 8)
        for mi in range(nmodels):
            mo = bodypartindex + bp * 16 + modelindex + mi * 148
            mname = mdl[mo : mo + 64].split(b'\0')[0].decode('latin1')
            (mtype,) = _i(mdl, mo + 64)
            (nmeshes, meshindex, nverts, vindex) = _i(mdl, mo + 72, 4)
            if nverts == 0:
                continue
            (vlods, vlo) = struct.unpack_from('<ii', vtx, bpoff + bp * 8 + vmo + mi * 8)
            (vmeshes, vmeshoff, sw) = struct.unpack_from('<iif', vtx, bpoff + bp * 8 + vmo + mi * 8 + vlo)  # LOD 0
            lod0 = bpoff + bp * 8 + vmo + mi * 8 + vlo
            for me in range(nmeshes):
                mo2 = mo + meshindex + me * 116
                (material, modelidx, nverts_m, voff) = _i(mdl, mo2, 4)
                mh = lod0 + vmeshoff + me * 9
                (nsg, sgoff) = struct.unpack_from('<ii', vtx, mh)
                for sgi in range(nsg):
                    sg = mh + sgoff + sgi * 25
                    (nvs, vo, nis, io, nst, sto) = struct.unpack_from('<6i', vtx, sg)
                    flags = vtx[sg + 24]
                    gv = [struct.unpack_from('<H', vtx, sg + vo + k * 9 + 4)[0] for k in range(nvs)]  # origMeshVertID
                    ind = struct.unpack_from('<%dH' % nis, vtx, sg + io)
                    for st in range(nst):
                        so = sg + sto + st * 27
                        (sni, sio, snv, svo, snb, sflags) = struct.unpack_from('<iiiihB', vtx, so)
                        sidx = struct.unpack_from('<%dH' % sni, vtx, sg + io + sio * 2)
                        n0 = len(idx_out)
                        if sflags & 1:  # trilist
                            for t in range(0, sni - 2, 3):
                                for q in range(3):
                                    idx_out.append(vindex // 48 + voff + gv[sidx[t + q]])
                        else:  # tristrip
                            for t in range(sni - 2):
                                a, b, c = sidx[t], sidx[t + 1], sidx[t + 2]
                                if t & 1:
                                    a, b = b, a
                                for q in (a, b, c):
                                    idx_out.append(vindex // 48 + voff + gv[q])
                        mat_out.extend([material] * ((len(idx_out) - n0) // 3))
    idx = np.array(idx_out, np.int64)
    ok = idx < len(V)
    tri_ok = ok.reshape(-1, 3).all(1)
    tmat = np.array(mat_out, np.int64)[tri_ok] if len(mat_out) == len(tri_ok) else np.zeros(int(tri_ok.sum()), np.int64)
    idx = idx[tri_ok.repeat(3)]
    cdpaths = [
        mdl[o : o + 128].split(b'\0')[0].decode('latin1') for o in (_i(mdl, cdindex + 4 * k)[0] for k in range(numcd))
    ]
    skinfam = (
        np.array(struct.unpack_from('<%dh' % (numskinref * numskinfam), mdl, skinindex), np.int64).reshape(
            numskinfam, numskinref
        )
        if numskinref and numskinfam
        else None
    )
    textures = [
        mdl[textureindex + k * 64 + _i(mdl, textureindex + k * 64)[0] :][:64].split(b'\0')[0].decode('latin1')
        for k in range(numtextures)
    ]
    used = np.unique(idx)
    remap = np.full(len(V), -1, np.int64)
    remap[used] = np.arange(len(used))
    pos = np.stack([V['pos'][used, 0], V['pos'][used, 1], V['pos'][used, 2]], 1).astype(np.float32)
    nrm = V['nrm'][used].astype(np.float32)
    uv = V['uv'][used].astype(np.float32)
    bone = V['b'][used, 0]
    nb_ = V['nb'][used].astype(int)
    w_ = V['w'][used].astype(np.float32)
    b_ = V['b'][used].astype(np.int64)
    sidx = np.zeros((len(used), 4), np.uint8)
    sw = np.zeros((len(used), 4), np.float32)
    for k in range(3):
        m = k < nb_
        sidx[m, k] = b_[m, k]
        sw[m, k] = w_[m, k]
    tot = sw.sum(1, keepdims=True)
    sw = np.where(tot > 0, sw / np.maximum(tot, 1e-9), 0)
    sw[tot[:, 0] <= 0, 0] = 1.0
    return dict(
        cdpaths=cdpaths,
        textures=textures,
        tri_material=tmat,
        uv=uv,
        skinfam=skinfam,
        name=name,
        version=ver,
        hull=(hull_min, hull_max),
        bones=bones,
        pos=pos,
        nrm=nrm,
        bone=bone,
        skin_index=sidx,
        skin_weight=sw,
        idx=remap[idx].astype(np.uint32).reshape(-1, 3),
    )
