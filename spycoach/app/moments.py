"""Moments of one player in one demo: the things you want to skip to.

moments(pt, ev, col) -> list of dict(b, kind, tags, vs, label, ...) sorted by time.
  kind  stab      he backstabbed someone (from the kill feed: every stab, any victim class)
                  tags: 'normal' (the victim was not watching him) or 'trick' (the victim was looking at him in the last second)
                        + the technique from his keys: 'circle' | 'matador' | 'glue' | 'backpedal' | 'inside' (inside = the victim turned the strafe and he backpedalled into him)
        swing     a knife swing that did not stab, tag 'hit' or 'miss' (recorder only: only his presses are known)
        stabbed   he was backstabbed
        died      any other death
        fight     a fight (>= 3 s of really fighting one enemy; cstrafe/engage.py) with the OPPONENT's level in it
        chance    a moment where a stab was there and he did not take it:
                  'inside' = the enemy turned the strafe within 160 u of him (the tutorial's inside-stab moment)
                  'circle' = the enemy strafed into him (level 1) and a scripted circle strafe against his recorded path reached stab geometry within 1 s
Technique and awareness use REAL keys for the recording player and keys decoded from movement for everyone else (flag 'keys').
options(pt, a, b, block) -> what A could have done from this block: four scripted techniques run against B's recorded next 1.5 s (exact SDK movement), plus both real paths.
"""
import numpy as np
import demo.pairs as PR
from cstrafe import movement as MV
from cstrafe.episodes import find_resets, runs_of_sign, reversals
from cstrafe.engage import level_of_window, level_with_inside, W as EW
from cstrafe.levels import stab_type
from spycoach.app.review import ghost, geometry_ok

W = 20                                  # 1.2 s of context before a stab


def keys(pt, col):
    real = bool(pt.cols[col]['recorder'])
    A = pt.A
    return (A['rkf'][:, col], A['rks'][:, col], True) if real else (A['kf'][:, col], A['ks'][:, col], False)


def was_aware(pr, i):
    """the victim's view was within 60 deg of the attacker on >= 40 % of the last second (fewer blocks near the start of a recording)"""
    ab = np.abs(pr['aim_b'][max(0, i - 16):i + 1])
    return bool(np.isfinite(ab).sum() >= 8 and np.nanmean(ab < 60) >= 0.4)


def technique(pt, col, tgt, i, pr=None):
    """stab type of `col` at block i against tgt (same rules as cstrafe.levels.stab_type), plus inside and awareness"""
    A, dt = pt.A, pt.block_s
    pr = pr if pr is not None else PR.pair(pt, col, tgt)
    if i < W + 1:                                              # too close to the start to name the stab
        return dict(type=None, inside=0, aware=was_aware(pr, i), real=False, reset=0)
    kf, ks, real = keys(pt, col)
    skf, sks = kf[i - W:i + 1], ks[i - W:i + 1]
    runs = [r for r in runs_of_sign(sks) if r[1] > W - 4]
    row = dict(s_have_keys=int(np.isfinite(sks).sum() > W // 2), s_back=float(np.nanmean(skf[W - 4:] == -1)), s_w=float(np.nanmean(skf[W - 16:] == 1)),
               d_close_s=float(np.nansum(pr['d'][i - W:i + 1] < 80) * dt), s_rev_07=reversals(sks[W - 11:]), s_rev_12=reversals(sks),
               s_commit_s=(runs[-1][1] - runs[-1][0]) * dt if runs else 0.0)
    typ = stab_type(row) if row['s_have_keys'] else None
    # inside: the victim turned the strafe in the last 1.2 s and the attacker was within 60 u of him while backing up
    vkf, vks, _ = keys(pt, tgt)
    vx, vy = PR.vel(A['x'][:, tgt], A['y'][:, tgt], dt)
    rs = find_resets(vkf[i - W:i + 1], vks[i - W:i + 1], vx[i - W:i + 1], vy[i - W:i + 1])
    inside = 0
    if rs:
        r0 = rs[-1][0]
        near = np.nanmin(pr['d'][i - W + max(0, r0 - 2):i + 1])
        inside = int(near <= 60.0 and float(np.nanmean(kf[i - 5:i + 1] == -1)) >= 0.3)
    return dict(type=typ, inside=inside, aware=was_aware(pr, i), real=real, reset=int(bool(rs)))


def level_before(pt, subj, oth, b, pr, *, stabbed=False):
    """his level (relative to oth) in the 1.5 s right BEFORE block b (same rules as the engaged windows); None when not enough data"""
    A, dt = pt.A, pt.block_s
    s = b - EW - 1
    if s < 0:
        return None
    kf, ks, _ = keys(pt, subj)
    vx, vy = PR.vel(A['x'][:, subj], A['y'][:, subj], dt)
    try:
        p = {k: v[s:s + EW] for k, v in pr.items()}
        label = level_with_inside(kf[s:s + EW], ks[s:s + EW], p['vr_a'], vx[s:s + EW], vy[s:s + EW], dt)
        return MV.encounter_level(label, p, MV.exchange_valid(p), dt, stabbed=stabbed)
    except Exception:  # noqa
        return None


# what counts as evidence for his level in THIS demo, and how much: a stab says most (user: "I stab him with a level 1 stab -> for now he is level 1")
EVIDENCE_W = {'stab': 3, 'fight': 2, 'swing': 1}
FAMILY = {'1i': '1', '3j': '3'}


def demo_levels(moms):
    """one level per enemy for this demo, from the moments against him: {vs: dict(level, sure, n, votes, why)}.
    level: '1' | '1i' | '0' | '4' | '4.1' | '3/1' | '3/4' | '3' (juking with no clear base level).
    Level 3 is a habit on top of a base level (DIGEST): it is only named when >= 35 % of the evidence is juking, and then paired with the base level.
    sure = at least two encounters that agree with >= 60 % of the weight; otherwise the label says 'unsure'."""
    by = {}
    for m in moms:
        lv = m.get('lvl') if m['kind'] in ('stab', 'swing') else ((m.get('tags') or [None])[0] if m['kind'] == 'fight' else None)
        if not lv or lv in ('mixed', 'still') or m.get('vs') is None or m['vs'] < 0:
            continue
        by.setdefault(m['vs'], []).append((m['b'], m['kind'], lv, EVIDENCE_W.get(m['kind'], 1)))
    out = {}
    for vs, ev in by.items():
        fam = {}
        for _, _, lv, w in ev:
            fam[FAMILY.get(lv, lv)] = fam.get(FAMILY.get(lv, lv), 0) + w
        tot = sum(fam.values())
        j = fam.get('3', 0)
        base = {k: v for k, v in fam.items() if k != '3'}
        if base:
            if '4.1' in base and '4' in base:                                  # 4.1 is a kind of level 4: one family, named 4.1 when >= 40 % of it is 4.1
                fam4 = base.pop('4') + base.pop('4.1'); base['4' if fam['4.1'] < 0.4 * fam4 else '4.1'] = fam4
            b = max(base, key=base.get)
            top = base[b]
            if b == '1':                                                        # 1 inside when most of his level-1 evidence was turning the strafe
                w1i = sum(w for _, _, lv, w in ev if lv == '1i'); w1 = sum(w for _, _, lv, w in ev if lv == '1')
                b = '1i' if w1i > w1 and w1i >= 4 else '1'
            if j >= 0.35 * tot and b in ('1', '1i', '4'):
                level, top = '3/' + ('1' if b == '1i' else b), top + j
            else:
                level = b
        else:
            level, top = '3', j
        n_enc = len(ev)
        sure = n_enc >= 2 and top >= 0.6 * tot and tot >= 4
        out[vs] = dict(level=level, sure=bool(sure), n=n_enc, votes={k: round(v, 1) for k, v in fam.items()},
                       why=[dict(b=int(b_), kind=k, lvl=lv) for b_, k, lv, _ in sorted(ev)])
    return out


def cls_at(pt, col, b):
    """his class at block b (the last alive row at or before b, else the column's usual class): a column can change class mid-demo"""
    if col is None or col < 0:
        return None
    c = pt.A['cls'][max(0, int(b) - 60):int(b) + 1, col]
    c = c[np.isfinite(c)]
    return int(c[-1]) if len(c) else pt.cols[col]['cls']


def blk_of(pt):
    t_lo, step = pt.meta['t_lo'], pt.meta['block']
    return lambda t: int(round((t - t_lo) / step))


def moments(pt, ev, col, fights=(), chances=True):
    blk = blk_of(pt)
    names = [c['name'] for c in pt.cols]
    out = []
    prc = {}

    def pair(a, b):
        if (a, b) not in prc:
            prc[(a, b)] = PR.pair(pt, a, b)
        return prc[(a, b)]
    stab_blocks = []
    for e in ev:
        if e['type'] != 'death':
            continue
        b = blk(e['tick'])
        if e['att'] == col and e['vic'] >= 0 and e['vic'] != col and e['stab']:
            t = technique(pt, col, e['vic'], b, pair(col, e['vic']))
            tags = ['trick' if t['aware'] else 'normal']
            if t['inside']:
                tags.append('inside')
            if t['type'] and t['type'] != 'other':
                tags.append(t['type'])
            out.append(dict(b=b, kind='stab', tags=tags, vs=e['vic'], vs_cls=cls_at(pt, e['vic'], b), keys='real' if t['real'] else 'decoded', reset=t['reset'],
                            lvl=level_before(pt, e['vic'], col, b, pair(e['vic'], col), stabbed=True)))
            stab_blocks.append(b)
        elif e['vic'] == col:
            if e['stab']:
                out.append(dict(b=b, kind='stabbed', tags=[], vs=e['att'], vs_cls=cls_at(pt, e['att'], b) if e['att'] >= 0 else None))
            else:
                out.append(dict(b=b, kind='died', tags=[], vs=e['att'] if e['att'] != col else -1, w=e.get('w') or ''))
    # misses / hits of the recorder (stabs already come from the kill feed)
    swing_blocks = []
    if pt.rec == col:
        for sw in PR.swings(pt, ev, col=col):
            swing_blocks.append(sw['block'])
            if sw['result'] == 'stab':
                continue
            t = technique(pt, col, sw['target'], sw['block'], pair(col, sw['target'])) if sw['range'] <= 100 else dict(type=None, inside=0)
            tags = [sw['result']] + ([t['type']] if t.get('type') and t['type'] != 'other' else []) + (['inside'] if t.get('inside') else [])
            out.append(dict(b=sw['block'], kind='swing', tags=tags, vs=sw['target'], vs_cls=cls_at(pt, sw['target'], sw['block']), range=round(sw['range']),
                            lvl=level_before(pt, sw['target'], col, sw['block'], pair(sw['target'], col)) if sw['range'] <= 150 else None))
    for f in fights:
        if f['a'] != col:
            continue
        out.append(dict(b=int(f['s0']), e=int(f['s1']), kind='fight', tags=[f.get('opp_level') or ''], vs=f['b'], vs_cls=cls_at(pt, f['b'], f['s0']), outcome=f.get('outcome')))
    if chances and pt.cols[col]['cls'] == 8:
        out += find_chances(pt, col, stab_blocks, pair, swing_blocks=swing_blocks)
    for m in out:
        m['vs_name'] = names[m['vs']] if m.get('vs') is not None and m['vs'] >= 0 else ''
    out.sort(key=lambda m: m['b'])
    return out


def find_chances(pt, col, stab_blocks, pair, step=6, swing_blocks=()):
    """inside chances (he turned the strafe close to you) and circle-strafe chances (he strafed into you), kept only when ALL hold:
    the scripted technique against his recorded path reaches stab geometry within 0.6 s, you did not reach stab geometry yourself in the next 1 s,
    and you neither stabbed nor swung at him in the next 1.5 s (then it is a stab / swing moment, not a skipped chance)."""
    A, dt, n = pt.A, pt.block_s, len(pt.grid)
    team = pt.cols[col]['team']
    en = [i for i, c in enumerate(pt.cols) if i != col and c['team'] != team]
    alive = np.isfinite(A['x'][:, col])
    busy = np.array(list(stab_blocks) + list(swing_blocks)) if (len(stab_blocks) or len(swing_blocks)) else np.zeros(0)
    pa = np.stack([A['x'][:, col], A['y'][:, col]], -1)
    out = []
    for b in en:
        d = np.hypot(A['x'][:, b] - A['x'][:, col], A['y'][:, b] - A['y'][:, col])
        close = alive & np.isfinite(d) & (d < 180) & (np.abs(A['z'][:, b] - A['z'][:, col]) < 60)
        if close.sum() < 10:
            continue
        pr = pair(b, col)                                                       # b's movement relative to col
        kf, ks, _ = keys(pt, b)
        vx, vy = PR.vel(A['x'][:, b], A['y'][:, b], dt)
        pb = np.stack([A['x'][:, b], A['y'][:, b]], -1)
        real_ok = geometry_ok(pa, A['yaw'][:, col], pb, A['yaw'][:, b])
        last = -100
        for i in range(EW + 2, n - 30, step):
            if not close[i] or i - last < 30:
                continue
            if len(busy) and ((busy >= i - 3) & (busy <= i + 25)).any():
                continue
            if real_ok[i:i + 17].any():
                continue
            s = i - EW + 1
            lvl = level_of_window(kf[s:i + 1], ks[s:i + 1], pr['vr_a'][s:i + 1], dt)
            rs = find_resets(kf[i - 10:i + 1], ks[i - 10:i + 1], vx[i - 10:i + 1], vy[i - 10:i + 1])
            kind = 'inside' if (rs and d[i] < 140) else ('circle' if lvl == '1' else None)
            if kind is None:
                continue
            try:
                g = ghost(pt, col, b, i, min(n - 2, i + 12), kind)
            except Exception:  # noqa
                continue
            fg = g['first_geometry_block']
            if fg is None or fg - i > 10:
                continue
            out.append(dict(b=int(i), kind='chance', tags=[kind], vs=int(b), vs_cls=cls_at(pt, b, i), at=int(fg)))
            last = i
    return out


PLAIN = {'0': 'running straight in / out', '1': 'strafing towards you', '1i': 'strafing towards you and turning the strafe', '3': 'strafing side to side',
         '3j': 'juking side to side', '4': 'going around / backing off', '4.1': 'hitting from the side, then backing off', '4.2': 'going around and widening the circle', '4.3': 'cutting the inside of your curve', 'still': 'standing', 'mixed': 'no clear pattern'}
TECH = ('inside', 'circle', 'matador', 'glue')


def options(pt, a, b, block, horizon=25):
    """what A could have done from `block`: scripted techniques against B's recorded path. B did not react to them (illustration, not a replay)."""
    A, dt, n = pt.A, pt.block_s, len(pt.grid)
    s0 = max(2, int(block)); s1 = min(n - 2, s0 + horizon)
    out = dict(a=a, b=b, s0=s0, s1=s1, opts=[])
    if not (np.isfinite(A['x'][s0, a]) and np.isfinite(A['x'][s0, b])):
        out['why'] = 'one of the two is not alive here'
        return out
    for t in TECH:
        try:
            g = ghost(pt, a, b, s0, s1, t)
        except Exception as e:  # noqa
            continue
        fg = g['first_geometry_block']
        out['opts'].append(dict(technique=t, path=g['path'], first=fg, secs=None if fg is None else round((fg - s0) * dt, 2), blocks=g['blocks_in_geometry']))
    # what each one is doing over the next 1.5 s (plain words), from the recorded movement
    for who, (subj, oth) in (('his', (b, a)), ('your', (a, b))):
        pr = PR.pair(pt, subj, oth)
        kf, ks, _ = keys(pt, subj)
        vx, vy = PR.vel(A['x'][:, subj], A['y'][:, subj], dt)
        e = min(n - 1, s0 + EW)
        lvl = level_of_window(kf[s0:e], ks[s0:e], pr['vr_a'][s0:e], dt)
        if lvl == '1' and find_resets(kf[s0:e], ks[s0:e], vx[s0:e], vy[s0:e]):
            lvl = '1i'
        out[who + '_level'] = lvl
        out[who + '_plain'] = PLAIN.get(lvl, '')
    # did A actually get stab geometry in the real recording over the same span
    pa = np.stack([A['x'][s0:s1, a], A['y'][s0:s1, a]], -1); pb = np.stack([A['x'][s0:s1, b], A['y'][s0:s1, b]], -1)
    ok = geometry_ok(pa, A['yaw'][s0:s1, a], pb, A['yaw'][s0:s1, b])
    k = np.flatnonzero(ok)
    out['real_first'] = int(s0 + k[0]) if len(k) else None
    return out


# ---------------------------------------------------------------- cross-demo index (player page: "his trickstabs / circle strafes / inside stabs ... in every demo")
import os as _os
from spycore.paths import DATA as _DATA
INDEX = _os.path.join(_DATA, 'moments_index.pkl')


def _demo_rows(stem):
    """every stab (any player, technique from real or decoded keys), plus the recorder's swings and chances"""
    try:
        import demo.ptrack as P
        from demo.corpus import events_of
        pt = P.PT(stem); ev = events_of(stem, pt)
        cols = sorted({e['att'] for e in ev if e['type'] == 'death' and e['stab'] and e['att'] >= 0} | {e['vic'] for e in ev if e['type'] == 'death' and e['stab'] and e['vic'] >= 0} | ({pt.rec} if pt.rec is not None else set()))
        rows = []
        for c in cols:
            for m in moments(pt, ev, c, (), chances=(c == pt.rec)):
                if m['kind'] in ('stab', 'stabbed', 'swing', 'chance'):
                    rows.append(dict(stem=stem, col=int(c), sid=pt.cols[c]['sid'], cls=int(pt.cols[c]['cls']), b=int(m['b']), t_s=round(m['b'] * pt.block_s, 1), kind=m['kind'], tags=','.join(m['tags']),
                                     vs=int(m['vs']) if m.get('vs') is not None else -1, vs_name=m.get('vs_name', ''), vs_cls=m.get('vs_cls'), keys=m.get('keys', '')))
        return rows
    except Exception as e:  # noqa
        return []


def build_index(workers=7):
    import pandas as pd
    import demo.ptrack as P
    from concurrent.futures import ProcessPoolExecutor
    stems = sorted(f[:-4] for f in _os.listdir(P.OUT) if f.endswith('.npz'))
    rows = []
    with ProcessPoolExecutor(workers) as ex:
        for k, r in enumerate(ex.map(_demo_rows, stems, chunksize=2)):
            rows += r
            if k % 100 == 0:
                print(k, len(rows), flush=True)
    df = pd.DataFrame(rows)
    df.to_pickle(INDEX)
    print('moments', len(df), df.kind.value_counts().to_dict())


# ---------------------------------------------------------------- his level from YOUR encounters, every demo (player list + player page use the same evidence as the viewer)
DLV_INDEX = _os.path.join(_DATA, 'dlevels_index.pkl')


def _demo_dlevels(stem):
    """rows (stem, rec_sid, sid, cls, b, kind, lvl): every encounter of the recording player with an enemy that carries a level reading"""
    try:
        import json
        import demo.ptrack as P
        from demo.corpus import events_of
        from cstrafe.engage import OUT as ENG
        from spycoach.app.review import span_levels, modal
        from cstrafe.profiles import fight_row
        pt = P.PT(stem)
        if pt.rec is None:
            return []
        ev = events_of(stem, pt); rec = pt.rec
        fp = _os.path.join(ENG, stem + '.json')
        allf = (json.load(open(fp)) if _os.path.exists(fp) else {}).get('fights', [])
        fights = []
        for f in allf:
            if f['a'] != rec:
                continue
            of = next((g for g in allf if g['a'] == f['b'] and g['b'] == rec and g['s0'] < f['s1'] and g['s1'] > f['s0']), None)
            if of:
                level = fight_row(stem, 0, of)['mode']
            else:
                pair, valid = MV.pair_exchange(pt, f['b'], rec, f['s0'], f['s1'])
                level = MV.encounter_level(modal(span_levels(pt, f['b'], rec, f['s0'], f['s1'])), pair, valid, pt.block_s)
            fights.append(dict(f, opp_level=level))
        rows = []
        for vs, L in demo_levels(moments(pt, ev, rec, fights, chances=False)).items():
            for w in L['why']:
                rows.append(dict(stem=stem, rec_sid=pt.cols[rec]['sid'], sid=pt.cols[vs]['sid'], cls=cls_at(pt, vs, w['b']), b=w['b'], kind=w['kind'], lvl=w['lvl']))
        return rows
    except Exception:  # noqa
        return []


def build_dlevels(workers=7):
    import pandas as pd
    import demo.ptrack as P
    from concurrent.futures import ProcessPoolExecutor
    stems = sorted(f[:-4] for f in _os.listdir(P.OUT) if f.endswith('.npz'))
    rows = []
    with ProcessPoolExecutor(workers) as ex:
        for k, r in enumerate(ex.map(_demo_dlevels, stems, chunksize=2)):
            rows += r
            if k % 100 == 0:
                print(k, len(rows), flush=True)
    pd.DataFrame(rows).to_pickle(DLV_INDEX)
    print('encounters', len(rows))


def add_dlevels(stem):
    """append one demo to the index (after an upload)"""
    import pandas as pd
    rows = _demo_dlevels(stem)
    df = pd.read_pickle(DLV_INDEX) if _os.path.exists(DLV_INDEX) else pd.DataFrame()
    if len(df):
        df = df[df.stem != stem]
    pd.concat([df, pd.DataFrame(rows)], ignore_index=True).to_pickle(DLV_INDEX)


if __name__ == '__main__':
    import sys as _sys
    build_dlevels() if 'dlevels' in _sys.argv else build_index()
