"""Fight review: what happened, what the tutorial would have prescribed, what was missed.
(A fight = cstrafe/engage.py)

review(tracks, events, fight) -> levels over time, prescribed counter, swings with their stab type, openings (strike
geometry held), slalom and inside-stab chances, ghost counters.

Ghosts: a scripted spy (exact SDK movement from the fight's first block, same speed class) runs a tutorial technique
against the enemy's RECORDED path. The enemy did not react to the ghost, so this shows 'would the technique have found
stab geometry if he had moved exactly like this' -- an illustration, not a causal replay.
"""

import json
import os

import numpy as np
from demo import pairs
from demo import mapgeo
from sim import core
from cstrafe.engage import LEVEL_CODES, OUT as ENGAGE_OUT, level_with_inside, STRIDE
from cstrafe.episodes import feats, find_resets, W as EPISODE_W
from cstrafe.levels import stab_type, PRESCRIBED

BLOCK_TICKS = 4
# max ground speed per class
SPEED = {1: 400.0, 2: 300.0, 3: 240.0, 4: 280.0, 5: 320.0, 6: 230.0, 7: 300.0, 8: 320.0, 9: 300.0}


def geometry_ok(pos_a, yaw_a, pos_b, yaw_b):
    """the strike rule on single states (numpy): reach 90 u / +-42 u, behind his shoulder line, view within 60 deg"""
    rel = pos_b - pos_a
    dist = np.hypot(rel[..., 0], rel[..., 1]) + 1e-9
    facing_a = np.stack([np.cos(np.radians(yaw_a)), np.sin(np.radians(yaw_a))], -1)
    facing_b = np.stack([np.cos(np.radians(yaw_b)), np.sin(np.radians(yaw_b))], -1)
    along = (rel * facing_a).sum(-1)
    lateral = np.abs(rel[..., 0] * facing_a[..., 1] - rel[..., 1] * facing_a[..., 0])
    direction = rel / dist[..., None]
    return (
        (along > 0)
        & (along <= 90)
        & (lateral <= 42)
        & ((direction * facing_b).sum(-1) > 0)
        & ((direction * facing_a).sum(-1) > 0.5)
        & ((facing_b * facing_a).sum(-1) > -0.3)
    )


def runs(mask, min_len=2):
    """[(start, end)) of the runs of True in mask that are at least min_len long"""
    out, i, n = [], 0, len(mask)
    while i < n:
        if mask[i]:
            j = i
            while j < n and mask[j]:
                j += 1
            if j - i >= min_len:
                out.append((i, j))
            i = j
        else:
            i += 1
    return out


def ghost(tracks, a, b, s0, s1, technique, delay=5):
    """Scripted spy from a's real state at s0 along the recorded path of b. Controllers see b `delay` blocks late
    (0.3 s) and never exceed human view speed."""
    arrays, dt = tracks.A, tracks.block_s
    max_speed = SPEED.get(tracks.cols[a]['cls'], 320.0)
    n_steps = s1 - s0
    pos = np.array([arrays['x'][s0, a], arrays['y'][s0, a]], float)
    yaw = float(arrays['yaw'][s0, a])
    vel = np.array(
        [
            (arrays['x'][s0, a] - arrays['x'][s0 - 1, a]) / dt,
            (arrays['y'][s0, a] - arrays['y'][s0 - 1, a]) / dt,
        ],
        float,
    )
    path, ok_blocks = [], []
    side = 0
    for k in range(n_steps):
        block = s0 + k
        # what the controller sees of b: `delay` blocks old
        seen_block = max(s0, block - delay)
        b_pos_seen = np.array([arrays['x'][seen_block, b], arrays['y'][seen_block, b]], float)
        b_yaw_seen = float(arrays['yaw'][seen_block, b])
        if not np.isfinite(b_pos_seen).all():
            break
        to_b = b_pos_seen - pos
        dist = float(np.hypot(*to_b))
        bearing = np.degrees(np.arctan2(to_b[1], to_b[0]))
        b_pos_now = np.array([arrays['x'][block, b], arrays['y'][block, b]], float)
        b_facing = np.array([np.cos(np.radians(b_yaw_seen)), np.sin(np.radians(b_yaw_seen))])
        # which side puts me behind him: the sign of (his facing x vector to me)
        cross = b_facing[0] * (pos - b_pos_seen)[1] - b_facing[1] * (pos - b_pos_seen)[0]
        if technique == 'circle':
            # I am behind his shoulder line
            behind = (
                float(np.dot(-(to_b / max(dist, 1e-9)), b_facing)) < 0
                if False
                else float(np.dot(to_b / max(dist, 1e-9), b_facing)) > 0
            )
            # ONE strafe direction around him (towards his back), never reversing
            orbit = 1 if cross > 0 else -1
            if dist > 160:
                # close the gap while circling
                fwd_key, side_key = 1, orbit
            elif behind:
                # behind him: step in and stab
                fwd_key, side_key = 1, 0
            else:
                # circle at range until behind
                fwd_key, side_key = 0, orbit
            # look past him in the direction of travel (wider circle): the tutorial's conscious adjusting
            target_yaw = bearing + (-35.0 if cross > 0 else 35.0) if (dist < 160 and not behind) else bearing
        elif technique == 'matador':
            fwd_key, side_key = 1, (1 if dist > 110 else -1)
            target_yaw = bearing
        elif technique == 'glue':
            b_motion = np.array(
                [
                    arrays['x'][seen_block, b] - arrays['x'][max(seen_block - 3, s0), b],
                    arrays['y'][seen_block, b] - arrays['y'][max(seen_block - 3, s0), b],
                ]
            )
            # copy his left/right
            side_key = (
                int(np.sign(b_motion[0] * np.sin(np.radians(yaw)) - b_motion[1] * np.cos(np.radians(yaw))))
                if np.hypot(*b_motion) > 4
                else 0
            )
            fwd_key, target_yaw = 1, bearing
        elif technique == 'inside':
            fwd_key, side_key = (-1 if dist < 85 else 1), (1 if cross > 0 else -1)
            target_yaw = bearing
        else:
            fwd_key, side_key, target_yaw = 1, 0, bearing
        turn = (target_yaw - yaw + 180) % 360 - 180
        # <= 500 deg/s: no aimbot
        turn = float(np.clip(turn, -30, 30))
        new_yaw = yaw + turn
        for tick in range(BLOCK_TICKS):
            tick_yaw = np.radians(yaw + turn * (tick + 1) / BLOCK_TICKS)
            vel = core.walk_accel(
                core.friction_step(vel[None], 0.015)[0:1],
                np.array([tick_yaw]),
                np.array([float(fwd_key)]),
                np.array([float(side_key)]),
                np.array([max_speed]),
                0.015,
            )[0]
            pos = pos + vel * 0.015
        yaw = new_yaw
        in_geometry = bool(geometry_ok(pos, yaw, b_pos_now, float(arrays['yaw'][block, b])))
        path.append([round(float(pos[0]), 1), round(float(pos[1]), 1), round(float(yaw), 1)])
        ok_blocks.append(in_geometry)
    first = next((k for k, hit in enumerate(ok_blocks) if hit), None)
    return dict(
        technique=technique,
        path=path,
        first_geometry_block=None if first is None else int(s0 + first),
        blocks_in_geometry=int(sum(ok_blocks)),
        s0=int(s0),
    )


def span_levels(tracks, subj, oth, s0, s1):
    """Tutorial level of `subj` (relative to `oth`) in windows across [s0, s1): same rules as the engaged windows,
    but not filtered by engagement"""
    arrays, dt = tracks.A, tracks.block_s
    pair = pairs.pair(tracks, subj, oth)
    is_recorder = tracks.cols[subj]['recorder']
    fwd_keys = arrays['rkf'][:, subj] if is_recorder else arrays['kf'][:, subj]
    side_keys = arrays['rks'][:, subj] if is_recorder else arrays['ks'][:, subj]
    vx, vy = pairs.vel(arrays['x'][:, subj], arrays['y'][:, subj], dt)
    out = []
    for start in range(
        max(0, s0), max(max(0, s0) + 1, min(len(tracks.grid) - EPISODE_W - 1, s1 - EPISODE_W + 1)), STRIDE
    ):
        level = level_with_inside(
            fwd_keys[start : start + EPISODE_W],
            side_keys[start : start + EPISODE_W],
            pair['vr_a'][start : start + EPISODE_W],
            vx[start : start + EPISODE_W],
            vy[start : start + EPISODE_W],
            dt,
        )
        out.append(dict(s=int(start), level=level))
    return out


def wlevel(window):
    """level code of an engage window, with '1i' when it is level 1 and he turned the strafe (5th field)"""
    if window[1] < 0:
        return None
    code = LEVEL_CODES[window[1]]
    return '1i' if code == '1' and len(window) > 4 and window[4] else code


def modal(levels):
    """the most common level of a list of windows (mixed / still do not count), or None"""
    counts = {}
    for window in levels:
        if window['level'] and window['level'] not in ('mixed', 'still'):
            counts[window['level']] = counts.get(window['level'], 0) + 1
    return max(counts, key=counts.get) if counts else None


def review(tracks, events, fight, geo=None, all_fights=()):
    arrays, dt = tracks.A, tracks.block_s
    a, b, s0, s1 = fight['a'], fight['b'], fight['s0'], fight['s1']
    n_blocks = len(tracks.grid)
    lo, hi = max(1, s0 - 20), min(n_blocks - 2, s1 + 20)
    # a's own engaged windows
    own = [dict(s=int(window[0]), level=wlevel(window)) for window in fight['windows']]
    # the OPPONENT's level is what decides which stab to use against him: his engaged windows against a if he had a
    # fight with a, else the same rules over the span (not engagement-filtered)
    opp_fight = next(
        (
            other
            for other in all_fights
            if other['a'] == b and other['b'] == a and other['s0'] < s1 and other['s1'] > s0
        ),
        None,
    )
    if opp_fight:
        opp = [dict(s=int(window[0]), level=wlevel(window)) for window in opp_fight['windows']]
    else:
        opp = span_levels(tracks, b, a, s0, s1)
    his, mine = modal(opp), modal(own)
    from cstrafe.profiles import fight_row

    if 'exchange' in fight.get('why', {}):
        mine = fight_row('', 0, fight)['mode']
    if opp_fight and 'exchange' in opp_fight.get('why', {}):
        his = fight_row('', 0, opp_fight)['mode']
    out = dict(
        a=a,
        b=b,
        s0=int(s0),
        s1=int(s1),
        levels=opp,
        own_levels=own,
        his_level=his,
        own_level=mine,
        opp_engaged=bool(opp_fight),
        prescribed=PRESCRIBED.get(his) if his else None,
        notes=[],
    )

    # --- this player's (a) swings if he is a recorder spy: stab type and outcome; and b's if b is the recorder
    pair = pairs.pair(tracks, a, b)
    swings = []
    for rec_col, tgt in ((a, b), (b, a)):
        if tracks.rec == rec_col and tracks.cols[rec_col]['cls'] == 8:
            for swing in pairs.swings(tracks, events, col=rec_col):
                if lo <= swing['block'] <= hi and swing['target'] == tgt and swing['block'] >= EPISODE_W + 2:
                    try:
                        features = feats(tracks, events, swing, geo, rec_col)
                        swings.append(
                            dict(
                                b=swing['block'],
                                by=int(rec_col),
                                result=swing['result'],
                                range=round(swing['range']),
                                type=stab_type(features),
                                rear=round(float(features['rear'])),
                                v_reset=int(features['v_reset']),
                                inside=int(features['s_inside']),
                            )
                        )
                    except Exception:  # noqa
                        swings.append(
                            dict(
                                b=swing['block'],
                                by=int(rec_col),
                                result=swing['result'],
                                range=round(swing['range']),
                                type=None,
                            )
                        )
    out['swings'] = swings

    # --- openings: the strike geometry held for >= 2 blocks (a attacking b), and for the recorder whether he swung
    pos_a = np.stack([arrays['x'][:, a], arrays['y'][:, a]], -1)
    pos_b = np.stack([arrays['x'][:, b], arrays['y'][:, b]], -1)
    geometry = np.zeros(n_blocks, bool)
    geometry[lo:hi] = geometry_ok(pos_a[lo:hi], arrays['yaw'][lo:hi, a], pos_b[lo:hi], arrays['yaw'][lo:hi, b]) & (
        np.abs(pair['dz'][lo:hi]) < 60
    )
    openings = []
    swing_blocks = np.array([swing['b'] for swing in swings if swing['by'] == a]) if swings else np.zeros(0)
    for start, end in runs(geometry, 2):
        swung = bool(len(swing_blocks) and ((swing_blocks >= start - 4) & (swing_blocks <= end + 1)).any())
        openings.append(
            dict(s=int(start), e=int(end), dur=round((end - start) * dt, 2), swung=swung if tracks.rec == a else None)
        )
    out['openings'] = openings
    out['missed'] = [opening for opening in openings if opening['swung'] is False]

    # --- slalom chance: his view flips across behind me (|aim| > 135 both sides of a sign flip)
    b_aim = pair['aim_b']
    slalom = [
        int(block)
        for block in range(lo, hi - 1)
        if np.isfinite(b_aim[block])
        and np.isfinite(b_aim[block + 1])
        and abs(b_aim[block]) > 135
        and abs(b_aim[block + 1]) > 135
        and np.sign(b_aim[block]) != np.sign(b_aim[block + 1])
    ]
    out['slalom'] = slalom[:10]

    # --- his resets (turning the strafe) = inside-stab chances
    b_fwd_keys = arrays['rkf'][:, b] if tracks.cols[b]['recorder'] else arrays['kf'][:, b]
    b_side_keys = arrays['rks'][:, b] if tracks.cols[b]['recorder'] else arrays['ks'][:, b]
    vx, vy = pairs.vel(arrays['x'][:, b], arrays['y'][:, b], dt)
    resets = find_resets(b_fwd_keys[lo:hi], b_side_keys[lo:hi], vx[lo:hi], vy[lo:hi])
    out['resets'] = [dict(s=int(lo + start), e=int(lo + end), rot=round(rot)) for start, end, rot in resets]

    # --- ghosts
    techs = [PRESCRIBED.get(his)] if his in PRESCRIBED else []
    techs += [tech for tech in ('circle', 'matador', 'glue', 'inside') if tech not in techs]
    ghosts = []
    for tech in techs[:4]:
        try:
            ghosts.append(ghost(tracks, a, b, max(s0, 6), min(s1, s0 + 100), {'backpedal': 'inside'}.get(tech, tech)))
        except Exception:  # noqa
            pass
    out['ghosts'] = ghosts
    if his:
        out['notes'].append(
            'his level in this fight: %s; the tutorial prescribes the %s stab' % (his, PRESCRIBED.get(his))
        )
    out['notes'].append(
        'his level is %s'
        % (
            'read from his engaged windows against you'
            if opp_fight
            else 'read from his movement over the span (he may not have been reacting to you)'
        )
    )
    if out['missed']:
        out['notes'].append(
            '%d opening(s) with strike geometry held and no swing (%.2f s in total)'
            % (len(out['missed']), sum(opening['dur'] for opening in out['missed']))
        )
    return out
