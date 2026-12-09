"""Train offline on expert Swipe corrections.

Run extract alongside the tracks and review database, then fit on a machine
with scikit-learn. Reviewer identities, sessions and notes stay in SQLite.
"""

import argparse
import hashlib
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from cstrafe import movement
from cstrafe.profiles import OUT
from demo import pairs, ptrack
from demo.blacklist import blocked
from .recognition import DB, MOVEMENT_ANSWERS, NO_FIGHT_ANSWERS, NOT_TRASHED
from .review_evidence import prediction


FIGHT = {**dict.fromkeys(NO_FIGHT_ANSWERS, 0), **dict.fromkeys(MOVEMENT_ANSWERS | {'3', '3j'}, 1)}
FAMILY = {'1': 0, '1i': 0, '4': 1, '4.1': 1, '4.2': 1}
TASKS = {'fight': FIGHT, 'level_1_vs_4': FAMILY}
SUBTYPE_41 = {'1': 0, '1i': 0, '4': 0, '4.1': 1, '4.2': 0}
PERIOD = 3.0
VERSION = 1


def features(pt, a, b, start, end):
    """Track-only features over the first three seconds of the stored clip."""
    clip = SimpleNamespace(block_s=pt.block_s, A={k: v[start:end] for k, v in pt.A.items()})
    p = pairs.pair(clip, b, a)  # In Swipe, b is the player whose movement is being labelled.
    seen = np.isfinite(p['d'])
    if seen.sum() < 3:
        return None
    d = p['d'][seen]
    aim_b, aim_a = (abs(p[k][seen]) for k in ('aim_a', 'aim_b'))
    see_b, see_a = aim_b < 50, aim_a < 50
    near = (d < 350) & (abs(p['dz'][seen]) < 150)
    xy = clip.A['x'][seen], clip.A['y'][seen]
    others = np.ones(xy[0].shape[1], dtype=bool)
    others[[a, b]] = False
    crowded = np.zeros(len(d), dtype=bool)
    for col in (a, b):
        dx, dy = (axis[:, others] - axis[:, col, None] for axis in xy)
        dz = clip.A['z'][seen]
        crowded |= ((dx * dx + dy * dy < 300**2) & (abs(dz[:, others] - dz[:, col, None]) < 150)).any(axis=1)
    fight = [
        float(x)
        for x in (
            *np.quantile(d, [0.1, 0.5, 0.9]),
            np.median(abs(p['dz'][seen])),
            see_b.mean(),
            see_a.mean(),
            (see_b & see_a).mean(),
            (near & see_b & see_a).mean(),
            crowded.mean(),
        )
    ]
    m = movement.motion(clip, b, a)
    visible = np.flatnonzero(seen)
    f = movement.window_feats(m, int(visible[0]), int(visible[-1]) + 1)
    level = [f['with_'] / seen.sum(), f['around'] / seen.sum()]
    level += [
        float(f[k])
        for k in (
            'lat',
            'b_lat',
            'side',
            'still',
            'rev_own',
            'passed',
            'out_opp',
            'out_early',
            'dgrow',
            'turn',
            'front',
        )
    ]
    return {'fight': fight, 'level_1_vs_4': level}


def extract(db_path):
    """Only read production data. Capture the rule baseline with the features."""
    with closing(sqlite3.connect(Path(db_path).resolve().as_uri() + '?mode=ro', uri=True)) as db:
        db.row_factory = sqlite3.Row
        has_reveals = db.execute("SELECT 1 FROM sqlite_master WHERE name='review_reveals'").fetchone()
        exposed = (
            "EXISTS(SELECT 1 FROM review_reveals r WHERE r.who=v.who AND r.key=v.key AND r.at<v.at)"
            if has_reveals
            else "0"
        )
        votes = db.execute(
            f'''
            SELECT c.*, v.answer, CASE WHEN u.id LIKE 'guest-%' THEN 'guest' ELSE u.role END role, {exposed} exposed
            FROM clips c JOIN votes v USING(key) JOIN users u ON u.id=v.who
            WHERE 1=1
        '''
            + NOT_TRASHED
            + ' ORDER BY stem,s,key'
        ).fetchall()
    by_clip = defaultdict(list)
    for v in votes:
        by_clip[v['key']].append(v)
    stats = Counter()
    counts = defaultdict(Counter)
    by_demo = defaultdict(list)
    for group in by_clip.values():
        for v in group:
            counts[v['role']][v['answer']] += 1
            if v['exposed']:
                stats['votes_edited_after_reveal'] += 1
        if any(v['role'] == 'expert' and v['answer'] in FIGHT and not v['exposed'] for v in group):
            by_demo[group[0]['stem']].append(group)
    rows = []
    for stem, groups in by_demo.items():
        try:
            pt = ptrack.PT(stem)
            with (Path(OUT) / (stem + '.json')).open() as f:
                rules = json.load(f)['fights']
        except (FileNotFoundError, KeyError, ValueError):
            stats['missing_tracks_or_baseline'] += len(groups)
            continue
        if blocked(pt.meta['map']):
            stats['blocked_map'] += len(groups)
            continue
        legacy = [
            dict(f, why={k: v for k, v in f.get('why', {}).items() if k not in ('retreat_links', 'exchange')})
            for f in rules
            if not f.get('why', {}).get('retreat_only')
        ]
        for group in groups:
            c = group[0]
            a, b, start = (c[k] for k in ('a', 'b', 's'))
            if not (0 <= min(a, b) < max(a, b) < len(pt.cols) and 0 <= start < c['e'] < len(pt.grid)):
                stats['invalid_clip'] += 1
                continue
            subject, opponent = (str(pt.cols[col]['sid'] or '') for col in (b, a))
            if not subject.isdecimal() or subject != c['subject']:
                stats['missing_subject'] += 1
                continue
            end = min(c['e'] + 1, start + round(PERIOD / pt.block_s))
            evidence = features(pt, a, b, start, end)
            if evidence is None:
                stats['missing_observations'] += 1
                continue
            read = prediction(rules, a, b, start, end, pt.block_s)
            old = prediction(legacy, a, b, start, end, pt.block_s)
            expert = Counter(v['answer'] for v in group if v['role'] == 'expert' and not v['exposed'])
            rows.append(
                dict(
                    key=c['key'],
                    demo=stem,
                    subject=subject,
                    opponent=opponent,
                    pair=sorted((a, b)),
                    start=start,
                    end=c['e'] + 1,
                    source=c['source'],
                    features=evidence,
                    expert=expert,
                    baseline={'fight': int(read['fight']), 'level_1_vs_4': FAMILY.get(read['level'], -1)},
                    subtype_41=dict(rules=int(read['level'] == '4.1'), legacy=int(old['level'] == '4.1')),
                )
            )
    return dict(
        version=VERSION, votes=len(votes), reviewed_clips=len(by_clip), answers=counts, excluded=stats, rows=rows
    )


def examples(rows, task):
    """Keep one unanimous example per overlapping pair, or per side for a level read."""
    groups = defaultdict(list)
    mapping = SUBTYPE_41 if task == 'level_4.1' else TASKS[task]
    for row in rows:
        side = row['subject'] if task != 'fight' else None
        groups[row['demo'], tuple(row['pair']), side].append(row)
    kept, disputed = [], 0
    for group in groups.values():
        batch, end = [], -1
        for row in sorted(group, key=lambda r: (r['start'], r['key'])) + [None]:
            if batch and (row is None or row['start'] >= end):
                # Out-of-scope movement (e.g. W/S) is evidence against a family
                # read if experts also supplied one. Abstentions supply no target.
                labels = {mapping.get(answer, -1) for r in batch for answer in r['expert'] if answer in FIGHT}
                if len(labels) > 1:
                    disputed += 1
                elif labels and -1 not in labels:
                    target = labels.pop()
                    best = max(
                        batch,
                        key=lambda r: (
                            sum(n for answer, n in r['expert'].items() if mapping.get(answer) == target),
                            -r['start'],
                            r['key'],
                        ),
                    )
                    kept.append(dict(best, target=target))
                batch = []
            if row is not None:
                end = max(end, row['end']) if batch else row['end']
                batch.append(row)
    return kept, disputed


def fold(demo, salt, n):
    digest = hashlib.sha256(f'{salt}:{demo}'.encode()).digest()
    return int.from_bytes(digest[:4], 'big') % n


def split(rows, is_test):
    test = [r for r in rows if is_test(r['demo'])]
    subjects = {r['subject'] for r in test}
    train = [r for r in rows if not is_test(r['demo']) and not subjects.intersection((r['subject'], r['opponent']))]
    return train, test


def arrays(rows, task):
    return np.array([r['features'][task] for r in rows]), np.array([r['target'] for r in rows], dtype=int)


def score(y, pred):
    counts = np.bincount(y, minlength=2)
    correct = pred == y
    tp, tn = int(sum(correct & (y == 1))), int(sum(correct & (y == 0)))
    positives = int(sum(pred == 1))
    return dict(
        n=len(y),
        positive=int(counts[1]),
        negative=int(counts[0]),
        tp=tp,
        tn=tn,
        fp=positives - tp,
        fn=int(counts[1]) - tp,
        coverage=float(np.mean(pred >= 0)) if len(y) else None,
        precision=tp / positives if positives else None,
        recall=tp / counts[1] if counts[1] else None,
        balanced_accuracy=float((tp / counts[1] + tn / counts[0]) / 2) if counts.all() else None,
    )


def improvement_interval(test, y, pred, baseline):
    by_demo = defaultdict(list)
    for i, row in enumerate(test):
        by_demo[row['demo']].append(i)
    groups = list(by_demo.values())
    rng = np.random.default_rng(0)
    differences = []
    for _ in range(2000):
        ix = np.concatenate([groups[i] for i in rng.integers(len(groups), size=len(groups))])
        if len(set(y[ix])) == 2:
            delta = (pred[ix] == y[ix]).astype(int) - (baseline[ix] == y[ix])
            differences.append((delta[y[ix] == 0].mean() + delta[y[ix] == 1].mean()) / 2)
    return np.quantile(differences, [0.025, 0.975]).tolist() if differences else None


def fit(snapshot):
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler

    if snapshot['version'] != VERSION:
        raise ValueError('re-extract the reviews with this version')
    report = {k: value for k, value in snapshot.items() if k != 'rows'}
    report['snapshot_sha256'] = hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()
    report['tasks'] = {}
    observed_41 = [row for row in snapshot['rows'] if 'subtype_41' in row]
    if observed_41:
        clean, conflicts = examples(observed_41, 'level_4.1')
        held_out = [r for r in clean if fold(r['demo'], 'swipe-v1-test', 4) == 0]
        report['level_4.1'] = dict(conflicts=conflicts)
        for name, rows in [('all_reviews', clean), ('held_out', held_out)]:
            truth = np.array([r['target'] for r in rows], dtype=int)
            report['level_4.1'][name] = {
                key: score(truth, np.array([r['subtype_41'][key] for r in rows], dtype=int))
                for key in ('rules', 'legacy')
            }
    models = {}
    # The same frozen demo assignment is used for both tasks. Model choice sees training folds only.
    for task in TASKS:
        rows, disputed = examples(snapshot['rows'], task)
        train, test = split(rows, lambda demo: fold(demo, 'swipe-v1-test', 4) == 0)
        X, y = arrays(train, task)
        Xt, yt = arrays(test, task)
        report['tasks'][task] = result = dict(
            examples=len(rows),
            conflicts=disputed,
            train=Counter(y.tolist()),
            test=Counter(yt.tolist()),
            test_demos=len({r['demo'] for r in test}),
            test_subjects=len({r['subject'] for r in test}),
            purged=len(rows) - len(train) - len(test),
        )
        support = np.bincount(y, minlength=2).min()
        if support < 2:
            result['status'] = 'insufficient_training_labels'
            continue
        candidates = {
            'logistic': make_pipeline(StandardScaler(), LogisticRegression(C=0.3, class_weight='balanced')),
            'shallow_forest': RandomForestClassifier(
                n_estimators=150, max_depth=3, min_samples_leaf=6, class_weight='balanced', random_state=0
            ),
        }
        cv = defaultdict(list)
        # With very few labels per class, fit a regularized baseline directly.
        # Model selection on folds this small would mostly measure their composition.
        for i in range(4 if support >= 15 else 0):
            a, b = split(train, lambda demo: fold(demo, 'swipe-v1-cv', 4) == i)
            if len({r['target'] for r in a}) < 2 or len({r['target'] for r in b}) < 2:
                continue
            xa, ya = arrays(a, task)
            xb, yb = arrays(b, task)
            for name, model in candidates.items():
                cv[name].append(score(yb, model.fit(xa, ya).predict(xb))['balanced_accuracy'])
        cv_mean = {name: float(np.mean(values)) for name, values in cv.items()}
        chosen = max(cv_mean, key=cv_mean.get) if cv_mean else 'logistic'
        model = candidates[chosen].fit(X, y)
        models[task] = model
        result.update(status='trained' if support >= 15 else 'exploratory', model=chosen, cv_balanced_accuracy=cv_mean)
        if not len(test):
            continue
        pred = model.predict(Xt)
        baseline = np.array([r['baseline'][task] for r in test])
        result['held_out'] = dict(
            candidate=score(yt, pred),
            rules=score(yt, baseline),
            delta_balanced_accuracy_ci95=improvement_interval(test, yt, pred, baseline),
        )
        result['by_source'] = {}
        for source in sorted({r['source'] for r in test}):
            ix = np.array([r['source'] == source for r in test])
            result['by_source'][source] = dict(candidate=score(yt[ix], pred[ix]), rules=score(yt[ix], baseline[ix]))
    return report, models


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    modes.add_parser('extract').add_argument('--db', default=DB)
    train = modes.add_parser('fit')
    train.add_argument('snapshot', type=Path)
    train.add_argument('output', type=Path, help='new directory for report.json and models.joblib')
    args = parser.parse_args()
    if args.mode == 'extract':
        print(json.dumps(extract(args.db), allow_nan=False))
        return
    import joblib

    report, models = fit(json.loads(args.snapshot.read_text()))
    args.output.mkdir()
    rendered = json.dumps(report, indent=2, allow_nan=False)
    (args.output / 'report.json').write_text(rendered + '\n')
    if models:
        joblib.dump(dict(version=VERSION, models=models), args.output / 'models.joblib')
    progress = benchmark_summary(report)
    if progress:
        (args.output / 'progress.json').write_text(json.dumps(progress) + '\n')
    print(rendered)


def benchmark_summary(report):
    """Public benchmark, without review keys or reviewer details."""
    fight = report['tasks']['fight']
    held_out = fight.get('held_out')
    if held_out:
        rules, candidate = (held_out[k]['balanced_accuracy'] for k in ('rules', 'candidate'))
        if rules is not None and candidate is not None:
            return dict(examples=fight['examples'], held_out=held_out['rules']['n'], rules=rules, candidate=candidate)
    return None


if __name__ == '__main__':
    main()
