"""Fight review: what happened, what the tutorial would have prescribed, what was missed.   (A fight = cstrafe/engage.py)

review(pt, ev, fight)  ->  levels over time, prescribed counter, swings with their stab type, openings (strike geometry held), slalom and inside-stab chances, ghost counters.
Ghosts: a scripted spy (exact SDK movement from the fight's first block, same speed class) runs a tutorial technique against the enemy's RECORDED path. The enemy did not react to the ghost,
so this shows 'would the technique have found stab geometry if he had moved exactly like this' -- an illustration, not a causal replay.
"""
import json, os
import numpy as np
import demo.pairs as PR
import demo.mapgeo as G
from sim import core
from cstrafe.engage import LEVEL_CODES, OUT as ENG, level_with_inside, STRIDE
from cstrafe.episodes import feats, find_resets, W as EW
from cstrafe.levels import stab_type, PRESCRIBED

BLOCK_TICKS = 4
SPEED = {1: 400., 2: 300., 3: 240., 4: 280., 5: 320., 6: 230., 7: 300., 8: 320., 9: 300.}


def geometry_ok(pa, ya, pb, yb):
    """the strike rule on single states (numpy): reach 90 u / +-42 u, behind his shoulder line, view within 60 deg"""
    v = pb - pa
    n = np.hypot(v[..., 0], v[..., 1]) + 1e-9
    fa = np.stack([np.cos(np.radians(ya)), np.sin(np.radians(ya))], -1); fb = np.stack([np.cos(np.radians(yb)), np.sin(np.radians(yb))], -1)
    along = (v * fa).sum(-1); lat = np.abs(v[..., 0] * fa[..., 1] - v[..., 1] * fa[..., 0])
    u = v / n[..., None]
    return (along > 0) & (along <= 90) & (lat <= 42) & ((u * fb).sum(-1) > 0) & ((u * fa).sum(-1) > 0.5) & ((fb * fa).sum(-1) > -0.3)


def runs(mask, min_len=2):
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


def ghost(pt, a, b, s0, s1, technique, delay=5):
    """scripted spy from a's real state at s0 along the recorded path of b. Controllers see b `delay` blocks late (0.3 s) and never exceed human view speed."""
    A, dt = pt.A, pt.block_s
    M = SPEED.get(pt.cols[a]['cls'], 320.0)
    T = s1 - s0
    pos = np.array([A['x'][s0, a], A['y'][s0, a]], float); yaw = float(A['yaw'][s0, a])
    vel = np.array([(A['x'][s0, a] - A['x'][s0 - 1, a]) / dt, (A['y'][s0, a] - A['y'][s0 - 1, a]) / dt], float)
    path, ok_blocks = [], []
    side = 0
    for k in range(T):
        i = s0 + k; j = max(s0, i - delay)
        bp = np.array([A['x'][j, b], A['y'][j, b]], float); byaw = float(A['yaw'][j, b])
        if not np.isfinite(bp).all():
            break
        v = bp - pos; d = float(np.hypot(*v)); brg = np.degrees(np.arctan2(v[1], v[0]))
        bnow = np.array([A['x'][i, b], A['y'][i, b]], float)
        fb = np.array([np.cos(np.radians(byaw)), np.sin(np.radians(byaw))])
        # which side puts me behind him: the sign of (his facing x vector to me)
        cr = fb[0] * (pos - bp)[1] - fb[1] * (pos - bp)[0]
        if technique == 'circle':
            behind = float(np.dot(-(v / max(d, 1e-9)), fb)) < 0 if False else float(np.dot(v / max(d, 1e-9), fb)) > 0      # I am behind his shoulder line
            orbit = 1 if cr > 0 else -1                                      # ONE strafe direction around him (towards his back), never reversing
            if d > 160:
                kf, ks = 1, orbit                                            # close the gap while circling
            elif behind:
                kf, ks = 1, 0                                                # behind him: step in and stab
            else:
                kf, ks = 0, orbit                                            # circle at range until behind
            tgt = brg + (-35.0 if cr > 0 else 35.0) if (d < 160 and not behind) else brg      # look past him in the direction of travel (wider circle): the tutorial's conscious adjusting
        elif technique == 'matador':
            kf, ks = 1, (1 if d > 110 else -1)
            tgt = brg
        elif technique == 'glue':
            lat = np.array([A['x'][j, b] - A['x'][max(j - 3, s0), b], A['y'][j, b] - A['y'][max(j - 3, s0), b]])
            ks = int(np.sign(lat[0] * np.sin(np.radians(yaw)) - lat[1] * np.cos(np.radians(yaw)))) if np.hypot(*lat) > 4 else 0   # copy his left/right
            kf, tgt = 1, brg
        elif technique == 'inside':
            kf, ks = (-1 if d < 85 else 1), (1 if cr > 0 else -1)
            tgt = brg
        else:
            kf, ks, tgt = 1, 0, brg
        dy = ((tgt - yaw + 180) % 360 - 180)
        dy = float(np.clip(dy, -30, 30))                                    # <= 500 deg/s: no aimbot
        y1 = yaw + dy
        for q in range(BLOCK_TICKS):
            yq = np.radians(yaw + dy * (q + 1) / BLOCK_TICKS)
            vel = core.walk_accel(core.friction_step(vel[None], 0.015)[0:1], np.array([yq]), np.array([float(kf)]), np.array([float(ks)]), np.array([M]), 0.015)[0]
            pos = pos + vel * 0.015
        yaw = y1
        g = bool(geometry_ok(pos, yaw, bnow, float(A['yaw'][i, b])))
        path.append([round(float(pos[0]), 1), round(float(pos[1]), 1), round(float(yaw), 1)]); ok_blocks.append(g)
    first = next((k for k, g in enumerate(ok_blocks) if g), None)
    return dict(technique=technique, path=path, first_geometry_block=None if first is None else int(s0 + first), blocks_in_geometry=int(sum(ok_blocks)), s0=int(s0))


def span_levels(pt, subj, oth, s0, s1):
    """tutorial level of `subj` (relative to `oth`) in windows across [s0, s1): same rules as the engaged windows, but not filtered by engagement"""
    A, dt = pt.A, pt.block_s
    pr = PR.pair(pt, subj, oth)
    real = pt.cols[subj]['recorder']
    kf = A['rkf'][:, subj] if real else A['kf'][:, subj]; ks = A['rks'][:, subj] if real else A['ks'][:, subj]
    vx, vy = PR.vel(A['x'][:, subj], A['y'][:, subj], dt)
    out = []
    for s in range(max(0, s0), max(max(0, s0) + 1, min(len(pt.grid) - EW - 1, s1 - EW + 1)), STRIDE):
        lvl = level_with_inside(kf[s:s + EW], ks[s:s + EW], pr['vr_a'][s:s + EW], vx[s:s + EW], vy[s:s + EW], dt)
        out.append(dict(s=int(s), level=lvl))
    return out


def wlevel(w):
    """level code of an engage window, with '1i' when it is level 1 and he turned the strafe (5th field)"""
    if w[1] < 0:
        return None
    c = LEVEL_CODES[w[1]]
    return '1i' if c == '1' and len(w) > 4 and w[4] else c


def modal(levels):
    cnt = {}
    for w in levels:
        if w['level'] and w['level'] not in ('mixed', 'still'):
            cnt[w['level']] = cnt.get(w['level'], 0) + 1
    return max(cnt, key=cnt.get) if cnt else None


def review(pt, ev, fi, geo=None, all_fights=()):
    A, dt = pt.A, pt.block_s
    a, b, s0, s1 = fi['a'], fi['b'], fi['s0'], fi['s1']
    n = len(pt.grid)
    lo, hi = max(1, s0 - 20), min(n - 2, s1 + 20)
    own = [dict(s=int(w[0]), level=wlevel(w)) for w in fi['windows']]          # a's own engaged windows
    # the OPPONENT's level is what decides which stab to use against him: his engaged windows against a if he had a fight with a, else the same rules over the span (not engagement-filtered)
    opp_fight = next((f for f in all_fights if f['a'] == b and f['b'] == a and f['s0'] < s1 and f['s1'] > s0), None)
    if opp_fight:
        opp = [dict(s=int(w[0]), level=wlevel(w)) for w in opp_fight['windows']]
    else:
        opp = span_levels(pt, b, a, s0, s1)
    his, mine = modal(opp), modal(own)
    from cstrafe.profiles import fight_row
    if 'exchange' in fi.get('why', {}):
        mine = fight_row('', 0, fi)['mode']
    if opp_fight and 'exchange' in opp_fight.get('why', {}):
        his = fight_row('', 0, opp_fight)['mode']
    out = dict(a=a, b=b, s0=int(s0), s1=int(s1), levels=opp, own_levels=own, his_level=his, own_level=mine, opp_engaged=bool(opp_fight), prescribed=PRESCRIBED.get(his) if his else None, notes=[])
    # --- this player's (a) swings if he is a recorder spy: stab type and outcome; and b's if b is the recorder
    pr = PR.pair(pt, a, b)
    swings = []
    for rec_col, tgt in ((a, b), (b, a)):
        if pt.rec == rec_col and pt.cols[rec_col]['cls'] == 8:
            for sw in PR.swings(pt, ev, col=rec_col):
                if lo <= sw['block'] <= hi and sw['target'] == tgt and sw['block'] >= EW + 2:
                    try:
                        f = feats(pt, ev, sw, geo, rec_col)
                        swings.append(dict(b=sw['block'], by=int(rec_col), result=sw['result'], range=round(sw['range']), type=stab_type(f), rear=round(float(f['rear'])), v_reset=int(f['v_reset']), inside=int(f['s_inside'])))
                    except Exception:  # noqa
                        swings.append(dict(b=sw['block'], by=int(rec_col), result=sw['result'], range=round(sw['range']), type=None))
    out['swings'] = swings
    # --- openings: the strike geometry held for >= 2 blocks (a attacking b), and for the recorder whether he swung
    pa = np.stack([A['x'][:, a], A['y'][:, a]], -1); pb = np.stack([A['x'][:, b], A['y'][:, b]], -1)
    ok = np.zeros(n, bool)
    ok[lo:hi] = geometry_ok(pa[lo:hi], A['yaw'][lo:hi, a], pb[lo:hi], A['yaw'][lo:hi, b]) & (np.abs(pr['dz'][lo:hi]) < 60)
    openings = []
    swing_blocks = np.array([s['b'] for s in swings if s['by'] == a]) if swings else np.zeros(0)
    for (i, j) in runs(ok, 2):
        swung = bool(len(swing_blocks) and ((swing_blocks >= i - 4) & (swing_blocks <= j + 1)).any())
        openings.append(dict(s=int(i), e=int(j), dur=round((j - i) * dt, 2), swung=swung if pt.rec == a else None))
    out['openings'] = openings
    out['missed'] = [o for o in openings if o['swung'] is False]
    # --- slalom chance: his view flips across behind me (|aim| > 135 both sides of a sign flip)
    ab = pr['aim_b']
    sl = [int(i) for i in range(lo, hi - 1) if np.isfinite(ab[i]) and np.isfinite(ab[i + 1]) and abs(ab[i]) > 135 and abs(ab[i + 1]) > 135 and np.sign(ab[i]) != np.sign(ab[i + 1])]
    out['slalom'] = sl[:10]
    # --- his resets (turning the strafe) = inside-stab chances
    kf_b = A['rkf'][:, b] if pt.cols[b]['recorder'] else A['kf'][:, b]; ks_b = A['rks'][:, b] if pt.cols[b]['recorder'] else A['ks'][:, b]
    vx, vy = PR.vel(A['x'][:, b], A['y'][:, b], dt)
    rs = find_resets(kf_b[lo:hi], ks_b[lo:hi], vx[lo:hi], vy[lo:hi])
    out['resets'] = [dict(s=int(lo + r0), e=int(lo + r1), rot=round(rot)) for r0, r1, rot in rs]
    # --- ghosts
    techs = [PRESCRIBED.get(his)] if his in PRESCRIBED else []
    techs += [t for t in ('circle', 'matador', 'glue', 'inside') if t not in techs]
    g = []
    for t in techs[:4]:
        try:
            g.append(ghost(pt, a, b, max(s0, 6), min(s1, s0 + 100), {'backpedal': 'inside'}.get(t, t)))
        except Exception:  # noqa
            pass
    out['ghosts'] = g
    if his:
        out['notes'].append('his level in this fight: %s; the tutorial prescribes the %s stab' % (his, PRESCRIBED.get(his)))
    out['notes'].append('his level is %s' % ('read from his engaged windows against you' if opp_fight else 'read from his movement over the span (he may not have been reacting to you)'))
    if out['missed']:
        out['notes'].append('%d opening(s) with strike geometry held and no swing (%.2f s in total)' % (len(out['missed']), sum(o['dur'] for o in out['missed'])))
    return out
