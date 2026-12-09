from types import SimpleNamespace

import numpy as np

from .review_evidence import crossover_blocks, movement_cues, prediction


def test_timestamped_towards_cue_uses_the_read_players_side():
    t = np.arange(45)
    tracks = {
        'x': np.c_[np.zeros_like(t), np.full_like(t, 150)].astype(float),
        'y': np.c_[12 * t, 12 * t].astype(float),
        'z': np.zeros((len(t), 2)),
        'team': np.tile([2, 3], (len(t), 1)),
        'yaw': np.c_[np.zeros_like(t), np.full_like(t, 180)].astype(float),
    }
    pt = SimpleNamespace(A=tracks, block_s=0.06)
    cues = movement_cues(pt, 0, 1, 5, 36, None)
    (cue,) = [cue for cue in cues if cue['label'] == 'Matched sideways movement']
    assert 5 <= cue['start'] < cue['at'] < cue['end'] <= 35
    assert cue['seconds'] == round((cue['at'] - 5) * pt.block_s, 1)


def test_swipe_requires_both_phases_inside_the_replay_for_41():
    fight = dict(
        a=1,
        b=0,
        a_sid='1',
        b_sid='2',
        a_cls=7,
        b_cls=8,
        s0=10,
        s1=48,
        dur=2.28,
        outcome='none',
        real_keys=False,
        map='arena',
        windows=[[10, 4], [18, 4]],
        why={'exchange': {'mirror': 0, 'orbit': 0.5, 'responses': 0, 'retreats': [[18, 23, 31]]}},
    )
    assert prediction([fight], 0, 1, 18, 35, 0.06)['level'] == '4.1'
    assert prediction([fight], 0, 1, 19, 35, 0.06)['level'] == '4'
    assert prediction([fight], 0, 1, 12, 30, 0.06)['level'] == '4'


def test_crossover_requires_passing_laterally_before_reversing():
    n = 10
    m = dict(
        dt=0.06,
        vx_a=np.zeros(n),
        vy_a=np.full(n, 300),
        x_a=np.zeros(n),
        xb=np.ones(n),
        y_a=np.arange(n) * 12,
        yb=np.arange(n) * 8 + 20,
    )
    assert crossover_blocks(m, np.zeros(n), np.ones(n, dtype=bool), [9]) == [5]
    m['yb'] += 25
    assert crossover_blocks(m, np.zeros(n), np.ones(n, dtype=bool), [9]) == []
