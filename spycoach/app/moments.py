"""Moments of one player in one demo: the things you want to skip to.

moments(tracks, events, col) -> list of dict(b, kind, tags, vs, label, ...) sorted by time.

  kind  stab      he backstabbed someone (from the kill feed: every stab, any victim class)
                  tags: 'normal' (the victim was not watching him) or 'trick' (the victim was looking at him in the
                        last second)
                        + the technique from his keys: 'circle' | 'matador' | 'glue' | 'backpedal' | 'inside'
                        (inside = the victim turned the strafe and he backpedalled into him)
        swing     a knife swing that did not stab, tag 'hit' or 'miss' (recorder only: only his presses are known)
        stabbed   he was backstabbed
        died      any other death
        fight     a fight (>= 3 s of really fighting one enemy; cstrafe/engage.py) with the OPPONENT's level in it
        chance    a moment where a stab was there and he did not take it:
                  'inside' = the enemy turned the strafe within 160 u of him (the tutorial's inside-stab moment)
                  'circle' = the enemy strafed into him (level 1) and a scripted circle strafe against his recorded
                             path reached stab geometry within 1 s

Technique and awareness use REAL keys for the recording player and keys decoded from movement for everyone else
(flag 'keys').

options(tracks, a, b, block) -> what A could have done from this block: four scripted techniques run against B's
recorded next 1.5 s (exact SDK movement), plus both real paths.
"""

import numpy as np
from demo import pairs
from cstrafe import movement
from cstrafe.episodes import find_resets, runs_of_sign, reversals
from cstrafe.engage import level_of_window, level_with_inside, W as ENGAGE_W
from cstrafe.levels import stab_type
from spycoach.app.review import ghost, geometry_ok

# 1.2 s of context before a stab
W = 20


def keys(tracks, col):
    """(forward keys, side keys, real): the recorder's real keys, else keys decoded from movement"""
    is_recorder = bool(tracks.cols[col]['recorder'])
    arrays = tracks.A
    return (
        (arrays['rkf'][:, col], arrays['rks'][:, col], True)
        if is_recorder
        else (arrays['kf'][:, col], arrays['ks'][:, col], False)
    )


def was_aware(pair, block):
    """The victim's view was within 60 deg of the attacker on >= 40 % of the last second
    (fewer blocks near the start of a recording)"""
    aim = np.abs(pair['aim_b'][max(0, block - 16) : block + 1])
    return bool(np.isfinite(aim).sum() >= 8 and np.nanmean(aim < 60) >= 0.4)


def technique(tracks, col, tgt, i, pair=None):
    """stab type of `col` at block i against tgt (same rules as cstrafe.levels.stab_type), plus inside and
    awareness"""
    arrays, dt = tracks.A, tracks.block_s
    pair = pair if pair is not None else pairs.pair(tracks, col, tgt)
    # too close to the start to name the stab
    if i < W + 1:
        return dict(type=None, inside=0, aware=was_aware(pair, i), real=False, reset=0)
    fwd_keys, side_keys, real = keys(tracks, col)
    window_fwd, window_side = fwd_keys[i - W : i + 1], side_keys[i - W : i + 1]
    runs = [run for run in runs_of_sign(window_side) if run[1] > W - 4]
    row = dict(
        s_have_keys=int(np.isfinite(window_side).sum() > W // 2),
        s_back=float(np.nanmean(window_fwd[W - 4 :] == -1)),
        s_w=float(np.nanmean(window_fwd[W - 16 :] == 1)),
        d_close_s=float(np.nansum(pair['d'][i - W : i + 1] < 80) * dt),
        s_rev_07=reversals(window_side[W - 11 :]),
        s_rev_12=reversals(window_side),
        s_commit_s=(runs[-1][1] - runs[-1][0]) * dt if runs else 0.0,
    )
    stab_kind = stab_type(row) if row['s_have_keys'] else None
    # inside: the victim turned the strafe in the last 1.2 s and the attacker was within 60 u of him while backing up
    victim_fwd, victim_side, _ = keys(tracks, tgt)
    victim_vx, victim_vy = pairs.vel(arrays['x'][:, tgt], arrays['y'][:, tgt], dt)
    resets = find_resets(
        victim_fwd[i - W : i + 1], victim_side[i - W : i + 1], victim_vx[i - W : i + 1], victim_vy[i - W : i + 1]
    )
    inside = 0
    if resets:
        reset_start = resets[-1][0]
        closest = np.nanmin(pair['d'][i - W + max(0, reset_start - 2) : i + 1])
        inside = int(closest <= 60.0 and float(np.nanmean(fwd_keys[i - 5 : i + 1] == -1)) >= 0.3)
    return dict(type=stab_kind, inside=inside, aware=was_aware(pair, i), real=real, reset=int(bool(resets)))


def level_before(tracks, subj, oth, b, pair, *, stabbed=False):
    """His level (relative to oth) in the 1.5 s right BEFORE block b (same rules as the engaged windows);
    None when not enough data"""
    arrays, dt = tracks.A, tracks.block_s
    start = b - ENGAGE_W - 1
    if start < 0:
        return None
    fwd_keys, side_keys, _ = keys(tracks, subj)
    vx, vy = pairs.vel(arrays['x'][:, subj], arrays['y'][:, subj], dt)
    try:
        window = {key: series[start : start + ENGAGE_W] for key, series in pair.items()}
        label = level_with_inside(
            fwd_keys[start : start + ENGAGE_W],
            side_keys[start : start + ENGAGE_W],
            window['vr_a'],
            vx[start : start + ENGAGE_W],
            vy[start : start + ENGAGE_W],
            dt,
        )
        return movement.encounter_level(label, window, movement.exchange_valid(window), dt, stabbed=stabbed)
    except Exception:  # noqa
        return None


# what counts as evidence for his level in THIS demo, and how much: a stab says most
# (user: "I stab him with a level 1 stab -> for now he is level 1")
EVIDENCE_W = {'stab': 3, 'fight': 2, 'swing': 1}
FAMILY = {'1i': '1', '3j': '3'}


def demo_levels(moment_list):
    """One level per enemy for this demo, from the moments against him: {vs: dict(level, sure, n, votes, why)}.
    level: '1' | '1i' | '0' | '4' | '4.1' | '3/1' | '3/4' | '3' (juking with no clear base level).
    Level 3 is a habit on top of a base level (DIGEST): it is only named when >= 35 % of the evidence is juking, and
    then paired with the base level.
    sure = at least two encounters that agree with >= 60 % of the weight; otherwise the label says 'unsure'."""
    by_enemy = {}
    for moment in moment_list:
        # his level read in this moment: stabs and swings carry it in lvl, fights in their tag
        read = (
            moment.get('lvl')
            if moment['kind'] in ('stab', 'swing')
            else ((moment.get('tags') or [None])[0] if moment['kind'] == 'fight' else None)
        )
        if not read or read in ('mixed', 'still') or moment.get('vs') is None or moment['vs'] < 0:
            continue
        by_enemy.setdefault(moment['vs'], []).append(
            (moment['b'], moment['kind'], read, EVIDENCE_W.get(moment['kind'], 1))
        )
    out = {}
    for vs, evidence in by_enemy.items():
        family_weight = {}
        for _, _, read, weight in evidence:
            family_weight[FAMILY.get(read, read)] = family_weight.get(FAMILY.get(read, read), 0) + weight
        total = sum(family_weight.values())
        juking = family_weight.get('3', 0)
        base = {family: weight for family, weight in family_weight.items() if family != '3'}
        if base:
            # 4.1 is a kind of level 4: one family, named 4.1 when >= 40 % of it is 4.1
            if '4.1' in base and '4' in base:
                level4 = base.pop('4') + base.pop('4.1')
                base['4' if family_weight['4.1'] < 0.4 * level4 else '4.1'] = level4
            best = max(base, key=base.get)
            top = base[best]
            # 1 inside when most of his level-1 evidence was turning the strafe
            if best == '1':
                weight_1i = sum(weight for _, _, read, weight in evidence if read == '1i')
                weight_1 = sum(weight for _, _, read, weight in evidence if read == '1')
                best = '1i' if weight_1i > weight_1 and weight_1i >= 4 else '1'
            if juking >= 0.35 * total and best in ('1', '1i', '4'):
                level, top = '3/' + ('1' if best == '1i' else best), top + juking
            else:
                level = best
        else:
            level, top = '3', juking
        n_enc = len(evidence)
        sure = n_enc >= 2 and top >= 0.6 * total and total >= 4
        out[vs] = dict(
            level=level,
            sure=bool(sure),
            n=n_enc,
            votes={family: round(weight, 1) for family, weight in family_weight.items()},
            why=[dict(b=int(block), kind=kind, lvl=read) for block, kind, read, _ in sorted(evidence)],
        )
    return out


def cls_at(tracks, col, b):
    """His class at block b (the last alive row at or before b, else the column's usual class):
    a column can change class mid-demo"""
    if col is None or col < 0:
        return None
    classes = tracks.A['cls'][max(0, int(b) - 60) : int(b) + 1, col]
    classes = classes[np.isfinite(classes)]
    return int(classes[-1]) if len(classes) else tracks.cols[col]['cls']


def blk_of(tracks):
    """tick -> block index of this demo"""
    t_lo, step = tracks.meta['t_lo'], tracks.meta['block']
    return lambda tick: int(round((tick - t_lo) / step))


def moments(tracks, events, col, fights=(), chances=True):
    block_of = blk_of(tracks)
    names = [player['name'] for player in tracks.cols]
    out = []
    pair_cache = {}

    def pair(a, b):
        if (a, b) not in pair_cache:
            pair_cache[(a, b)] = pairs.pair(tracks, a, b)
        return pair_cache[(a, b)]

    # stabs, being stabbed and deaths (kill feed)
    stab_blocks = []
    for event in events:
        if event['type'] != 'death':
            continue
        block = block_of(event['tick'])
        if event['att'] == col and event['vic'] >= 0 and event['vic'] != col and event['stab']:
            tech = technique(tracks, col, event['vic'], block, pair(col, event['vic']))
            tags = ['trick' if tech['aware'] else 'normal']
            if tech['inside']:
                tags.append('inside')
            if tech['type'] and tech['type'] != 'other':
                tags.append(tech['type'])
            out.append(
                dict(
                    b=block,
                    kind='stab',
                    tags=tags,
                    vs=event['vic'],
                    vs_cls=cls_at(tracks, event['vic'], block),
                    keys='real' if tech['real'] else 'decoded',
                    reset=tech['reset'],
                    lvl=level_before(tracks, event['vic'], col, block, pair(event['vic'], col), stabbed=True),
                )
            )
            stab_blocks.append(block)
        elif event['vic'] == col:
            if event['stab']:
                out.append(
                    dict(
                        b=block,
                        kind='stabbed',
                        tags=[],
                        vs=event['att'],
                        vs_cls=cls_at(tracks, event['att'], block) if event['att'] >= 0 else None,
                    )
                )
            else:
                out.append(
                    dict(
                        b=block,
                        kind='died',
                        tags=[],
                        vs=event['att'] if event['att'] != col else -1,
                        w=event.get('w') or '',
                    )
                )

    # misses / hits of the recorder (stabs already come from the kill feed)
    swing_blocks = []
    if tracks.rec == col:
        for swing in pairs.swings(tracks, events, col=col):
            swing_blocks.append(swing['block'])
            if swing['result'] == 'stab':
                continue
            tech = (
                technique(tracks, col, swing['target'], swing['block'], pair(col, swing['target']))
                if swing['range'] <= 100
                else dict(type=None, inside=0)
            )
            tags = (
                [swing['result']]
                + ([tech['type']] if tech.get('type') and tech['type'] != 'other' else [])
                + (['inside'] if tech.get('inside') else [])
            )
            out.append(
                dict(
                    b=swing['block'],
                    kind='swing',
                    tags=tags,
                    vs=swing['target'],
                    vs_cls=cls_at(tracks, swing['target'], swing['block']),
                    range=round(swing['range']),
                    lvl=level_before(tracks, swing['target'], col, swing['block'], pair(swing['target'], col))
                    if swing['range'] <= 150
                    else None,
                )
            )

    for fight in fights:
        if fight['a'] != col:
            continue
        out.append(
            dict(
                b=int(fight['s0']),
                e=int(fight['s1']),
                kind='fight',
                tags=[fight.get('opp_level') or ''],
                vs=fight['b'],
                vs_cls=cls_at(tracks, fight['b'], fight['s0']),
                outcome=fight.get('outcome'),
            )
        )
    if chances and tracks.cols[col]['cls'] == 8:
        out += find_chances(tracks, col, stab_blocks, pair, swing_blocks=swing_blocks)
    for moment in out:
        moment['vs_name'] = names[moment['vs']] if moment.get('vs') is not None and moment['vs'] >= 0 else ''
    out.sort(key=lambda moment: moment['b'])
    return out


def find_chances(tracks, col, stab_blocks, pair, step=6, swing_blocks=()):
    """Inside chances (he turned the strafe close to you) and circle-strafe chances (he strafed into you), kept only
    when ALL hold: the scripted technique against his recorded path reaches stab geometry within 0.6 s, you did not
    reach stab geometry yourself in the next 1 s, and you neither stabbed nor swung at him in the next 1.5 s
    (then it is a stab / swing moment, not a skipped chance)."""
    arrays, dt, n_blocks = tracks.A, tracks.block_s, len(tracks.grid)
    team = tracks.cols[col]['team']
    enemies = [i for i, player in enumerate(tracks.cols) if i != col and player['team'] != team]
    alive = np.isfinite(arrays['x'][:, col])
    busy = np.array(list(stab_blocks) + list(swing_blocks)) if (len(stab_blocks) or len(swing_blocks)) else np.zeros(0)
    pos_col = np.stack([arrays['x'][:, col], arrays['y'][:, col]], -1)
    out = []
    for enemy in enemies:
        dist = np.hypot(arrays['x'][:, enemy] - arrays['x'][:, col], arrays['y'][:, enemy] - arrays['y'][:, col])
        close = alive & np.isfinite(dist) & (dist < 180) & (np.abs(arrays['z'][:, enemy] - arrays['z'][:, col]) < 60)
        if close.sum() < 10:
            continue
        # the enemy's movement relative to col
        enemy_pair = pair(enemy, col)
        fwd_keys, side_keys, _ = keys(tracks, enemy)
        vx, vy = pairs.vel(arrays['x'][:, enemy], arrays['y'][:, enemy], dt)
        pos_enemy = np.stack([arrays['x'][:, enemy], arrays['y'][:, enemy]], -1)
        real_geometry = geometry_ok(pos_col, arrays['yaw'][:, col], pos_enemy, arrays['yaw'][:, enemy])
        last = -100
        for block in range(ENGAGE_W + 2, n_blocks - 30, step):
            if not close[block] or block - last < 30:
                continue
            if len(busy) and ((busy >= block - 3) & (busy <= block + 25)).any():
                continue
            if real_geometry[block : block + 17].any():
                continue
            start = block - ENGAGE_W + 1
            level = level_of_window(
                fwd_keys[start : block + 1], side_keys[start : block + 1], enemy_pair['vr_a'][start : block + 1], dt
            )
            resets = find_resets(
                fwd_keys[block - 10 : block + 1],
                side_keys[block - 10 : block + 1],
                vx[block - 10 : block + 1],
                vy[block - 10 : block + 1],
            )
            kind = 'inside' if (resets and dist[block] < 140) else ('circle' if level == '1' else None)
            if kind is None:
                continue
            try:
                ghost_run = ghost(tracks, col, enemy, block, min(n_blocks - 2, block + 12), kind)
            except Exception:  # noqa
                continue
            first_geometry = ghost_run['first_geometry_block']
            if first_geometry is None or first_geometry - block > 10:
                continue
            out.append(
                dict(
                    b=int(block),
                    kind='chance',
                    tags=[kind],
                    vs=int(enemy),
                    vs_cls=cls_at(tracks, enemy, block),
                    at=int(first_geometry),
                )
            )
            last = block
    return out


PLAIN = {
    '0': 'running straight in / out',
    '1': 'strafing towards you',
    '1i': 'strafing towards you and turning the strafe',
    '3': 'strafing side to side',
    '3j': 'juking side to side',
    '4': 'going around / backing off',
    '4.1': 'hitting from the side, then backing off',
    '4.2': 'going around and widening the circle',
    '4.3': 'cutting the inside of your curve',
    'still': 'standing',
    'mixed': 'no clear pattern',
}
TECH = ('inside', 'circle', 'matador', 'glue')


def options(tracks, a, b, block, horizon=25):
    """What A could have done from `block`: scripted techniques against B's recorded path.
    B did not react to them (illustration, not a replay)."""
    arrays, dt, n_blocks = tracks.A, tracks.block_s, len(tracks.grid)
    s0 = max(2, int(block))
    s1 = min(n_blocks - 2, s0 + horizon)
    out = dict(a=a, b=b, s0=s0, s1=s1, opts=[])
    if not (np.isfinite(arrays['x'][s0, a]) and np.isfinite(arrays['x'][s0, b])):
        out['why'] = 'one of the two is not alive here'
        return out
    for tech in TECH:
        try:
            ghost_run = ghost(tracks, a, b, s0, s1, tech)
        except Exception as exc:  # noqa
            continue
        first_geometry = ghost_run['first_geometry_block']
        out['opts'].append(
            dict(
                technique=tech,
                path=ghost_run['path'],
                first=first_geometry,
                secs=None if first_geometry is None else round((first_geometry - s0) * dt, 2),
                blocks=ghost_run['blocks_in_geometry'],
            )
        )
    # what each one is doing over the next 1.5 s (plain words), from the recorded movement
    for side, (subject, other) in (('his', (b, a)), ('your', (a, b))):
        pair = pairs.pair(tracks, subject, other)
        fwd_keys, side_keys, _ = keys(tracks, subject)
        vx, vy = pairs.vel(arrays['x'][:, subject], arrays['y'][:, subject], dt)
        end = min(n_blocks - 1, s0 + ENGAGE_W)
        level = level_of_window(fwd_keys[s0:end], side_keys[s0:end], pair['vr_a'][s0:end], dt)
        if level == '1' and find_resets(fwd_keys[s0:end], side_keys[s0:end], vx[s0:end], vy[s0:end]):
            level = '1i'
        out[side + '_level'] = level
        out[side + '_plain'] = PLAIN.get(level, '')
    # did A actually get stab geometry in the real recording over the same span
    pos_a = np.stack([arrays['x'][s0:s1, a], arrays['y'][s0:s1, a]], -1)
    pos_b = np.stack([arrays['x'][s0:s1, b], arrays['y'][s0:s1, b]], -1)
    geometry = geometry_ok(pos_a, arrays['yaw'][s0:s1, a], pos_b, arrays['yaw'][s0:s1, b])
    hits = np.flatnonzero(geometry)
    out['real_first'] = int(s0 + hits[0]) if len(hits) else None
    return out


# ---------------------------------------------------------------- cross-demo index
# player page: "his trickstabs / circle strafes / inside stabs ... in every demo"
import os as _os
from spycore.paths import DATA as _DATA

INDEX = _os.path.join(_DATA, 'moments_index.pkl')


def _demo_rows(stem):
    """every stab (any player, technique from real or decoded keys), plus the recorder's swings and chances"""
    try:
        from demo import ptrack
        from demo.corpus import events_of

        tracks = ptrack.PT(stem)
        events = events_of(stem, tracks)
        cols = sorted(
            {event['att'] for event in events if event['type'] == 'death' and event['stab'] and event['att'] >= 0}
            | {event['vic'] for event in events if event['type'] == 'death' and event['stab'] and event['vic'] >= 0}
            | ({tracks.rec} if tracks.rec is not None else set())
        )
        rows = []
        for col in cols:
            for moment in moments(tracks, events, col, (), chances=(col == tracks.rec)):
                if moment['kind'] in ('stab', 'stabbed', 'swing', 'chance'):
                    rows.append(
                        dict(
                            stem=stem,
                            col=int(col),
                            sid=tracks.cols[col]['sid'],
                            cls=int(tracks.cols[col]['cls']),
                            b=int(moment['b']),
                            t_s=round(moment['b'] * tracks.block_s, 1),
                            kind=moment['kind'],
                            tags=','.join(moment['tags']),
                            vs=int(moment['vs']) if moment.get('vs') is not None else -1,
                            vs_name=moment.get('vs_name', ''),
                            vs_cls=moment.get('vs_cls'),
                            keys=moment.get('keys', ''),
                        )
                    )
        return rows
    except Exception as exc:  # noqa
        return []


def build_index(workers=7):
    import pandas as pd
    from demo import ptrack
    from concurrent.futures import ProcessPoolExecutor

    stems = sorted(name[:-4] for name in _os.listdir(ptrack.OUT) if name.endswith('.npz'))
    rows = []
    with ProcessPoolExecutor(workers) as pool:
        for k, demo_rows in enumerate(pool.map(_demo_rows, stems, chunksize=2)):
            rows += demo_rows
            if k % 100 == 0:
                print(k, len(rows), flush=True)
    index = pd.DataFrame(rows)
    index.to_pickle(INDEX)
    print('moments', len(index), index.kind.value_counts().to_dict())


# ---------------------------------------------------------------- his level from YOUR encounters, every demo
# (player list + player page use the same evidence as the viewer)
DLV_INDEX = _os.path.join(_DATA, 'dlevels_index.pkl')


def _demo_dlevels(stem):
    """rows (stem, rec_sid, sid, cls, b, kind, lvl): every encounter of the recording player with an enemy that
    carries a level reading"""
    try:
        import json
        from demo import ptrack
        from demo.corpus import events_of
        from cstrafe.engage import OUT as engage_out
        from spycoach.app.review import span_levels, modal
        from cstrafe.profiles import fight_row

        tracks = ptrack.PT(stem)
        if tracks.rec is None:
            return []
        events = events_of(stem, tracks)
        rec = tracks.rec
        path = _os.path.join(engage_out, stem + '.json')
        all_fights = (json.load(open(path)) if _os.path.exists(path) else {}).get('fights', [])
        fights = []
        for fight in all_fights:
            if fight['a'] != rec:
                continue
            # the same fight seen from the opponent's side, if the engage pass found it
            mirrored = next(
                (
                    other
                    for other in all_fights
                    if other['a'] == fight['b']
                    and other['b'] == rec
                    and other['s0'] < fight['s1']
                    and other['s1'] > fight['s0']
                ),
                None,
            )
            if mirrored:
                level = fight_row(stem, 0, mirrored)['mode']
            else:
                pair, valid = movement.pair_exchange(tracks, fight['b'], rec, fight['s0'], fight['s1'])
                level = movement.encounter_level(
                    modal(span_levels(tracks, fight['b'], rec, fight['s0'], fight['s1'])), pair, valid, tracks.block_s
                )
            fights.append(dict(fight, opp_level=level))
        rows = []
        for vs, enemy_level in demo_levels(moments(tracks, events, rec, fights, chances=False)).items():
            for item in enemy_level['why']:
                rows.append(
                    dict(
                        stem=stem,
                        rec_sid=tracks.cols[rec]['sid'],
                        sid=tracks.cols[vs]['sid'],
                        cls=cls_at(tracks, vs, item['b']),
                        b=item['b'],
                        kind=item['kind'],
                        lvl=item['lvl'],
                    )
                )
        return rows
    except Exception:  # noqa
        return []


def build_dlevels(workers=7):
    import pandas as pd
    from demo import ptrack
    from concurrent.futures import ProcessPoolExecutor

    stems = sorted(name[:-4] for name in _os.listdir(ptrack.OUT) if name.endswith('.npz'))
    rows = []
    with ProcessPoolExecutor(workers) as pool:
        for k, demo_rows in enumerate(pool.map(_demo_dlevels, stems, chunksize=2)):
            rows += demo_rows
            if k % 100 == 0:
                print(k, len(rows), flush=True)
    pd.DataFrame(rows).to_pickle(DLV_INDEX)
    print('encounters', len(rows))


def add_dlevels(stem):
    """append one demo to the index (after an upload)"""
    import pandas as pd

    rows = _demo_dlevels(stem)
    index = pd.read_pickle(DLV_INDEX) if _os.path.exists(DLV_INDEX) else pd.DataFrame()
    if len(index):
        index = index[index.stem != stem]
    pd.concat([index, pd.DataFrame(rows)], ignore_index=True).to_pickle(DLV_INDEX)


if __name__ == '__main__':
    import sys as _sys

    build_dlevels() if 'dlevels' in _sys.argv else build_index()
