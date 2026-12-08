import sqlite3
from contextlib import closing
from types import SimpleNamespace

import numpy as np

from . import review_candidates as C
from . import recognition as R, review_queue as Q


def exchange(dt):
    n = round(2 / dt)
    t = np.arange(n) * dt
    retreat = t >= 1
    return dict(
        d=100 + 160 * np.maximum(t - 1, 0),
        vr_a=np.where(retreat, -160., 0.),
        vr_b=np.zeros(n),
        vt_a=np.where(retreat, 0., 180.),
        vt_b=np.where(retreat, 0., 180.),
        aim_a=np.zeros(n),
        aim_b=np.zeros(n),
    )


def test_lateral_exchange_then_retreat_requires_real_observations_and_gap_growth():
    for dt in (.04, .06):
        pair = exchange(dt)
        eligible = np.ones_like(pair['d'], dtype=bool)
        at, = C.backoff_blocks(pair, eligible, dt)
        assert .9 <= at * dt <= 1.1

        eligible[round(1 / dt)] = False
        assert not C.backoff_blocks(pair, eligible, dt).size
        eligible[:] = True
        pair['d'][:] = 100
        assert not C.backoff_blocks(pair, eligible, dt).size


def test_mirroring_or_already_widening_does_not_match_backoff():
    pair = exchange(.06)
    eligible = np.ones_like(pair['d'], dtype=bool)
    pair['vt_b'] *= -1
    assert not C.backoff_blocks(pair, eligible, .06).size
    pair['vt_b'] *= -1
    pair['vr_a'][:] = -160
    assert not C.backoff_blocks(pair, eligible, .06).size


def test_miner_indexes_the_opponent_on_the_class_at_the_retreat(monkeypatch):
    n, dt = 60, .06
    cols = [{'sid': '1'}, {'sid': '2'}, {'sid': '3'}]
    a = {'team': np.tile([2, 3, 2], (n, 1)), 'cls': np.tile([8, 7, 2], (n, 1))}
    pt = SimpleNamespace(stem='demo', meta={'map': 'plr_hightower'}, rec=0, block_s=dt, A=a, cols=cols)
    monkeypatch.setattr(C.pairs, 'pair', lambda pt, b, rec: dict(d=np.full(n, 100), dz=np.zeros(n)))
    monkeypatch.setattr(C, 'backoff_blocks', lambda p, eligible, dt: np.array([20, 40]))
    (_, stem, a, b, start, end, sid, cls, source), = C.backoff_candidates(pt)
    assert (stem, a, b, sid, cls, source) == ('demo', 0, 1, '2', 7, Q.BACKOFF_SOURCE)
    assert start == 0 and end == n - 1
    pt.meta['map'] = 'tr_spy_11c'
    assert C.backoff_candidates(pt) == []


def test_backoff_pass_keeps_existing_filters_and_falls_back(monkeypatch):
    monkeypatch.setattr(Q.np.random, 'randint', lambda *_: 2)
    candidate = Q.clip('candidate', 0, 1, 0, 60, '2', 8, Q.BACKOFF_SOURCE)
    ordinary = Q.clip('ordinary', 0, 1, 0, 60, '2', 1, 'detector')
    with closing(sqlite3.connect(':memory:')) as db:
        db.row_factory = sqlite3.Row
        db.executescript(R.SCHEMA)
        db.executemany(Q.INSERT, [candidate, ordinary])
        assert Q.get_card(db, '1')[0]['key'] == candidate[0]
        assert Q.get_card(db, '1', defer=lambda r: r['cls'] == 8)[0]['key'] == ordinary[0]
        assert Q.get_card(db, '1', key=candidate[0], defer=lambda r: r['cls'] == 8)[0]['key'] == candidate[0]


def test_fight_reindex_updates_the_observed_class_on_an_existing_card():
    old = Q.clip('demo', 0, 1, 0, 60, '2', 1, 'detector')
    current = Q.clip('demo', 0, 1, 0, 60, '2', 7, 'detector')
    with closing(sqlite3.connect(':memory:')) as db:
        db.executescript(R.SCHEMA)
        db.execute(Q.INSERT, old)
        db.execute('INSERT INTO votes VALUES (?,?,?,?)', ('1', old[0], '4.1', 0))
        db.execute(Q.INDEX_FIGHT, current)
        assert db.execute('SELECT cls FROM clips WHERE key=?', (old[0],)).fetchone() == (7,)
        assert db.execute('SELECT answer FROM votes WHERE key=?', (old[0],)).fetchone() == ('4.1',)


def test_withdrawn_41_links_still_open_but_do_not_queue():
    retired = Q.clip('demo', 0, 1, 0, 60, '2', 7, Q.WITHDRAWN_SOURCE)
    with closing(sqlite3.connect(':memory:')) as db:
        db.row_factory = sqlite3.Row
        db.executescript(R.SCHEMA)
        db.execute(Q.INSERT, retired)
        assert Q.get_card(db, '1') is None
        assert Q.get_card(db, '1', key=retired[0])[0]['key'] == retired[0]
