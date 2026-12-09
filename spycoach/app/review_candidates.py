"""Mine possible 4.1 encounters for blind review, independently of fight verdicts."""

import argparse

import numpy as np

from cstrafe.movement import LAT_MIN
from demo import pairs, ptrack
from demo.blacklist import blocked
from . import recognition, review_queue


def backoff_blocks(pair, eligible, dt):
    """Find a lateral exchange followed by the subject actively opening the gap."""
    before, after = max(2, round(0.54 / dt)), max(2, round(0.30 / dt))
    span = before + after
    if len(eligible) < span:
        return np.empty(0, dtype=int)

    def count(mask, width):
        return np.convolve(mask, np.ones(width, dtype=int), mode='valid')

    # pairs.vt_a and pairs.vt_b use opposite axes. Matching signs rotate the pair.
    radial = pair['vr_a']
    retreat_distance = pair['d'][before : len(eligible) - after + 1]
    gap_growth = pair['d'][span - 1 :] - retreat_distance
    a, b = pair['vt_a'], pair['vt_b']
    orbit = (a * b > LAT_MIN**2) & (np.abs(a) > LAT_MIN) & (np.abs(b) > LAT_MIN)
    orbit &= radial >= -70
    attention = (np.abs(pair['aim_a']) < 85) & (np.abs(pair['aim_b']) < 85)
    observed = eligible & np.isfinite(radial) & np.isfinite(pair['vr_b'])
    candidates = (
        (count(observed, span) == span)
        & (count(orbit, before)[:-after] >= max(2, round(0.18 / dt)))
        & (count(attention, before)[:-after] >= 2)
        & (count(radial <= -95, after)[before:] >= max(2, round(0.22 / dt)))
        & (gap_growth >= 20)
        & (retreat_distance <= 220)
    )
    # Contiguous matches describe one retreat. Use the earliest qualifying block.
    return before + np.flatnonzero(candidates & ~np.r_[False, candidates[:-1]])


def backoff_candidates(tracks):
    """Sample opponents of the recorder, spaced out within each pair and capped per demo."""
    rec = tracks.rec
    if rec is None or blocked(tracks.meta['map']):
        return []
    dt = tracks.block_s
    lead, length, spacing = (round(seconds / dt) for seconds in (1.2, 8, 15))
    team, cls = tracks.A['team'], tracks.A['cls']
    rows = []
    for b, subject in enumerate(tracks.cols):
        sid = str(subject['sid'] or '')
        if b == rec or not sid.isdecimal() or sid == str(tracks.cols[rec]['sid']):
            continue
        opponents = np.isin(team[:, b], (2, 3)) & (team[:, rec] == 5 - team[:, b])
        if not opponents.any():
            continue
        pair = pairs.pair(tracks, b, rec)
        eligible = opponents & (pair['d'] < 360) & (np.abs(pair['dz']) < 115)
        events = backoff_blocks(pair, eligible, dt)
        selected = []
        # Prefer close attempts and distribute the selected clips across opponents below.
        for at in sorted(events, key=lambda at: pair['d'][at]):
            if any(abs(at - other) < spacing for other in selected):
                continue
            start = max(0, int(at) - lead)
            observed_class = cls[at, b]
            if not np.isfinite(observed_class) or not 1 <= observed_class <= 9:
                continue
            # Start on the same life and class so playback reaches the evidence.
            alive = eligible[start : at + 1] & (cls[start : at + 1, b] == observed_class)
            missing = np.flatnonzero(~alive)
            if len(missing):
                start += int(missing[-1]) + 1
            if at - start < round(0.54 / dt):
                continue
            end = min(len(team) - 1, start + length)
            row = review_queue.clip(tracks.stem, rec, b, start, end, sid, observed_class, review_queue.BACKOFF_SOURCE)
            rows.append((len(selected), pair['d'][at], row))
            selected.append(at)
            if len(selected) == 3:
                break
    return [row for _, _, row in sorted(rows)[:12]]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stems', nargs='+')
    parser.add_argument('--index', action='store_true', help='add candidates to Swipe; default prints keys only')
    args = parser.parse_args()
    rows = []
    for stem in args.stems:
        if '/' in stem or '\\' in stem:
            parser.error('expected demo stems')
        rows.extend(backoff_candidates(ptrack.PT(stem)))
    if args.index and rows:
        with recognition.database() as db:
            db.executemany(review_queue.INSERT, rows)
    for key, stem, *_ in rows:
        print(stem, key)


if __name__ == '__main__':
    main()
