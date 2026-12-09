"""Fit and audit family suggestions from blind expert review snapshots."""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler

from cstrafe import recognizer
from demo import ptrack
from spycoach.app.recognition_train import FAMILY, FIGHT, fold, split


def records(snapshot):
    grouped = defaultdict(list)
    for row in snapshot["rows"]:
        grouped[row["demo"]].append(row)
    rows = []
    for demo, clips in grouped.items():
        pt = ptrack.PT(demo)
        seen = defaultdict(list)
        for r in sorted(clips, key=lambda r: r["start"]):
            labels = {("4" if FAMILY[k] else "1") if k in FAMILY else "other" for k in r["expert"] if k in FIGHT}
            if len(labels) != 1:
                continue
            a, b = r["pair"]
            if str(pt.cols[a]["sid"]) != r["subject"]:
                a, b = b, a
            if str(pt.cols[a]["sid"]) != r["subject"]:
                continue
            # The saved clip covers at least its stored interval. Restrict the
            # prediction to that interval, before the answer was revealed.
            start, end = r["start"], r["end"]
            group = seen[a, b]
            label = labels.pop()
            if group and start < group[-1]["overlap_end"]:
                group[-1]["overlap_end"] = max(group[-1]["overlap_end"], end)
                group[-1]["conflict"] |= group[-1]["label"] != label
                continue
            group.append(
                dict(r, label=label, x=recognizer.features(pt, a, b, start, end), overlap_end=end, conflict=False)
            )
        rows.extend(r for group in seen.values() for r in group if not r["conflict"])
    return rows


def fit(rows):
    rows = [r for r in rows if r["x"] is not None]
    X = np.stack([r["x"] for r in rows])
    scale = StandardScaler().fit(X)
    model = LogisticRegression(C=0.25, class_weight="balanced", max_iter=1000, random_state=0).fit(
        scale.transform(X), [recognizer.CLASSES.index(r["label"]) for r in rows]
    )
    coef = model.coef_ / scale.scale_
    return dict(
        features=recognizer.FEATURES,
        classes=recognizer.CLASSES,
        minimum_score=0.55,
        coef=coef.tolist(),
        bias=(model.intercept_ - coef @ scale.mean_).tolist(),
    )


def audit(model, rows):
    counts = defaultdict(Counter)
    for r in rows:
        counts[r["label"]][recognizer.estimate(r["x"], model) or "abstain"] += 1
    return dict(counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--later", type=Path)
    parser.add_argument("--write", type=Path)
    args = parser.parse_args()
    data = json.loads(args.snapshot.read_text())
    rows = records(data)
    train, test = split(rows, lambda demo: fold(demo, "swipe-v1-test", 4) == 0)
    model = fit(train)
    print("train", len(train), "held out", len(test), json.dumps(audit(model, test)))
    if args.later:
        keys = {r["key"] for r in data["rows"]}
        demos = {r["demo"] for r in train}
        people = {p for r in train for p in (r["subject"], r["opponent"])}
        fresh = [
            r
            for r in records(json.loads(args.later.read_text()))
            if r["key"] not in keys and r["demo"] not in demos and r["subject"] not in people
        ]
        print("later unseen", len(fresh), json.dumps(audit(model, fresh)))
    if args.write:
        args.write.write_text(json.dumps(model, indent=2) + "\n")


if __name__ == "__main__":
    main()
