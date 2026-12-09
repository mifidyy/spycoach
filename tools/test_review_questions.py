import pytest

from spycoach.app import recognition, review_queue
from tools import review_questions as worker


def test_question_selection_and_first_ambiguous_delivery(tmp_path, monkeypatch):
    monkeypatch.setattr(recognition, 'DB', str(tmp_path / 'questions.sqlite'))
    rare = review_queue.clip('demo', 0, 1, 0, 50, 'subject', 8, 'candidate_4.2')
    ordinary = review_queue.clip('demo', 0, 1, 60, 110, 'subject', 8, 'detector')
    key = rare[0]
    with recognition.database() as db:
        db.executemany(review_queue.INSERT, [ordinary, rare])
        db.execute("INSERT INTO users VALUES('1','expert','expert')")
        db.execute("INSERT INTO users VALUES('2','other','expert')")

    messages, sent = [], []
    media = 'https://cdn.discordapp.com/attachments/fixture.png'

    def discord(path, payload=None):
        if path == '/users/@me':
            return {'id': '1000', 'bot': True}
        if payload is None:
            assert path == worker.CHANNEL + '?limit=100'
            return messages
        sent.append(payload)
        assert path == worker.CHANNEL
        assert payload['content'] == worker.question(key)
        messages.append({'id': '100', 'author': {'id': '1000', 'bot': True}, 'content': payload['content']})
        raise TimeoutError('delivery unknown')

    monkeypatch.setattr(worker, 'discord', discord)
    monkeypatch.setattr(worker, 'remote', worker.store)
    with pytest.raises(TimeoutError):
        worker.poll()
    assert worker.store({})['recent'] == [{'key': key, 'msg': None}]

    messages.append(
        {
            'id': '101',
            'author': {'id': '1', 'username': 'expert'},
            'content': 'Open4.3.',
            'message_reference': {'message_id': '100'},
            'attachments': [{'url': media}],
        }
    )
    messages.append(
        {
            'id': '102',
            'author': {'id': '2', 'username': 'other'},
            'content': 'level 3',
            'message_reference': {'message_id': '100'},
        }
    )
    worker.poll()
    worker.poll()
    assert len(sent) == 1
    assert worker.store({})['recent'] == [{'key': key, 'msg': '100'}]
    with recognition.database() as db:
        assert [tuple(row) for row in db.execute('SELECT id,key,attachments FROM replies ORDER BY id')] == [
            ('101', key, f'["{media}"]'),
            ('102', key, '[]'),
        ]
        assert [tuple(row) for row in db.execute('SELECT who,key,answer FROM votes')] == [('1', key, 'open_4.3')]


def test_only_unambiguous_channel_replies_are_saved(monkeypatch):
    monkeypatch.setattr(worker, 'EXCLUDED', {'ignored_user'})  # SPYCOACH_QUESTIONS_IGNORE
    a, b = 'a' * 32, 'b' * 32
    records = [{'key': a, 'msg': '100'}, {'key': b, 'msg': '200'}]
    author = {'id': '3', 'username': 'reader'}
    links = [worker.SITE + key for key in (a, b)]
    messages = [
        {'id': '1', 'author': author, 'content': '4.2', 'message_reference': {'message_id': '100'}},
        {'id': '2', 'author': author, 'content': links[0]},
        {'id': '3', 'author': author, 'content': links[0], 'message_reference': {'message_id': '200'}},
        {'id': '4', 'author': author, 'content': ' '.join(links)},
        {'id': '5', 'author': author, 'content': links[0] + 'a'},
        {'id': '6', 'author': author, 'content': 'claude ' + links[0]},
        {'id': '7', 'author': {'id': '5', 'username': 'Ignored_User'}, 'content': links[0]},
        {'id': '8', 'author': author, 'content': '4.2'},
    ]
    assert [(r['id'], r['key']) for r in worker.matches(messages, records)] == [('1', a), ('2', a)]
