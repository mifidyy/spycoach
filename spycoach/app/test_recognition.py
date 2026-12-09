import io
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from . import recognition
from . import review_queue


@pytest.fixture(autouse=True)
def temporary_database(tmp_path, monkeypatch):
    monkeypatch.setattr(recognition, 'DB', str(tmp_path / 'reviews.sqlite'))
    monkeypatch.delenv('SPYCOACH_ADMIN_DISCORD_ID', raising=False)


def client():
    return SimpleNamespace(headers={'Host': 'tf2.top'})


def accept_cookie(handler):
    handler.headers['Cookie'] = handler.review_cookie.split(';', 1)[0]


def test_discord_login_rotates_session_and_consumes_state(monkeypatch):
    handler = client()
    calls = []

    def discord(request, timeout=None):
        calls.append(request.full_url)
        assert request.get_header('User-agent') == recognition.DISCORD_USER_AGENT
        if request.get_method() == 'POST':
            assert request.get_header('Content-type') == 'application/x-www-form-urlencoded'
            fields = parse_qs(request.data.decode())
            assert fields['code'] == ['discord-code']
            assert len(fields['code_verifier'][0]) >= 43
            return io.BytesIO(b'{"access_token":"fixture"}')
        assert request.get_header('Authorization') == 'Bearer fixture'
        return io.BytesIO(json.dumps({'id': '1000', 'username': 'owner'}).encode())

    monkeypatch.setattr(recognition, 'CLIENT_ID', 'fixture-app')
    monkeypatch.setenv('SPYCOACH_ADMIN_DISCORD_ID', '1000')
    monkeypatch.setattr(recognition, 'urlopen', discord)
    with recognition.database() as db:
        assert recognition.account(db, handler)['guest']
        assert 'Secure' in handler.review_cookie
        accept_cookie(handler)
        guest_cookie = handler.headers['Cookie']
        guest = recognition.session(db, handler)['id']
        card = review_queue.clip('demo', 0, 1, 0, 30, 'subject', 8, 'sample')
        db.execute(review_queue.INSERT, card)
        db.execute('INSERT INTO issued VALUES(?,?,0)', (guest, card[0]))
        db.commit()
        recognition.vote(db, guest, card[0], '4.1', note='Different on the second encounter', varies=True, level3='3j')
        db.commit()
        q = parse_qs(urlsplit(recognition.discord_login(handler, db, {}, False)).query)
        assert q['code_challenge_method'] == ['S256']
        callback = {'state': q['state'], 'code': ['discord-code']}
        with pytest.raises(ValueError, match='expired'):
            recognition.discord_login(client(), db, callback, True)
        assert recognition.discord_login(handler, db, callback, True) == '/#/account'
        assert not recognition.session(db, handler)
        accept_cookie(handler)
        assert handler.headers['Cookie'] != guest_cookie
        assert recognition.account(db, handler) == {
            'name': 'owner',
            'role': 'admin',
            'guest': False,
            'login': True,
            'id': '1000',
            'avatar': '',
        }
        assert [tuple(row) for row in db.execute('SELECT who,key,answer FROM votes')] == [('1000', card[0], '4.1')]
        assert [tuple(row) for row in db.execute('SELECT * FROM review_notes')] == [
            ('1000', card[0], 1, 'Different on the second encounter'),
        ]
        assert [tuple(row) for row in db.execute('SELECT * FROM level3_reads')] == [('1000', card[0], '3j')]
        with pytest.raises(ValueError, match='expired'):
            recognition.discord_login(handler, db, callback, True)
        assert len(calls) == 2


def test_concurrent_votes_and_independent_reviewer_credit():
    users = [('1000', 'owner', 'admin'), ('2000', 'expert', 'expert'), ('3000', 'member', 'member')]
    cards = [review_queue.clip('demo', 0, 1, start, start + 30, 'subject', 8, 'sample') for start in (0, 40, 80)]
    key = cards[0][0]
    with recognition.database() as db:
        db.executemany('INSERT INTO users VALUES(?,?,?)', users)
        db.executemany(review_queue.INSERT, cards)
        db.executemany('INSERT INTO issued VALUES(?,?,0)', [(u[0], key) for u in users])
        for who, _, role in users:
            handler = client()
            recognition.new_session(db, handler, who)
            accept_cookie(handler)
            assert recognition.allowed(db, handler) == (role in {'admin', 'expert'})

    def submit(who, answer):
        with recognition.database() as db:
            recognition.vote(db, who, key, answer)

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(lambda _: submit('3000', '4.2'), range(8)))
    with pytest.raises(ValueError, match='already has your answer'):
        submit('3000', '4.1')

    def score(who):
        with recognition.database() as db:
            return recognition.stats(db, db.execute('SELECT * FROM users WHERE id=?', (who,)).fetchone())

    assert score('3000')['reviewed'] == 1
    assert score('3000')['confirmed'] == 0
    submit('2000', '4.2')
    assert score('3000')['confirmed'] == 1
    assert score('2000')['confirmed'] == 0
    submit('1000', '4.1')
    assert score('3000')['confirmed'] == 1  # the admin is not a trusted reader: no extra weight, no conflict
    with recognition.database() as db:
        db.execute("INSERT INTO users VALUES('4000','expert two','expert')")
        db.execute('INSERT INTO issued VALUES(?,?,0)', ('4000', key))
    submit('4000', '4.1')
    assert score('3000')['confirmed'] == 0  # a second expert who disagrees does
    with recognition.database() as db:
        got = review_queue.get_card(db, '3000', cards[1][0], skip=[cards[2][0]])
        assert [card['key'] for card in got] == [cards[1][0]]
        assert review_queue.get_card(db, '3000', key)[0]['answered']
        db.execute("UPDATE users SET role='member' WHERE id='2000'")
    assert score('3000')['confirmed'] == 0


def test_notes_preserve_labels_and_stay_off_the_public_leaderboard():
    users = [('1000', 'owner', 'admin'), ('2000', 'expert', 'expert'), ('3000', 'member', 'member')]
    first, second = [review_queue.clip('demo', 0, 1, start, start + 30, 'subject', 8, 'sample') for start in (0, 40)]
    with recognition.database() as db:
        db.executemany('INSERT INTO users VALUES(?,?,?)', users)
        db.executemany(review_queue.INSERT, [first, second])
        db.executemany(
            'INSERT INTO issued VALUES(?,?,0)',
            [
                ('2000', first[0]),
                ('3000', first[0]),
                ('2000', second[0]),
            ],
        )

    def submit(who, key, answer, **fields):
        with recognition.database() as db:
            recognition.vote(db, who, key, answer, **fields)

    submit('3000', first[0], '4.1', note='  Held the angle in the other encounter.  ', varies=True, level3='3')
    submit('3000', first[0], '4.1', note='Repeated request')
    submit('2000', first[0], '4.1')
    with pytest.raises(ValueError, match='500 characters'):
        submit('2000', second[0], '4.2', note='x' * 501)
    with pytest.raises(ValueError, match='choose a movement'):
        submit('2000', second[0], '3')
    with pytest.raises(ValueError, match='add level 3'):
        submit('2000', second[0], 'unclear', level3='3')
    submit('2000', second[0], 'unclear', varies=True)
    with recognition.database() as db:
        assert [tuple(row) for row in db.execute('SELECT key,answer FROM confirmed')] == [(first[0], '4.1')]
        assert db.execute('SELECT count(*) FROM votes').fetchone()[0] == 3
        assert [tuple(row) for row in db.execute('SELECT * FROM level3_reads')] == [('3000', first[0], '3')]
        member = recognition.stats(db, {'id': '3000', 'role': 'member'})
        expert = recognition.stats(db, {'id': '2000', 'role': 'expert'})
        admin = recognition.stats(db, {'id': '1000', 'role': 'admin'})
        assert member['confirmed'] == 1
        assert [(r['name'], r['n']) for r in member['board']] == [('member', 1)]
        assert [(r['name'], r['n']) for r in member['board_all']] == [('expert', 2), ('member', 1)]
        assert member['notes'] == [
            {
                'key': first[0],
                'note': 'Held the angle in the other encounter.',
                'varies': 1,
                'reviewer': 'member',
            }
        ]
        assert expert['notes'] == [{'key': second[0], 'note': '', 'varies': 1, 'reviewer': 'expert'}]
        assert {n['key'] for n in admin['notes']} == {first[0], second[0]}


def test_automatic_queue_defers_spy_mge_but_keeps_direct_links():
    regular, duel = [review_queue.clip('demo', 0, 1, start, start + 30, 'subject', 8, 'sample') for start in (0, 40)]
    with recognition.database() as db:
        db.executemany(review_queue.INSERT, [regular, duel])
        allowed = review_queue.get_card(db, 'guest-1', defer=lambda c: c['key'] == duel[0])
        assert [c['key'] for c in allowed] == [regular[0]]
        direct = review_queue.get_card(db, 'guest-1', duel[0], defer=lambda c: c['key'] == duel[0])
        assert direct[0]['key'] == duel[0]
        assert review_queue.get_card(db, 'guest-1', defer=lambda c: True) is None


def test_followup_queue_gets_independent_expert_review(monkeypatch):
    monkeypatch.setattr(review_queue.np.random, 'randint', lambda _: 1)
    rare = review_queue.clip('rare', 0, 1, 0, 50, 'subject', 1, 'sample')
    common = review_queue.clip('common', 0, 1, 0, 50, 'subject', 1, 'detector')
    with recognition.database() as db:
        db.executemany(
            'INSERT INTO users VALUES(?,?,?)',
            [(who, who, 'expert') for who in ('1', '2', '3')] + [('guest-1', 'Guest', 'member')],
        )
        db.executemany(review_queue.INSERT, [rare, common])
        db.executemany(
            'INSERT INTO votes VALUES(?,?,?,0)',
            [('1', rare[0], '4.2'), ('guest-1', rare[0], '4.2'), ('1', common[0], '1')],
        )
        assert db.execute('SELECT 1 FROM confirmed WHERE key=?', (rare[0],)).fetchone()
        assert review_queue.get_card(db, '2')[0]['key'] == rare[0]
        db.execute('INSERT INTO votes VALUES(?,?,?,0)', ('2', rare[0], '4.2'))
        assert review_queue.get_card(db, '3')[0]['key'] == common[0]
        db.execute('UPDATE votes SET answer=? WHERE who=? AND key=?', ('4.1', '2', rare[0]))
        assert review_queue.get_card(db, '3')[0]['key'] == rare[0]


def test_reveal_notes_and_verified_detector_corrections():
    clip = review_queue.clip('review', 0, 1, 10, 150, 'subject', 1, 'detector')
    key = clip[0]
    cue = dict(id='towards:12', label='Strafes towards', at=12)
    with recognition.database() as db:
        db.executemany(
            'INSERT INTO users VALUES(?,?,?)',
            [('1', 'Reviewer', 'member'), ('2', 'Expert', 'expert'), ('3', 'Admin', 'admin')],
        )
        db.execute(review_queue.INSERT, clip)
        db.execute('INSERT INTO votes VALUES(?,?,?,0)', ('1', key, '4'))
        db.execute('INSERT INTO review_notes VALUES(?,?,?,?)', ('1', key, 1, 'Initial note'))
        assert recognition.review_context(db, '1', key, {'fight': True, 'level': '1'}) == dict(
            note='Initial note', flagged=[]
        )
        db.commit()
        recognition.save_review_note(db, '1', key, '  Goes around at the arrow.  ', cue)
        db.commit()
        assert recognition.review_context(db, '1', key, {'fight': True, 'level': '4'}) == dict(
            note='Goes around at the arrow.', flagged=[cue['id']]
        )
        assert recognition.review_impact(db, '1') == dict(
            reviewed=1, confirmed=0, contested=1, supported=0, cues_flagged=1
        )
        db.execute('INSERT INTO votes VALUES(?,?,?,0)', ('2', key, '4'))
        assert recognition.review_impact(db, '1')['supported'] == 1
        assert recognition.stats(db, {'id': '3', 'role': 'admin'})['cue_flags'][0]['block'] == 12
        db.commit()
        recognition.undo(db, '1', key)
        assert recognition.review_impact(db, '1')['cues_flagged'] == 0
        assert db.execute('SELECT 1 FROM review_reveals WHERE who=? AND key=?', ('1', key)).fetchone()


def test_concurrent_queue_requests_issue_cards():
    cards = [review_queue.clip('demo', 0, 1, start, start + 30, 'subject', 8, 'sample') for start in range(0, 400, 40)]
    with recognition.database() as db:
        db.executemany(review_queue.INSERT, cards)

    def review_group(number):
        with recognition.database() as db:
            return review_queue.get_card(db, f'guest-{number}', cards[0][0])

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert all(len(group) == 3 for group in pool.map(review_group, range(16)))


def test_new_outcomes_never_confirm_except_demo_ended_and_leaderboards_split(tmp_path, monkeypatch):
    monkeypatch.setattr(recognition, 'EMOTICONS', str(tmp_path))
    (tmp_path / 'a.png').write_bytes(b'x')
    (tmp_path / 'notes.txt').write_text('no')
    clips = [review_queue.clip('demo', 0, 1, start, start + 30, 'subject', 8, 'sample') for start in (0, 40, 80)]
    with recognition.database() as db:
        db.executemany(
            'INSERT INTO users VALUES(?,?,?)',
            [('1000', 'owner', 'admin'), ('2000', 'expert', 'member'), ('3000', 'member', 'member')],
        )
        db.executemany(review_queue.INSERT, clips)
        db.executemany('INSERT INTO issued VALUES(?,?,0)', [(w, c[0]) for w in ('2000', '3000') for c in clips])
        db.execute("INSERT INTO avatars VALUES('3000','abc123')")
        assert recognition.set_role(db, '2000', 'expert')
        assert [b['image'] for b in recognition.badge_rows(db, '2000')] == ['a.png']
        recognition.set_role(db, '2000', 'member')
        recognition.set_role(db, '2000', 'expert')
        assert len(recognition.badge_rows(db, '2000')) == 1
        db.commit()
        for who, key, answer in [
            ('2000', clips[0][0], 'not_enough_info'),
            ('3000', clips[0][0], 'not_enough_info'),
            ('2000', clips[1][0], 'demo_ended'),
            ('3000', clips[1][0], 'demo_ended'),
            ('3000', clips[2][0], '4.1'),
        ]:
            recognition.vote(db, who, key, answer)
            db.commit()
        assert [tuple(r) for r in db.execute('SELECT key,answer FROM confirmed')] == [(clips[1][0], 'demo_ended')]
        mine = recognition.stats(db, {'id': '3000', 'role': 'member'})
        assert {r['name']: r['n'] for r in mine['board']} == {'member': 1}
        assert {r['name']: r['n'] for r in mine['board_all']} == {'member': 3, 'expert': 2}
        assert {r['name']: r['avatar'] for r in mine['board_all']}[
            'member'
        ] == 'https://cdn.discordapp.com/avatars/3000/abc123.png?size=64'
        assert 'members' not in mine
        card = recognition.profile(db, '3000')
        assert card['reviewed'] == 3 and card['confirmed'] == 1 and card['answers']['not_enough_info'] == 1
        assert card['streak'] == 1 and card['milestones'][0]['label'] == 'First look'
        assert recognition.profile(db, 'guest-1') is None


def test_admin_assigns_and_removes_custom_badges(tmp_path, monkeypatch):
    monkeypatch.setattr(recognition, 'EMOTICONS', str(tmp_path))
    (tmp_path / 'wink.gif').write_bytes(b'x')
    with recognition.database() as db:
        db.executemany(
            'INSERT INTO users VALUES(?,?,?)',
            [('1000', 'owner', 'admin'), ('3000', 'member', 'member'), ('guest-9', 'Guest', 'member')],
        )
        slug = recognition.assign_badge(db, '1000', '3000', ' Grandfather ', image='wink.gif')
        assert [(b['label'], b['image']) for b in recognition.badge_rows(db, '3000')] == [('Grandfather', 'wink.gif')]
        with pytest.raises(ValueError, match='unknown emoticon'):
            recognition.assign_badge(db, '1000', '3000', 'x', image='../../etc/passwd')
        with pytest.raises(ValueError, match='unknown member'):
            recognition.assign_badge(db, '1000', 'guest-9', 'x', icon='⭐')
        with pytest.raises(ValueError, match='24 characters'):
            recognition.assign_badge(db, '1000', '3000', 'y' * 25)
        with pytest.raises(ValueError, match='expert role'):
            recognition.remove_badge(db, '3000', 'expert')
        assert recognition.remove_badge(db, '3000', slug) and not recognition.badge_rows(db, '3000')


def test_spy_duels_pass_the_queue_rarely_but_their_groups_stay_whole():
    duels = [review_queue.clip('demo', 0, 1, start, start + 30, 'subject', 8, 'sample') for start in (0, 40)]
    with recognition.database() as db:
        db.executemany(review_queue.INSERT, duels)
        got = review_queue.get_card(db, 'guest-1', defer=lambda c: True, group_ok=lambda a, b: True)
        assert got is None
        got = review_queue.get_card(db, 'guest-1', defer=lambda c: False, group_ok=lambda a, b: True)
        assert len(got) == 2
        got = review_queue.get_card(db, 'guest-1', defer=lambda c: False, group_ok=lambda a, b: False)
        assert len(got) == 1


def test_stand_in_expert_badge_becomes_a_picture_once_emoticons_exist(tmp_path, monkeypatch):
    monkeypatch.setattr(recognition, 'EMOTICONS', str(tmp_path))
    with recognition.database() as db:
        db.execute("INSERT INTO users VALUES('2000','expert','expert')")
        recognition.sync_expert_badges(db)
        assert [(b['icon'], b['image']) for b in recognition.badge_rows(db, '2000')] == [('🗡️', '')]
        (tmp_path / 'cool.png').write_bytes(b'x')
        recognition.sync_expert_badges(db)
        assert [(b['icon'], b['image']) for b in recognition.badge_rows(db, '2000')] == [('', 'cool.png')]
        (tmp_path / 'other.png').write_bytes(b'x')
        recognition.sync_expert_badges(db)
        assert [b['image'] for b in recognition.badge_rows(db, '2000')] == ['cool.png']


def test_undo_by_key_allows_a_repick_and_card_reports_the_pick():
    clip = review_queue.clip('demo', 0, 1, 0, 30, 'subject', 8, 'sample')
    with recognition.database() as db:
        db.execute("INSERT INTO users VALUES('3000','member','member')")
        db.execute(review_queue.INSERT, clip)
        db.execute('INSERT INTO issued VALUES(?,?,0)', ('3000', clip[0]))
        db.commit()
        at = recognition.vote(db, '3000', clip[0], '4.1')
        db.commit()
        assert isinstance(at, float)
        got = review_queue.get_card(db, '3000', clip[0])[0]
        db.commit()
        assert got['answered'] and got['picked'] == '4.1'
        assert recognition.undo(db, '3000', clip[0], at + 1) is False  # a stale time changes nothing
        db.commit()
        assert recognition.undo(db, '3000', clip[0]) is True
        db.commit()
        assert not review_queue.get_card(db, '3000', clip[0])[0]['answered']
        db.commit()
        recognition.vote(db, '3000', clip[0], '4.2')
        db.commit()
        assert db.execute('SELECT answer FROM votes').fetchone()[0] == '4.2'


def test_admin_has_no_expert_weight_or_badge_but_experts_and_admin_can_trash(tmp_path, monkeypatch):
    monkeypatch.setattr(recognition, 'EMOTICONS', str(tmp_path))
    (tmp_path / 'a.png').write_bytes(b'x')
    first, second = [review_queue.clip('demo', 0, 1, start, start + 30, 'subject', 8, 'sample') for start in (0, 40)]
    other = review_queue.clip('other', 0, 1, 0, 30, 'subject', 8, 'sample')
    with recognition.database() as db:
        db.executemany(
            'INSERT INTO users VALUES(?,?,?)',
            [('1000', 'owner', 'admin'), ('2000', 'expert', 'expert'), ('3000', 'member', 'member')],
        )
        db.execute("INSERT INTO badges VALUES('1000','expert','Expert','','a.png','',0)")
        recognition.sync_expert_badges(db)
        assert not recognition.badge_rows(db, '1000') and len(recognition.badge_rows(db, '2000')) == 1
        db.executemany(review_queue.INSERT, [first, second, other])
        with pytest.raises(ValueError, match='experts only'):
            recognition.trash(db, '3000', 'member', 'clip', first[0])
        recognition.trash(db, '1000', 'admin', 'clip', first[0])
        with pytest.raises(ValueError, match='only the admin'):
            recognition.trash(db, '2000', 'expert', 'demo', 'other')
        recognition.trash(db, '1000', 'admin', 'demo', 'other')
        seen = set()
        for _ in range(12):
            card = review_queue.get_card(db, 'guest-1')
            seen |= {c['key'] for c in card}
            db.commit()
        assert seen == {second[0]}
        assert review_queue.get_card(db, 'guest-1', first[0])[0]['trashed']
        db.commit()
        assert {(t['scope'], t['ref']) for t in recognition.stats(db, {'id': '2000', 'role': 'expert'})['trash']} == {
            ('clip', first[0]),
            ('demo', 'other'),
        }
        assert 'trash' not in recognition.stats(db, {'id': '3000', 'role': 'member'})
        assert recognition.trash(db, '2000', 'expert', 'clip', first[0], restore=True)
        assert {c['key'] for c in review_queue.get_card(db, 'guest-2')} <= {first[0], second[0]}
