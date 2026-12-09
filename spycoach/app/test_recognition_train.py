import sqlite3
from contextlib import closing

from .recognition import SCHEMA
from .recognition_train import examples, extract, fit, split


def row(key, answer, *, demo='d', subject='1', opponent='2', start=0, pair=(0, 1)):
    return dict(
        key=key,
        demo=demo,
        subject=subject,
        opponent=opponent,
        start=start,
        end=start + 30,
        pair=pair,
        expert={answer: 1},
    )


def test_ambiguous_reviews_and_overlapping_clips():
    one = row('one', '1')
    reverse = row('reverse', '4', subject='2', opponent='1', start=5)
    unknown = row('unknown', 'not_enough_info', start=40)
    assert len(examples([one, reverse, unknown], 'fight')[0]) == 1
    assert len(examples([one, reverse, unknown], 'level_1_vs_4')[0]) == 2
    no_fight = row('negative', 'not_a_fight', start=10)
    assert examples([one, no_fight, unknown], 'fight') == ([], 1)
    assert examples([row('rare', 'open_4.3'), row('family', '4')], 'level_1_vs_4') == ([], 1)


def test_held_out_subject_cannot_appear_on_either_side_of_training_clip():
    held = row('held', '1')
    same_demo = row('same_demo', '4', subject='3', opponent='4')
    same_subject = row('same_subject', '1', demo='e')
    same_opponent = row('same_opponent', '4', demo='f', subject='5', opponent='1')
    clean = row('clean', 'not_a_fight', demo='g', subject='5', opponent='2')
    assert split([held, same_demo, same_subject, same_opponent, clean], lambda demo: demo == 'd') == (
        [clean],
        [held, same_demo],
    )


def test_empty_snapshot_records_insufficient_labels():
    report, models = fit({'version': 1, 'rows': []})
    assert not models
    assert all(t['status'] == 'insufficient_training_labels' for t in report['tasks'].values())


def test_subtype_scores_distinguish_41_from_plain_4():
    def example(key, answer, start, rules, legacy):
        return dict(
            row(key, answer, start=start),
            subtype_41=dict(rules=rules, legacy=legacy),
            features={'fight': [0], 'level_1_vs_4': [0]},
            baseline={'fight': 1, 'level_1_vs_4': 1},
        )

    rows = [example('positive', '4.1', 0, 1, 0), example('negative', '4', 40, 0, 0)]
    report, _ = fit({'version': 1, 'rows': rows})
    all_reviews = report['level_4.1']['all_reviews']
    assert all_reviews['rules']['recall'] == 1
    assert all_reviews['legacy']['recall'] == 0
    assert all_reviews['rules']['negative'] == 1


def test_offline_extraction_omits_an_expert_vote_after_reveal(tmp_path):
    path = tmp_path / 'reviews.sqlite'
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(SCHEMA)
        db.execute("INSERT INTO users VALUES ('1','Reviewer','expert')")
        db.execute("INSERT INTO clips VALUES ('key','demo',0,1,0,50,'2',1,'sample')")
        db.execute("INSERT INTO votes VALUES ('1','key','4',20)")
        db.execute("INSERT INTO review_reveals VALUES ('1','key',10,1,'4')")
    result = extract(path)
    assert result['votes'] == 1
    assert result['excluded'] == {'votes_edited_after_reveal': 1}
    assert result['rows'] == []
