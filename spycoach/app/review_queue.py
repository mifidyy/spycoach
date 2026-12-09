"""Index replayable intervals from detector output and an independent sample of alive pairs."""

import hashlib
import json
import os
import threading
from contextlib import closing
import numpy as np
from demo import ptrack
from . import recognition

_ready = None
_lock = threading.Lock()
INSERT = 'INSERT OR IGNORE INTO clips VALUES(?,?,?,?,?,?,?,?,?)'
INDEX_FIGHT = '''INSERT INTO clips VALUES(?,?,?,?,?,?,?,?,?)
ON CONFLICT(key) DO UPDATE SET cls=excluded.cls WHERE clips.cls<>excluded.cls'''
BACKOFF_SOURCE = 'candidate_4.1'
WITHDRAWN_SOURCE = 'withdrawn_41'
ACTIVE_CLIP = f" AND c.source<>'{WITHDRAWN_SOURCE}'"


def clip(stem, a, b, s, e, sid, cls, source):
    key = hashlib.sha256(json.dumps([stem, int(a), int(b), int(s), int(e)]).encode()).hexdigest()[:32]
    return key, stem, int(a), int(b), int(s), int(e), str(sid or ''), int(cls), source


def index(table):
    global _ready
    with _lock:
        if table is _ready:
            return
        rows = []
        for fight in table.itertuples():
            blocks = max(1, int(fight.s1 - fight.s0))
            end = min(fight.s1, fight.s0 + max(1, round(8 * blocks / max(0.01, fight.dur))))
            rows.append(
                clip(
                    fight.stem,
                    fight.b,
                    fight.a,
                    fight.s0,
                    end,
                    fight.a_sid,
                    fight.a_cls,
                    'candidate_4.2' if fight.mode == '4.2' else 'detector',
                )
            )
        with recognition.database() as db:
            db.executemany(INDEX_FIGHT, rows)
        _ready = table


def sample(stem):
    """Deterministic independent samples, including interactions with no readable level."""
    path = os.path.join(ptrack.OUT, stem + '.npz')
    rng = np.random.default_rng(int.from_bytes(hashlib.sha256(stem.encode()).digest()[:4], 'big'))
    with np.load(path) as npz:
        meta = json.loads(str(npz['meta']))
        x, y, height, team, cls = (npz[field] for field in ('x', 'y', 'z', 'team', 'cls'))
    block_s = meta['block'] * meta['tick_s']
    width = max(2, round(3 / block_s))
    rows = []
    for start in rng.permutation(np.arange(0, len(x) - width, width))[:96]:
        mid = start + width // 2
        dx = x[mid, :, None] - x[mid, :]
        dy = y[mid, :, None] - y[mid, :]
        close = (dx * dx + dy * dy < 500**2) & (np.abs(height[mid, :, None] - height[mid, :]) < 160)
        close &= (team[mid, :, None] != team[mid, :]) & np.isin(team[mid], (2, 3)) & np.isin(team[mid, :, None], (2, 3))
        pairs = np.argwhere(close)
        if not len(pairs):
            continue
        a, b = pairs[rng.integers(len(pairs))]
        if not np.isfinite(x[start : start + width, [a, b]]).all() or not np.isfinite(cls[mid, b]):
            continue
        rows.append(clip(stem, a, b, start, start + width - 1, meta['cols'][b]['sid'], cls[mid, b], 'sample'))
        if len(rows) >= 6:
            break
    return rows


def sample_all():
    with recognition.database() as db:
        db.execute('CREATE TABLE IF NOT EXISTS sampled(stem TEXT PRIMARY KEY,mtime INTEGER)')
    for filename in sorted(os.listdir(ptrack.OUT)):
        if not filename.endswith('.npz'):
            continue
        stem = filename[:-4]
        stamp = os.stat(os.path.join(ptrack.OUT, filename)).st_mtime_ns
        with recognition.database() as db:
            if db.execute('SELECT 1 FROM sampled WHERE stem=? AND mtime=?', (stem, stamp)).fetchone():
                continue
        try:
            rows = sample(stem)
        except (KeyError, OSError, ValueError) as err:
            print('review sample skipped', stem, type(err).__name__, flush=True)
            continue
        with recognition.database() as db:
            db.executemany(INSERT, rows)
            db.execute('INSERT OR REPLACE INTO sampled VALUES(?,?)', (stem, stamp))


DECISIVE = "answer NOT IN ('unclear','not_enough_info','demo_ended')"
NEEDS_EXPERT_REVIEW = f'''
    AND EXISTS (SELECT 1 FROM votes WHERE key=c.key AND {DECISIVE})
    AND NOT EXISTS (
        SELECT 1 FROM votes JOIN users ON id=who
        WHERE key=c.key AND role='expert' AND {DECISIVE}
        GROUP BY key HAVING count(*) >= 3 OR (count(*) >= 2 AND count(DISTINCT answer)=1)
    )
'''
RARE_FIRST = '''
    CASE WHEN EXISTS (
        SELECT 1 FROM votes WHERE key=c.key AND answer IN ('4.1','4.2','4.3','open_4.3')
    ) THEN 0 ELSE 1 END,
'''


def get_card(db, who, key=None, skip=(), defer=None, group_ok=None, clip_end=None):
    """The next card group (up to 3 clips of one player) for reviewer `who`, or None.

    defer(clip) -> True keeps a clip out of the automatic queue (direct links ignore it).
    group_ok(first, other) -> may `other` share a card group with `first`.
    clip_end(clip) -> last block the clip is shown until (default: its stored end)."""
    end = clip_end or (lambda card: card['e'])
    if key:
        row = db.execute('SELECT * FROM clips WHERE key=?', (key,)).fetchone()
    else:
        params = [who, *skip]
        skip_filter = ' AND c.key NOT IN (' + ','.join('?' for _ in skip) + ')' if skip else ''
        base = (
            '''SELECT c.* FROM clips c WHERE NOT EXISTS(SELECT 1 FROM votes v WHERE v.key=c.key AND v.who=?)'''
            + recognition.NOT_TRASHED
            + ACTIVE_CLIP
            + skip_filter
        )
        # Experts check existing answers, even when a single expert already confirmed them.
        choice = int(np.random.randint(4))
        extra = {
            0: " AND c.source='sample'",
            1: " AND EXISTS(SELECT 1 FROM votes v WHERE v.key=c.key)"
            " AND NOT EXISTS(SELECT 1 FROM confirmed f WHERE f.key=c.key)",
            2: f" AND c.source='{BACKOFF_SOURCE}'",
        }.get(choice, '')

        def pick(filter_sql, priority=''):
            with closing(db.execute(base + filter_sql + ' ORDER BY ' + priority + ' random()', params)) as candidates:
                return next((candidate for candidate in candidates if defer is None or not defer(candidate)), None)

        expert = choice == 1 and db.execute("SELECT 1 FROM users WHERE id=? AND role='expert'", (who,)).fetchone()
        row = pick(NEEDS_EXPERT_REVIEW, RARE_FIRST) if expert else pick(extra)
        if not row and extra:
            row = pick('')
    if not row:
        return None
    group = [row]
    near = db.execute(
        '''SELECT c.* FROM clips c WHERE stem=? AND b=? AND cls=? AND subject=?
                      AND NOT EXISTS(SELECT 1 FROM votes v WHERE v.key=c.key AND v.who=?)'''
        + recognition.NOT_TRASHED
        + ACTIVE_CLIP
        + '''
                      ORDER BY abs(s-?) LIMIT 20''',
        (row['stem'], row['b'], row['cls'], row['subject'], who, row['s']),
    ).fetchall()
    for other in near:
        if other['key'] not in skip and all(other['s'] > end(card) or end(other) < card['s'] for card in group):
            if not key and defer is not None and group_ok is None and defer(other):
                continue
            if group_ok is not None and not group_ok(row, other):
                continue
            group.append(other)
        if len(group) == 3:
            break
    db.executemany(
        "INSERT OR IGNORE INTO issued VALUES(?,?,strftime('%s','now'))", [(who, card['key']) for card in group]
    )
    answered = key and db.execute('SELECT answer FROM votes WHERE who=? AND key=?', (who, key)).fetchone()
    gone = {
        card['key']
        for card in group
        if db.execute(
            "SELECT 1 FROM trash WHERE (scope='clip' AND ref=?) OR (scope='demo' AND ref=?)",
            (card['key'], card['stem']),
        ).fetchone()
    }
    return [
        dict(
            card,
            answered=bool(answered and card['key'] == key),
            picked=answered[0] if answered and card['key'] == key else None,
            trashed=card['key'] in gone,
        )
        for card in group
    ]
