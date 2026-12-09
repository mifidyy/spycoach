"""SpyCoach local app: `python -m spycoach serve [--port 8765]`.

Everything loads on demand; any demo in the corpus, any player (SteamID or name).

Routes (JSON unless noted):

Public
  - /, /index.html                          the page
  - /static/<file>, /assets/<path>, /jslib/<file>, /emoticons/<file>
  - /play                                   redirect to /#/fight
  - /fastdl/maps/<file>                     the game servers' renamed maps
  - /auth/login, /auth/callback             Discord sign-in
  - /api/fight, /api/fight/stream/<n>       the fight servers
  - /api/demo/<stem>                        demo metadata
  - /api/demo/<stem>/tracks                 player tracks (binary, gzip)
  - /api/map/<name>, /api/mesh/<name>       map geometry (the mesh is binary)
  - /api/weapon/<class file>/<item index>   a weapon's world model (binary)
  - /api/profile/<id>                       a reviewer's public profile

Signed in (review session)
  - /api/account, /api/recognitions
  - /api/review-card, /api/review-history, /api/review-read
  - POST /api/recognize, /api/undo-review, /api/review-note, /api/trash, /api/grant, /api/badge

Reviewers with permission
  - /api/corpus
  - /api/players?q=&limit=&offset=&sort=&lv=
  - /api/player/<sid>?vs=
  - /api/pmoments/<sid>?kind=&cls=
  - /api/fights/<sid>?cls=&vs=&stem=
  - /api/moments/<stem>/<col>, /api/dlevels/<stem>/<col>
  - /api/pair/<stem>/<a>/<b>, /api/intent/<stem>/<a>/<b>
  - /api/options/<stem>/<a>/<b>/<block>, /api/review/<stem>/<a>/<b>/<s0>
  - /api/reaction/<stem>/<a>/<b>/<start>/<end>
  - /api/demolevels/<stem>, /api/session/<stem>
  - /api/cstrafe, /api/textbook, /api/aiinfo, /api/ai/<stem>/<a>/<b>/<block>
  - /api/feedback (GET list, POST add), /api/swipe?n=&skip=
  - /api/inbox (GET list), /api/job/<stem>
  - POST /api/upload/<name>, /api/uploadpart/<name>?id=&i=&n=&size=, /api/ingest/<stem>
"""

import gzip
import json
import os
import random
import struct
import subprocess
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from functools import lru_cache
from urllib.error import HTTPError, URLError

import numpy as np
from cstrafe.levels import CONFIRMED_PROFILES, CONFIRMED_PROFILE_NAMES, confirmed_level
from demo import ptrack
from demo import pairs
from demo import mapgeo
from demo import pstate
from demo.corpus import events_of, CLASS_NAMES
from spycore.paths import DATA, DATA_ROOT, FINDINGS
from spycoach.app import recognition, review_queue

HERE = os.path.dirname(os.path.abspath(__file__))
INBOX = os.path.join(DATA, 'inbox')
# static files that are data, not code (the bot's exported net for /#/fight)
SITE = os.environ.get('SPYCOACH_SITE_DATA', os.path.join(DATA_ROOT, 'site'))
_lock = threading.Lock()


def jload(path, default=None):
    try:
        return json.load(open(path))
    except Exception:  # noqa
        return default


class State:
    def __init__(self):
        self.reload()

    def reload(self):
        self.corpus = jload(os.path.join(DATA, 'corpus.json'), [])
        self.players = jload(os.path.join(DATA, 'players_index.json'), {})
        for sid, confirmed_name in CONFIRMED_PROFILE_NAMES.items():
            player = self.players.get(sid)
            if player and player['name'] != confirmed_name:
                player['aliases'] = [alias for alias in [player['name'], *player['aliases']] if alias != confirmed_name]
                player['name'] = confirmed_name
        links = jload(os.path.join(DATA, 'players_links.json'), {})
        self.h2h, self.sid_demos = links.get('h2h', {}), links.get('sid_demos', {})
        try:
            from cstrafe.profiles import load_table

            self.fights = load_table()
        except Exception as exc:  # noqa
            print('no fight table:', exc)
            import pandas as pd

            self.fights = pd.DataFrame()
        self.corpus_by = {row['stem']: row for row in self.corpus}

        # demo -> every player name in it, so the Demos filter finds a player
        names = {}
        for sid, demo_list in self.sid_demos.items():
            player_name = (self.players.get(sid) or {}).get('name')
            if player_name:
                for entry in demo_list:
                    names.setdefault(entry[0], set()).add(player_name)
        for row in self.corpus:
            row['players'] = ' '.join(sorted(names.get(row['stem'], ())))

        # search index: (sid, lower-case name + aliases, player)
        self.names = []
        for sid, info in self.players.items():
            self.names.append((sid, (info['name'] + ' ' + ' '.join(info['aliases'])).lower(), info))
        self.cstrafe = jload(os.path.join(FINDINGS, 'V3', 'cstrafe.json'), {})
        self.ai = jload(os.path.join(FINDINGS, 'V3', 'ai.json'), {})


STATE = State()


@lru_cache(maxsize=8)
def get_pt(stem):
    return ptrack.PT(stem)


def is_spy_duel(tracks, a, b, start):
    if not (0 <= start < len(tracks.grid) and 0 <= min(a, b) and max(a, b) < len(tracks.cols)):
        return False
    return bool((tracks.A['cls'][start, [a, b]] == 8).all())


@lru_cache(maxsize=32768)
def is_spy_mge(stem, a, b, start):
    map_name = STATE.corpus_by.get(stem, {}).get('map') or ''
    return map_name.lower().startswith(('mge_', 'tr_spy_')) and is_spy_duel(get_pt(stem), a, b, start)


@lru_cache(maxsize=96)
def _class_grid(stem):
    """Only the class array of a demo (the queue asks about thousands of clips; loading whole tracks for each
    would thrash get_pt's cache)."""
    with np.load(os.path.join(ptrack.OUT, stem + '.npz')) as npz:
        return npz['cls']


@lru_cache(maxsize=32768)
def is_spy_duel_clip(stem, a, b, start):
    try:
        classes = _class_grid(stem)
        return bool(
            0 <= start < len(classes)
            and max(a, b) < classes.shape[1]
            and classes[start, a] == 8
            and classes[start, b] == 8
        )
    except Exception:  # noqa: a demo that will not load is not a spy duel, the clip route reports it
        return False


@lru_cache(maxsize=32768)
def involves_spy_clip(stem, a, b, start, end):
    """The player being READ (b) is a spy at any block of the clip. Who he fights (a) does not matter.
    Class data is the REAL class, so a spy disguised as a scout counts too (reading him means recognising a spy).
    A demo that will not load counts as spy: when in doubt the clip stays out of the filtered queue."""
    try:
        classes = _class_grid(stem)
        if b >= classes.shape[1]:
            return True
        return bool((classes[max(0, start) : end + 1, b] == 8).any())
    except Exception:  # noqa
        return True


# a Swipe clip is shown for at least this long
# (stored clips are 3-8 s; extended when served so their keys and votes stay)
CLIP_S = 15.0


@lru_cache(maxsize=96)
def _alive_grid(stem):
    """(blocks x players) bool: the player is alive (dead players have no position in the track store)"""
    with np.load(os.path.join(ptrack.OUT, stem + '.npz')) as npz:
        return np.isfinite(npz['x'])


def clip_end(card):
    """Last block of the clip as served: CLIP_S seconds after its start, but it ends at the first respawn of either
    player after a REAL death (a kill event) inside the clip, even when the full length is not there yet.
    Tracks also have short gaps with no position that are not deaths, so the death comes from the events and the
    respawn is the first block after it where he is alive for 4 blocks in a row.
    (The viewer still stops the clip on its own when the demo ends.)"""
    try:
        tracks = get_pt(card['stem'])
        n_blocks, start = len(tracks.grid), card['s']
        end = int(min(n_blocks - 1, max(card['e'], start + round(CLIP_S / tracks.block_s))))
        alive = _alive_grid(card['stem'])
        t_lo, step = tracks.meta['t_lo'], tracks.meta['block']
        first_respawn = end
        for event in get_events(card['stem']):
            if event['type'] != 'death' or event['vic'] not in (card['a'], card['b']):
                continue
            death_block = int(round((event['tick'] - t_lo) / step))
            if not start <= death_block <= end:
                continue
            victim_alive = alive[:, event['vic']]
            for block in range(death_block + 1, min(end, n_blocks - 4) + 1):
                if victim_alive[block : block + 4].all():
                    first_respawn = min(first_respawn, block)
                    break
        return int(max(start + round(3 / tracks.block_s), first_respawn)) if first_respawn < end else end
    except Exception:  # noqa
        return card['e']


@lru_cache(maxsize=256)
def swipe_evidence(stem, a, b, start, end):
    from cstrafe.engage import OUT as engage_out
    from . import review_evidence

    tracks = get_pt(stem)
    fights = jload(os.path.join(engage_out, stem + '.json'), {}).get('fights', [])
    read = review_evidence.prediction(fights, a, b, start, end + 1, tracks.block_s)
    map_name = tracks.meta['map']
    cues = review_evidence.movement_cues(
        tracks, a, b, start, end + 1, mapgeo.geo(map_name) if map_name else None, get_pstate(stem)
    )
    return dict(read=read, cues=cues)


def evidence_for_card(card):
    return swipe_evidence(card['stem'], card['a'], card['b'], card['s'], clip_end(card))


# share of spy v spy clips that pass the automatic queue (direct links always work)
SPY_DUEL_RATE = 0.12


@lru_cache(maxsize=4096)
def map_blacklisted(stem):
    from demo.blacklist import blocked

    return blocked(STATE.corpus_by.get(stem, {}).get('map'))


def swipe_filter(no_spy=False, players=()):
    """defer(clip): maps on the blacklist never; the same player is not shown on a different class than the one
    already shown this session (players = ['subject:cls', ...]); no_spy: every clip whose READ player is a spy is
    hidden, else spy v spy is rare."""
    shown = {}
    for entry in players:
        subject, _, cls = entry.partition(':')
        if subject and cls.isdigit():
            shown.setdefault(subject, set()).add(int(cls))

    def defer(card):
        if map_blacklisted(card['stem']):
            return True
        if confirmed_level(card['subject'], card['cls']):
            return True
        if card['subject'] and shown.get(card['subject']) and int(card['cls']) not in shown[card['subject']]:
            return True
        if no_spy:
            return involves_spy_clip(card['stem'], card['a'], card['b'], card['s'], card['e'])
        return swipe_defer(card)

    return defer


def swipe_defer(card):
    """Spy v spy duels are rarer: each one passes with probability SPY_DUEL_RATE (spy duels on MGE / spy training
    maps count as well)."""
    return is_spy_duel_clip(card['stem'], card['a'], card['b'], card['s']) and random.random() >= SPY_DUEL_RATE


def swipe_group_ok(first, other):
    """A card group is one player on one class, all spy duels or none (so a lone duel is not stripped of the
    player's other encounters)."""
    if map_blacklisted(other['stem']) or other['cls'] != first['cls'] or other['subject'] != first['subject']:
        return False
    return is_spy_duel_clip(first['stem'], first['a'], first['b'], first['s']) == is_spy_duel_clip(
        other['stem'], other['a'], other['b'], other['s']
    )


@lru_cache(maxsize=8)
def get_pstate(stem):
    """Player state per block (demo/pstate.py): weapon, cloak, disguise, Dead Ringer, hand raised;
    known = 0 everywhere when the demo has no pstate.bin"""
    return pstate.blocks(get_pt(stem))


@lru_cache(maxsize=8)
def get_events(stem):
    return events_of(stem, get_pt(stem))


def demo_meta(stem):
    tracks = get_pt(stem)
    all_events = get_events(stem)
    t_lo, step = tracks.meta['t_lo'], tracks.meta['block']

    def block_of(tick):
        return int(round((tick - t_lo) / step))

    cols = [
        dict(
            i=i,
            name=player['name'],
            sid=player['sid'],
            cls=player['cls'],
            team=player['team'],
            recorder=player['recorder'],
            ent=player['ent'],
            alive_s=round(player['n_alive'] * tracks.block_s, 1),
        )
        for i, player in enumerate(tracks.cols)
    ]
    events = []
    for event in all_events:
        if event['type'] == 'death' or (event['type'] == 'hurt' and event['wid'] == 7):
            events.append(
                dict(
                    b=block_of(event['tick']),
                    t=event['type'],
                    a=event['att'],
                    v=event['vic'],
                    w=event['w'] or ('knife' if event['wid'] == 7 else ''),
                    stab=event['stab'],
                    kill=event['kill'],
                    dmg=event['dmg'],
                )
            )
    swings = []
    if tracks.rec is not None:
        for swing in pairs.swings(tracks, all_events):
            swings.append(dict(b=swing['block'], tgt=swing['target'], r=round(swing['range']), res=swing['result']))

    # attack presses of the recorder (knife cooldown in the HUD): only those made with the knife out,
    # when the weapon is known
    presses, knife_known = [], False
    if tracks.rec is not None:
        player_state = get_pstate(stem)
        recorder = tracks.rec
        for block in sorted({block_of(int(tick)) for tick in tracks.press_ticks}):
            if 0 <= block < len(tracks.grid) and player_state['wknown'][block, recorder] > 0:
                knife_known = True
                if player_state['knife'][block, recorder] > 0:
                    presses.append(block)
            elif not (0 <= block < len(tracks.grid) and player_state['known'][block, recorder] > 0):
                presses.append(block)
    for event in all_events:
        if event['type'] == 'feign':
            events.append(
                dict(
                    b=block_of(event['tick']),
                    t='feign',
                    a=event['att'],
                    v=event['vic'],
                    w=event['w'] or '',
                    stab=0,
                    kill=0,
                    dmg=0,
                )
            )
    return dict(
        stem=stem,
        map=tracks.meta['map'],
        n=int(len(tracks.grid)),
        block_s=tracks.block_s,
        presses=presses,
        knife_known=knife_known,
        pstate=bool(pstate.available(stem)),
        tick_s=tracks.meta['tick_s'],
        t_lo=t_lo,
        rec=tracks.rec,
        cols=cols,
        events=events,
        swings=swings,
        key_agree=tracks.meta['key_agree_distinguishable'],
        extra=tracks.meta.get('extra'),
        dur_s=round(len(tracks.grid) * tracks.block_s, 1),
        corpus=STATE.corpus_by.get(stem, {}),
    )


NAN16 = -32768


def tracks_bytes(stem):
    """Binary track store for the viewer: a little-endian uint32 header length, a JSON header
    (n blocks, m players, fields = [(name, dtype)], scales), then each field's (n x m) array in order."""
    tracks = get_pt(stem)
    arrays = tracks.A
    n_blocks, n_players = arrays['x'].shape

    def quantize(values, scale=1.0, dtype=np.int16, nan_value=NAN16):
        scaled = np.where(np.isfinite(values), np.rint(values * scale), nan_value)
        return scaled.astype(dtype)

    def quantize_yaw(yaw):
        wrapped = np.where(np.isfinite(yaw), ((yaw + 180) % 360) - 180, np.nan)
        return quantize(wrapped, 50.0)

    fields = [
        ('x', quantize(arrays['x'])),
        ('y', quantize(arrays['y'])),
        ('z', quantize(arrays['z'])),
        ('yaw', quantize_yaw(arrays['yaw'])),
        ('pitch', quantize(arrays['pitch'], 100.0)),
        ('hp', quantize(arrays['hp'])),
        ('cls', quantize(arrays['cls'], 1, np.int8, -128)),
        ('kf', quantize(arrays['kf'], 1, np.int8, -128)),
        ('ks', quantize(arrays['ks'], 1, np.int8, -128)),
        ('rkf', quantize(arrays['rkf'], 1, np.int8, -128)),
        ('rks', quantize(arrays['rks'], 1, np.int8, -128)),
        ('atk', quantize(arrays['atk'], 1, np.int8, -128)),
    ]
    # player state (demo/pstate.py), one int8 bit field + disguise class; -128 = unknown
    # st bits: 1 knife out, 2 other melee, 4 gun/other weapon, 8 cloaked, 16 disguised,
    #          32 Dead Ringer fake death, 64 hand raised (backstab possible)
    player_state = get_pstate(stem)
    state_bits = (
        (player_state['knife'] > 0) * 1
        + ((player_state['melee'] > 0) & (player_state['knife'] == 0)) * 2
        + ((player_state['wknown'] > 0) & (player_state['melee'] == 0)) * 4
        + (player_state['cloaked'] > 0) * 8
        + (player_state['disguised'] > 0) * 16
        + (player_state['feign'] > 0) * 32
        + (player_state['backstab'] > 0) * 64
    ).astype(np.int8)
    state_bits = np.where(player_state['known'] > 0, state_bits, -128).astype(np.int8)
    # chg (Demoknight, TODO 5): 1 shield equipped, 2 charging; charge meter 0..100 in 'cm'
    charge_bits = ((player_state['shield'] > 0) * 1 + (player_state['charging'] > 0) * 2).astype(np.int8)
    fields += [
        ('st', state_bits),
        ('dcls', np.where(player_state['known'] > 0, player_state['dclass'], -128).astype(np.int8)),
        ('chg', np.where(player_state['known'] > 0, charge_bits, -128).astype(np.int8)),
        ('cm', np.where(player_state['known'] > 0, np.clip(player_state['charge'], 0, 100), -128).astype(np.int8)),
        # wd: active weapon item index (tools/items.py), -1 unknown
        (
            'wd',
            np.where(
                (player_state['known'] > 0) & (player_state['wdef'] > 0) & (player_state['wdef'] < 32767),
                player_state['wdef'],
                -1,
            ).astype(np.int16),
        ),
    ]
    header = json.dumps(
        dict(
            n=n_blocks,
            m=n_players,
            fields=[(name, str(array.dtype)) for name, array in fields],
            yaw_scale=50,
            pitch_scale=100,
        )
    ).encode()
    body = b''.join(np.ascontiguousarray(array).tobytes() for _, array in fields)
    return struct.pack('<I', len(header)) + header + body


def pair_series(stem, a, b):
    tracks = get_pt(stem)
    pair = pairs.pair(tracks, a, b)
    geometry = mapgeo.geo(tracks.meta['map'])
    out = {}
    for key in ['d', 'dz', 'rear_a', 'rear_b', 'aim_a', 'aim_b', 'vr_a', 'vt_a', 'vr_b', 'vt_b',
                'speed_a', 'speed_b', 'orb', 'vfwd_b', 'vside_b', 'vfwd_a', 'vside_a']:  # fmt: skip
        out[key] = [None if not np.isfinite(value) else round(float(value), 1) for value in pair[key]]
    if geometry is not None:
        for name, col in (('wall_a', a), ('wall_b', b)):
            wall = geometry.wall_dist(tracks.A['x'][:, col], tracks.A['y'][:, col], tracks.A['z'][:, col], 300.0)
            out[name] = [None if not np.isfinite(value) else round(float(value)) for value in wall]
    return out


def leveled_sids():
    """players who can have a level at all (a fight or an encounter with a recorder)"""
    sids = set(CONFIRMED_PROFILES)
    if STATE.fights is not None and len(STATE.fights):
        sids |= set(STATE.fights.a_sid.dropna().astype(str))
    encounters = dlevels_index()
    if encounters is not None and len(encounters):
        sids |= set(encounters.sid.dropna().astype(str))
    return sids


def lv_match(level, want):
    """Level filter of the player list: 'any' = has a level; '1' also matches 1 inside and 3/1;
    '4' also 4.1 and 3/4; 'multiple'; or an exact code"""
    if not level:
        return False
    if want == 'any':
        return True
    codes = (level.get('alt') or []) if level['code'] == 'multiple' else [level['code']]
    if want == 'multiple':
        return level['code'] == 'multiple'
    family = {
        '1': ('1', '1i', '3/1'),
        '4': ('4', '4.1', '3/4'),
        '3': ('3', '3/1', '3/4'),
        '0': ('0',),
    }.get(want, (want,))
    return any(code in family or (code == '3/4.1/4.3' and want in ('3', '4', '4.1', '4.3')) for code in codes)


def search_players(query, limit=60, offset=0, sort='hours', level_filter=''):
    """All players, paged. query = name / old name / SteamID64 / [U:1:n] / profile URL;
    sort = hours | kills | demos | name; level_filter = level filter (lv_match)"""
    query = query.strip().lower()
    if query:
        sid = query
        if query.startswith('[u:1:'):
            try:
                sid = str(int(query[5:-1]) + ptrack.STEAM_BASE)
            except Exception:  # noqa
                pass
        if 'steamcommunity.com/profiles/' in query:
            sid = query.rstrip('/').split('/')[-1]
        if sid in STATE.players:
            return dict(total=1, items=[brief(STATE.players[sid])])
        rows = [player for _, search_text, player in STATE.names if query in search_text]
    else:
        rows = list(STATE.players.values())
    if level_filter:
        leveled = leveled_sids()
        rows = [
            player
            for player in rows
            if player['sid'] in leveled and lv_match(verdict(player['sid'], None), level_filter)
        ]
    key = {
        'hours': lambda player: -player['hours'],
        'kills': lambda player: -sum(player['kills'].values()),
        'demos': lambda player: -player['demos'],
        'name': lambda player: player['name'].lower(),
    }.get(sort, lambda player: -player['hours'])
    rows.sort(key=key)
    return dict(total=len(rows), items=[brief(player) for player in rows[offset : offset + limit]])


@lru_cache(maxsize=20000)
def top_level(sid):
    """His level on the class with the most fights that showed a level (clear / likely / mixed verdicts, as on the
    demo page), for the Players list. (Before 2026-11-26 'mixed' was skipped, so a spy main with many mixed fights
    was listed with the level of a class he played for minutes.)"""
    if label := confirmed_level(sid):
        return dict(label=label, cls=next(iter(CONFIRMED_PROFILES[sid])), state='confirmed')
    from cstrafe.profiles import profile as fight_profile

    fights = STATE.fights
    if fights is None or len(fights) == 0:
        return None
    his_fights = fights[fights.a_sid == sid]
    if not len(his_fights):
        return None
    best = None
    for cls, _count in his_fights.dropna(subset=['mode']).a_cls.value_counts().items():
        class_profile = fight_profile(fights, sid, int(cls))
        if class_profile.get('state') in ('clear', 'likely', 'mixed') and class_profile.get('label'):
            best = dict(label=class_profile['label'], cls=int(cls), state=class_profile['state'])
            break
    return best


def brief(player):
    return dict(
        sid=player['sid'],
        name=player['name'],
        aliases=player['aliases'][:3],
        classes=list(player['secs_cls']),
        demos=player['demos'],
        hours=player['hours'],
        kills=sum(player['kills'].values()),
        deaths=sum(player['deaths'].values()),
        stabs=player['stabs'],
        lv=list_level(player['sid']),
        level=top_level(player['sid']),
    )


@lru_cache(maxsize=1)
def dlevels_index():
    import pandas as pd
    from spycoach.app.moments import DLV_INDEX

    return pd.read_pickle(DLV_INDEX) if os.path.exists(DLV_INDEX) else None


@lru_cache(maxsize=4096)
def encounter_level(sid, cls=None):
    """His level from the recording player's encounters with him (stabs, swings, fights; the 1.5 s before each),
    over all demos -- the viewer's 'his level in this demo', summed.
    dict(level, sure, n, demos=[dict(stem, col?, level, n)]) or None"""
    from spycoach.app.moments import demo_levels

    index = dlevels_index()
    if index is None or not len(index):
        return None
    rows = index[index.sid == sid]
    if cls is not None:
        rows = rows[rows.cls == int(cls)]
    if not len(rows):
        return None
    encounters = [
        dict(kind=kind, lvl=level, tags=[level], vs=0, b=int(block))
        for kind, level, block in zip(rows.kind, rows.lvl, rows.b)
    ]
    overall = demo_levels(encounters).get(0)
    if not overall:
        return None
    per_demo = []
    for stem, demo_rows in rows.groupby('stem'):
        demo_level = demo_levels(
            [
                dict(kind=kind, lvl=level, tags=[level], vs=0, b=int(block))
                for kind, level, block in zip(demo_rows.kind, demo_rows.lvl, demo_rows.b)
            ]
        ).get(0)
        if demo_level:
            per_demo.append(
                dict(
                    stem=stem,
                    level=demo_level['level'],
                    sure=demo_level['sure'],
                    n=demo_level['n'],
                    b=int(demo_rows.b.min()),
                )
            )
    per_demo.sort(key=lambda item: item['stem'], reverse=True)
    return dict(level=overall['level'], sure=overall['sure'], n=overall['n'], votes=overall['votes'], demos=per_demo)


@lru_cache(maxsize=40000)
def verdict(sid, cls=None):
    """THE level of a player (one class, or all classes when cls is None). Every screen shows this one:
    the player list, the player page headline, the viewer's fallback.

    1. his fights against everyone (cstrafe.profiles) when they give a clear/likely read, 'multiple' when he
       switches (state mixed or a '+' label);
    2. otherwise your encounters with him (stabs, swings, fights; moments.demo_levels summed over demos);
    3. otherwise the unsure read from his fights.

    -> dict(code, sure, src, fights, encounters, alt) with code an LV code ('1', '1i', '3/1', '3/4', '4', '4.1',
       '0', '3') or 'multiple'; alt = the levels he switches between."""
    if code := confirmed_level(sid, cls):
        return dict(code=code, sure=True, src='confirmed', fights=0, encounters=0, alt=[])
    try:
        from cstrafe.profiles import profile as fight_profile

        fight_read = (
            fight_profile(STATE.fights, sid, cls, None) if STATE.fights is not None and len(STATE.fights) else {}
        )
    except Exception:  # noqa
        fight_read = {}
    encounters = encounter_level(sid, cls)
    label, state = fight_read.get('label'), fight_read.get('state')
    # fight-profile label -> level code
    normalize = lambda label_part: {  # noqa: E731
        '4/4.1': '4',
        '3/4/4.1': '3/4',
        '1 inside': '1i',
        '3/1 inside': '3/1',
        '3/0': '3',
    }.get(label_part.strip(), label_part.strip())
    base = dict(fights=fight_read.get('voting_fights') or 0, encounters=(encounters or {}).get('n') or 0)
    if label and (state == 'mixed' or ' + ' in label):
        alt = (
            [normalize(part) for part in label.split(' + ')]
            if ' + ' in label
            else [
                level
                for level, share in sorted((fight_read.get('shares') or {}).items(), key=lambda item: -item[1])
                if share >= 0.2 and level != '3'
            ]
        )
        return dict(base, code='multiple', sure=True, src='fights', alt=alt[:3])
    if label and state in ('clear', 'likely'):
        return dict(base, code=normalize(label), sure=True, src='fights', alt=[])
    if encounters:
        return dict(base, code=encounters['level'], sure=encounters['sure'], src='encounters', alt=[])
    if label and state == 'unsure':
        return dict(base, code=normalize(label), sure=False, src='fights', alt=[])
    return None


def list_level(sid):
    return verdict(sid, None)


def counter_plan(level_label):
    """Prescribed stab + measured success per stab type for a level (from the circle-strafing study) and the turner
    branch"""
    if not level_label or not STATE.cstrafe:
        return None
    base = level_label.replace('3/', '').split(' + ')[0]
    level = {'4/4.1': '4', '1 inside': '1i'}.get(base, base)
    claims = {claim['id']: claim for claim in STATE.cstrafe.get('claims', [])}
    from cstrafe.levels import PRESCRIBED

    cells = [
        row
        for row in claims.get('C10b', {}).get('table', [])
        if row.get('level') == {'1i': '1'}.get(level, level) and row.get('n', 0) >= 40
    ]
    cells.sort(key=lambda row: -row['rate'])
    out = dict(
        level=level,
        prescribed=PRESCRIBED.get(level),
        measured=[dict(stab=row['stab_type'], rate=row['rate'], n=row['n']) for row in cells],
    )
    if level in ('1', '1i') and 'C17' in claims:
        c17 = claims['C17']
        out['turner'] = dict(verdict=c17['verdict'], why=c17['why'])
    return out


def levels_block(sid, cls=None, vs=None):
    from cstrafe.profiles import profile

    if STATE.fights is None or len(STATE.fights) == 0:
        return None
    levels = profile(STATE.fights, sid, cls, vs)
    levels['counter'] = (
        counter_plan(levels.get('label')) if levels.get('state') in ('clear', 'likely', 'mixed') else None
    )
    return levels


def profile(sid, vs=None):
    player = STATE.players.get(sid)
    if not player:
        return None

    classes = []
    recorded = {CLASS_NAMES[cls]: 0 for cls in CONFIRMED_PROFILES.get(sid, {})} | player['secs_cls']
    for class_name, secs in sorted(recorded.items(), key=lambda item: -item[1]):
        class_id = {name: cid for cid, name in CLASS_NAMES.items()}.get(class_name)
        levels = levels_block(sid, class_id, vs) if class_id is not None else None
        if class_id is None:
            continue
        classes.append(dict(cls=class_id, cls_name=class_name, secs=secs, levels=levels))

    # head to head: [his kills, his stabs, his deaths, times he was stabbed] against each opponent
    opponents = []
    me = sid
    seen = {}
    for pair_key, counts in STATE.h2h.items():
        sid_a, sid_b = pair_key.split('|')
        if sid_a == me:
            seen.setdefault(sid_b, [0, 0, 0, 0])[0:2] = counts
        elif sid_b == me:
            seen.setdefault(sid_a, [0, 0, 0, 0])[2:4] = counts
    for other_sid, counts in sorted(seen.items(), key=lambda item: -(item[1][0] + item[1][2]))[:25]:
        other = STATE.players.get(other_sid)
        opponents.append(
            dict(
                sid=other_sid,
                name=other['name'] if other else other_sid,
                kills=counts[0],
                stabs=counts[1],
                deaths=counts[2],
                stabbed=counts[3],
            )
        )

    demos = sorted(STATE.sid_demos.get(sid, []), key=lambda item: item[0], reverse=True)
    demos = [
        dict(
            stem=demo_stem,
            col=demo_col,
            cls=CLASS_NAMES.get(demo_cls, '?'),
            map=STATE.corpus_by.get(demo_stem, {}).get('map'),
            dur=STATE.corpus_by.get(demo_stem, {}).get('dur_s'),
        )
        for demo_stem, demo_col, demo_cls in demos[:80]
    ]

    with recognition.database() as db:
        reviewed = []
        for example in recognition.player_examples(db, sid):
            stem, col = example['stem'], example['b']
            if stem not in STATE.corpus_by or map_blacklisted(stem):
                continue
            # Clips imported before class attribution was fixed can have the
            # player's dominant class in cls. Use only the observed interval.
            try:
                classes_here = np.unique(_class_grid(stem)[example['s'] : example['e'] + 1, col])
            except (OSError, IndexError, ValueError, KeyError):
                continue
            classes_here = classes_here[np.isin(classes_here, list(CLASS_NAMES))]
            if len(classes_here) == 1:
                reviewed.append(dict(example, cls=int(classes_here[0])))

    return dict(
        player=player,
        reviewed=reviewed,
        classes=classes,
        encounters={str(entry['cls']): encounter_level(sid, entry['cls']) for entry in classes},
        verdicts={str(entry['cls']): verdict(sid, entry['cls']) for entry in classes},
        list_level=list_level(sid),
        overall=levels_block(sid, None, vs),
        opponents=opponents,
        demos=demos,
        swing=swing_table(sid),
        vs=vs,
        vs_name=(STATE.players.get(vs) or {}).get('name') if vs else None,
    )


def fights_for(sid, cls=None, vs=None, limit=400, stem=None):
    fights = STATE.fights
    if fights is None or len(fights) == 0:
        return dict(fights=[])
    rows = fights[fights.a_sid == sid]
    if cls:
        rows = rows[rows.a_cls == int(cls)]
    if vs:
        rows = rows[rows.b_sid == vs]
    if stem:
        rows = rows[rows.stem == stem]
    rows = rows.sort_values(['stem', 's0'], ascending=[False, True]).head(limit)
    out = [
        dict(
            stem=row.stem,
            fid=int(row.fid),
            a=int(row.a),
            b=int(row.b),
            s0=int(row.s0),
            s1=int(row.s1),
            cls=int(row.a_cls),
            why=fight_reason(row),
            dur=float(row.dur),
            t_s=float(row.t_s),
            vs_name=row.b_name,
            vs_sid=row.b_sid,
            vs_cls=CLASS_NAMES.get(int(row.b_cls), '?'),
            level=row['mode'] if isinstance(row['mode'], str) else None,
            retreat=row.retreat,
            outcome=row.outcome,
        )
        for _, row in rows.iterrows()
    ]
    return dict(fights=out, sid=sid)


def fight_reason(fight):
    """one line: what he did in this fight (from the fight's summed window features)"""
    bits = []
    informative = fight.w_with + fight.w_around
    if informative >= 4:
        same_share = fight.w_with / informative
        bits.append('same sideways direction %d %%' % round(100 * same_share))
    else:
        bits.append('the enemy hardly strafed')
    if fight['mode'] in ('1', '1i'):
        bits.append('followed his change of direction')
    if fight['mode'] == '1i':
        bits.append('turned the strafe')
    if fight.w_rev_own >= 2:
        bits.append('changed direction on his own %d×' % fight.w_rev_own)
    if fight.w_backoff:
        bits.append('backed off after going around')
    if getattr(fight, 'w_widen', 0):
        bits.append('kept widening the circle')
    if getattr(fight, 'w_cuts', 0):
        bits.append('cut the inside of his curve %d×' % fight.w_cuts)
    return ', '.join(bits)


def demo_levels(stem):
    """Every player who really fought in this demo: his level HERE, his level over every demo (same class),
    WHY (plain sentences), the one stab that fits, and his fights here (to jump to).
    Levels v4 (cstrafe/movement.py)."""
    from cstrafe.profiles import profile as fight_profile
    from cstrafe.levels import counter_code

    fights = STATE.fights
    tracks = get_pt(stem)
    roster = [
        dict(col=col, sid=player['sid'], name=player['name'], cls=player['cls'], is_rec=col == tracks.rec)
        for col, player in enumerate(tracks.cols)
        if player['team'] >= 2
    ]
    rec = tracks.rec
    context = dict(
        stem=stem,
        map=tracks.meta['map'],
        rec=rec,
        rec_name=tracks.cols[rec]['name'] if rec is not None else None,
        roster=roster,
        dur_s=round(len(tracks.grid) * tracks.block_s, 1),
    )
    if fights is None or len(fights) == 0:
        return dict(context, players=[], n_fights=0)
    demo_fights = fights[fights.stem == stem]
    out = []
    for (a, cls), group in demo_fights.groupby(['a', 'a_cls']):
        a = int(a)
        cls = int(cls)
        sid = group.a_sid.iloc[0]
        here = (
            fight_profile(demo_fights, sid, cls, stem=stem)
            if sid
            else fight_profile(demo_fights[demo_fights.a == a].assign(a_sid='_'), '_', cls)
        )
        overall = fight_profile(fights, sid, cls) if sid else None
        label_here = here.get('label') if here.get('state') != 'none' else None
        label_overall = (
            overall.get('label') if overall and overall.get('state') in ('clear', 'likely', 'mixed') else None
        )
        known = confirmed_level(sid, cls)
        if known:
            label_overall = known
        label_used = label_overall or label_here
        his_fights = [
            dict(
                t_s=float(row.t_s),
                s0=int(row.s0),
                s1=int(row.s1),
                dur=float(row.dur),
                b=int(row.b),
                vs_name=row.b_name,
                vs_cls=int(row.b_cls),
                level=row['mode'] if isinstance(row['mode'], str) else None,
                retreat=row.retreat,
                outcome=row.outcome,
                why=fight_reason(row),
            )
            for _, row in group.sort_values('s0').iterrows()
        ]
        out.append(
            dict(
                col=a,
                sid=sid,
                name=tracks.cols[a]['name'],
                cls=cls,
                team=tracks.cols[a]['team'],
                is_rec=(a == rec),
                vs_rec=bool((group.b == rec).any()) if rec is not None else False,
                here=dict(
                    label=label_here,
                    state=here.get('state'),
                    confidence=here.get('confidence'),
                    n_fights=here.get('n_fights'),
                    voting=here.get('voting_fights'),
                    why=here.get('why', []),
                ),
                corpus=dict(
                    label=label_overall,
                    state='confirmed' if known else overall.get('state'),
                    n_fights=overall.get('n_fights', 0),
                    demos=int(fights[(fights.a_sid == sid) & (fights.a_cls == cls)].stem.nunique()),
                )
                if overall
                else None,
                stab=counter_code(label_used),
                fights=his_fights,
            )
        )
    out.sort(key=lambda player: (not player['vs_rec'], player['is_rec'], -len(player['fights'])))
    return dict(context, players=out, n_fights=int(len(demo_fights)))


def review_for(stem, a, b, s0):
    from cstrafe.engage import OUT as engage_out
    from spycoach.app.review import review

    fight = None
    all_fights = json.load(open(os.path.join(engage_out, stem + '.json')))['fights']
    for candidate in all_fights:
        if candidate['a'] == a and candidate['b'] == b and candidate['s0'] == s0:
            fight = candidate
            break
    if fight is None:
        raise ValueError('fight not found')
    tracks = get_pt(stem)
    return review(tracks, get_events(stem), fight, mapgeo.geo(tracks.meta['map']), all_fights)


@lru_cache(maxsize=32)
def moments_for(stem, col):
    """Every moment of one player in one demo (stabs by type, swings, deaths, fights with the opponent's level,
    chances); spycoach/app/moments.py"""
    from cstrafe.engage import OUT as engage_out
    from spycoach.app.moments import moments
    from spycoach.app.review import span_levels, modal
    from cstrafe import movement
    from cstrafe.profiles import fight_row

    tracks = get_pt(stem)
    all_fights = (jload(os.path.join(engage_out, stem + '.json'), {}) or {}).get('fights', [])
    fights = []
    for fight in all_fights:
        if fight['a'] != col:
            continue
        # the same fight seen from the opponent's side, if the engage pass found it
        mirrored = next(
            (
                other
                for other in all_fights
                if other['a'] == fight['b']
                and other['b'] == col
                and other['s0'] < fight['s1']
                and other['s1'] > fight['s0']
            ),
            None,
        )
        if mirrored:
            opp_level = fight_row(stem, 0, mirrored)['mode']
        else:
            levels = span_levels(tracks, fight['b'], col, fight['s0'], fight['s1'])
            pair, valid = movement.pair_exchange(tracks, fight['b'], col, fight['s0'], fight['s1'])
            opp_level = movement.encounter_level(modal(levels), pair, valid, tracks.block_s)
        fights.append(dict(fight, opp_level=opp_level))
    # chances = 'what could have been possible': dropped (TODO Direction)
    return moments(tracks, get_events(stem), col, fights, chances=False)


@lru_cache(maxsize=256)
def options_for(stem, a, b, block):
    from spycoach.app.moments import options

    return options(get_pt(stem), a, b, block)


@lru_cache(maxsize=32)
@lru_cache(maxsize=64)
def intent_for(stem, a, b):
    """What each of the two players is DOING over the next 1.5 s, per 2 blocks, as a level code
    (v4: cstrafe/movement.py, the same rule as the fights). 'engaged' = he keeps his view on the other.
    Colours and labels the arrows; None = no information (the other one was not strafing)."""
    from cstrafe import movement
    from cstrafe.engage import LEVEL_CODES, W

    tracks = get_pt(stem)
    n_blocks = len(tracks.grid)
    names = LEVEL_CODES + ['1i', '4.3']
    out = dict(stride=2, W=W, names=names)
    for side, (subject, other) in (('a', (a, b)), ('b', (b, a))):
        motion = movement.motion(tracks, subject, other)
        geometry = mapgeo.geo(tracks.meta['map']) if tracks.meta['map'] else None
        if geometry is not None:
            # walls edge strafes out: same rule as the fights (cstrafe.engage)
            motion['wall_a'] = geometry.wall_dist(
                motion['x_a'], motion['y_a'], movement.fill_short(tracks.A['z'][:, subject]), 300.0
            )
        is_recorder = tracks.cols[subject]['recorder']
        keys_fwd = tracks.A['rkf'][:, subject] if is_recorder else tracks.A['kf'][:, subject]
        keys_side = tracks.A['rks'][:, subject] if is_recorder else tracks.A['ks'][:, subject]
        codes = movement.series(motion, keys_fwd, keys_side, W, 2)
        pair, valid = movement.pair_exchange(tracks, subject, other, 0, n_blocks, get_pstate(stem))
        mirrors, arcs = movement.exchange_masks(pair, valid, tracks.block_s)
        responses = np.zeros(n_blocks, dtype=bool)
        responses[movement.mirror_responses(pair, mirrors, tracks.block_s)] = True
        # cumulative counts, so the count inside any window is cum[hi] - cum[lo]
        cum_mirrors, cum_arcs, cum_responses = (np.r_[0, np.cumsum(mask)] for mask in (mirrors, arcs, responses))
        for k, code in enumerate(codes):
            lo, hi = 2 * k, 2 * k + W
            if code == '4.1':
                codes[k] = '4'
            elif code in ('1', '1i') and not (
                cum_responses[hi] > cum_responses[lo]
                and movement.mirror_read(
                    (cum_mirrors[hi] - cum_mirrors[lo]) * tracks.block_s,
                    (cum_arcs[hi] - cum_arcs[lo]) * tracks.block_s,
                )
            ):
                codes[k] = None
        for arc, _, end in movement.retreat_spans(pair, valid, tracks.block_s, arcs):
            lo, hi = (arc + 1) // 2, min((end + 1) // 2, len(codes))
            for i in range(lo, hi):
                codes[i] = '4.1'
        aim = np.abs(motion['aim_a'])
        distance = motion['d']
        with np.errstate(all='ignore'):
            # a level only means something in a fight: nothing when far apart
            far = [not (np.nanmedian(distance[i : i + W]) < 400) for i in range(0, len(codes) * 2, 2)]
        out[side] = [-1 if far[k] else (names.index(code) if code in names else -1) for k, code in enumerate(codes)]
        engaged = []
        for i in range(0, len(codes) * 2, 2):
            aim_window, distance_window = aim[i : i + W], distance[i : i + W]
            engaged.append(
                int(
                    np.isfinite(aim_window).all()
                    and (aim_window < 50).mean() >= 0.6
                    and np.isfinite(distance_window).all()
                    and (distance_window < 350).mean() >= 0.9
                )
            )
        out[side + '_eng'] = engaged
        # matador cue (TODO 8): he comes straight at the other one: time until he is in knife reach
        # (tenths of a second; -1 = not coming).
        # Said EARLY on purpose (the user: 'tell it earlier even if you're not able to tell'):
        # from MAT_EARLY s before contact, whatever the window says.
        radial_speed = motion['vr_a']
        gap = motion['d']
        matador = []
        for i in range(0, len(codes) * 2, 2):
            closing_speed = (
                np.nanmean(radial_speed[i : i + 3]) if np.isfinite(radial_speed[i : i + 3]).any() else np.nan
            )
            time_to_contact = (
                (gap[i] - 80.0) / closing_speed
                if (np.isfinite(closing_speed) and closing_speed > 120 and np.isfinite(gap[i]) and 90 < gap[i] < 600)
                else np.nan
            )
            matador.append(
                int(round(10 * time_to_contact))
                if np.isfinite(time_to_contact) and time_to_contact <= MAT_EARLY
                else -1
            )
        out[side + '_mat'] = matador
    return out


# s before he reaches you: 'get ready'; the viewer says 'start now' at <= 0.7 s
MAT_EARLY = 1.5


def session_summary(stem):
    """What to take away from one demo of a recording spy: results, swings, how each stab type did against each
    level, and the clearest mismatches"""
    all_swings = swing_df()
    if all_swings is None:
        return dict(ok=False)
    from cstrafe.levels import victim_level, stab_type, PRESCRIBED

    swings = all_swings[all_swings.stem == stem].copy()
    tracks = get_pt(stem)
    if tracks.rec is None or len(swings) < 5:
        return dict(ok=False, why='no swings of a recording spy in this demo')
    swings['stab'] = (swings.result == 'stab').astype(int)
    swings['hit'] = (swings.result != 'miss').astype(int)
    swings['lvl'] = swings.apply(victim_level, axis=1)
    swings['typ'] = swings.apply(stab_type, axis=1)
    near = swings[swings['range'] <= 100]
    out = dict(
        ok=True,
        player=tracks.cols[tracks.rec]['name'],
        swings=int(len(swings)),
        hits=int(swings.hit.sum()),
        stabs=int(swings.stab.sum()),
        front=float((near.rear < 60).mean()) if len(near) else None,
        front_stab=float(near[near.rear < 60].stab.mean()) if (near.rear < 60).any() else None,
        behind_stab=float(near[near.rear >= 120].stab.mean()) if (near.rear >= 120).any() else None,
    )
    rows = []
    for level in ('0', '1', '3', '4'):
        at_level = near[near.lvl == level]
        if len(at_level) < 4:
            continue
        types = {}
        for technique in ('matador', 'circle', 'glue', 'backpedal', 'other'):
            with_technique = at_level[at_level.typ == technique]
            if len(with_technique):
                types[technique] = dict(n=int(len(with_technique)), stab=int(with_technique.stab.sum()))
        rows.append(
            dict(
                level=level,
                n=int(len(at_level)),
                stabs=int(at_level.stab.sum()),
                prescribed=PRESCRIBED.get(level),
                types=types,
            )
        )
    out['levels'] = rows

    tips = []
    if out['front'] is not None and out['front'] > 0.3 and out['front_stab'] is not None:
        tips.append(
            '%.0f %% of your swings came from in front of him (his rear angle under 60 degrees) and %.0f %% of those '
            'backstabbed; from behind (over 120 degrees) %.0f %% did.'
            % (100 * out['front'], 100 * out['front_stab'], 100 * (out['behind_stab'] or 0))
        )
    for row in rows:
        technique_names = dict(matador='matador', circle='circle strafe', glue='glue stab', backpedal='backpedal stab')
        named = {name: counts for name, counts in row['types'].items() if name != 'other'}
        most_used = max(named.items(), key=lambda item: item[1]['n']) if named else None
        n_other = row['types'].get('other', dict(n=0))['n']
        if row['prescribed'] and row['n'] >= 8:
            prescribed = row['types'].get(row['prescribed'], dict(n=0, stab=0))
            if most_used and most_used[0] != row['prescribed'] and most_used[1]['n'] >= 5:
                tips.append(
                    'Against level %s you most often used the %s (%d swings, %d stabs); '
                    'the tutorial prescribes the %s (you tried it %d times, %d stabs).'
                    % (
                        row['level'],
                        technique_names[most_used[0]],
                        most_used[1]['n'],
                        most_used[1]['stab'],
                        technique_names[row['prescribed']],
                        prescribed['n'],
                        prescribed['stab'],
                    )
                )
            elif n_other > 0.5 * row['n']:
                tips.append(
                    'Against level %s %d of %d swings had no clear technique '
                    '(the tutorial prescribes the %s, tried %d times, %d stabs).'
                    % (
                        row['level'],
                        n_other,
                        row['n'],
                        technique_names[row['prescribed']],
                        prescribed['n'],
                        prescribed['stab'],
                    )
                )
    out['tips'] = tips[:4]
    return out


_moments_index_cache = {}


def moments_index():
    from spycoach.app.moments import INDEX
    import pandas as pd

    if not os.path.exists(INDEX):
        return None
    mtime = os.path.getmtime(INDEX)
    if _moments_index_cache.get('mt') != mtime:
        _moments_index_cache['df'] = pd.read_pickle(INDEX)
        _moments_index_cache['mt'] = mtime
    return _moments_index_cache['df']


# moment kinds of the player page: kind -> row filter over the moments index
KINDS = dict(
    normal=lambda moments: (moments.kind == 'stab') & moments.tags.str.contains('normal'),
    trick=lambda moments: (moments.kind == 'stab') & moments.tags.str.contains('trick'),
    circle=lambda moments: moments.kind.isin(['stab', 'swing']) & moments.tags.str.contains('circle'),
    inside=lambda moments: moments.kind.isin(['stab', 'swing']) & moments.tags.str.contains('inside'),
    matador=lambda moments: moments.kind.isin(['stab', 'swing']) & moments.tags.str.contains('matador'),
    glue=lambda moments: (
        moments.kind.isin(['stab', 'swing'])
        & (moments.tags.str.contains('glue') | moments.tags.str.contains('backpedal'))
    ),
    swing=lambda moments: moments.kind == 'swing',
    chance=lambda moments: moments.kind == 'chance',
    stabbed=lambda moments: moments.kind == 'stabbed',
)


def player_moments(sid, kind=None, cls=None, limit=300):
    """A player's moments across every demo: counts per kind (stab techniques: stabs only, and stabs+swings) and the
    list for one kind, latest demo first"""
    index = moments_index()
    if index is None:
        return dict(ready=False)
    rows = index[index.sid == sid]
    if cls:
        rows = rows[rows.cls == int(cls)]
    counts = {name: int(select(rows).sum()) for name, select in KINDS.items()}
    stabs = rows[rows.kind == 'stab']
    techniques = {
        name: int(((stabs.kind == 'stab') & stabs.tags.str.contains(name)).sum())
        for name in ('circle', 'inside', 'matador', 'glue', 'backpedal')
    }
    out = dict(
        ready=True,
        counts=counts,
        stabs=int(len(stabs)),
        stab_tech=techniques,
        decoded=bool(len(stabs) and (stabs['keys'] == 'decoded').mean() > 0.5),
    )
    if kind in KINDS:
        selected = rows[KINDS[kind](rows)].sort_values(['stem', 'b'], ascending=[False, True]).head(limit)
        out['items'] = [
            dict(
                stem=row.stem,
                col=int(row.col),
                b=int(row.b),
                t_s=float(row.t_s),
                kind=row.kind,
                tags=row.tags.split(',') if row.tags else [],
                vs=int(row.vs),
                vs_name=row.vs_name,
                # NaN != NaN: no opponent class
                vs_cls=None if row.vs_cls != row.vs_cls or row.vs_cls is None else int(row.vs_cls),
            )
            for row in selected.itertuples()
        ]
        out['total'] = int(KINDS[kind](rows).sum())
    return out


@lru_cache(maxsize=1)
def swing_df():
    import pandas as pd

    path = os.path.join(DATA, 'cstrafe_swings.pkl')
    return pd.read_pickle(path) if os.path.exists(path) else None


def swing_table(sid):
    all_swings = swing_df()
    if all_swings is None:
        return None
    swings = all_swings[all_swings.spy_sid == sid]
    if len(swings) < 30:
        return None
    swings = swings.assign(stab=(swings.result == 'stab').astype(int), hit=(swings.result != 'miss').astype(int))
    range_edges = [0, 40, 55, 70, 85, 100, 120, 150]
    angle_edges = [0, 60, 80, 90, 100, 120, 150, 181]

    by_range_bin = swings.assign(b=np.digitize(swings['range'], range_edges[1:-1]))
    by_range = [
        dict(
            lo=range_edges[i],
            hi=range_edges[i + 1],
            n=int((by_range_bin.b == i).sum()),
            hit=float(by_range_bin[by_range_bin.b == i].hit.mean()) if (by_range_bin.b == i).any() else None,
            stab=float(by_range_bin[by_range_bin.b == i].stab.mean()) if (by_range_bin.b == i).any() else None,
        )
        for i in range(len(range_edges) - 1)
    ]

    near_by_angle = swings[swings['range'] <= 100].assign(b=lambda near: np.digitize(near.rear, angle_edges[1:-1]))
    by_rear = [
        dict(
            lo=angle_edges[i],
            hi=angle_edges[i + 1],
            n=int((near_by_angle.b == i).sum()),
            stab=float(near_by_angle[near_by_angle.b == i].stab.mean()) if (near_by_angle.b == i).any() else None,
        )
        for i in range(len(angle_edges) - 1)
    ]

    from cstrafe.levels import victim_level, stab_type, PRESCRIBED

    typed = swings[(swings['range'] <= 100) & (swings.s_have_keys == 1) & (swings.v_obs >= 12)].copy()
    typed['lvl'] = typed.apply(victim_level, axis=1)
    typed['typ'] = typed.apply(stab_type, axis=1)
    by_type = [
        dict(
            type=technique,
            share=float((typed.typ == technique).mean()),
            stab=float(typed[typed.typ == technique].stab.mean()),
            n=int((typed.typ == technique).sum()),
        )
        for technique in ('matador', 'circle', 'glue', 'backpedal', 'other')
        if (typed.typ == technique).sum() >= 10
    ]
    by_level = []
    for level in ('0', '1', '3', '4'):
        row = dict(level=level, prescribed=PRESCRIBED.get(level), n=int((typed.lvl == level).sum()), types=[])
        for technique in ('matador', 'circle', 'glue', 'backpedal'):
            mask = (typed.lvl == level) & (typed.typ == technique)
            if mask.sum() >= 8:
                row['types'].append(dict(type=technique, n=int(mask.sum()), stab=float(typed[mask].stab.mean())))
        if row['n'] >= 15:
            by_level.append(row)
    return dict(
        n=int(len(swings)),
        hit=float(swings.hit.mean()),
        stab=float(swings.stab.mean()),
        by_range=by_range,
        by_rear=by_rear,
        by_type=by_type,
        by_level=by_level,
    )


def inbox():
    os.makedirs(INBOX, exist_ok=True)
    out = []
    for filename in sorted(os.listdir(INBOX)):
        if filename.endswith('.dem'):
            stem = os.path.splitext(filename)[0]
            out.append(dict(file=filename, stem=stem, ingested=os.path.exists(os.path.join(ptrack.OUT, stem + '.npz'))))
    return out


# stem -> {state, step, steps, error, result}: the analyse progress the page polls
JOBS = {}
STEPS = [
    ('parse', 'reading the demo'),
    ('tracks', 'building player tracks'),
    ('map', 'map geometry'),
    ('fights', 'finding fights and levels'),
    ('moments', 'stabs, swings and chances'),
]
# public deployment: keep uploads bounded
MAX_UPLOAD = int(os.environ.get('SPYCOACH_MAX_UPLOAD_MB', '400')) << 20


def safe_stem(name):
    """file name -> demo stem: letters, digits, - _ . only (no paths)"""
    import re

    base = os.path.basename(name or '').strip()
    if base.lower().endswith('.dem'):
        base = base[:-4]
    stem = re.sub(r'[^A-Za-z0-9._-]+', '_', base).strip('._')[:80]
    return stem or 'upload'


def file_sha1(path):
    import hashlib

    sha1 = hashlib.sha1()
    with open(path, 'rb') as file:
        for chunk in iter(lambda: file.read(1 << 20), b''):
            sha1.update(chunk)
    return sha1.hexdigest()


def known_source(stem):
    """the original .dem of an analysed demo (inbox or one of dump_full.SOURCES), or None"""
    import glob
    from demo import dump_full

    for pattern in dump_full.SOURCES:
        for path in glob.glob(pattern):
            if dump_full.stem(path) == stem:
                return path
    return None


def upload(name, rfile, length):
    """Stream an uploaded .dem into the inbox. Refuses non-demos (header HL2DEMO). The same file again is not parsed
    again; a DIFFERENT demo with a name that is already taken gets the name plus a short content hash."""
    import hashlib

    if length <= 8 or length > MAX_UPLOAD:
        return dict(ok=False, error='empty or too large (%d bytes)' % length)
    stem = safe_stem(name)
    os.makedirs(INBOX, exist_ok=True)
    tmp = os.path.join(INBOX, stem + '.dem.part')
    remaining, header, sha = length, b'', hashlib.sha1()
    with open(tmp, 'wb') as out_file:
        while remaining > 0:
            chunk = rfile.read(min(1 << 20, remaining))
            if not chunk:
                break
            if len(header) < 8:
                header += chunk[: 8 - len(header)]
            out_file.write(chunk)
            sha.update(chunk)
            remaining -= len(chunk)
    if remaining > 0 or header != b'HL2DEMO\x00':
        os.remove(tmp)
        return dict(ok=False, error='upload incomplete' if remaining > 0 else 'not a TF2 demo (.dem header missing)')
    digest = sha.hexdigest()
    if os.path.exists(os.path.join(ptrack.OUT, stem + '.npz')) or os.path.exists(os.path.join(INBOX, stem + '.dem')):
        source = known_source(stem)
        same = source is not None and os.path.getsize(source) == length and file_sha1(source) == digest
        if same and os.path.exists(os.path.join(ptrack.OUT, stem + '.npz')) and stem in STATE.corpus_by:
            os.remove(tmp)
            return dict(ok=True, stem=stem, exists=True, result=analysed_summary(stem))
        if not same:
            # another demo that happens to share the name
            stem = stem + '_' + digest[:6]
            if os.path.exists(os.path.join(ptrack.OUT, stem + '.npz')) and stem in STATE.corpus_by:
                os.remove(tmp)
                return dict(ok=True, stem=stem, exists=True, result=analysed_summary(stem))
    os.replace(tmp, os.path.join(INBOX, stem + '.dem'))
    return dict(ok=True, stem=stem, exists=False)


# Cloudflare (tf2.top) refuses request bodies > 100 MB (HTTP 413): the page sends 32 MB pieces
CHUNK_MAX = 64 << 20
# upload id -> next piece index
_parts = {}
_parts_lock = threading.Lock()


def upload_part(name, uid, index, count, size, rfile, length):
    """One piece of a chunked upload (in order). The last piece hands the joined file to upload()
    (same checks: TF2 header, duplicates, size cap)."""
    import re

    if (
        not re.fullmatch(r'[0-9a-f]{16,32}', uid or '')
        or not (0 <= index < count <= 4096)
        or length <= 0
        or length > CHUNK_MAX
        or size > MAX_UPLOAD
        or size <= 8
    ):
        return dict(ok=False, error='bad upload piece')
    os.makedirs(INBOX, exist_ok=True)
    tmp = os.path.join(INBOX, uid + '.chunks')
    with _parts_lock:
        if _parts.get(uid, 0) != index:
            return dict(ok=False, error='piece %d out of order (expected %d)' % (index, _parts.get(uid, 0)))
        if index == 0 and os.path.exists(tmp):
            os.remove(tmp)
        remaining = length
        with open(tmp, 'ab') as out_file:
            while remaining > 0:
                chunk = rfile.read(min(1 << 20, remaining))
                if not chunk:
                    break
                out_file.write(chunk)
                remaining -= len(chunk)
        if remaining > 0 or os.path.getsize(tmp) > size:
            _parts.pop(uid, None)
            os.path.exists(tmp) and os.remove(tmp)
            return dict(ok=False, error='upload incomplete')
        _parts[uid] = index + 1
        if index < count - 1:
            return dict(ok=True, part=index)
        _parts.pop(uid, None)
    try:
        if os.path.getsize(tmp) != size:
            return dict(ok=False, error='upload incomplete (%d of %d bytes)' % (os.path.getsize(tmp), size))
        with open(tmp, 'rb') as joined:
            return upload(name, joined, size)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def analysed_summary(stem):
    tracks = get_pt(stem)
    events = get_events(stem)
    rec = tracks.rec
    col = rec if rec is not None else 0
    stabs = sum(1 for event in events if event['type'] == 'death' and event['stab'] and event['att'] == col)
    return dict(
        stem=stem,
        map=tracks.meta['map'],
        minutes=round(len(tracks.grid) * tracks.block_s / 60, 1),
        players=len(tracks.cols),
        recorder=tracks.cols[col]['name'] if rec is not None else None,
        col=col,
        cls=CLASS_NAMES.get(tracks.cols[col]['cls']),
        stabs=stabs,
    )


def start_analyse(stem):
    job = JOBS.get(stem)
    if job and job['state'] == 'running':
        return job
    JOBS[stem] = dict(
        state='running',
        step=None,
        steps=[step for step, _ in STEPS],
        labels=dict(STEPS),
        error=None,
        result=None,
    )
    threading.Thread(target=analyse, args=(stem,), daemon=True).start()
    return JOBS[stem]


def analyse(stem):
    job = JOBS[stem]
    try:
        result = ingest(stem, lambda step: job.update(step=step))
        if not result.get('ok'):
            job.update(state='error', error=result.get('error'))
            return
        job.update(state='done', step='done', result=analysed_summary(stem))
    except Exception as exc:  # noqa
        import traceback

        traceback.print_exc()
        job.update(state='error', error='%s: %s' % (type(exc).__name__, exc))


def ingest(stem, progress=lambda step: None):
    """Parse an inbox demo -> full dump -> ptrack -> map -> fights (cstrafe.engage) -> moments index; the corpus row
    is saved, the fights and moments are live at once. Player aggregates (play time, kills, demo lists in
    players_index.json) only change with the next `python -m demo.corpus`."""
    from demo import dump_full

    path = os.path.join(INBOX, stem + '.dem')
    with _lock:
        progress('parse')
        out = os.path.join(dump_full.IDX, stem)
        parsed = subprocess.run([dump_full.SPYDUMP, path, out, '--bin'], capture_output=True, text=True, timeout=600)
        if parsed.returncode != 0:
            return dict(ok=False, error='the parser failed: ' + (parsed.stderr or parsed.stdout)[-300:])

        progress('tracks')
        _built, status = ptrack.build(stem, force=True)
        if status != 'ok':
            return dict(ok=False, error=status)
        get_pt.cache_clear()
        get_pstate.cache_clear()
        get_events.cache_clear()
        moments_for.cache_clear()
        intent_for.cache_clear()
        options_for.cache_clear()
        tracks = get_pt(stem)

        progress('map')
        if tracks.meta['map']:
            mapgeo.build(tracks.meta['map'])
        events = get_events(stem)
        meta = tracks.meta
        recorder = tracks.cols[meta['rec_col']] if meta['rec_col'] is not None else None
        row = dict(
            stem=stem,
            map=meta['map'],
            dur_s=round((meta['t_hi'] - meta['t_lo']) * meta['tick_s'], 1),
            tick_s=meta['tick_s'],
            n_players=len(tracks.cols),
            recorder=recorder['name'] if recorder else None,
            recorder_sid=recorder['sid'] if recorder else None,
            recorder_cls=CLASS_NAMES.get(recorder['cls']) if recorder else None,
            key_agree=meta['key_agree'],
            key_agree_hard=meta['key_agree_distinguishable'],
            kills=sum(1 for event in events if event['type'] == 'death'),
            backstabs=sum(event['stab'] for event in events if event['type'] == 'death'),
            blocks=len(tracks.grid),
            nick_header=meta['nick'],
            uploaded=True,
        )
        STATE.corpus = [existing for existing in STATE.corpus if existing['stem'] != stem] + [row]
        STATE.corpus_by[stem] = row
        is_spy_mge.cache_clear()
        save_corpus()
        # the player pages list this demo right away (in memory; the next corpus build makes it permanent)
        for col, player in enumerate(tracks.cols):
            if player['sid']:
                demo_list = STATE.sid_demos.setdefault(player['sid'], [])
                if not any(entry[0] == stem for entry in demo_list):
                    demo_list.append([stem, col, player['cls']])

        progress('fights')
        from cstrafe import engage
        from cstrafe.profiles import load_table

        _, n_fights, err = engage.build(stem)
        if n_fights < 0:
            print('engage failed for', stem, err)
        try:
            STATE.fights = load_table()
            verdict.cache_clear()
            swipe_pool.cache_clear()
            swipe_evidence.cache_clear()
            with recognition.database() as db:
                db.executemany(review_queue.INSERT, review_queue.sample(stem))
        except Exception as exc:  # noqa
            print('fight table reload failed:', exc)
        try:
            from .review_candidates import backoff_candidates

            candidates = backoff_candidates(tracks)
            if candidates:
                with recognition.database() as db:
                    db.executemany(review_queue.INSERT, candidates)
        except Exception as exc:  # noqa
            print('review candidates failed for', stem, exc)

        progress('moments')
        add_to_moments_index(stem)
        return dict(ok=True, stem=stem)


def save_corpus():
    path = os.path.join(DATA, 'corpus.json')
    tmp = path + '.tmp'
    json.dump(STATE.corpus, open(tmp, 'w'), separators=(',', ':'))
    os.replace(tmp, path)


def add_to_moments_index(stem):
    from spycoach.app.moments import add_dlevels

    try:
        add_dlevels(stem)
        dlevels_index.cache_clear()
        verdict.cache_clear()
        encounter_level.cache_clear()
    except Exception as exc:  # noqa
        print('dlevels index:', exc)
    import pandas as pd
    from spycoach.app.moments import INDEX, _demo_rows

    rows = _demo_rows(stem)
    index = moments_index()
    new_rows = pd.DataFrame(rows)
    index = new_rows if index is None else pd.concat([index[index.stem != stem], new_rows], ignore_index=True)
    tmp = INDEX + '.tmp'
    index.to_pickle(tmp)
    os.replace(tmp, INDEX)


class RequestHandler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *args):  # quiet
        pass

    def send(self, code, body, ctype='application/json', gz=False):
        if isinstance(body, (dict, list)):
            body = json.dumps(
                body, separators=(',', ':'), default=lambda obj: obj.item() if hasattr(obj, 'item') else str(obj)
            ).encode()
        if gz and len(body) > 1024 and 'gzip' in self.headers.get('Accept-Encoding', ''):
            body = gzip.compress(body, 3)
            self.send_response(code)
            self.send_header('Content-Encoding', 'gzip')
        else:
            self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        if getattr(self, 'review_cookie', None):
            self.send_header('Set-Cookie', self.review_cookie)
            self.review_cookie = None
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        query = urllib.parse.parse_qs(url.query)
        parts = [urllib.parse.unquote(part) for part in url.path.strip('/').split('/')]
        # %2F / ..: no path tricks inside one part
        if any(('/' in part) or ('\\' in part) or part.startswith('..') or ('\x00' in part) for part in parts):
            return self.send(404, b'not found', 'text/plain')
        try:
            # ---- Discord sign-in
            if url.path in ('/auth/login', '/auth/callback'):
                try:
                    with recognition.database() as db:
                        dest = recognition.discord_login(self, db, query, url.path.endswith('callback'))
                except HTTPError as err:
                    print('Discord sign-in:', urllib.parse.urlsplit(err.url).path, 'HTTP', err.code, flush=True)
                    return self.send(
                        502, b'Discord rejected the sign-in request. Start again from the Scoreboard.', 'text/plain'
                    )
                except (URLError, TimeoutError) as err:
                    print('Discord sign-in:', type(err).__name__, flush=True)
                    return self.send(502, b'Could not reach Discord. Start again from the Scoreboard.', 'text/plain')
                except Exception as err:
                    print('Discord sign-in:', url.path, type(err).__name__, str(err)[:120], flush=True)
                    return self.send(
                        400,
                        b'Discord sign-in unavailable or expired. Open the site in the same browser you sign in with '
                        b'(not the Discord app browser), allow cookies, wait for Swipe to load, then retry.',
                        'text/plain',
                    )
                self.send_response(303)
                self.send_header('Location', dest)
                self.send_header('Cache-Control', 'no-store')
                self.send_header('Content-Length', '0')
                if getattr(self, 'review_cookie', None):
                    self.send_header('Set-Cookie', self.review_cookie)
                    self.review_cookie = None
                self.end_headers()
                return

            # ---- files
            if url.path == '/' or url.path == '/index.html':
                return self.send(200, open(os.path.join(HERE, 'index.html'), 'rb').read(), 'text/html; charset=utf-8')
            if parts[0] == 'static':
                path = os.path.join(HERE, os.path.basename(parts[1]))
                if not os.path.isfile(path):
                    path = os.path.join(SITE, os.path.basename(parts[1]))
                # never the Python source
                if not path.endswith(('.js', '.css', '.json', '.svg', '.png', '.ico')) or not os.path.isfile(path):
                    return self.send(404, b'not found', 'text/plain')
                content_type = (
                    'application/javascript'
                    if path.endswith('.js')
                    else 'text/css'
                    if path.endswith('.css')
                    else 'application/json'
                    if path.endswith('.json')
                    else 'application/octet-stream'
                )
                return self.send(200, open(path, 'rb').read(), content_type)
            # badge pictures (emoticons/): public
            if parts[0] == 'emoticons' and len(parts) == 2:
                path = os.path.join(recognition.EMOTICONS, os.path.basename(parts[1]))
                if not path.lower().endswith(recognition.EMOTICON_EXT) or not os.path.isfile(path):
                    return self.send(404, b'no emoticon', 'text/plain')
                content_type = {
                    '.svg': 'image/svg+xml',
                    '.gif': 'image/gif',
                    '.webp': 'image/webp',
                    '.jpg': 'image/jpeg',
                    '.jpeg': 'image/jpeg',
                }.get(os.path.splitext(path)[1].lower(), 'image/png')
                return self.send(200, open(path, 'rb').read(), content_type)
            # the link people share: it outlives the server's changing address
            if url.path == '/play':
                self.send_response(302)
                self.send_header('Location', '/#/fight')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            # the game servers' renamed maps
            if parts[0] == 'fastdl' and len(parts) == 3 and parts[1] == 'maps':
                from spycoach.app import fight

                return fight.download(self, parts[2])
            if parts[0] == 'assets':
                path = os.path.normpath(os.path.join(HERE, 'assets', *parts[1:]))
                if not path.startswith(os.path.join(HERE, 'assets')) or not os.path.exists(path):
                    return self.send(404, b'no asset', 'text/plain')
                return self.send(200, open(path, 'rb').read(), 'application/octet-stream', gz=True)
            if parts[0] == 'jslib':
                path = os.path.normpath(os.path.join(HERE, 'jslib', *parts[1:]))
                if not path.startswith(os.path.join(HERE, 'jslib')) or not os.path.exists(path):
                    return self.send(404, b'no file', 'text/plain')
                return self.send(200, open(path, 'rb').read(), 'application/javascript', gz=True)
            if parts[0] != 'api':
                return self.send(404, b'not found', 'text/plain')

            # ---- /api/<route>/...
            route = parts[1]
            # the fight servers: public
            if route == 'fight':
                from spycoach.app import fight

                if len(parts) == 4 and parts[2] == 'stream' and parts[3].isdigit():
                    return fight.stream(self, int(parts[3]))
                return self.send(200, fight.status())

            # ---- signed-in reviewer routes
            if route in ('account', 'recognitions', 'review-card', 'review-history', 'review-read'):
                if route == 'review-card':
                    review_queue.index(STATE.fights)
                with recognition.database() as db:
                    if route == 'account':
                        result = recognition.account(db, self)
                    else:
                        user = recognition.session(db, self)
                        if not user:
                            return self.send(401, dict(error='refresh your session'))
                        if route == 'recognitions':
                            result = recognition.stats(db, user)
                            result['benchmark'] = jload(os.path.join(DATA, 'recognition_progress.json'))
                        elif route == 'review-read':
                            key = query.get('key', [''])[0]
                            card = db.execute(
                                'SELECT c.* FROM clips c JOIN votes v USING(key) WHERE c.key=? AND v.who=?',
                                (key, user['id']),
                            ).fetchone()
                            if not card:
                                return self.send(403, dict(error='Save your answer to see the detector read.'))
                            result = evidence_for_card(card)
                            context = recognition.review_context(db, user['id'], key, result['read'])
                            result = dict(result, **context, impact=recognition.review_impact(db, user['id']))
                        elif route == 'review-history':
                            try:
                                result = recognition.history(db, user['id'], query.get('before', [None])[0])
                            except ValueError:
                                return self.send(400, dict(error='invalid history cursor'))
                            for item in result['items']:
                                item['name'] = STATE.players.get(item['subject'], {}).get('name')
                                item['map'] = STATE.corpus_by.get(item['stem'], {}).get('map')
                        else:
                            # review-card: the next Swipe cards
                            # the Swipe filter "Spies: hidden"
                            no_spy = query.get('nospy', ['0'])[0] == '1'
                            cards = review_queue.get_card(
                                db,
                                user['id'],
                                query.get('key', [None])[0],
                                query.get('skip', [''])[0].split(',')[-100:],
                                defer=swipe_filter(
                                    no_spy, [entry for entry in query.get('pl', [''])[0].split(',') if entry][-60:]
                                ),
                                group_ok=(
                                    lambda first, other: (
                                        swipe_group_ok(first, other)
                                        and not involves_spy_clip(
                                            other['stem'], other['a'], other['b'], other['s'], other['e']
                                        )
                                    )
                                )
                                if no_spy
                                else swipe_group_ok,
                                clip_end=clip_end,
                            )
                            db.commit()
                            result = []
                            for card in cards or []:
                                tracks = get_pt(card['stem'])
                                a, b, clip_start = card['a'], card['b'], card['s']
                                if max(a, b) >= len(tracks.cols) or not 0 <= clip_start < len(tracks.grid):
                                    continue
                                card['e'] = clip_end(card)
                                cls = tracks.A['cls'][clip_start, b]
                                if np.isfinite(cls) and 1 <= cls <= 9:
                                    card['cls'] = int(cls)
                                card['name'] = tracks.cols[b]['name']
                                card['enemy'] = tracks.cols[a]['name']
                                card['map'] = tracks.meta['map']
                                card['spy_duel'] = is_spy_duel(tracks, a, b, clip_start)
                                result.append(card)
                return self.send(200, result)
            # public reviewer profile (signed-in reviewers only)
            if route == 'profile' and len(parts) == 3:
                with recognition.database() as db:
                    reviewer = recognition.profile(db, parts[2])
                return self.send(200 if reviewer else 404, reviewer or dict(error='unknown reviewer'))

            # ---- everything else needs reviewer permission, except the demo viewer's data
            if route not in ('demo', 'map', 'mesh', 'weapon'):
                with recognition.database() as db:
                    if not recognition.allowed(db, self):
                        return self.send(403, dict(error='permission required'))
            if route == 'corpus':
                return self.send(200, STATE.corpus, gz=True)
            if route == 'players':
                return self.send(
                    200,
                    search_players(
                        query.get('q', [''])[0],
                        int(query.get('limit', ['60'])[0]),
                        int(query.get('offset', ['0'])[0]),
                        query.get('sort', ['hours'])[0],
                        query.get('lv', [''])[0],
                    ),
                )
            if route == 'player':
                player = profile(parts[2], query.get('vs', [None])[0])
                return self.send(200 if player else 404, player or dict(error='unknown player'), gz=True)
            if route == 'demo' and len(parts) == 3:
                return self.send(200, demo_meta(parts[2]), gz=True)
            if route == 'demo' and parts[3] == 'tracks':
                return self.send(200, tracks_bytes(parts[2]), 'application/octet-stream', gz=True)
            if route == 'map':
                map_path = os.path.join(mapgeo.OUT, parts[2] + '.json')
                if not os.path.exists(map_path):
                    mapgeo.build(parts[2])
                return self.send(200, open(map_path, 'rb').read() if os.path.exists(map_path) else b'null', gz=True)
            # /api/weapon/<class file>/<item index>: the weapon's world model (tools/weapons.py, cached)
            if route == 'weapon':
                from tools import weapons

                return self.send(200, weapons.get(parts[2], parts[3]), 'application/octet-stream', gz=True)
            if route == 'mesh':
                mesh_path = os.path.join(mapgeo.OUT, parts[2] + '.mesh')
                if not os.path.exists(mesh_path):
                    mapgeo.build_mesh(parts[2])
                return self.send(
                    200,
                    open(mesh_path, 'rb').read() if os.path.exists(mesh_path) else b'',
                    'application/octet-stream',
                    gz=True,
                )
            if route == 'pmoments':
                return self.send(
                    200,
                    player_moments(parts[2], query.get('kind', [None])[0], query.get('cls', [None])[0]),
                    gz=True,
                )
            if route == 'moments':
                return self.send(200, moments_for(parts[2], int(parts[3])), gz=True)
            if route == 'dlevels':
                from spycoach.app.moments import demo_levels as moments_demo_levels

                a = int(parts[3])
                out = {str(col): level for col, level in moments_demo_levels(moments_for(parts[2], a)).items()}
                tracks = get_pt(parts[2])
                # no read in this demo: his overall verdict (all demos), marked overall=True
                for other, player in enumerate(tracks.cols):
                    if other == a or player['team'] == tracks.cols[a]['team'] or not player['sid']:
                        continue
                    known = CONFIRMED_PROFILES.get(player['sid'])
                    if known:
                        out.setdefault(str(other), {})['confirmed'] = known
                    if out.get(str(other), {}).get('level'):
                        continue
                    his_verdict = verdict(player['sid'], player['cls'])
                    if his_verdict and his_verdict['code'] != 'multiple' and his_verdict['src'] != 'confirmed':
                        out.setdefault(str(other), {}).update(
                            level=his_verdict['code'],
                            sure=his_verdict['sure'],
                            n=0,
                            why=[],
                            overall=True,
                            src=his_verdict['src'],
                        )
                return self.send(200, out, gz=True)
            if route == 'options':
                return self.send(200, options_for(parts[2], int(parts[3]), int(parts[4]), int(parts[5])), gz=True)
            if route == 'reaction' and len(parts) == 7:
                from spycoach.app.reaction_coach import clip_reaction

                stem = parts[2]
                tracks = get_pt(stem)
                a, b, start, end = map(int, parts[3:])
                return self.send(200, clip_reaction(tracks, a, b, start, end, get_pstate(stem)))
            if route == 'intent':
                return self.send(200, intent_for(parts[2], int(parts[3]), int(parts[4])), gz=True)
            if route == 'pair':
                return self.send(200, pair_series(parts[2], int(parts[3]), int(parts[4])), gz=True)
            if route == 'demolevels':
                return self.send(200, demo_levels(parts[2]), gz=True)
            if route == 'fights':
                return self.send(
                    200,
                    fights_for(
                        parts[2],
                        query.get('cls', [None])[0],
                        query.get('vs', [None])[0],
                        stem=query.get('stem', [None])[0],
                    ),
                    gz=True,
                )
            if route == 'review':
                return self.send(200, review_for(parts[2], int(parts[3]), int(parts[4]), int(parts[5])), gz=True)
            if route == 'session':
                return self.send(200, session_summary(parts[2]))
            if route == 'cstrafe':
                return self.send(200, STATE.cstrafe, gz=True)
            # textbook movement through the level detector (cstrafe/textbook.py)
            if route == 'textbook':
                return self.send(200, jload(os.path.join(FINDINGS, 'V4', 'textbook.json'), {}), gz=True)
            if route == 'aiinfo':
                ai3_reports = {
                    name: jload(os.path.join(FINDINGS, 'V3', filename), None)
                    for name, filename in (
                        ('worker', 'ai3_worker.json'),
                        ('control', 'ai3_control_train.json'),
                        ('manager', 'ai3_manager.json'),
                        ('eval', 'ai3_eval.json'),
                    )
                }
                for name in ('worker', 'control', 'manager'):
                    if ai3_reports[name]:
                        ai3_reports[name].pop('history', None)
                return self.send(200, dict(STATE.ai, v3=ai3_reports))
            if route == 'ai':
                try:
                    from spycoach.app import ai_api
                except ImportError as exc:
                    # the models live in the private spybot package
                    return self.send(503, dict(error='AI advisor not installed (%s)' % exc))
                return self.send(
                    200,
                    ai_api.advise(get_pt(parts[2]), get_events(parts[2]), int(parts[3]), int(parts[4]), int(parts[5])),
                )
            if route == 'feedback':
                vs = query.get('vs', [None])[0]
                return self.send(
                    200,
                    feedback_list(query.get('stem', [None])[0], int(vs) if vs not in (None, '') else None),
                    gz=True,
                )
            if route == 'swipe':
                return self.send(
                    200,
                    swipe_batch(
                        min(20, int(query.get('n', ['8'])[0])),
                        [key for key in query.get('skip', [''])[0].split(',') if key],
                    ),
                )
            if route == 'inbox':
                return self.send(200, inbox())
            if route == 'job':
                return self.send(200, JOBS.get(parts[2]) or dict(state='none'))
            return self.send(404, dict(error='no route'))
        except Exception as exc:  # noqa
            import traceback

            traceback.print_exc()
            return self.send(500, dict(error='%s: %s' % (type(exc).__name__, exc)))

    def do_POST(self):
        url = urllib.parse.urlparse(self.path)
        parts = url.path.strip('/').split('/')
        if any(('..' in part) or ('\\' in part) or ('%2f' in part.lower()) for part in parts):
            return self.send(404, b'not found', 'text/plain')
        try:
            if self.headers.get('Origin') and urllib.parse.urlsplit(self.headers['Origin']).netloc != self.headers.get(
                'Host'
            ):
                return self.send(403, dict(error='origin mismatch'))
            with recognition.database() as db:
                user = recognition.session(db, self)
                # ---- signed-in reviewer actions: a small JSON body
                if parts in (
                    ['api', 'recognize'],
                    ['api', 'grant'],
                    ['api', 'undo-review'],
                    ['api', 'badge'],
                    ['api', 'trash'],
                    ['api', 'review-note'],
                ):
                    if not user:
                        return self.send(401, dict(error='refresh your session'))
                    size = int(self.headers.get('Content-Length', 0))
                    max_size = 4096 if parts[1] in ('recognize', 'review-note') else 1024
                    if self.headers.get_content_type() != 'application/json' or not 0 < size <= max_size:
                        self.close_connection = True
                        return self.send(400, dict(error='invalid request'))
                    try:
                        body = json.loads(self.rfile.read(size))
                    except (ValueError, UnicodeError):
                        body = None
                    if not isinstance(body, dict):
                        return self.send(400, dict(error='invalid request'))
                    if parts[1] == 'undo-review':
                        try:
                            removed = recognition.undo(db, user['id'], body.get('key'), body.get('at'))
                        except ValueError as err:
                            return self.send(400, dict(error=str(err)))
                        db.commit()
                        return self.send(200, dict(ok=True, removed=removed))
                    if parts[1] == 'review-note':
                        key, cue_id = body.get('key'), body.get('cue')
                        if not isinstance(key, str) or (cue_id is not None and not isinstance(cue_id, str)):
                            return self.send(400, dict(error='Invalid encounter or cue.'))
                        card = db.execute(
                            'SELECT c.* FROM clips c JOIN votes v USING(key) WHERE c.key=? AND v.who=?',
                            (key, user['id']),
                        ).fetchone()
                        if not card:
                            return self.send(403, dict(error='Save your answer to leave feedback.'))
                        cue = (
                            next(
                                (
                                    candidate
                                    for candidate in evidence_for_card(card)['cues']
                                    if candidate['id'] == cue_id
                                ),
                                None,
                            )
                            if cue_id
                            else None
                        )
                        if cue_id and not cue:
                            return self.send(
                                409, dict(error='This movement cue changed. Reopen the encounter to review it.')
                            )
                        try:
                            recognition.save_review_note(
                                db, user['id'], key, body.get('note', ''), cue, body.get('flagged', True)
                            )
                        except ValueError as err:
                            return self.send(400, dict(error=str(err)))
                    elif parts[1] == 'grant':
                        if user['role'] != 'admin':
                            return self.send(403, dict(error='admin required'))
                        if body.get('role') not in ('expert', 'member') or not str(body.get('id', '')).isdigit():
                            return self.send(400, dict(error='invalid grant'))
                        if not recognition.set_role(db, body['id'], body['role']):
                            return self.send(404, dict(error='reviewer unavailable'))
                    elif parts[1] == 'trash':
                        try:
                            scope = 'demo' if body.get('stem') else 'clip'
                            recognition.trash(
                                db,
                                user['id'],
                                user['role'],
                                scope,
                                body.get('stem') or body.get('key'),
                                restore=bool(body.get('restore')),
                            )
                        except ValueError as err:
                            return self.send(
                                403 if str(err) in ('experts only', 'only the admin can trash a whole demo') else 400,
                                dict(error=str(err)),
                            )
                    elif parts[1] == 'badge':
                        if user['role'] != 'admin':
                            return self.send(403, dict(error='admin required'))
                        who = str(body.get('id', ''))
                        try:
                            if body.get('remove'):
                                recognition.remove_badge(db, who, str(body.get('slug', '')))
                            else:
                                recognition.assign_badge(
                                    db, user['id'], who, body.get('label'), body.get('icon', ''), body.get('image', '')
                                )
                        except ValueError as err:
                            return self.send(400, dict(error=str(err)))
                    else:
                        # recognize: the reviewer's answer for one clip
                        try:
                            saved_at = recognition.vote(
                                db,
                                user['id'],
                                body.get('key'),
                                body.get('answer'),
                                note=body.get('note', ''),
                                varies=body.get('varies', False),
                                level3=body.get('level3'),
                            )
                        except ValueError as err:
                            return self.send(400, dict(error=str(err)))
                        db.commit()
                        return self.send(200, dict(ok=True, at=saved_at))
                    db.commit()
                    return self.send(200, dict(ok=True))
                if not recognition.allowed(db, self):
                    self.close_connection = True
                    return self.send(403, dict(error='permission required'))

            # ---- reviewers with permission
            if parts[:2] == ['api', 'upload']:
                length = int(self.headers.get('Content-Length') or 0)
                result = upload(urllib.parse.unquote(parts[2]) if len(parts) > 2 else '', self.rfile, length)
                if result.get('ok') and not result.get('exists'):
                    result['job'] = start_analyse(result['stem'])
                return self.send(200, result)
            # chunked upload (tf2.top: Cloudflare's 100 MB body limit)
            if parts[:2] == ['api', 'uploadpart']:
                params = urllib.parse.parse_qs(url.query)
                arg = lambda name: (params.get(name) or [''])[0]  # noqa: E731
                length = int(self.headers.get('Content-Length') or 0)
                result = upload_part(
                    urllib.parse.unquote(parts[2]) if len(parts) > 2 else '',
                    arg('id'),
                    int(arg('i') or -1),
                    int(arg('n') or 0),
                    int(arg('size') or 0),
                    self.rfile,
                    length,
                )
                if result.get('ok') and 'stem' in result and not result.get('exists'):
                    result['job'] = start_analyse(result['stem'])
                return self.send(200, result)
            if parts[:2] == ['api', 'feedback']:
                length = int(self.headers.get('Content-Length') or 0)
                if length <= 0 or length > 4096:
                    return self.send(400, dict(ok=False, error='bad size'))
                body = json.loads(self.rfile.read(length).decode('utf-8', 'replace'))
                who = self.headers.get('CF-Connecting-IP') or self.client_address[0]
                return self.send(200, feedback_add(body if isinstance(body, dict) else {}, who))
            # a demo already in the inbox folder
            if parts[:2] == ['api', 'ingest']:
                return self.send(200, dict(ok=True, stem=parts[2], job=start_analyse(parts[2])))
            return self.send(404, dict(error='no route'))
        except Exception as exc:  # noqa
            return self.send(500, dict(error='%s: %s' % (type(exc).__name__, exc)))


# ---------------------------------------------------------------- feedback
# "that reading is wrong, it was level X / can't tell" on any level reading
FEEDBACK = os.path.join(DATA, 'feedback.jsonl')
FB_SAYS = ('right', 'wrong', '3', '0', '1', '1i', '3/1', '3/4', '4', '4.1', '4.2', '4.3', 'cant_tell', 'not_a_fight')
FB_KINDS = ('demo_level', 'moment', 'why', 'demo_player', 'swipe')
_fb_lock = threading.Lock()
# visitor -> recent submit times (memory only; nothing about the visitor is stored)
_fb_rate = {}


def feedback_add(body, visitor):
    """Append one flag. body: {stem, a, vs, b, kind, shown, says, note}.
    Returns the stored row (with names) or an error."""
    import time, hashlib

    now = time.time()
    visitor_key = hashlib.sha1(visitor.encode()).hexdigest()[:16]
    recent = [stamp for stamp in _fb_rate.get(visitor_key, []) if now - stamp < 600]
    # the Swipe page is made for quick answers
    if len(recent) >= (300 if body.get('kind') == 'swipe' else 40):
        return dict(ok=False, error='too many flags in 10 minutes, try later')
    try:
        stem = safe_stem(str(body.get('stem', '')))
        a, vs, b = int(body.get('a', -1)), int(body.get('vs', -1)), int(body.get('b', -1))
        kind, says = str(body.get('kind', '')), str(body.get('says', ''))
        shown = str(body.get('shown', ''))[:40]
        note = str(body.get('note', ''))[:500].strip()
        end_block = int(body.get('e', -1))
    except Exception:  # noqa
        return dict(ok=False, error='bad request')
    if kind not in FB_KINDS or says not in FB_SAYS:
        return dict(ok=False, error='unknown kind / answer')
    if not os.path.exists(os.path.join(ptrack.OUT, stem + '.npz')):
        return dict(ok=False, error='unknown demo')
    tracks = get_pt(stem)
    name_of = lambda col: tracks.cols[col]['name'] if 0 <= col < len(tracks.cols) else None  # noqa: E731
    sid_of = lambda col: tracks.cols[col]['sid'] if 0 <= col < len(tracks.cols) else None  # noqa: E731
    row = dict(
        ts=int(now),
        stem=stem,
        a=a,
        vs=vs,
        b=b,
        t_s=round(b * tracks.block_s, 1) if b >= 0 else None,
        kind=kind,
        shown=shown,
        says=says,
        note=note,
        a_name=name_of(a),
        vs_name=name_of(vs),
        vs_sid=sid_of(vs),
        vs_cls=int(tracks.cols[vs]['cls']) if 0 <= vs < len(tracks.cols) else None,
    )
    if end_block >= 0:
        row['e'] = end_block
    with _fb_lock:
        if os.path.exists(FEEDBACK) and os.path.getsize(FEEDBACK) > 50 << 20:
            return dict(ok=False, error='feedback store full')
        with open(FEEDBACK, 'a') as out_file:
            out_file.write(json.dumps(row, ensure_ascii=False) + '\n')
    _fb_rate[visitor_key] = recent + [now]
    return dict(ok=True, row=row)


# ---------------------------------------------------------------- Swipe page
# the fights whose level reading is the least sure, one trimmed clip at a time
SWIPE_CLIP_S = 8.0
# level code -> its family, to compare a fight's windows with his level in that demo
_LEVEL_FAMILY = {'0': '0', '1': '1', '3': '3', '3j': '3', '4': '4', '4.1': '4', '4.2': '4'}


@lru_cache(maxsize=1)
def swipe_pool():
    """[(score, row index)] over every fight with a level reading, most unsure first.
    Unsure = the fight's own windows split between levels, the player's level in that demo is not clear, or this
    fight reads differently from his level in that demo. Short fights (2-10 s) are preferred: they fit one clip."""
    from cstrafe.profiles import profile as fight_profile

    fights = STATE.fights
    if fights is None or len(fights) == 0:
        return []
    fights = fights[fights['mode'].notna()]
    out = []
    for (stem, a, cls), group in fights.groupby(['stem', 'a', 'a_cls']):
        sid = group.a_sid.iloc[0]
        here = fight_profile(group, sid, cls, stem=stem) if sid else {}
        label, state = here.get('label'), here.get('state')
        for index, row in group.iterrows():
            # the fight's windows per level family
            family_windows = {}
            for code, family in _LEVEL_FAMILY.items():
                family_windows[family] = family_windows.get(family, 0) + int(row.get('n_' + code, 0) or 0)
            total = sum(family_windows.values())
            top_share = max(family_windows.values()) / total if total else 1.0
            score = (1.0 - top_share) + (0.5 if state in ('unsure', 'mixed', None) else 0.0)
            base = (label or '').split(' + ')[0].replace('3/', '').replace('4.3/', '')
            if label and _LEVEL_FAMILY.get(
                row['mode'] if row['mode'] != '1i' else '1', row['mode']
            ) != _LEVEL_FAMILY.get(base.replace(' inside', ''), base):
                score += 0.3
            if not (2.0 <= row.dur <= 10.0):
                score -= 0.3
            out.append((round(score, 3), int(index)))
    out.sort(key=lambda item: -item[0])
    return out


def swipe_counts():
    counts = {}
    for row in feedback_list(limit=10**7):
        if row.get('kind') == 'swipe':
            key = '%s:%s:%s:%s' % (row['stem'], row['vs'], row['a'], row['b'])
            counts[key] = counts.get(key, 0) + 1
    return counts


def swipe_batch(n=8, skip=(), seed=None):
    """n cards from the most unsure ~3000 fights (random among them, so two people do not get the same order);
    none that 2 people already answered.
    card: the clip (watched from the enemy's eyes: a = enemy, vs = him), what the app read, his level in that demo
    and his other fights there."""
    import random
    from cstrafe.profiles import profile as fight_profile

    pool = swipe_pool()[:3000]
    if not pool:
        return []
    done = swipe_counts()
    skip = set(skip)
    rng = random.Random(seed)
    order = [index for _, index in pool]
    rng.shuffle(order)
    fights = STATE.fights
    out = []
    for index in order:
        fight = fights.loc[index]
        key = '%s:%d:%d:%d' % (fight.stem, fight.a, fight.b, fight.s0)
        if key in skip or done.get(key, 0) >= 2:
            continue
        his_fights = fights[(fights.stem == fight.stem) & (fights.a == fight.a)]
        sid = fight.a_sid
        here = fight_profile(his_fights, sid, int(fight.a_cls), stem=fight.stem) if sid else {}
        block_s = float(fight.dur) / max(int(fight.s1 - fight.s0), 1)
        end = int(min(fight.s1, fight.s0 + round(SWIPE_CLIP_S / block_s)))
        other_fights = [
            dict(
                t_s=float(other.t_s),
                s0=int(other.s0),
                e=int(min(other.s1, other.s0 + round(SWIPE_CLIP_S / block_s))),
                b=int(other.b),
                vs_name=other.b_name,
                level=other['mode'] if isinstance(other['mode'], str) else None,
                dur=float(other.dur),
            )
            for _, other in his_fights.sort_values('s0').iterrows()
            if int(other.s0) != int(fight.s0)
        ][:12]
        out.append(
            dict(
                key=key,
                stem=fight.stem,
                map=fight['map'],
                a=int(fight.b),
                vs=int(fight.a),
                s0=int(fight.s0),
                e=end,
                dur=float(fight.dur),
                t_s=float(fight.t_s),
                name=fight.a_name,
                cls=int(fight.a_cls),
                enemy=fight.b_name,
                enemy_cls=int(fight.b_cls),
                read=fight['mode'],
                why=fight_reason(fight),
                here=dict(label=here.get('label'), state=here.get('state'), fights=here.get('n_fights')),
                other=other_fights,
            )
        )
        if len(out) >= n:
            break
    return out


def feedback_list(stem=None, vs=None, limit=1000):
    if not os.path.exists(FEEDBACK):
        return []
    rows = []
    for line in open(FEEDBACK, encoding='utf-8'):
        try:
            row = json.loads(line)
        except Exception:  # noqa
            continue
        if stem and row.get('stem') != stem:
            continue
        if vs is not None and row.get('vs') != vs:
            continue
        rows.append(row)
    return rows[-limit:][::-1]


def serve(port=8765, host='127.0.0.1'):
    os.makedirs(INBOX, exist_ok=True)
    server = ThreadingHTTPServer((host, port), RequestHandler)

    def warm():
        # the level filter of the player list needs every verdict once
        try:
            for sid in leveled_sids():
                verdict(sid, None)
            print('verdicts warm', flush=True)
            swipe_pool()
            print('swipe queue warm', flush=True)
        except Exception as exc:  # noqa
            print('warm failed:', exc, flush=True)

    threading.Thread(target=review_queue.sample_all, daemon=True).start()
    threading.Thread(target=warm, daemon=True).start()
    print('SpyCoach on http://%s:%d  (drop .dem files into %s and press "ingest")' % (host, port, INBOX), flush=True)
    server.serve_forever()


if __name__ == '__main__':
    serve(int(sys.argv[1]) if len(sys.argv) > 1 else 8765)
