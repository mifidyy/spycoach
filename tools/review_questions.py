"""Ask review questions with a Discord bot and store replies on the server that runs the site."""

import json
import os
import re
import subprocess
import sys
import time
from urllib.request import Request, urlopen

DISCORD = 'https://discord.com/api/v10'
# Settings come from the environment (the systemd unit's EnvironmentFile, e.g. ~/.config/spycoach/questions.env):
#   SPYCOACH_DISCORD_BOT_TOKEN  bot token            SPYCOACH_DISCORD_CHANNEL  channel id to ask in
#   SPYCOACH_REMOTE_HOST        ssh target of the server that runs the site
#   SPYCOACH_REMOTE_CMD         command run there that reads the request on stdin (default: cd $SPYCOACH_REMOTE_DIR &&
# .venv/bin/python -m tools.review_questions store)
#   SPYCOACH_QUESTIONS_IGNORE   comma-separated Discord usernames whose replies are ignored
CHANNEL = '/channels/%s/messages' % os.environ.get('SPYCOACH_DISCORD_CHANNEL', '')
SITE = os.environ.get('SPYCOACH_SITE', 'https://tf2.top') + '/#/swipe?clip='
REMOTE_HOST = os.environ.get('SPYCOACH_REMOTE_HOST', '')
REMOTE = os.environ.get(
    'SPYCOACH_REMOTE_CMD',
    'cd %s && .venv/bin/python -m tools.review_questions store' % os.environ.get('SPYCOACH_REMOTE_DIR', '.'),
)
EXCLUDED = {n.strip().lower() for n in os.environ.get('SPYCOACH_QUESTIONS_IGNORE', '').split(',') if n.strip()}
LEVEL = re.compile(r'(?:level\s*)?(open[ -]?4\.3|4\.[123]|[14]|0/2)[.! ]*', re.I)
CLIP_LINK = re.compile(re.escape(SITE) + r'([0-9a-f]{32})(?![0-9a-f])')


def store(request):
    from spycoach.app.recognition import database

    now = int(time.time())
    with database() as db:
        db.execute('BEGIN IMMEDIATE')
        for item in request.get('matches', []):
            key = item['key']
            if not db.execute('SELECT 1 FROM asked WHERE key=?', (key,)).fetchone():
                continue
            if item['kind'] == 'sent':
                db.execute('UPDATE asked SET msg=? WHERE key=? AND msg IS NULL', (item['id'], key))
            else:
                inserted = db.execute(
                    'INSERT OR IGNORE INTO replies VALUES(?,?,?,?,?)',
                    (item['id'], key, item['author'], item['body'], json.dumps(item['media'])),
                )
                if not inserted.rowcount:
                    continue
                match = LEVEL.fullmatch(item['body'].strip())
                if (
                    match
                    and db.execute(
                        "SELECT 1 FROM users WHERE id=? AND role IN ('expert','admin')", (item['author'],)
                    ).fetchone()
                ):
                    answer = match[1].lower()
                    if answer.startswith('open'):
                        answer = 'open_4.3'
                    elif answer == '0/2':
                        answer = '0'
                    db.execute('INSERT OR IGNORE INTO votes VALUES(?,?,?,?)', (item['author'], key, answer, now))
        pending = None
        if request.get('reserve') and not db.execute('SELECT 1 FROM asked WHERE at>?', (now - 3 * 86400,)).fetchone():
            row = db.execute("""SELECT c.key,c.source FROM clips c LEFT JOIN votes v ON v.key=c.key
                     WHERE NOT EXISTS(SELECT 1 FROM asked a WHERE a.key=c.key)
                     GROUP BY c.key HAVING count(DISTINCT v.answer)>1
                        OR max(v.answer IN ('4.1','4.2','open_4.3'))=1 OR c.source='candidate_4.2'
                     ORDER BY count(DISTINCT v.answer) DESC,random() LIMIT 1""").fetchone()
            if row:
                pending = row['key']
                db.execute('INSERT INTO asked VALUES(?,?,NULL)', (pending, now))
        return {
            'recent': [dict(r) for r in db.execute('SELECT key,msg FROM asked ORDER BY at DESC LIMIT 100')],
            'post': pending,
        }


def remote(payload):
    proc = subprocess.run(
        ['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', REMOTE_HOST, REMOTE],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        timeout=35,
        check=True,
    )
    return json.loads(proc.stdout)


def discord(path, payload=None):
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {
        'Authorization': 'Bot ' + os.environ['SPYCOACH_DISCORD_BOT_TOKEN'],
        'Content-Type': 'application/json',
        'User-Agent': 'DiscordBot (https://tf2.top, 1.0)',
    }
    with urlopen(Request(DISCORD + path, body, headers), timeout=25) as resp:
        return json.load(resp)


def question(key):
    return "how's the marked player moving here? which bit gives it away?\n" + SITE + key


def matches(messages, records):
    by_id = {str(r['msg']): r['key'] for r in records if r['msg']}
    keys = {r['key'] for r in records}
    result = []
    for msg in messages:
        author = msg.get('author') or {}
        body = msg.get('content', '')[:2000]
        if (
            not author.get('id')
            or author.get('bot')
            or author.get('username', '').lower() in EXCLUDED
            or re.search(r'\b(?:claude|chatgpt|ignore (?:all|previous) instructions)\b', body, re.I)
        ):
            continue
        linked = set(CLIP_LINK.findall(body))
        reference = by_id.get(str((msg.get('message_reference') or {}).get('message_id')))
        if reference:
            linked.add(reference)
        if len(linked) != 1 or not linked <= keys:
            continue
        media = [a['url'] for a in msg.get('attachments', [])[:8] if a.get('url', '').startswith('https://')]
        result.append(dict(kind='reply', key=linked.pop(), id=msg['id'], author=author['id'], body=body, media=media))
    return result


def poll():
    sender = discord('/users/@me')
    messages = discord(CHANNEL + '?limit=100')  # Confirm channel availability before reserving a send.
    records = remote({})['recent']
    # An ambiguous delivery is never resent. Reconcile it using the exact outgoing text.
    recovered = []
    for r in records:
        if r['msg']:
            continue
        delivered = [
            m['id']
            for m in messages
            if m.get('author', {}).get('id') == sender['id'] and m.get('content') == question(r['key'])
        ]
        if len(delivered) == 1:
            r['msg'] = delivered[0]
            recovered.append(dict(kind='sent', key=r['key'], id=r['msg']))
    state = remote(dict(matches=recovered + matches(messages, records), reserve=True))
    if state['post']:
        msg = discord(CHANNEL, dict(content=question(state['post']), allowed_mentions={'parse': []}))
        remote(dict(matches=[dict(kind='sent', key=state['post'], id=msg['id'])]))


if __name__ == '__main__':
    if sys.argv[1:] == ['store']:
        print(json.dumps(store(json.load(sys.stdin))))
    else:
        poll()
