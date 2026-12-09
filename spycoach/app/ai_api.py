"""AI advice for any moment of any demo and any pair (a = subject, b = opponent).

OFFLINE analysis of recorded play; model-based suggestions trained in simulation are unverified in the real game.

advise() -> predicted opponent path (mean + calibrated sigma at +0.24/0.48/0.96 s), backstab-geometry probabilities,
kill value, policy prior, planner scores for the 9 key combinations.
"""

import json
import os
import threading

import numpy as np
import torch
from ai import arena
from ai.features import feat, from_frame, K, H_STEPS
from ai.model import statics, KEY_COMBOS
from ai.train import MODEL, RECORDERS


_lock = threading.Lock()
# the loaded model: net, idx (player -> embedding row), scale (sigma calibration per horizon)
_model_cache = {}


def names():
    """display names of the key combinations: W/S + A/D, or 'none'"""
    return [
        ('W' if fwd > 0 else 'S' if fwd < 0 else '') + ('D' if side > 0 else 'A' if side < 0 else '') or 'none'
        for fwd, side in KEY_COMBOS
    ]


def get():
    if 'net' not in _model_cache:
        checkpoint = torch.load(MODEL, map_location=arena.dev)
        net, idx = arena.load_net(MODEL)
        _model_cache.update(net=net, idx=idx, scale=checkpoint.get('sigma_scale', [1, 1, 1]))
    return _model_cache['net'], _model_cache['idx'], _model_cache['scale']


def window(tracks, a, b, i):
    """the last K blocks (up to block i) of both players: positions, yaw and keys"""
    arrays = tracks.A
    blocks = np.arange(-K + 1, 1) + i
    if blocks[0] < 1 or i >= len(tracks.grid):
        raise ValueError('too close to the start of the demo (need 1 s of history)')

    def key(col, which):
        is_recorder = tracks.cols[col]['recorder']
        return arrays['rk' + which][blocks - 1, col] if is_recorder else arrays['k' + which][blocks - 1, col]

    history = dict(
        ax=arrays['x'][blocks, a],
        ay=arrays['y'][blocks, a],
        az=arrays['z'][blocks, a],
        ayaw=arrays['yaw'][blocks, a],
        akf=key(a, 'f'),
        aks=key(a, 's'),
        bx=arrays['x'][blocks, b],
        by=arrays['y'][blocks, b],
        bz=arrays['z'][blocks, b],
        byaw=arrays['yaw'][blocks, b],
        bkf=key(b, 'f'),
        bks=key(b, 's'),
    )
    for name, values in history.items():
        if not np.isfinite(values).all():
            raise ValueError('both players must be alive and visible for the last second (%s)' % name)
    return history


def advise(tracks, events, a, b, i):
    with _lock:
        net, idx, scale = get()
        history = window(tracks, a, b, i)
        history_t = {
            name: torch.tensor(values, dtype=torch.float32, device=arena.dev)[None] for name, values in history.items()
        }
        features, origin, angle = feat(history_t, arena.dev)
        cls_a = torch.tensor([tracks.cols[a]['cls']], device=arena.dev)
        cls_b = torch.tensor([tracks.cols[b]['cls']], device=arena.dev)
        sid_a, sid_b = tracks.cols[a]['sid'], tracks.cols[b]['sid']
        player_a = torch.tensor([idx.get(sid_a, 0)], device=arena.dev)
        player_b = torch.tensor([idx.get(sid_b, 0)], device=arena.dev)
        recorder_id = torch.tensor([RECORDERS.get(sid_a, 0)], device=arena.dev)
        static_feats = statics(
            torch.tensor([300.0], device=arena.dev),
            torch.tensor([300.0], device=arena.dev),
            torch.tensor([float(tracks.A['ping'][i, a])], device=arena.dev),
            torch.tensor([float(tracks.A['ping'][i, b])], device=arena.dev),
            cls_a,
            cls_b,
        )
        with torch.no_grad():
            out = net(features, cls_a, cls_b, player_a, player_b, static_feats, recorder_id)

        # predicted opponent position per horizon, back in world coordinates
        pred = []
        for j, horizon in enumerate(H_STEPS):
            px, py = out['mean'][0, j, 0], out['mean'][0, j, 1]
            world_x, world_y = from_frame(origin, angle, px[None], py[None])
            yaw = float(torch.rad2deg(torch.atan2(out['mean'][0, j, 3], out['mean'][0, j, 2]) + angle[0]))
            pred.append(
                dict(
                    h=round(horizon * 0.06, 2),
                    x=float(world_x[0]),
                    y=float(world_y[0]),
                    sd=float(torch.exp(out['logsd_pos'][0, j]) * scale[j] * 300.0),
                    yaw=yaw,
                )
            )
        values = torch.sigmoid(out['val'][0]).tolist()
        rear = torch.sigmoid(out['rear'][0]).tolist()
        key_probs = torch.softmax(out['key'][0], -1).tolist()
        key_names = names()
        policy = sorted([(key_names[k], round(p, 3)) for k, p in enumerate(key_probs)], key=lambda item: -item[1])[:4]

        # planner on a copy of the real window, shifted so the pair sits near the origin (the sim has a circular arena)
        mid_x = (history['ax'][-1] + history['bx'][-1]) / 2
        mid_y = (history['ay'][-1] + history['by'][-1]) / 2
        sim = arena.Sim(1)
        for player, prefix in ((0, 'a'), (1, 'b')):
            sim.Hx[0, player] = torch.tensor(history[prefix + 'x'] - mid_x, device=arena.dev, dtype=torch.float32)
            sim.Hy[0, player] = torch.tensor(history[prefix + 'y'] - mid_y, device=arena.dev, dtype=torch.float32)
            sim.Hyaw[0, player] = torch.tensor(history[prefix + 'yaw'], device=arena.dev, dtype=torch.float32)
            sim.Hkf[0, player] = torch.tensor(history[prefix + 'kf'], device=arena.dev, dtype=torch.float32)
            sim.Hks[0, player] = torch.tensor(history[prefix + 'ks'], device=arena.dev, dtype=torch.float32)
            sim.pos[0, player] = torch.tensor(
                [history[prefix + 'x'][-1] - mid_x, history[prefix + 'y'][-1] - mid_y],
                device=arena.dev,
                dtype=torch.float32,
            )
            sim.vel[0, player] = torch.tensor(
                [
                    (history[prefix + 'x'][-1] - history[prefix + 'x'][-2]) / tracks.block_s,
                    (history[prefix + 'y'][-1] - history[prefix + 'y'][-2]) / tracks.block_s,
                ],
                device=arena.dev,
                dtype=torch.float32,
            )
            sim.yaw[0, player] = float(history[prefix + 'yaw'][-1])
        gen = torch.Generator(device=arena.dev)
        gen.manual_seed(i)
        spec_a = arena.Spec('clone', idx.get(sid_a, 0), RECORDERS.get(sid_a, 0))
        spec_b = arena.Spec('clone', idx.get(sid_b, 0), 0)
        best, score = arena.plan(net, sim, 0, spec_a, spec_b, gen, R=24)
        scores = score[0].tolist()
        plan = sorted(
            [
                dict(keys=key_names[k], f=KEY_COMBOS[k][0], s=KEY_COMBOS[k][1], score=round(scores[k], 3))
                for k in range(9)
            ],
            key=lambda item: -item['score'],
        )
        return dict(
            block=i,
            a=a,
            b=b,
            pred=pred,
            value=dict(a_kills_b=values[0], b_kills_a=values[1], a_stabs_b=values[2], b_stabs_a=values[3]),
            rear=dict(h024=rear[0], h048=rear[1]),
            policy=policy,
            plan=plan,
            known=dict(a=sid_a in idx, b=sid_b in idx),
            note='model-based suggestion; trained on recorded play and simulation; unverified in the real game',
        )
