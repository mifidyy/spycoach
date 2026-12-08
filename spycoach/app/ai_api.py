"""AI advice for any moment of any demo and any pair (a = subject, b = opponent). OFFLINE analysis of recorded play; model-based suggestions trained in simulation are unverified in the real game.
advise() -> predicted opponent path (mean + calibrated sigma at +0.24/0.48/0.96 s), backstab-geometry probabilities, kill value, policy prior, planner scores for the 9 key combinations.
"""
import json, os, threading
import numpy as np, torch
from ai import arena as A
from ai.features import feat, from_frame, K, H_STEPS
from ai.model import statics, KEY_COMBOS
from ai.train import MODEL, RECORDERS


_lock = threading.Lock()
_st = {}


def names():
    return [('W' if f > 0 else 'S' if f < 0 else '') + ('D' if s > 0 else 'A' if s < 0 else '') or 'none' for f, s in KEY_COMBOS]


def get():
    if 'net' not in _st:
        ck = torch.load(MODEL, map_location=A.dev)
        net, idx = A.load_net(MODEL)
        _st.update(net=net, idx=idx, scale=ck.get('sigma_scale', [1, 1, 1]))
    return _st['net'], _st['idx'], _st['scale']


def window(pt, a, b, i):
    A_ = pt.A
    ar = np.arange(-K + 1, 1) + i
    if ar[0] < 1 or i >= len(pt.grid):
        raise ValueError('too close to the start of the demo (need 1 s of history)')
    def key(c, which):
        real = pt.cols[c]['recorder']
        return A_['rk' + which][ar - 1, c] if real else A_['k' + which][ar - 1, c]
    H = dict(ax=A_['x'][ar, a], ay=A_['y'][ar, a], az=A_['z'][ar, a], ayaw=A_['yaw'][ar, a], akf=key(a, 'f'), aks=key(a, 's'),
             bx=A_['x'][ar, b], by=A_['y'][ar, b], bz=A_['z'][ar, b], byaw=A_['yaw'][ar, b], bkf=key(b, 'f'), bks=key(b, 's'))
    for k, v in H.items():
        if not np.isfinite(v).all():
            raise ValueError('both players must be alive and visible for the last second (%s)' % k)
    return H


def advise(pt, ev, a, b, i):
    with _lock:
        net, idx, scale = get()
        H = window(pt, a, b, i)
        Ht = {k: torch.tensor(v, dtype=torch.float32, device=A.dev)[None] for k, v in H.items()}
        X, origin, ang = feat(Ht, A.dev)
        ca = torch.tensor([pt.cols[a]['cls']], device=A.dev); cb = torch.tensor([pt.cols[b]['cls']], device=A.dev)
        sa, sb = pt.cols[a]['sid'], pt.cols[b]['sid']
        pa = torch.tensor([idx.get(sa, 0)], device=A.dev); pb = torch.tensor([idx.get(sb, 0)], device=A.dev); st = torch.tensor([RECORDERS.get(sa, 0)], device=A.dev)
        stat = statics(torch.tensor([300.], device=A.dev), torch.tensor([300.], device=A.dev), torch.tensor([float(pt.A['ping'][i, a])], device=A.dev), torch.tensor([float(pt.A['ping'][i, b])], device=A.dev), ca, cb)
        with torch.no_grad():
            o = net(X, ca, cb, pa, pb, stat, st)
        pred = []
        for j, h in enumerate(H_STEPS):
            px, py = o['mean'][0, j, 0], o['mean'][0, j, 1]
            wx, wy = from_frame(origin, ang, px[None], py[None])
            yaw = float(torch.rad2deg(torch.atan2(o['mean'][0, j, 3], o['mean'][0, j, 2]) + ang[0]))
            pred.append(dict(h=round(h * 0.06, 2), x=float(wx[0]), y=float(wy[0]), sd=float(torch.exp(o['logsd_pos'][0, j]) * scale[j] * 300.0), yaw=yaw))
        val = torch.sigmoid(o['val'][0]).tolist(); rear = torch.sigmoid(o['rear'][0]).tolist()
        keys = torch.softmax(o['key'][0], -1).tolist(); nm = names()
        pol = sorted([(nm[k], round(p, 3)) for k, p in enumerate(keys)], key=lambda t: -t[1])[:4]
        # planner on a copy of the real window, shifted so the pair sits near the origin (the sim has a circular arena)
        mx = (H['ax'][-1] + H['bx'][-1]) / 2; my = (H['ay'][-1] + H['by'][-1]) / 2
        sim = A.Sim(1)
        for p_, c_ in ((0, 'a'), (1, 'b')):
            sim.Hx[0, p_] = torch.tensor(H[c_ + 'x'] - mx, device=A.dev, dtype=torch.float32); sim.Hy[0, p_] = torch.tensor(H[c_ + 'y'] - my, device=A.dev, dtype=torch.float32)
            sim.Hyaw[0, p_] = torch.tensor(H[c_ + 'yaw'], device=A.dev, dtype=torch.float32); sim.Hkf[0, p_] = torch.tensor(H[c_ + 'kf'], device=A.dev, dtype=torch.float32); sim.Hks[0, p_] = torch.tensor(H[c_ + 'ks'], device=A.dev, dtype=torch.float32)
            sim.pos[0, p_] = torch.tensor([H[c_ + 'x'][-1] - mx, H[c_ + 'y'][-1] - my], device=A.dev, dtype=torch.float32)
            sim.vel[0, p_] = torch.tensor([(H[c_ + 'x'][-1] - H[c_ + 'x'][-2]) / pt.block_s, (H[c_ + 'y'][-1] - H[c_ + 'y'][-2]) / pt.block_s], device=A.dev, dtype=torch.float32)
            sim.yaw[0, p_] = float(H[c_ + 'yaw'][-1])
        gen = torch.Generator(device=A.dev); gen.manual_seed(i)
        spec_a = A.Spec('clone', idx.get(sa, 0), RECORDERS.get(sa, 0)); spec_b = A.Spec('clone', idx.get(sb, 0), 0)
        best, score = A.plan(net, sim, 0, spec_a, spec_b, gen, R=24)
        sc = score[0].tolist()
        plan = sorted([dict(keys=nm[k], f=KEY_COMBOS[k][0], s=KEY_COMBOS[k][1], score=round(sc[k], 3)) for k in range(9)], key=lambda t: -t['score'])
        return dict(block=i, a=a, b=b, pred=pred, value=dict(a_kills_b=val[0], b_kills_a=val[1], a_stabs_b=val[2], b_stabs_a=val[3]), rear=dict(h024=rear[0], h048=rear[1]), policy=pol, plan=plan,
                    known=dict(a=sa in idx, b=sb in idx), note='model-based suggestion; trained on recorded play and simulation; unverified in the real game')
