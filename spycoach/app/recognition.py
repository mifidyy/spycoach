"""Persistent clip reviews, Discord identity and recognition credit."""

import base64
import hashlib
import json
import os
import random
import secrets
import sqlite3
import time
from contextlib import contextmanager
from http.cookies import SimpleCookie
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from spycore.paths import DATA, DATA_ROOT

DB = os.environ.get('SPYCOACH_REVIEW_DB', os.path.join(DATA, 'recognition.sqlite'))
CLIENT_ID = os.getenv('DISCORD_CLIENT_ID', '')
CALLBACK = os.getenv('DISCORD_REDIRECT_URI', 'https://tf2.top/auth/callback')
DISCORD_USER_AGENT = 'SpyCoach/2.0 (+https://tf2.top)'
MOVEMENT_ANSWERS = {'0', '1', '1i', '4', '4.1', '4.2', '4.3', 'open_4.3'}
# not_enough_info: the clip shows too little to read (no view of the movement).
# demo_ended: the demo stopped before the encounter finished (the recorder died, left range, disconnected).
# 'unclear' is the old "Can't tell" button: still accepted for stored votes, no longer offered.
OUTCOME_ANSWERS = {'one_sided', 'other_target', 'not_a_fight', 'not_enough_info', 'demo_ended', 'unclear'}
ANSWERS = MOVEMENT_ANSWERS | OUTCOME_ANSWERS
# never confirm a clip: they say nothing about the encounter
NO_VERDICT = ('unclear', 'not_enough_info')
NO_FIGHT_ANSWERS = {'one_sided', 'other_target', 'not_a_fight'}
# SQL filter: no clip that is trashed, on its own or with its whole demo
NOT_TRASHED = (
    " AND c.key NOT IN (SELECT ref FROM trash WHERE scope='clip')"
    " AND c.stem NOT IN (SELECT ref FROM trash WHERE scope='demo')"
)
# badge pictures (third-party, not in git)
EMOTICONS = os.environ.get('SPYCOACH_EMOTICONS', str(DATA_ROOT / 'emoticons'))
EMOTICON_EXT = ('.png', '.gif', '.webp', '.jpg', '.jpeg', '.svg')
# automatic badges by reviews / confirmed reads (name, threshold, emoji, colour); computed from the votes, never stored
MILESTONES = (
    ('reviewed', 1, 'First look', '👀', '#7a8aa6'),
    ('reviewed', 25, 'Apprentice', '🔍', '#4aa391'),
    ('reviewed', 100, 'Regular', '🎯', '#3f8fd6'),
    ('reviewed', 500, 'Veteran', '🛡️', '#9b6bd6'),
    ('reviewed', 2000, 'Legend', '👑', '#e0a22a'),
    ('confirmed', 10, 'Sharp eye', '🦅', '#2fb5a0'),
    ('confirmed', 50, 'Eagle eye', '🦉', '#d6762f'),
    ('confirmed', 200, 'Oracle', '🔮', '#c2367a'),
)
LEVEL3_PATTERNS = {'3', '3j'}
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,name TEXT NOT NULL,role TEXT DEFAULT 'member');
CREATE UNIQUE INDEX IF NOT EXISTS owner ON users(role) WHERE role='admin';
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,who TEXT,expires INTEGER);
CREATE TABLE IF NOT EXISTS states(token TEXT PRIMARY KEY,session TEXT,expires INTEGER,verifier TEXT);
CREATE TABLE IF NOT EXISTS clips(key TEXT PRIMARY KEY,stem TEXT,a INTEGER,b INTEGER,s INTEGER,e INTEGER,subject TEXT,cls INTEGER,source TEXT);
CREATE INDEX IF NOT EXISTS subject ON clips(stem,b,cls,s);
CREATE TABLE IF NOT EXISTS votes(who TEXT,key TEXT,answer TEXT,at INTEGER,PRIMARY KEY(who,key));
CREATE INDEX IF NOT EXISTS clipvotes ON votes(key,answer);
CREATE INDEX IF NOT EXISTS recentvotes ON votes(who,at);
CREATE TABLE IF NOT EXISTS review_notes(
    who TEXT NOT NULL,key TEXT NOT NULL,varies INTEGER NOT NULL,note TEXT NOT NULL,
    PRIMARY KEY(who,key)
);
CREATE TABLE IF NOT EXISTS level3_reads(
    who TEXT NOT NULL,key TEXT NOT NULL,pattern TEXT NOT NULL CHECK (pattern IN ('3','3j')),
    PRIMARY KEY(who,key)
);
CREATE TABLE IF NOT EXISTS review_reveals(
    who TEXT NOT NULL,key TEXT NOT NULL,at REAL NOT NULL,fight INTEGER,level TEXT,
    PRIMARY KEY(who,key)
);
CREATE TABLE IF NOT EXISTS review_cue_flags(
    who TEXT NOT NULL,key TEXT NOT NULL,cue TEXT NOT NULL,label TEXT NOT NULL,block INTEGER NOT NULL,
    PRIMARY KEY(who,key,cue)
);
CREATE TABLE IF NOT EXISTS issued(who TEXT,key TEXT,at INTEGER,PRIMARY KEY(who,key));
CREATE TABLE IF NOT EXISTS asked(key TEXT PRIMARY KEY,at INTEGER,msg TEXT);
CREATE TABLE IF NOT EXISTS replies(id TEXT PRIMARY KEY,key TEXT,author_id TEXT,body TEXT,attachments TEXT);
CREATE TABLE IF NOT EXISTS badges(
    who TEXT NOT NULL,slug TEXT NOT NULL,label TEXT NOT NULL,icon TEXT NOT NULL DEFAULT '',image TEXT NOT NULL DEFAULT '',
    by TEXT NOT NULL DEFAULT '',at INTEGER NOT NULL,PRIMARY KEY(who,slug)
);
CREATE TABLE IF NOT EXISTS trash(scope TEXT NOT NULL CHECK (scope IN ('clip','demo')),ref TEXT NOT NULL,who TEXT NOT NULL,at INTEGER NOT NULL,PRIMARY KEY(scope,ref));
CREATE TABLE IF NOT EXISTS avatars(who TEXT PRIMARY KEY,hash TEXT NOT NULL);
DROP VIEW IF EXISTS confirmed;
CREATE VIEW confirmed AS SELECT key,min(answer) answer FROM votes
 JOIN users ON users.id=votes.who WHERE role='expert' AND answer NOT IN ('unclear','not_enough_info')
 GROUP BY key HAVING count(DISTINCT answer)=1;
"""
_ready = set()


@contextmanager
def database():
    db = sqlite3.connect(DB, timeout=20)
    db.row_factory = sqlite3.Row
    try:
        if DB not in _ready:
            db.executescript(SCHEMA)
            _ready.add(DB)
        with db:
            yield db
    finally:
        db.close()


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def cookie(handler, key):
    jar = SimpleCookie()
    jar.load(handler.headers.get('Cookie', ''))
    return jar[key].value if key in jar else ''


def session(db, handler):
    return db.execute(
        'SELECT users.* FROM sessions JOIN users ON who=id WHERE token=? AND expires>?',
        (digest(cookie(handler, 'review_session')), time.time()),
    ).fetchone()


def new_session(db, handler, who):
    token = secrets.token_urlsafe(32)
    db.execute(
        'DELETE FROM sessions WHERE expires<? OR token=?', (time.time(), digest(cookie(handler, 'review_session')))
    )
    db.execute('INSERT INTO sessions VALUES(?,?,?)', (digest(token), who, time.time() + 2592000))
    secure = '; Secure' if handler.headers.get('Host', '').split(':')[0] not in ('localhost', '127.0.0.1') else ''
    handler.review_cookie = f'review_session={token}; HttpOnly; SameSite=Lax; Path=/; Max-Age=2592000{secure}'


def account(db, handler):
    user = session(db, handler)
    if user is None:
        who = 'guest-' + secrets.token_hex(16)
        db.execute('INSERT INTO users(id,name) VALUES(?,?)', (who, 'Guest'))
        new_session(db, handler, who)
        user = db.execute('SELECT * FROM users WHERE id=?', (who,)).fetchone()
    guest = user['id'].startswith('guest-')
    return dict(
        name=user['name'],
        role=user['role'],
        guest=guest,
        login=bool(CLIENT_ID),
        id=None if guest else user['id'],
        avatar='' if guest else avatar_url(who_avatar(db, user['id']), user['id']),
    )


def who_avatar(db, who):
    row = db.execute('SELECT hash FROM avatars WHERE who=?', (who,)).fetchone()
    return row[0] if row else ''


def avatar_url(avatar, who):
    """Discord CDN picture of a signed-in user, or '' (the page then draws an initial)."""
    if not avatar or not str(who).isdigit() or not all(char.isalnum() or char == '_' for char in avatar):
        return ''
    return f'https://cdn.discordapp.com/avatars/{who}/{avatar}.{"gif" if avatar.startswith("a_") else "png"}?size=64'


def login_return(value):
    # Only accept a local hash route. OAuth state carries the destination across Discord.
    return value if value.startswith('/#/') and not any(char in value for char in '\r\n') else '/#/account'


def discord_login(handler, db, query, callback):
    args = dict(client_id=CLIENT_ID, redirect_uri=CALLBACK)
    if not callback:
        if session(db, handler) is None:
            raise ValueError('open Swipe before signing in')
        dest = login_return(query.get('return', [''])[0])
        state = secrets.token_urlsafe(32) + (('.' + dest) if dest != '/#/account' else '')
        db.execute('DELETE FROM states WHERE expires<?', (time.time(),))
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        args.update(code_challenge_method='S256', code_challenge=challenge)
        db.execute(
            'INSERT INTO states VALUES(?,?,?,?)',
            (digest(state), digest(cookie(handler, 'review_session')), time.time() + 600, verifier),
        )
        return 'https://discord.com/oauth2/authorize?' + urlencode(
            dict(args, response_type='code', scope='identify', state=state)
        )
    raw_state = query.get('state', [''])[0]
    state = digest(raw_state)
    with db:
        valid = db.execute(
            'DELETE FROM states WHERE token=? AND session=? AND expires>? RETURNING verifier',
            (state, digest(cookie(handler, 'review_session')), time.time()),
        ).fetchone()
    if not valid:
        raise ValueError('sign-in expired')
    args.update(code=query.get('code', [''])[0], code_verifier=valid['verifier'], grant_type='authorization_code')
    token_request = Request(
        'https://discord.com/api/oauth2/token',
        urlencode(args).encode(),
        headers={
            'Content-Type': 'application/x-www-form-urlencoded',
            'User-Agent': DISCORD_USER_AGENT,
        },
    )
    with urlopen(token_request, timeout=12) as resp:
        token = json.load(resp)['access_token']
    profile_request = Request(
        'https://discord.com/api/v10/users/@me',
        headers={
            'Authorization': 'Bearer ' + token,
            'User-Agent': DISCORD_USER_AGENT,
        },
    )
    with urlopen(profile_request, timeout=12) as resp:
        profile = json.load(resp)
    who, name, avatar = profile['id'], profile['username'], profile.get('avatar') or ''
    db.execute('INSERT INTO users(id,name) VALUES(?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name', (who, name))
    db.execute('INSERT INTO avatars VALUES(?,?) ON CONFLICT(who) DO UPDATE SET hash=excluded.hash', (who, avatar))
    owner = os.getenv('SPYCOACH_ADMIN_DISCORD_ID')
    if owner and who == owner and not db.execute("SELECT 1 FROM users WHERE role='admin'").fetchone():
        db.execute("UPDATE users SET role='admin' WHERE id=?", (who,))
    guest = session(db, handler)
    if guest and guest['id'].startswith('guest-'):
        guest_id = guest['id']
        db.execute(
            '''INSERT INTO review_notes
                      SELECT ?,n.key,n.varies,n.note FROM review_notes n WHERE n.who=?
                      AND NOT EXISTS(SELECT 1 FROM votes v WHERE v.who=? AND v.key=n.key)''',
            (who, guest_id, who),
        )
        db.execute(
            '''INSERT INTO level3_reads
                      SELECT ?,p.key,p.pattern FROM level3_reads p WHERE p.who=?
                      AND NOT EXISTS(SELECT 1 FROM votes v WHERE v.who=? AND v.key=p.key)''',
            (who, guest_id, who),
        )
        db.execute('INSERT OR IGNORE INTO votes SELECT ?,key,answer,at FROM votes WHERE who=?', (who, guest_id))
        db.execute('DELETE FROM review_notes WHERE who=?', (guest_id,))
        db.execute('DELETE FROM level3_reads WHERE who=?', (guest_id,))
        db.execute('DELETE FROM votes WHERE who=?', (guest_id,))
    new_session(db, handler, who)
    return login_return(raw_state.partition('.')[2])


def can_trash(role):
    return role in ('expert', 'admin')


def trash(db, who, role, scope, ref, restore=False):
    """Experts and the admin take bad data out of the queue for everybody (a clip, or every clip of a demo);
    it can be restored."""
    if not can_trash(role):
        raise ValueError('experts only')
    if scope not in ('clip', 'demo') or not isinstance(ref, str) or not 0 < len(ref) < 200:
        raise ValueError('nothing to trash')
    if scope == 'demo' and role != 'admin':
        raise ValueError('only the admin can trash a whole demo')
    if restore:
        return bool(db.execute('DELETE FROM trash WHERE scope=? AND ref=?', (scope, ref)).rowcount)
    db.execute('INSERT OR IGNORE INTO trash VALUES(?,?,?,?)', (scope, ref, who, time.time()))
    return True


def trashed(db):
    return [
        dict(row)
        for row in db.execute('''SELECT t.scope,t.ref,coalesce(u.name,'?') name,t.at,c.stem FROM trash t
        LEFT JOIN users u ON u.id=t.who LEFT JOIN clips c ON t.scope='clip' AND c.key=t.ref ORDER BY t.at DESC LIMIT 100''')
    ]


def allowed(db, handler):
    user = session(db, handler)
    return bool(user and user['role'] in ('expert', 'admin'))


def vote(db, who, key, answer, *, note='', varies=False, level3=None):
    if not isinstance(key, str) or not isinstance(answer, str) or answer not in ANSWERS:
        raise ValueError('choose a movement or an encounter answer')
    if not isinstance(note, str) or len(note) > 500 or not isinstance(varies, bool):
        raise ValueError('use a note of up to 500 characters')
    if level3 is not None and (
        not isinstance(level3, str) or level3 not in LEVEL3_PATTERNS or answer not in MOVEMENT_ANSWERS
    ):
        raise ValueError('add level 3 to a movement answer')
    db.execute('BEGIN IMMEDIATE')
    existing = db.execute('SELECT answer FROM votes WHERE who=? AND key=?', (who, key)).fetchone()
    if existing:
        if existing[0] != answer:
            raise ValueError('this encounter already has your answer')
        return None
    now = time.time()
    issued = db.execute('SELECT at FROM issued WHERE who=? AND key=?', (who, key)).fetchone()
    if not issued or now - issued[0] < 1.5:
        raise ValueError('watch the encounter first')
    if db.execute('SELECT count(*) FROM votes WHERE who=? AND at>?', (who, now - 60)).fetchone()[0] >= 20:
        raise ValueError('take a short break and retry')
    db.execute('INSERT INTO votes VALUES(?,?,?,?)', (who, key, answer, now))
    if level3 is not None:
        db.execute('INSERT INTO level3_reads VALUES(?,?,?)', (who, key, level3))
    # Notes describe the reviewer's observations. The encounter label stays in votes.answer.
    store_note(db, who, key, note, varies)
    return now


def store_note(db, who, key, note, varies):
    note = note.strip()
    if note or varies:
        db.execute('INSERT OR REPLACE INTO review_notes VALUES(?,?,?,?)', (who, key, varies, note))
    else:
        db.execute('DELETE FROM review_notes WHERE who=? AND key=?', (who, key))


def player_examples(db, sid):
    """Independent blind movement reads. Keep disagreements and outcome votes out of the library."""
    rows = db.execute(
        '''
        SELECT c.key,c.stem,c.a,c.b,c.s,c.e,c.cls,v.answer,pat.pattern
        FROM clips c JOIN votes v USING(key) JOIN users u ON u.id=v.who
        LEFT JOIN review_reveals rev ON rev.key=v.key AND rev.who=v.who
        LEFT JOIN level3_reads pat ON pat.key=v.key AND pat.who=v.who
        WHERE c.subject=? AND u.role='expert' AND (rev.at IS NULL OR rev.at>=v.at)
    '''
        + NOT_TRASHED
        + ' ORDER BY c.stem DESC,c.s,c.key',
        (sid,),
    )
    clips = {}
    for row in rows:
        record = dict(row)
        clip = clips.setdefault(
            record['key'],
            {field: record[field] for field in ('stem', 'a', 'b', 's', 'e', 'cls')}
            | dict(answers=set(), patterns=set()),
        )
        if record['answer'] not in NO_VERDICT:
            clip['answers'].add(record['answer'])
        if record['pattern']:
            clip['patterns'].add(record['pattern'])
    examples = []
    for clip in clips.values():
        answers = clip.pop('answers')
        patterns = clip.pop('patterns')
        if len(answers) == 1 and answers <= MOVEMENT_ANSWERS:
            examples.append(
                dict(clip, level=answers.pop(), pattern=next(iter(patterns)) if len(patterns) == 1 else None)
            )
    return examples


def review_context(db, who, key, read):
    """Record first exposure to the detector so edited answers can be kept out of blind training."""
    db.execute(
        'INSERT OR IGNORE INTO review_reveals VALUES(?,?,?,?,?)', (who, key, time.time(), read['fight'], read['level'])
    )
    note = db.execute('SELECT note,varies FROM review_notes WHERE who=? AND key=?', (who, key)).fetchone()
    flags = [row[0] for row in db.execute('SELECT cue FROM review_cue_flags WHERE who=? AND key=?', (who, key))]
    return dict(note=note['note'] if note else '', flagged=flags)


def save_review_note(db, who, key, note, cue=None, flagged=True):
    if not isinstance(note, str) or len(note) > 500 or type(flagged) is not bool:
        raise ValueError('Notes can be up to 500 characters.')
    db.execute('BEGIN IMMEDIATE')
    if not db.execute('SELECT 1 FROM votes WHERE who=? AND key=?', (who, key)).fetchone():
        raise ValueError('Save an answer for this encounter first.')
    previous = db.execute('SELECT varies FROM review_notes WHERE who=? AND key=?', (who, key)).fetchone()
    store_note(db, who, key, note, previous[0] if previous else False)
    if cue and flagged:
        db.execute(
            'INSERT OR IGNORE INTO review_cue_flags VALUES(?,?,?,?,?)', (who, key, cue['id'], cue['label'], cue['at'])
        )
    elif cue:
        db.execute('DELETE FROM review_cue_flags WHERE who=? AND key=? AND cue=?', (who, key, cue['id']))


def history(db, who, before=None):
    query = '''SELECT v.key,v.answer,v.at,c.stem,c.subject,n.note,n.varies,p.pattern
             FROM votes v LEFT JOIN clips c ON c.key=v.key
             LEFT JOIN review_notes n ON n.who=v.who AND n.key=v.key
             LEFT JOIN level3_reads p ON p.who=v.who AND p.key=v.key
             WHERE v.who=?'''
    params = [who]
    if before:
        timestamp, _, key = before.partition(':')
        at = float(timestamp)
        if not 0 <= at < 1e12 or not key:
            raise ValueError('invalid history cursor')
        query += ' AND (v.at,v.key)<(?,?)'
        params.extend((at, key))
    rows = db.execute(query + ' ORDER BY v.at DESC,v.key DESC LIMIT 51', params).fetchall()
    cursor = f"{rows[49]['at']}:{rows[49]['key']}" if len(rows) > 50 else None
    return dict(items=[dict(row) for row in rows[:50]], next=cursor)


def undo(db, who, key, at=None):
    """Take back your own answer. `at` (the time the answer was saved) guards against undoing a newer one;
    without it the current answer goes."""
    if not isinstance(key, str) or (at is not None and (type(at) not in (int, float) or not 0 <= at < 1e12)):
        raise ValueError('invalid submission')
    db.execute('BEGIN IMMEDIATE')
    if not db.execute(
        'DELETE FROM votes WHERE who=? AND key=?' + ('' if at is None else ' AND at=?'),
        (who, key) + (() if at is None else (at,)),
    ).rowcount:
        return False
    db.execute('DELETE FROM review_notes WHERE who=? AND key=?', (who, key))
    db.execute('DELETE FROM level3_reads WHERE who=? AND key=?', (who, key))
    db.execute('DELETE FROM review_cue_flags WHERE who=? AND key=?', (who, key))
    return True


def emoticons():
    try:
        return sorted(
            name for name in os.listdir(EMOTICONS) if name.lower().endswith(EMOTICON_EXT) and not name.startswith('.')
        )
    except OSError:
        return []


def give_expert_badge(db, who):
    """Experts get one picture from the emoticons folder, chosen once at random and then kept
    (a re-grant keeps the same one)."""
    pictures = emoticons()
    have = db.execute("SELECT image FROM badges WHERE who=? AND slug='expert'", (who,)).fetchone()
    # a stand-in badge (no picture yet) is upgraded as soon as the folder has pictures
    if have and (have[0] or not pictures):
        return
    image = random.choice(pictures) if pictures else ''
    db.execute(
        "INSERT OR REPLACE INTO badges VALUES(?,'expert','Expert',?,?,'',?)",
        (who, '' if image else '🗡️', image, time.time()),
    )


def sync_expert_badges(db):
    # the admin is not an expert (their reads carry no extra weight): no expert badge either
    db.execute("DELETE FROM badges WHERE slug='expert' AND who IN (SELECT id FROM users WHERE role='admin')")
    for row in db.execute(
        "SELECT id FROM users WHERE role='expert' AND id NOT LIKE 'guest-%'"
        " AND id NOT IN (SELECT who FROM badges WHERE slug='expert' AND (image!='' OR ?))",
        (not emoticons(),),
    ).fetchall():
        give_expert_badge(db, row['id'])


def set_role(db, who, role):
    changed = db.execute("UPDATE users SET role=? WHERE id=? AND role!='admin'", (role, who)).rowcount
    if changed and role == 'expert':
        give_expert_badge(db, who)
    return bool(changed)


def assign_badge(db, admin, who, label, icon='', image=''):
    """Custom badge from the admin: a short name plus an emoji or one of the emoticon pictures."""
    if not isinstance(label, str) or not 1 <= len(label.strip()) <= 24:
        raise ValueError('name the badge in up to 24 characters')
    if not isinstance(icon, str) or len(icon) > 8 or not isinstance(image, str):
        raise ValueError('use one emoji or an emoticon')
    if image and image not in emoticons():
        raise ValueError('unknown emoticon')
    if not db.execute("SELECT 1 FROM users WHERE id=? AND id NOT LIKE 'guest-%'", (who,)).fetchone():
        raise ValueError('unknown member')
    label = label.strip()
    slug = 'custom-' + hashlib.sha1(label.lower().encode()).hexdigest()[:10]
    db.execute(
        'INSERT OR REPLACE INTO badges VALUES(?,?,?,?,?,?,?)',
        (who, slug, label, icon.strip() or ('' if image else '⭐'), image, admin, time.time()),
    )
    return slug


def remove_badge(db, who, slug):
    if slug == 'expert':
        raise ValueError('the expert badge follows the expert role')
    return bool(db.execute('DELETE FROM badges WHERE who=? AND slug=?', (who, slug)).rowcount)


def badge_rows(db, who):
    return [dict(row) for row in db.execute('SELECT slug,label,icon,image FROM badges WHERE who=? ORDER BY at', (who,))]


def milestones(reviewed, confirmed):
    have = {'reviewed': reviewed, 'confirmed': confirmed}
    return [
        dict(slug=f'{kind}-{need}', label=label, icon=icon, color=color, need=need, kind=kind)
        for kind, need, label, icon, color in MILESTONES
        if have[kind] >= need
    ]


SCORED = """FROM votes v JOIN confirmed c ON v.key=c.key AND v.answer=c.answer
    WHERE EXISTS(SELECT 1 FROM votes e JOIN users x ON x.id=e.who
    WHERE e.key=v.key AND e.answer=v.answer AND e.who!=v.who AND x.role='expert')"""


def counts(db, who):
    return (
        db.execute('SELECT count(*) FROM votes WHERE who=?', (who,)).fetchone()[0],
        db.execute('SELECT count(*) ' + SCORED + ' AND v.who=?', (who,)).fetchone()[0],
    )


def review_impact(db, who):
    reviewed, confirmed = counts(db, who)
    rows = db.execute(
        '''
        SELECT v.answer, r.fight, r.level, EXISTS (
            SELECT 1 FROM votes e JOIN users x ON x.id=e.who JOIN confirmed f ON f.key=e.key AND f.answer=e.answer
            WHERE e.key=v.key AND e.answer=v.answer AND e.who!=v.who AND x.role='expert'
        ) supported
        FROM votes v JOIN clips c USING(key) JOIN review_reveals r ON r.who=v.who AND r.key=v.key
        WHERE v.who=?
    '''
        + NOT_TRASHED,
        (who,),
    ).fetchall()
    contested = supported = 0
    for answer, fight, level, verified in rows:
        differs = (answer in NO_FIGHT_ANSWERS and fight) or (
            answer in MOVEMENT_ANSWERS and (not fight or (level is not None and answer != level))
        )
        if differs:
            contested += 1
            supported += verified
    flags = db.execute(
        'SELECT count(*) FROM review_cue_flags f JOIN clips c USING(key) WHERE f.who=?' + NOT_TRASHED, (who,)
    ).fetchone()[0]
    return dict(reviewed=reviewed, confirmed=confirmed, contested=contested, supported=supported, cues_flagged=flags)


def boards(db):
    """Two leaderboards. verified: reads an independent expert confirmed. all: everything reviewed, confirmed or not."""

    def rows(sql):
        out = [dict(row) for row in db.execute(sql)]
        for row in out:
            row['avatar'] = avatar_url(row.pop('av'), row['id'])
            row['badges'] = badge_rows(db, row['id']) + milestones(*counts(db, row['id']))[-1:]
        return out

    verified = rows(
        'SELECT u.id,u.name,coalesce(a.hash,\'\') av,count(*) n FROM (SELECT v.who '
        + SCORED
        + ") s JOIN users u ON u.id=s.who LEFT JOIN avatars a ON a.who=u.id WHERE u.id NOT LIKE 'guest-%'"
        ' GROUP BY u.id ORDER BY n DESC,u.name LIMIT 20'
    )
    everyone = rows(
        "SELECT u.id,u.name,coalesce(a.hash,'') av,count(*) n FROM votes v JOIN users u ON u.id=v.who"
        " LEFT JOIN avatars a ON a.who=u.id WHERE u.id NOT LIKE 'guest-%'"
        " GROUP BY u.id ORDER BY n DESC,u.name LIMIT 20"
    )
    return verified, everyone


def profile(db, who):
    """Public profile of a signed-in reviewer: what they reviewed, how often experts agreed, badges.
    None for guests and unknown ids."""
    user = db.execute("SELECT * FROM users WHERE id=? AND id NOT LIKE 'guest-%'", (who,)).fetchone()
    if not user:
        return None
    reviewed, confirmed = counts(db, who)
    judged = db.execute(
        'SELECT count(*) FROM votes v JOIN confirmed c ON c.key=v.key WHERE v.who=?', (who,)
    ).fetchone()[0]
    first, last = db.execute('SELECT min(at),max(at) FROM votes WHERE who=?', (who,)).fetchone()
    answers = {
        row['answer']: row['n']
        for row in db.execute('SELECT answer,count(*) n FROM votes WHERE who=? GROUP BY answer', (who,))
    }
    days = {row[0] for row in db.execute("SELECT DISTINCT cast(at/86400 as integer) FROM votes WHERE who=?", (who,))}
    streak, day = 0, int(time.time() // 86400)
    # nothing yet today: the streak still counts through yesterday
    if day not in days:
        day -= 1
    while day in days:
        streak += 1
        day -= 1
    today = db.execute("SELECT count(*) FROM votes WHERE who=? AND at>?", (who, time.time() - 86400)).fetchone()[0]
    notes = db.execute('SELECT count(*) FROM review_notes WHERE who=?', (who,)).fetchone()[0]
    rank = db.execute(
        "SELECT count(*)+1 FROM (SELECT who,count(*) n FROM votes WHERE who NOT LIKE 'guest-%' GROUP BY who) WHERE n>?",
        (reviewed,),
    ).fetchone()[0]
    return dict(
        id=user['id'],
        name=user['name'],
        role=user['role'],
        avatar=avatar_url(who_avatar(db, who), who),
        reviewed=reviewed,
        confirmed=confirmed,
        judged=judged,
        agreement=round(confirmed / judged, 3) if judged else None,
        answers=answers,
        notes=notes,
        today=today,
        streak=streak,
        first=first,
        last=last,
        rank=rank if reviewed else None,
        badges=badge_rows(db, who),
        milestones=milestones(reviewed, confirmed),
    )


def stats(db, user):
    # Credit requires an independent trusted read. Conflicting expert reads remain unresolved.
    sync_expert_badges(db)
    verified, everyone = boards(db)
    reviewed, confirmed = counts(db, user['id'])
    out = dict(board=verified, board_all=everyone, reviewed=reviewed, confirmed=confirmed)
    out['impact'] = review_impact(db, user['id'])
    out['expert_labels'] = db.execute(
        "SELECT count(*) FROM confirmed JOIN clips c USING(key) WHERE answer!='demo_ended'" + NOT_TRASHED
    ).fetchone()[0]
    out['notes'] = [
        dict(row)
        for row in db.execute(
            '''SELECT n.key,n.note,n.varies,users.name reviewer
        FROM review_notes n JOIN votes v ON v.who=n.who AND v.key=n.key JOIN users ON users.id=n.who
        WHERE (? OR n.who=?) ORDER BY v.at DESC LIMIT 30''',
            (user['role'] == 'admin', user['id']),
        )
    ]
    if can_trash(user['role']):
        out['trash'] = trashed(db)
    if user['role'] == 'admin':
        out['cue_flags'] = [
            dict(row)
            for row in db.execute('''SELECT f.key,f.label,f.block,n.note,u.name reviewer
            FROM review_cue_flags f JOIN votes v USING(who,key) JOIN users u ON u.id=f.who
            LEFT JOIN review_notes n USING(who,key) ORDER BY v.at DESC LIMIT 30''')
        ]
        out['replies'] = [
            dict(row) for row in db.execute('SELECT key,body,attachments FROM replies ORDER BY id DESC LIMIT 30')
        ]
        out['members'] = [
            dict(id=row['id'], name=row['name'], role=row['role'], badges=badge_rows(db, row['id']))
            for row in db.execute("SELECT id,name,role FROM users WHERE id NOT LIKE 'guest-%' ORDER BY name")
        ]
        out['emoticons'] = emoticons()
    return out
