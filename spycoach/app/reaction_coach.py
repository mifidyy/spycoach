"""Replay coaching from earlier matching opportunities and a population prior."""

from functools import lru_cache
import json
from pathlib import Path

import numpy as np

from demo import pstate
from spycore.paths import DATA
from demo.reaction import RESPONSES, VERSION, keys, opportunities, personalize, population

MODEL = Path(DATA) / 'reaction/population.json'
BRANCHES = (
    dict(
        response='tracking',
        cue='He keeps moving sideways with you.',
        guidance='Stay on the same wide arc if it is clear. Break off if the wall closes your route.',
    ),
    dict(
        response='turns_inward',
        cue='He turns and steps toward you.',
        guidance='Watch for the angle reset at your side. If it opens room inside, take the shorter line.',
    ),
    dict(
        response='other',
        cue='He moves away, stops tracking, or the response is unclear.',
        guidance='Recheck spacing before committing to either route.',
    ),
)


@lru_cache(maxsize=2)
def _load_model(path, modified_ns):
    data = json.loads(path.read_text())
    if data.get('version') != VERSION:
        return None
    counts = {tuple(key): np.asarray(values) for key, values in data['counts']}
    exclusions = {
        stem: {tuple(key): np.asarray(values) for key, values in items}
        for stem, items in data.get('excluded_counts', {}).items()
    }
    return counts, exclusions, set(data['training_demos']), data.get('duplicate_demos', {})


def count_dict(values):
    return {key: int(value) for key, value in zip(RESPONSES, values)}


def clip_reaction(pt, attacker, defender, start, end, states=None):
    """Return the first eligible decision in [start, end), with support through that decision."""
    if not (0 <= min(attacker, defender) <= max(attacker, defender) < len(pt.cols)):
        return None
    if attacker == defender or not 0 <= start < end <= len(pt.grid) or pt.rec != attacker:
        return None
    if states is None:
        if not pstate.available(pt.stem):
            return None
        states = pstate.blocks(pt)
    decision = next(
        (event for event in opportunities(pt, attacker, defender, states, stop=end) if start <= event.block < end), None
    )
    if decision is None:
        return None

    counts = np.zeros(len(RESPONSES), dtype=int)
    first = np.zeros_like(counts)
    repeated = np.zeros_like(counts)
    sid = pt.cols[defender]['sid']
    comparables = []
    if sid:
        for col, who in enumerate(pt.cols):
            if who['sid'] == sid:
                comparables.extend(
                    event
                    for event in opportunities(pt, attacker, col, states, stop=decision.block + 1)
                    if event.block < decision.block and event.context == decision.context
                )
    for index, event in enumerate(sorted(comparables, key=lambda item: item.block)):
        if event.response is not None:
            counts[event.response] += 1
            (first if index == 0 else repeated)[event.response] += 1

    prior, support = None, None
    if MODEL.is_file():
        trained = _load_model(MODEL, MODEL.stat().st_mtime_ns)
        if trained:
            model, exclusions, training_demos, aliases = trained
            stem = aliases.get(pt.stem, pt.stem)
            if stem in exclusions:
                excluded = exclusions[stem]
                model = {key: model.get(key, 0) - excluded.get(key, 0) for key in keys(decision.context)}
            if stem not in training_demos or stem in exclusions:
                prior, support = population(model, decision.context)
    chance = personalize(prior, counts).tolist() if prior is not None else None
    return dict(
        block=decision.block,
        tick=int(pt.grid[decision.block]),
        horizon_s=(decision.end - decision.block) * pt.block_s,
        wall_context=decision.context[2],
        weapon_context=decision.context[1],
        population=count_dict(support) if support is not None else None,
        opponent=count_dict(counts),
        opponent_opportunities=len(comparables),
        first_response=count_dict(first),
        later_responses=count_dict(repeated),
        response_distribution=dict(zip(RESPONSES, chance)) if chance is not None else None,
        branches=BRANCHES,
    )
