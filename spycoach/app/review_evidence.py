"""Fight rule reads and timestamped movement cues for reviewed Swipe clips."""

from types import SimpleNamespace

import numpy as np

from cstrafe import movement
from cstrafe.profiles import fight_row


def prediction(fights, a, b, start, end, block_s):
    """Find the strongest overlapping fight for the player being read (b). End is exclusive."""
    best, length = None, 0
    for f in fights:
        if (f['a'], f['b']) != (b, a):
            continue
        overlap = min(end, f['s1']) - max(start, f['s0'])
        if overlap > length and overlap * block_s >= 0.75:
            best, length = f, overlap
    if best is None:
        return dict(fight=False, level=None)
    motion = best.get('why', {}).get('exchange')
    if motion and motion['retreats']:
        visible = [span for span in motion['retreats'] if start <= span[0] and span[2] <= end]
        best = dict(best, why=dict(best['why'], exchange=dict(motion, retreats=visible)))
    return dict(fight=True, level=fight_row('', 0, best)['mode'])


def crossover_blocks(m, other_yaw, same, reversals):
    """Flag a possible crossover when a shared lateral strafe ends after the subject overtakes."""
    out = []
    width = max(3, round(0.5 / m['dt']))
    for turn in reversals:
        pre = max(0, turn - width)
        shared = np.flatnonzero(same[pre:turn]) + pre
        if len(shared) < 3 or turn - shared[-1] > max(2, round(0.2 / m['dt'])):
            continue
        start = shared[0]
        yaw = np.radians(other_yaw[start])
        axis = np.array([-np.sin(yaw), np.cos(yaw)])
        velocity = np.c_[m['vx_a'][shared], m['vy_a'][shared]] @ axis
        relative = np.c_[m['x_a'][shared] - m['xb'][shared], m['y_a'][shared] - m['yb'][shared]]
        lateral = (relative @ axis) * np.sign(np.median(velocity))
        if lateral[0] < -8 and lateral[-1] > 8:
            out.append(int(shared[np.flatnonzero(lateral >= 0)[0]]))
    return out


def movement_cues(pt, a, b, start, end, geo, states=None):
    """Expose local evidence. Crossover is an extra geometric cue, outside the level rule."""
    n = end - start
    if n < 12:
        return []
    clip = SimpleNamespace(A={k: v[start:end] for k, v in pt.A.items()}, block_s=pt.block_s)
    m = movement.motion(clip, b, a)
    if geo is not None:
        m['wall_a'] = geo.wall_dist(m['x_a'], m['y_a'], movement.fill_short(pt.A['z'][start:end, b]), 300.0)
    la, lb = m['lat_a'], m['lat_b']
    near = np.isfinite(pt.A['x'][start:end, [a, b]]).all(axis=1) & (m['d'] < 400)
    both = near & (np.abs(la) > movement.LAT_MIN) & (np.abs(lb) > movement.LAT_MIN)
    same = both & (np.sign(la) == np.sign(lb))
    p, valid = movement.pair_exchange(pt, b, a, start, end, states)
    mirrors, around = movement.exchange_masks(p, valid, pt.block_s)
    rev_a, rev_b = movement.reversals(la), movement.reversals(lb)
    cues = []

    def add(kind, label, lo, hi, at, why):
        cues.append(
            dict(
                id=f'{kind}:{start + at}',
                label=label,
                start=int(start + max(0, lo)),
                end=int(start + min(n - 1, hi)),
                at=int(start + at),
                seconds=round(at * pt.block_s, 1),
                why=why,
            )
        )

    for kind, label, mask, why in (
        (
            'towards',
            'Matched sideways movement',
            mirrors,
            'Both maintain the same sideways direction while the opponent stays in front.',
        ),
        ('around', 'Goes around', around, 'The two sideways movements go in opposite directions, rotating the pair.'),
        (
            'widens',
            'Widens the circle',
            around & (m['vr_a'] < -movement.OUT_42),
            'The player moves outward while going around the opponent.',
        ),
    ):
        bounds = np.flatnonzero(np.diff(np.r_[False, mask, False]))
        # Show the longest stretches so snippets on either side of a track gap do not crowd the list.
        spans = sorted(zip(bounds[::2], bounds[1::2]), key=lambda r: r[0] - r[1])
        for lo, hi in spans[:3]:
            if (hi - lo) * pt.block_s >= 0.22:
                add(kind, label, lo, hi - 1, (lo + hi) // 2, why)

    before, after = round(0.25 / pt.block_s), round(0.3 / pt.block_s)
    for arc, back, stop in movement.retreat_spans(p, valid, pt.block_s, around)[:3]:
        add(
            'backoff',
            'Circles, then backs off',
            arc,
            stop - 1,
            arc,
            'Watch the sustained arc first. The player creates distance while facing the opponent.',
        )
    for kind, label, events, why in (
        (
            'turn',
            'Changes strafe angle',
            movement.strafe_turns(m),
            'A sideways strafe leads into a forward step, a turn and a back-off.',
        ),
        (
            'reverse',
            'Reverses on their own',
            movement.unforced(m, movement.own_reversals(rev_a, rev_b)),
            'The player reverses without a recent reversal by the opponent.',
        ),
        (
            'cut',
            'Cuts inside the curve',
            movement.corner_cuts(m),
            'The player takes a tighter line inside the opponent’s turn.',
        ),
        (
            'crossover',
            'Possible crossover',
            crossover_blocks(m, pt.A['yaw'][start:end, a], same, rev_a),
            'The player pulls ahead sideways before reversing. This cue is a geometry estimate.',
        ),
    ):
        for at in [int(i) for i in events if near[i]][:3]:
            add(kind, label, at - before, at + after, at, why)
    for lo, hi in movement.two_point_patterns(pt, b, a, start, end, states)[:3]:
        add(
            'two_points',
            'Returns to two lateral points',
            lo - start,
            hi - start,
            hi - start,
            'Three turns revisit the first lateral position. At least two lack a preceding opponent reversal.',
        )
    return sorted(cues, key=lambda c: (c['at'], c['id']))
