"""SpyCoach local app: `python -m spycoach serve [--port 8765]`.  Everything loads on demand; any demo in the corpus, any player (SteamID or name).
Routes (JSON unless noted): /api/corpus /api/players?q= /api/player/<sid> /api/demo/<stem> /api/demo/<stem>/tracks (binary, gzip) /api/map/<name> /api/pair/<stem>/<a>/<b>
/api/cstrafe /api/ai/<stem>/<a>/<b>/<block> /api/inbox (GET list, POST ingest)
"""
import gzip, json, os, random, struct, subprocess, sys, threading, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from functools import lru_cache
from urllib.error import HTTPError, URLError
import numpy as np
from cstrafe.levels import CONFIRMED_PROFILES, CONFIRMED_PROFILE_NAMES, confirmed_level
import demo.ptrack as P
import demo.pairs as PR
import demo.mapgeo as G
import demo.pstate as PS
from demo.corpus import events_of, CLASS_NAMES
from spycore.paths import DATA, DATA_ROOT, FINDINGS
from spycoach.app import recognition as R, review_queue as Q

HERE = os.path.dirname(os.path.abspath(__file__))
D = DATA
INBOX = os.path.join(D, 'inbox')
SITE = os.environ.get('SPYCOACH_SITE_DATA', os.path.join(DATA_ROOT, 'site'))     # static files that are data, not code (the bot's exported net for /#/fight)
_lock = threading.Lock()


def jload(p, default=None):
    try:
        return json.load(open(p))
    except Exception:  # noqa
        return default


class State:
    def __init__(self):
        self.reload()

    def reload(self):
        self.corpus = jload(os.path.join(D, 'corpus.json'), [])
        self.players = jload(os.path.join(D, 'players_index.json'), {})
        for sid, name in CONFIRMED_PROFILE_NAMES.items():
            player = self.players.get(sid)
            if player and player['name'] != name:
                player['aliases'] = [p for p in [player['name'], *player['aliases']] if p != name]
                player['name'] = name
        links = jload(os.path.join(D, 'players_links.json'), {})
        self.h2h, self.sid_demos = links.get('h2h', {}), links.get('sid_demos', {})
        try:
            from cstrafe.profiles import load_table
            self.fights = load_table()
        except Exception as e:  # noqa
            print('no fight table:', e)
            import pandas as pd
            self.fights = pd.DataFrame()
        self.corpus_by = {r['stem']: r for r in self.corpus}
        names = {}                                                         # demo -> every player name in it, so the Demos filter finds a player
        for sid, L in self.sid_demos.items():
            nm = (self.players.get(sid) or {}).get('name')
            if nm:
                for st in L:
                    names.setdefault(st[0], set()).add(nm)
        for r in self.corpus:
            r['players'] = ' '.join(sorted(names.get(r['stem'], ())))
        self.names = []                                                    # search index
        for sid, p in self.players.items():
            self.names.append((sid, (p['name'] + ' ' + ' '.join(p['aliases'])).lower(), p))
        self.cstrafe = jload(os.path.join(FINDINGS, 'V3', 'cstrafe.json'), {})
        self.ai = jload(os.path.join(FINDINGS, 'V3', 'ai.json'), {})


S = State()


@lru_cache(maxsize=8)
def get_pt(stem):
    return P.PT(stem)


def is_spy_duel(pt, a, b, start):
    if not (0<=start<len(pt.grid) and 0<=min(a,b) and max(a,b)<len(pt.cols)):
        return False
    return bool((pt.A['cls'][start,[a,b]]==8).all())


@lru_cache(maxsize=32768)
def is_spy_mge(stem, a, b, start):
    map_name=S.corpus_by.get(stem,{}).get('map') or ''
    return map_name.lower().startswith(('mge_','tr_spy_')) and is_spy_duel(get_pt(stem),a,b,start)


@lru_cache(maxsize=96)
def _class_grid(stem):
    """Only the class array of a demo (the queue asks about thousands of clips; loading whole tracks for each would thrash get_pt's cache)."""
    with np.load(os.path.join(P.OUT, stem + '.npz')) as z:
        return z['cls']


@lru_cache(maxsize=32768)
def is_spy_duel_clip(stem, a, b, start):
    try:
        cls = _class_grid(stem)
        return bool(0 <= start < len(cls) and max(a, b) < cls.shape[1] and cls[start, a] == 8 and cls[start, b] == 8)
    except Exception:  # noqa: a demo that will not load is not a spy duel, the clip route reports it
        return False


@lru_cache(maxsize=32768)
def involves_spy_clip(stem, a, b, start, end):
    """The player being READ (b) is a spy at any block of the clip. Who he fights (a) does not matter. Class data is the REAL class, so a spy disguised as a scout counts
    too (reading him means recognising a spy). A demo that will not load counts as spy: when in doubt the clip stays out of the filtered queue."""
    try:
        cls = _class_grid(stem)
        if b >= cls.shape[1]:
            return True
        return bool((cls[max(0, start):end + 1, b] == 8).any())
    except Exception:  # noqa
        return True


CLIP_S = 15.0                 # a Swipe clip is shown for at least this long (stored clips are 3-8 s; extended when served so their keys and votes stay)


@lru_cache(maxsize=96)
def _alive_grid(stem):
    """(blocks x players) bool: the player is alive (dead players have no position in the track store)"""
    with np.load(os.path.join(P.OUT, stem + '.npz')) as z:
        return np.isfinite(z['x'])


def clip_end(c):
    """last block of the clip as served: CLIP_S seconds after its start, but it ends at the first respawn of either player after a REAL death (a kill event) inside the
    clip, even when the full length is not there yet. Tracks also have short gaps with no position that are not deaths, so the death comes from the events and the
    respawn is the first block after it where he is alive for 4 blocks in a row. (The viewer still stops the clip on its own when the demo ends.)"""
    try:
        pt = get_pt(c['stem'])
        n, s = len(pt.grid), c['s']
        end = int(min(n - 1, max(c['e'], s + round(CLIP_S / pt.block_s))))
        alive = _alive_grid(c['stem'])
        t_lo, step = pt.meta['t_lo'], pt.meta['block']
        first = end
        for e in get_events(c['stem']):
            if e['type'] != 'death' or e['vic'] not in (c['a'], c['b']):
                continue
            d = int(round((e['tick'] - t_lo) / step))
            if not s <= d <= end:
                continue
            col = alive[:, e['vic']]
            for k in range(d + 1, min(end, n - 4) + 1):
                if col[k:k + 4].all():
                    first = min(first, k)
                    break
        return int(max(s + round(3 / pt.block_s), first)) if first < end else end
    except Exception:  # noqa
        return c['e']


@lru_cache(maxsize=256)
def swipe_evidence(stem, a, b, start, end):
    from cstrafe.engage import OUT as ENG
    from . import review_evidence

    pt = get_pt(stem)
    fights = jload(os.path.join(ENG, stem + '.json'), {}).get('fights', [])
    read = review_evidence.prediction(fights, a, b, start, end + 1, pt.block_s)
    map_name = pt.meta['map']
    cues = review_evidence.movement_cues(pt, a, b, start, end + 1, G.geo(map_name) if map_name else None, get_pstate(stem))
    return dict(read=read, cues=cues)


def evidence_for_card(card):
    return swipe_evidence(card['stem'], card['a'], card['b'], card['s'], clip_end(card))


SPY_DUEL_RATE = 0.12          # share of spy v spy clips that pass the automatic queue (direct links always work)


@lru_cache(maxsize=4096)
def map_blacklisted(stem):
    from demo.blacklist import blocked
    return blocked(S.corpus_by.get(stem,{}).get('map'))


def swipe_filter(no_spy=False, players=()):
    """defer(clip): maps on the blacklist never; the same player is not shown on a different class than the one already shown this session
    (players = ['subject:cls', ...]); no_spy: every clip whose READ player is a spy is hidden, else spy v spy is rare."""
    shown = {}
    for t in players:
        subject, _, cls = t.partition(':')
        if subject and cls.isdigit():
            shown.setdefault(subject, set()).add(int(cls))

    def defer(c):
        if map_blacklisted(c['stem']):
            return True
        if confirmed_level(c['subject'], c['cls']):
            return True
        if c['subject'] and shown.get(c['subject']) and int(c['cls']) not in shown[c['subject']]:
            return True
        if no_spy:
            return involves_spy_clip(c['stem'], c['a'], c['b'], c['s'], c['e'])
        return swipe_defer(c)
    return defer


def swipe_defer(c):
    """Spy v spy duels are rarer: each one passes with probability SPY_DUEL_RATE (spy duels on MGE / spy training maps count as well)."""
    return is_spy_duel_clip(c['stem'],c['a'],c['b'],c['s']) and random.random()>=SPY_DUEL_RATE


def swipe_group_ok(first, other):
    """A card group is one player on one class, all spy duels or none (so a lone duel is not stripped of the player's other encounters)."""
    if map_blacklisted(other['stem']) or other['cls']!=first['cls'] or other['subject']!=first['subject']:
        return False
    return is_spy_duel_clip(first['stem'],first['a'],first['b'],first['s'])==is_spy_duel_clip(other['stem'],other['a'],other['b'],other['s'])


@lru_cache(maxsize=8)
def get_pstate(stem):
    """player state per block (demo/pstate.py): weapon, cloak, disguise, Dead Ringer, hand raised; known = 0 everywhere when the demo has no pstate.bin"""
    return PS.blocks(get_pt(stem))


@lru_cache(maxsize=8)
def get_events(stem):
    return events_of(stem, get_pt(stem))


def demo_meta(stem):
    pt = get_pt(stem)
    ev = get_events(stem)
    t_lo, step = pt.meta['t_lo'], pt.meta['block']

    def blk(t):
        return int(round((t - t_lo) / step))
    cols = [dict(i=i, name=c['name'], sid=c['sid'], cls=c['cls'], team=c['team'], recorder=c['recorder'], ent=c['ent'], alive_s=round(c['n_alive'] * pt.block_s, 1)) for i, c in enumerate(pt.cols)]
    events = []
    for e in ev:
        if e['type'] == 'death' or (e['type'] == 'hurt' and e['wid'] == 7):
            events.append(dict(b=blk(e['tick']), t=e['type'], a=e['att'], v=e['vic'], w=e['w'] or ('knife' if e['wid'] == 7 else ''), stab=e['stab'], kill=e['kill'], dmg=e['dmg']))
    sw = []
    if pt.rec is not None:
        for s in PR.swings(pt, ev):
            sw.append(dict(b=s['block'], tgt=s['target'], r=round(s['range']), res=s['result']))
    presses, knife_known = [], False
    if pt.rec is not None:                                     # attack presses of the recorder (knife cooldown in the HUD): only those made with the knife out, when the weapon is known
        B = get_pstate(stem); r = pt.rec
        for t in sorted({blk(int(t)) for t in pt.press_ticks}):
            if 0 <= t < len(pt.grid) and B['wknown'][t, r] > 0:
                knife_known = True
                if B['knife'][t, r] > 0:
                    presses.append(t)
            elif not (0 <= t < len(pt.grid) and B['known'][t, r] > 0):
                presses.append(t)
    for e in ev:
        if e['type'] == 'feign':
            events.append(dict(b=blk(e['tick']), t='feign', a=e['att'], v=e['vic'], w=e['w'] or '', stab=0, kill=0, dmg=0))
    return dict(stem=stem, map=pt.meta['map'], n=int(len(pt.grid)), block_s=pt.block_s, presses=presses, knife_known=knife_known, pstate=bool(PS.available(stem)), tick_s=pt.meta['tick_s'], t_lo=t_lo, rec=pt.rec, cols=cols, events=events, swings=sw,
                key_agree=pt.meta['key_agree_distinguishable'], extra=pt.meta.get('extra'), dur_s=round(len(pt.grid) * pt.block_s, 1), corpus=S.corpus_by.get(stem, {}))


I16 = np.int16
NAN16 = -32768


def tracks_bytes(stem):
    pt = get_pt(stem)
    A = pt.A
    n, m = A['x'].shape

    def q(a, scale=1.0, dt=I16, nanv=NAN16):
        v = np.where(np.isfinite(a), np.rint(a * scale), nanv)
        return v.astype(dt)

    def yawq(a):
        y = np.where(np.isfinite(a), ((a + 180) % 360) - 180, np.nan)
        return q(y, 50.0)
    f = [('x', q(A['x'])), ('y', q(A['y'])), ('z', q(A['z'])), ('yaw', yawq(A['yaw'])), ('pitch', q(A['pitch'], 100.0)), ('hp', q(A['hp'])),
         ('cls', q(A['cls'], 1, np.int8, -128)), ('kf', q(A['kf'], 1, np.int8, -128)), ('ks', q(A['ks'], 1, np.int8, -128)), ('rkf', q(A['rkf'], 1, np.int8, -128)),
         ('rks', q(A['rks'], 1, np.int8, -128)), ('atk', q(A['atk'], 1, np.int8, -128))]
    # player state (demo/pstate.py), one int8 bit field + disguise class; -128 = unknown
    # st bits: 1 knife out, 2 other melee, 4 gun/other weapon, 8 cloaked, 16 disguised, 32 Dead Ringer fake death, 64 hand raised (backstab possible)
    B = get_pstate(stem)
    st = ((B['knife'] > 0) * 1 + ((B['melee'] > 0) & (B['knife'] == 0)) * 2 + ((B['wknown'] > 0) & (B['melee'] == 0)) * 4 + (B['cloaked'] > 0) * 8 + (B['disguised'] > 0) * 16
          + (B['feign'] > 0) * 32 + (B['backstab'] > 0) * 64).astype(np.int8)
    st = np.where(B['known'] > 0, st, -128).astype(np.int8)
    # chg (Demoknight, TODO 5): 1 shield equipped, 2 charging; charge meter 0..100 in 'cm'
    chg = ((B['shield'] > 0) * 1 + (B['charging'] > 0) * 2).astype(np.int8)
    f += [('st', st), ('dcls', np.where(B['known'] > 0, B['dclass'], -128).astype(np.int8)),
          ('chg', np.where(B['known'] > 0, chg, -128).astype(np.int8)), ('cm', np.where(B['known'] > 0, np.clip(B['charge'], 0, 100), -128).astype(np.int8)),
          ('wd', np.where((B['known'] > 0) & (B['wdef'] > 0) & (B['wdef'] < 32767), B['wdef'], -1).astype(np.int16))]       # active weapon item index (tools/items.py), -1 unknown
    head = json.dumps(dict(n=n, m=m, fields=[(k, str(v.dtype)) for k, v in f], yaw_scale=50, pitch_scale=100)).encode()
    body = b''.join(np.ascontiguousarray(v).tobytes() for _, v in f)
    return struct.pack('<I', len(head)) + head + body


def pair_series(stem, a, b):
    pt = get_pt(stem)
    pr = PR.pair(pt, a, b)
    geo = G.geo(pt.meta['map'])
    out = {}
    for k in ['d', 'dz', 'rear_a', 'rear_b', 'aim_a', 'aim_b', 'vr_a', 'vt_a', 'vr_b', 'vt_b', 'speed_a', 'speed_b', 'orb', 'vfwd_b', 'vside_b', 'vfwd_a', 'vside_a']:
        out[k] = [None if not np.isfinite(x) else round(float(x), 1) for x in pr[k]]
    if geo is not None:
        for nm, c in (('wall_a', a), ('wall_b', b)):
            w = geo.wall_dist(pt.A['x'][:, c], pt.A['y'][:, c], pt.A['z'][:, c], 300.0)
            out[nm] = [None if not np.isfinite(x) else round(float(x)) for x in w]
    return out


def leveled_sids():
    """players who can have a level at all (a fight or an encounter with a recorder)"""
    out = set(CONFIRMED_PROFILES)
    if S.fights is not None and len(S.fights):
        out |= set(S.fights.a_sid.dropna().astype(str))
    df = dlevels_index()
    if df is not None and len(df):
        out |= set(df.sid.dropna().astype(str))
    return out


def lv_match(v, want):
    """level filter of the player list: 'any' = has a level; '1' also matches 1 inside and 3/1; '4' also 4.1 and 3/4; 'multiple'; or an exact code"""
    if not v:
        return False
    if want == 'any':
        return True
    codes = (v.get('alt') or []) if v['code'] == 'multiple' else [v['code']]
    if want == 'multiple':
        return v['code'] == 'multiple'
    fam = {'1': ('1', '1i', '3/1'), '4': ('4', '4.1', '3/4'), '3': ('3', '3/1', '3/4'), '0': ('0',)}.get(want, (want,))
    return any(c in fam or (c == '3/4.1/4.3' and want in ('3', '4', '4.1', '4.3')) for c in codes)


def search_players(q, limit=60, offset=0, sort='hours', lv=''):
    """all players, paged. q = name / old name / SteamID64 / [U:1:n] / profile URL; sort = hours | kills | demos | name; lv = level filter (lv_match)"""
    q = q.strip().lower()
    if q:
        sid = q
        if q.startswith('[u:1:'):
            try:
                sid = str(int(q[5:-1]) + P.STEAM_BASE)
            except Exception:  # noqa
                pass
        if 'steamcommunity.com/profiles/' in q:
            sid = q.rstrip('/').split('/')[-1]
        if sid in S.players:
            return dict(total=1, items=[brief(S.players[sid])])
        rows = [p for _, nm, p in S.names if q in nm]
    else:
        rows = list(S.players.values())
    if lv:
        ok = leveled_sids()
        rows = [p for p in rows if p['sid'] in ok and lv_match(verdict(p['sid'], None), lv)]
    key = {'hours': lambda p: -p['hours'], 'kills': lambda p: -sum(p['kills'].values()), 'demos': lambda p: -p['demos'], 'name': lambda p: p['name'].lower()}.get(sort, lambda p: -p['hours'])
    rows.sort(key=key)
    return dict(total=len(rows), items=[brief(p) for p in rows[offset:offset + limit]])


@lru_cache(maxsize=20000)
def top_level(sid):
    """his level on the class with the most fights that showed a level (clear / likely / mixed verdicts, as on the demo page), for the Players list.
    (Before 2026-11-26 'mixed' was skipped, so a spy main with many mixed fights was listed with the level of a class he played for minutes.)"""
    if label := confirmed_level(sid):
        return dict(label=label, cls=next(iter(CONFIRMED_PROFILES[sid])), state='confirmed')
    from cstrafe.profiles import profile as prof
    t = S.fights
    if t is None or len(t) == 0:
        return None
    d = t[t.a_sid == sid]
    if not len(d):
        return None
    best = None
    for cls, n in d.dropna(subset=['mode']).a_cls.value_counts().items():
        p = prof(t, sid, int(cls))
        if p.get('state') in ('clear', 'likely', 'mixed') and p.get('label'):
            best = dict(label=p['label'], cls=int(cls), state=p['state'])
            break
    return best


def brief(p):
    return dict(sid=p['sid'], name=p['name'], aliases=p['aliases'][:3], classes=list(p['secs_cls']), demos=p['demos'], hours=p['hours'], kills=sum(p['kills'].values()), deaths=sum(p['deaths'].values()), stabs=p['stabs'], lv=list_level(p['sid']), level=top_level(p['sid']))


@lru_cache(maxsize=1)
def dlevels_index():
    import pandas as pd
    from spycoach.app.moments import DLV_INDEX
    return pd.read_pickle(DLV_INDEX) if os.path.exists(DLV_INDEX) else None


@lru_cache(maxsize=4096)
def encounter_level(sid, cls=None):
    """his level from the recording player's encounters with him (stabs, swings, fights; the 1.5 s before each), over all demos -- the viewer's 'his level in this demo', summed.
    dict(level, sure, n, demos=[dict(stem, col?, level, n)]) or None"""
    from spycoach.app.moments import demo_levels
    df = dlevels_index()
    if df is None or not len(df):
        return None
    r = df[df.sid == sid]
    if cls is not None:
        r = r[r.cls == int(cls)]
    if not len(r):
        return None
    moms = [dict(kind=k, lvl=l, tags=[l], vs=0, b=int(b)) for k, l, b in zip(r.kind, r.lvl, r.b)]
    L = demo_levels(moms).get(0)
    if not L:
        return None
    per = []
    for stem, g in r.groupby('stem'):
        d = demo_levels([dict(kind=k, lvl=l, tags=[l], vs=0, b=int(b)) for k, l, b in zip(g.kind, g.lvl, g.b)]).get(0)
        if d:
            per.append(dict(stem=stem, level=d['level'], sure=d['sure'], n=d['n'], b=int(g.b.min())))
    per.sort(key=lambda d: d['stem'], reverse=True)
    return dict(level=L['level'], sure=L['sure'], n=L['n'], votes=L['votes'], demos=per)


@lru_cache(maxsize=40000)
def verdict(sid, cls=None):
    """THE level of a player (one class, or all classes when cls is None). Every screen shows this one: the player list, the player page headline, the viewer's fallback.
    1. his fights against everyone (cstrafe.profiles) when they give a clear/likely read, 'multiple' when he switches (state mixed or a '+' label);
    2. otherwise your encounters with him (stabs, swings, fights; moments.demo_levels summed over demos);
    3. otherwise the unsure read from his fights.
    -> dict(code, sure, src, fights, encounters, alt) with code an LV code ('1', '1i', '3/1', '3/4', '4', '4.1', '0', '3') or 'multiple'; alt = the levels he switches between."""
    if code := confirmed_level(sid, cls):
        return dict(code=code, sure=True, src='confirmed', fights=0, encounters=0, alt=[])
    try:
        from cstrafe.profiles import profile as prof
        L = prof(S.fights, sid, cls, None) if S.fights is not None and len(S.fights) else {}
    except Exception:  # noqa
        L = {}
    E = encounter_level(sid, cls)
    lab, state = L.get('label'), L.get('state')
    norm = lambda x: {'4/4.1': '4', '3/4/4.1': '3/4', '1 inside': '1i', '3/1 inside': '3/1', '3/0': '3'}.get(x.strip(), x.strip())
    base = dict(fights=L.get('voting_fights') or 0, encounters=(E or {}).get('n') or 0)
    if lab and (state == 'mixed' or ' + ' in lab):
        alt = [norm(x) for x in lab.split(' + ')] if ' + ' in lab else [k for k, v in sorted((L.get('shares') or {}).items(), key=lambda t: -t[1]) if v >= 0.2 and k != '3']
        return dict(base, code='multiple', sure=True, src='fights', alt=alt[:3])
    if lab and state in ('clear', 'likely'):
        return dict(base, code=norm(lab), sure=True, src='fights', alt=[])
    if E:
        return dict(base, code=E['level'], sure=E['sure'], src='encounters', alt=[])
    if lab and state == 'unsure':
        return dict(base, code=norm(lab), sure=False, src='fights', alt=[])
    return None


def list_level(sid):
    return verdict(sid, None)


def counter_plan(level_label):
    """prescribed stab + measured success per stab type for a level (from the circle-strafing study) and the turner branch"""
    if not level_label or not S.cstrafe:
        return None
    base = level_label.replace('3/', '').split(' + ')[0]
    lvl = {'4/4.1': '4', '1 inside': '1i'}.get(base, base)
    claims = {c['id']: c for c in S.cstrafe.get('claims', [])}
    from cstrafe.levels import PRESCRIBED
    cells = [r for r in claims.get('C10b', {}).get('table', []) if r.get('level') == {'1i': '1'}.get(lvl, lvl) and r.get('n', 0) >= 40]
    cells.sort(key=lambda r: -r['rate'])
    out = dict(level=lvl, prescribed=PRESCRIBED.get(lvl), measured=[dict(stab=r['stab_type'], rate=r['rate'], n=r['n']) for r in cells])
    if lvl in ('1', '1i') and 'C17' in claims:
        c17 = claims['C17']
        out['turner'] = dict(verdict=c17['verdict'], why=c17['why'])
    return out


def levels_block(sid, cls=None, vs=None):
    from cstrafe.profiles import profile
    if S.fights is None or len(S.fights) == 0:
        return None
    p = profile(S.fights, sid, cls, vs)
    p['counter'] = counter_plan(p.get('label')) if p.get('state') in ('clear', 'likely', 'mixed') else None
    return p


def profile(sid, vs=None):
    p = S.players.get(sid)
    if not p:
        return None
    classes = []
    recorded = {CLASS_NAMES[c]: 0 for c in CONFIRMED_PROFILES.get(sid, {})} | p['secs_cls']
    for cn, secs in sorted(recorded.items(), key=lambda t: -t[1]):
        cid = {v: k for k, v in CLASS_NAMES.items()}.get(cn)
        lv = levels_block(sid, cid, vs) if cid is not None else None
        if cid is None:
            continue
        classes.append(dict(cls=cid, cls_name=cn, secs=secs, levels=lv))
    opp = []
    me = sid
    seen = {}
    for k, v in S.h2h.items():
        a, b = k.split('|')
        if a == me:
            seen.setdefault(b, [0, 0, 0, 0])[0:2] = v
        elif b == me:
            seen.setdefault(a, [0, 0, 0, 0])[2:4] = v
    for o, v in sorted(seen.items(), key=lambda t: -(t[1][0] + t[1][2]))[:25]:
        op = S.players.get(o)
        opp.append(dict(sid=o, name=op['name'] if op else o, kills=v[0], stabs=v[1], deaths=v[2], stabbed=v[3]))
    demos = sorted(S.sid_demos.get(sid, []), key=lambda t: t[0], reverse=True)
    demos = [dict(stem=s, col=c, cls=CLASS_NAMES.get(cl, '?'), map=S.corpus_by.get(s, {}).get('map'), dur=S.corpus_by.get(s, {}).get('dur_s')) for s, c, cl in demos[:80]]
    with R.database() as db:
        reviewed = []
        for example in R.player_examples(db, sid):
            stem, col = example['stem'], example['b']
            if stem not in S.corpus_by or map_blacklisted(stem):
                continue
            # Clips imported before class attribution was fixed can have the
            # player's dominant class in cls. Use only the observed interval.
            try:
                classes_here = np.unique(_class_grid(stem)[example['s']:example['e'] + 1, col])
            except (OSError, IndexError, ValueError, KeyError):
                continue
            classes_here = classes_here[np.isin(classes_here, list(CLASS_NAMES))]
            if len(classes_here) == 1:
                reviewed.append(dict(example, cls=int(classes_here[0])))
    return dict(player=p, reviewed=reviewed, classes=classes, encounters={str(c['cls']): encounter_level(sid, c['cls']) for c in classes}, verdicts={str(c['cls']): verdict(sid, c['cls']) for c in classes}, list_level=list_level(sid), overall=levels_block(sid, None, vs), opponents=opp, demos=demos, swing=swing_table(sid), vs=vs, vs_name=(S.players.get(vs) or {}).get('name') if vs else None)


def fights_for(sid, cls=None, vs=None, limit=400, stem=None):
    t = S.fights
    if t is None or len(t) == 0:
        return dict(fights=[])
    d = t[t.a_sid == sid]
    if cls:
        d = d[d.a_cls == int(cls)]
    if vs:
        d = d[d.b_sid == vs]
    if stem:
        d = d[d.stem == stem]
    d = d.sort_values(['stem', 's0'], ascending=[False, True]).head(limit)
    out = [dict(stem=r.stem, fid=int(r.fid), a=int(r.a), b=int(r.b), s0=int(r.s0), s1=int(r.s1), cls=int(r.a_cls), why=fight_reason(r), dur=float(r.dur), t_s=float(r.t_s), vs_name=r.b_name, vs_sid=r.b_sid, vs_cls=CLASS_NAMES.get(int(r.b_cls), '?'),
                 level=r['mode'] if isinstance(r['mode'], str) else None, retreat=r.retreat, outcome=r.outcome) for _, r in d.iterrows()]
    return dict(fights=out, sid=sid)


def fight_reason(r):
    """one line: what he did in this fight (from the fight's summed window features)"""
    bits = []
    inf = r.w_with + r.w_around
    if inf >= 4:
        ws = r.w_with / inf
        bits.append('same sideways direction %d %%' % round(100 * ws))
    else:
        bits.append('the enemy hardly strafed')
    if r['mode'] in ('1', '1i'):
        bits.append('followed his change of direction')
    if r['mode'] == '1i':
        bits.append('turned the strafe')
    if r.w_rev_own >= 2:
        bits.append('changed direction on his own %d×' % r.w_rev_own)
    if r.w_backoff:
        bits.append('backed off after going around')
    if getattr(r, 'w_widen', 0):
        bits.append('kept widening the circle')
    if getattr(r, 'w_cuts', 0):
        bits.append('cut the inside of his curve %d×' % r.w_cuts)
    return ', '.join(bits)


def demo_levels(stem):
    """every player who really fought in this demo: his level HERE, his level over every demo (same class), WHY (plain sentences),
    the one stab that fits, and his fights here (to jump to). Levels v4 (cstrafe/movement.py)."""
    from cstrafe.profiles import profile as prof
    from cstrafe.levels import counter_code
    t = S.fights
    pt = get_pt(stem)
    roster = [dict(col=i, sid=c['sid'], name=c['name'], cls=c['cls'], is_rec=i == pt.rec) for i, c in enumerate(pt.cols) if c['team'] >= 2]
    rec = pt.rec
    context = dict(stem=stem, map=pt.meta['map'], rec=rec, rec_name=pt.cols[rec]['name'] if rec is not None else None,
                   roster=roster, dur_s=round(len(pt.grid) * pt.block_s, 1))
    if t is None or len(t) == 0:
        return dict(context, players=[], n_fights=0)
    d = t[t.stem == stem]
    out = []
    for (a, cls), g in d.groupby(['a', 'a_cls']):
        a = int(a); cls = int(cls); sid = g.a_sid.iloc[0]
        here = prof(d, sid, cls, stem=stem) if sid else prof(d[d.a == a].assign(a_sid='_'), '_', cls)
        allp = prof(t, sid, cls) if sid else None
        lab = here.get('label') if here.get('state') != 'none' else None
        lab_all = allp.get('label') if allp and allp.get('state') in ('clear', 'likely', 'mixed') else None
        known = confirmed_level(sid, cls)
        if known:
            lab_all = known
        use = lab_all or lab
        fights = [dict(t_s=float(r.t_s), s0=int(r.s0), s1=int(r.s1), dur=float(r.dur), b=int(r.b), vs_name=r.b_name, vs_cls=int(r.b_cls), level=r['mode'] if isinstance(r['mode'], str) else None, retreat=r.retreat,
                       outcome=r.outcome, why=fight_reason(r)) for _, r in g.sort_values('s0').iterrows()]
        out.append(dict(col=a, sid=sid, name=pt.cols[a]['name'], cls=cls, team=pt.cols[a]['team'], is_rec=(a == rec), vs_rec=bool((g.b == rec).any()) if rec is not None else False,
                        here=dict(label=lab, state=here.get('state'), confidence=here.get('confidence'), n_fights=here.get('n_fights'), voting=here.get('voting_fights'), why=here.get('why', [])),
                        corpus=dict(label=lab_all, state='confirmed' if known else allp.get('state'), n_fights=allp.get('n_fights', 0), demos=int(t[(t.a_sid == sid) & (t.a_cls == cls)].stem.nunique())) if allp else None,
                        stab=counter_code(use), fights=fights))
    out.sort(key=lambda p: (not p['vs_rec'], p['is_rec'], -len(p['fights'])))
    return dict(context, players=out, n_fights=int(len(d)))


def review_for(stem, a, b, s0):
    from cstrafe.engage import OUT as ENG
    from spycoach.app.review import review
    fi = None
    allf = json.load(open(os.path.join(ENG, stem + '.json')))['fights']
    for f in allf:
        if f['a'] == a and f['b'] == b and f['s0'] == s0:
            fi = f
            break
    if fi is None:
        raise ValueError('fight not found')
    pt = get_pt(stem)
    return review(pt, get_events(stem), fi, G.geo(pt.meta['map']), allf)


@lru_cache(maxsize=32)
def moments_for(stem, col):
    """every moment of one player in one demo (stabs by type, swings, deaths, fights with the opponent's level, chances); spycoach/app/moments.py"""
    from cstrafe.engage import OUT as ENG
    from spycoach.app.moments import moments
    from spycoach.app.review import span_levels, modal
    from cstrafe import movement as MV
    from cstrafe.profiles import fight_row
    pt = get_pt(stem)
    allf = (jload(os.path.join(ENG, stem + '.json'), {}) or {}).get('fights', [])
    fights = []
    for f in allf:
        if f['a'] != col:
            continue
        of = next((g for g in allf if g['a'] == f['b'] and g['b'] == col and g['s0'] < f['s1'] and g['s1'] > f['s0']), None)
        if of:
            opp_level = fight_row(stem, 0, of)['mode']
        else:
            lv = span_levels(pt, f['b'], col, f['s0'], f['s1'])
            pair, valid = MV.pair_exchange(pt, f['b'], col, f['s0'], f['s1'])
            opp_level = MV.encounter_level(modal(lv), pair, valid, pt.block_s)
        fights.append(dict(f, opp_level=opp_level))
    return moments(pt, get_events(stem), col, fights, chances=False)      # chances = 'what could have been possible': dropped (TODO Direction)


@lru_cache(maxsize=256)
def options_for(stem, a, b, block):
    from spycoach.app.moments import options
    return options(get_pt(stem), a, b, block)


@lru_cache(maxsize=32)
@lru_cache(maxsize=64)
def intent_for(stem, a, b):
    """what each of the two players is DOING over the next 1.5 s, per 2 blocks, as a level code (v4: cstrafe/movement.py, the same rule as the fights).
    'engaged' = he keeps his view on the other. Colours and labels the arrows; None = no information (the other one was not strafing)."""
    from cstrafe import movement as MV
    from cstrafe.engage import LEVEL_CODES, W
    pt = get_pt(stem)
    n = len(pt.grid)
    names = LEVEL_CODES + ['1i', '4.3']
    out = dict(stride=2, W=W, names=names)
    for who, (subj, oth) in (('a', (a, b)), ('b', (b, a))):
        M = MV.motion(pt, subj, oth)
        geo = G.geo(pt.meta['map']) if pt.meta['map'] else None
        if geo is not None:                                                # walls edge strafes out: same rule as the fights (cstrafe.engage)
            M['wall_a'] = geo.wall_dist(M['x_a'], M['y_a'], MV.fill_short(pt.A['z'][:, subj]), 300.0)
        real = pt.cols[subj]['recorder']
        kf = pt.A['rkf'][:, subj] if real else pt.A['kf'][:, subj]
        ks = pt.A['rks'][:, subj] if real else pt.A['ks'][:, subj]
        codes = MV.series(M, kf, ks, W, 2)
        pair, valid = MV.pair_exchange(pt, subj, oth, 0, n, get_pstate(stem))
        mirrors, arcs = MV.exchange_masks(pair, valid, pt.block_s)
        responses = np.zeros(n, dtype=bool)
        responses[MV.mirror_responses(pair, mirrors, pt.block_s)] = True
        cm, ca, cr = (np.r_[0, np.cumsum(mask)] for mask in (mirrors, arcs, responses))
        for k, code in enumerate(codes):
            lo, hi = 2 * k, 2 * k + W
            if code == '4.1':
                codes[k] = '4'
            elif code in ('1', '1i') and not (cr[hi] > cr[lo] and MV.mirror_read(
                    (cm[hi] - cm[lo]) * pt.block_s, (ca[hi] - ca[lo]) * pt.block_s)):
                codes[k] = None
        for arc, _, end in MV.retreat_spans(pair, valid, pt.block_s, arcs):
            lo, hi = (arc + 1) // 2, min((end + 1) // 2, len(codes))
            for i in range(lo, hi):
                codes[i] = '4.1'
        aim = np.abs(M['aim_a']); d = M['d']
        with np.errstate(all='ignore'):
            far = [not (np.nanmedian(d[i:i + W]) < 400) for i in range(0, len(codes) * 2, 2)]       # a level only means something in a fight: nothing when far apart
        out[who] = [-1 if far[k] else (names.index(c) if c in names else -1) for k, c in enumerate(codes)]
        eng = []
        for i in range(0, len(codes) * 2, 2):
            ai, di = aim[i:i + W], d[i:i + W]
            eng.append(int(np.isfinite(ai).all() and (ai < 50).mean() >= 0.6 and np.isfinite(di).all() and (di < 350).mean() >= 0.9))
        out[who + '_eng'] = eng
        # matador cue (TODO 8): he comes straight at the other one: time until he is in knife reach (tenths of a second; -1 = not coming).
        # Said EARLY on purpose (the user: 'tell it earlier even if you're not able to tell'): from MAT_EARLY s before contact, whatever the window says.
        vr = M['vr_a']; dd = M['d']; mat = []
        for i in range(0, len(codes) * 2, 2):
            v = np.nanmean(vr[i:i + 3]) if np.isfinite(vr[i:i + 3]).any() else np.nan
            ttc = (dd[i] - 80.0) / v if (np.isfinite(v) and v > 120 and np.isfinite(dd[i]) and 90 < dd[i] < 600) else np.nan
            mat.append(int(round(10 * ttc)) if np.isfinite(ttc) and ttc <= MAT_EARLY else -1)
        out[who + '_mat'] = mat
    return out


MAT_EARLY = 1.5           # s before he reaches you: 'get ready'; the viewer says 'start now' at <= 0.7 s


def session_summary(stem):
    """what to take away from one demo of a recording spy: results, swings, how each stab type did against each level, and the clearest mismatches"""
    df = swing_df()
    if df is None:
        return dict(ok=False)
    from cstrafe.levels import victim_level, stab_type, PRESCRIBED
    d = df[df.stem == stem].copy()
    pt = get_pt(stem)
    if pt.rec is None or len(d) < 5:
        return dict(ok=False, why='no swings of a recording spy in this demo')
    d['stab'] = (d.result == 'stab').astype(int); d['hit'] = (d.result != 'miss').astype(int)
    d['lvl'] = d.apply(victim_level, axis=1); d['typ'] = d.apply(stab_type, axis=1)
    near = d[d['range'] <= 100]
    out = dict(ok=True, player=pt.cols[pt.rec]['name'], swings=int(len(d)), hits=int(d.hit.sum()), stabs=int(d.stab.sum()), front=float((near.rear < 60).mean()) if len(near) else None,
               front_stab=float(near[near.rear < 60].stab.mean()) if (near.rear < 60).any() else None, behind_stab=float(near[near.rear >= 120].stab.mean()) if (near.rear >= 120).any() else None)
    rows = []
    for l in ('0', '1', '3', '4'):
        m = near[near.lvl == l]
        if len(m) < 4:
            continue
        types = {}
        for t in ('matador', 'circle', 'glue', 'backpedal', 'other'):
            mt = m[m.typ == t]
            if len(mt):
                types[t] = dict(n=int(len(mt)), stab=int(mt.stab.sum()))
        rows.append(dict(level=l, n=int(len(m)), stabs=int(m.stab.sum()), prescribed=PRESCRIBED.get(l), types=types))
    out['levels'] = rows
    tips = []
    if out['front'] is not None and out['front'] > 0.3 and out['front_stab'] is not None:
        tips.append('%.0f %% of your swings came from in front of him (his rear angle under 60 degrees) and %.0f %% of those backstabbed; from behind (over 120 degrees) %.0f %% did.' % (100 * out['front'], 100 * out['front_stab'], 100 * (out['behind_stab'] or 0)))
    for r in rows:
        TN = dict(matador='matador', circle='circle strafe', glue='glue stab', backpedal='backpedal stab')
        named = {k: v for k, v in r['types'].items() if k != 'other'}
        used = max(named.items(), key=lambda t: t[1]['n']) if named else None
        n_other = r['types'].get('other', dict(n=0))['n']
        if r['prescribed'] and r['n'] >= 8:
            pres = r['types'].get(r['prescribed'], dict(n=0, stab=0))
            if used and used[0] != r['prescribed'] and used[1]['n'] >= 5:
                tips.append('Against level %s you most often used the %s (%d swings, %d stabs); the tutorial prescribes the %s (you tried it %d times, %d stabs).' % (r['level'], TN[used[0]], used[1]['n'], used[1]['stab'], TN[r['prescribed']], pres['n'], pres['stab']))
            elif n_other > 0.5 * r['n']:
                tips.append('Against level %s %d of %d swings had no clear technique (the tutorial prescribes the %s, tried %d times, %d stabs).' % (r['level'], n_other, r['n'], TN[r['prescribed']], pres['n'], pres['stab']))
    out['tips'] = tips[:4]
    return out


_MI = {}


def moments_index():
    from spycoach.app.moments import INDEX
    import pandas as pd
    if not os.path.exists(INDEX):
        return None
    mt = os.path.getmtime(INDEX)
    if _MI.get('mt') != mt:
        _MI['df'] = pd.read_pickle(INDEX); _MI['mt'] = mt
    return _MI['df']


KINDS = dict(normal=lambda d: (d.kind == 'stab') & d.tags.str.contains('normal'), trick=lambda d: (d.kind == 'stab') & d.tags.str.contains('trick'),
             circle=lambda d: d.kind.isin(['stab', 'swing']) & d.tags.str.contains('circle'), inside=lambda d: d.kind.isin(['stab', 'swing']) & d.tags.str.contains('inside'),
             matador=lambda d: d.kind.isin(['stab', 'swing']) & d.tags.str.contains('matador'), glue=lambda d: d.kind.isin(['stab', 'swing']) & (d.tags.str.contains('glue') | d.tags.str.contains('backpedal')),
             swing=lambda d: d.kind == 'swing', chance=lambda d: d.kind == 'chance', stabbed=lambda d: d.kind == 'stabbed')


def player_moments(sid, kind=None, cls=None, limit=300):
    """a player's moments across every demo: counts per kind (stab techniques: stabs only, and stabs+swings) and the list for one kind, latest demo first"""
    df = moments_index()
    if df is None:
        return dict(ready=False)
    d = df[df.sid == sid]
    if cls:
        d = d[d.cls == int(cls)]
    counts = {k: int(f(d).sum()) for k, f in KINDS.items()}
    stabs = d[d.kind == 'stab']
    tech = {k: int(((stabs.kind == 'stab') & stabs.tags.str.contains(k)).sum()) for k in ('circle', 'inside', 'matador', 'glue', 'backpedal')}
    out = dict(ready=True, counts=counts, stabs=int(len(stabs)), stab_tech=tech, decoded=bool(len(stabs) and (stabs['keys'] == 'decoded').mean() > 0.5))
    if kind in KINDS:
        sel = d[KINDS[kind](d)].sort_values(['stem', 'b'], ascending=[False, True]).head(limit)
        out['items'] = [dict(stem=r.stem, col=int(r.col), b=int(r.b), t_s=float(r.t_s), kind=r.kind, tags=r.tags.split(',') if r.tags else [], vs=int(r.vs), vs_name=r.vs_name, vs_cls=None if r.vs_cls != r.vs_cls or r.vs_cls is None else int(r.vs_cls)) for r in sel.itertuples()]
        out['total'] = int(KINDS[kind](d).sum())
    return out


@lru_cache(maxsize=1)
def swing_df():
    import pandas as pd
    p = os.path.join(D, 'cstrafe_swings.pkl')
    return pd.read_pickle(p) if os.path.exists(p) else None


def swing_table(sid):
    df = swing_df()
    if df is None:
        return None
    d = df[df.spy_sid == sid]
    if len(d) < 30:
        return None
    d = d.assign(stab=(d.result == 'stab').astype(int), hit=(d.result != 'miss').astype(int))
    rb = [0, 40, 55, 70, 85, 100, 120, 150]
    ab = [0, 60, 80, 90, 100, 120, 150, 181]
    d1 = d.assign(b=np.digitize(d['range'], rb[1:-1]))
    rng = [dict(lo=rb[i], hi=rb[i + 1], n=int((d1.b == i).sum()), hit=float(d1[d1.b == i].hit.mean()) if (d1.b == i).any() else None, stab=float(d1[d1.b == i].stab.mean()) if (d1.b == i).any() else None) for i in range(len(rb) - 1)]
    d2 = d[d['range'] <= 100].assign(b=lambda x: np.digitize(x.rear, ab[1:-1]))
    ang = [dict(lo=ab[i], hi=ab[i + 1], n=int((d2.b == i).sum()), stab=float(d2[d2.b == i].stab.mean()) if (d2.b == i).any() else None) for i in range(len(ab) - 1)]
    from cstrafe.levels import victim_level, stab_type, PRESCRIBED
    dd = d[(d['range'] <= 100) & (d.s_have_keys == 1) & (d.v_obs >= 12)].copy()
    dd['lvl'] = dd.apply(victim_level, axis=1); dd['typ'] = dd.apply(stab_type, axis=1)
    by_type = [dict(type=t, share=float((dd.typ == t).mean()), stab=float(dd[dd.typ == t].stab.mean()), n=int((dd.typ == t).sum())) for t in ('matador', 'circle', 'glue', 'backpedal', 'other') if (dd.typ == t).sum() >= 10]
    by_level = []
    for l in ('0', '1', '3', '4'):
        row = dict(level=l, prescribed=PRESCRIBED.get(l), n=int((dd.lvl == l).sum()), types=[])
        for t in ('matador', 'circle', 'glue', 'backpedal'):
            m = (dd.lvl == l) & (dd.typ == t)
            if m.sum() >= 8:
                row['types'].append(dict(type=t, n=int(m.sum()), stab=float(dd[m].stab.mean())))
        if row['n'] >= 15:
            by_level.append(row)
    return dict(n=int(len(d)), hit=float(d.hit.mean()), stab=float(d.stab.mean()), by_range=rng, by_rear=ang, by_type=by_type, by_level=by_level)


def inbox():
    os.makedirs(INBOX, exist_ok=True)
    out = []
    for f in sorted(os.listdir(INBOX)):
        if f.endswith('.dem'):
            st = os.path.splitext(f)[0]
            out.append(dict(file=f, stem=st, ingested=os.path.exists(os.path.join(P.OUT, st + '.npz'))))
    return out


JOBS = {}                                    # stem -> {state, step, steps, error, result}: the analyse progress the page polls
STEPS = [('parse', 'reading the demo'), ('tracks', 'building player tracks'), ('map', 'map geometry'), ('fights', 'finding fights and levels'), ('moments', 'stabs, swings and chances')]
MAX_UPLOAD = int(os.environ.get('SPYCOACH_MAX_UPLOAD_MB', '400')) << 20          # public deployment: keep uploads bounded


def safe_stem(name):
    """file name -> demo stem: letters, digits, - _ . only (no paths)"""
    import re
    base = os.path.basename(name or '').strip()
    if base.lower().endswith('.dem'):
        base = base[:-4]
    st = re.sub(r'[^A-Za-z0-9._-]+', '_', base).strip('._')[:80]
    return st or 'upload'


def file_sha1(path):
    import hashlib
    h = hashlib.sha1()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def known_source(stem):
    """the original .dem of an analysed demo (inbox or one of dump_full.SOURCES), or None"""
    import glob
    from demo import dump_full
    for pat in dump_full.SOURCES:
        for f in glob.glob(pat):
            if dump_full.stem(f) == stem:
                return f
    return None


def upload(name, rfile, length):
    """stream an uploaded .dem into the inbox. Refuses non-demos (header HL2DEMO). The same file again is not parsed again;
    a DIFFERENT demo with a name that is already taken gets the name plus a short content hash."""
    import hashlib
    if length <= 8 or length > MAX_UPLOAD:
        return dict(ok=False, error='empty or too large (%d bytes)' % length)
    stem = safe_stem(name)
    os.makedirs(INBOX, exist_ok=True)
    tmp = os.path.join(INBOX, stem + '.dem.part')
    left, head, sha = length, b'', hashlib.sha1()
    with open(tmp, 'wb') as f:
        while left > 0:
            chunk = rfile.read(min(1 << 20, left))
            if not chunk:
                break
            if len(head) < 8:
                head += chunk[:8 - len(head)]
            f.write(chunk); sha.update(chunk); left -= len(chunk)
    if left > 0 or head != b'HL2DEMO\x00':
        os.remove(tmp)
        return dict(ok=False, error='upload incomplete' if left > 0 else 'not a TF2 demo (.dem header missing)')
    digest = sha.hexdigest()
    if os.path.exists(os.path.join(P.OUT, stem + '.npz')) or os.path.exists(os.path.join(INBOX, stem + '.dem')):
        src = known_source(stem)
        same = src is not None and os.path.getsize(src) == length and file_sha1(src) == digest
        if same and os.path.exists(os.path.join(P.OUT, stem + '.npz')) and stem in S.corpus_by:
            os.remove(tmp)
            return dict(ok=True, stem=stem, exists=True, result=analysed_summary(stem))
        if not same:
            stem = stem + '_' + digest[:6]                                 # another demo that happens to share the name
            if os.path.exists(os.path.join(P.OUT, stem + '.npz')) and stem in S.corpus_by:
                os.remove(tmp)
                return dict(ok=True, stem=stem, exists=True, result=analysed_summary(stem))
    os.replace(tmp, os.path.join(INBOX, stem + '.dem'))
    return dict(ok=True, stem=stem, exists=False)


CHUNK_MAX = 64 << 20                                                # Cloudflare (tf2.top) refuses request bodies > 100 MB (HTTP 413): the page sends 32 MB pieces
_parts = {}                                                         # upload id -> next piece index
_parts_lock = threading.Lock()


def upload_part(name, uid, i, n, size, rfile, length):
    """one piece of a chunked upload (in order). The last piece hands the joined file to upload() (same checks: TF2 header, duplicates, size cap)."""
    import re
    if not re.fullmatch(r'[0-9a-f]{16,32}', uid or '') or not (0 <= i < n <= 4096) or length <= 0 or length > CHUNK_MAX or size > MAX_UPLOAD or size <= 8:
        return dict(ok=False, error='bad upload piece')
    os.makedirs(INBOX, exist_ok=True)
    tmp = os.path.join(INBOX, uid + '.chunks')
    with _parts_lock:
        if _parts.get(uid, 0) != i:
            return dict(ok=False, error='piece %d out of order (expected %d)' % (i, _parts.get(uid, 0)))
        if i == 0 and os.path.exists(tmp):
            os.remove(tmp)
        left = length
        with open(tmp, 'ab') as f:
            while left > 0:
                chunk = rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                f.write(chunk); left -= len(chunk)
        if left > 0 or os.path.getsize(tmp) > size:
            _parts.pop(uid, None); os.path.exists(tmp) and os.remove(tmp)
            return dict(ok=False, error='upload incomplete')
        _parts[uid] = i + 1
        if i < n - 1:
            return dict(ok=True, part=i)
        _parts.pop(uid, None)
    try:
        if os.path.getsize(tmp) != size:
            return dict(ok=False, error='upload incomplete (%d of %d bytes)' % (os.path.getsize(tmp), size))
        with open(tmp, 'rb') as f:
            return upload(name, f, size)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def analysed_summary(stem):
    pt = get_pt(stem)
    ev = get_events(stem)
    rec = pt.rec
    a = rec if rec is not None else 0
    stabs = sum(1 for e in ev if e['type'] == 'death' and e['stab'] and e['att'] == a)
    return dict(stem=stem, map=pt.meta['map'], minutes=round(len(pt.grid) * pt.block_s / 60, 1), players=len(pt.cols), recorder=pt.cols[a]['name'] if rec is not None else None, col=a,
                cls=CLASS_NAMES.get(pt.cols[a]['cls']), stabs=stabs)


def start_analyse(stem):
    j = JOBS.get(stem)
    if j and j['state'] == 'running':
        return j
    JOBS[stem] = dict(state='running', step=None, steps=[s for s, _ in STEPS], labels=dict(STEPS), error=None, result=None)
    threading.Thread(target=analyse, args=(stem,), daemon=True).start()
    return JOBS[stem]


def analyse(stem):
    j = JOBS[stem]
    try:
        r = ingest(stem, lambda step: j.update(step=step))
        if not r.get('ok'):
            j.update(state='error', error=r.get('error'))
            return
        j.update(state='done', step='done', result=analysed_summary(stem))
    except Exception as e:  # noqa
        import traceback; traceback.print_exc()
        j.update(state='error', error='%s: %s' % (type(e).__name__, e))


def ingest(stem, progress=lambda step: None):
    """parse an inbox demo -> full dump -> ptrack -> map -> fights (cstrafe.engage) -> moments index; the corpus row is saved, the fights and moments are live at once.
    Player aggregates (play time, kills, demo lists in players_index.json) only change with the next `python -m demo.corpus`."""
    from demo import dump_full
    path = os.path.join(INBOX, stem + '.dem')
    with _lock:
        progress('parse')
        out = os.path.join(dump_full.IDX, stem)
        r = subprocess.run([dump_full.SPYDUMP, path, out, '--bin'], capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            return dict(ok=False, error='the parser failed: ' + (r.stderr or r.stdout)[-300:])
        progress('tracks')
        s, st = P.build(stem, force=True)
        if st != 'ok':
            return dict(ok=False, error=st)
        get_pt.cache_clear(); get_pstate.cache_clear(); get_events.cache_clear(); moments_for.cache_clear(); intent_for.cache_clear(); options_for.cache_clear()
        pt = get_pt(stem)
        progress('map')
        if pt.meta['map']:
            G.build(pt.meta['map'])
        ev = get_events(stem)
        m = pt.meta
        rec = pt.cols[m['rec_col']] if m['rec_col'] is not None else None
        row = dict(stem=stem, map=m['map'], dur_s=round((m['t_hi'] - m['t_lo']) * m['tick_s'], 1), tick_s=m['tick_s'], n_players=len(pt.cols), recorder=rec['name'] if rec else None, recorder_sid=rec['sid'] if rec else None,
                   recorder_cls=CLASS_NAMES.get(rec['cls']) if rec else None, key_agree=m['key_agree'], key_agree_hard=m['key_agree_distinguishable'],
                   kills=sum(1 for e in ev if e['type'] == 'death'), backstabs=sum(e['stab'] for e in ev if e['type'] == 'death'), blocks=len(pt.grid), nick_header=m['nick'], uploaded=True)
        S.corpus = [r for r in S.corpus if r['stem'] != stem] + [row]
        S.corpus_by[stem] = row
        is_spy_mge.cache_clear()
        save_corpus()
        for i, c in enumerate(pt.cols):                                    # the player pages list this demo right away (in memory; the next corpus build makes it permanent)
            if c['sid']:
                L = S.sid_demos.setdefault(c['sid'], [])
                if not any(x[0] == stem for x in L):
                    L.append([stem, i, c['cls']])
        progress('fights')
        from cstrafe import engage
        from cstrafe.profiles import load_table
        _, nf, err = engage.build(stem)
        if nf < 0:
            print('engage failed for', stem, err)
        try:
            S.fights = load_table(); verdict.cache_clear(); swipe_pool.cache_clear(); swipe_evidence.cache_clear()
            with R.database() as db:
                db.executemany(Q.INSERT,Q.sample(stem))
        except Exception as e:  # noqa
            print('fight table reload failed:', e)
        try:
            from .review_candidates import backoff_candidates
            candidates = backoff_candidates(pt)
            if candidates:
                with R.database() as db:
                    db.executemany(Q.INSERT, candidates)
        except Exception as e:  # noqa
            print('review candidates failed for', stem, e)
        progress('moments')
        add_to_moments_index(stem)
        return dict(ok=True, stem=stem)


def save_corpus():
    p = os.path.join(D, 'corpus.json')
    tmp = p + '.tmp'
    json.dump(S.corpus, open(tmp, 'w'), separators=(',', ':'))
    os.replace(tmp, p)


def add_to_moments_index(stem):
    from spycoach.app.moments import add_dlevels
    try:
        add_dlevels(stem); dlevels_index.cache_clear(); verdict.cache_clear(); encounter_level.cache_clear()
    except Exception as e:  # noqa
        print('dlevels index:', e)
    import pandas as pd
    from spycoach.app.moments import INDEX, _demo_rows
    rows = _demo_rows(stem)
    df = moments_index()
    new = pd.DataFrame(rows)
    df = new if df is None else pd.concat([df[df.stem != stem], new], ignore_index=True)
    tmp = INDEX + '.tmp'
    df.to_pickle(tmp); os.replace(tmp, INDEX)


class H(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *a):  # quiet
        pass

    def send(self, code, body, ctype='application/json', gz=False):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, separators=(',', ':'), default=lambda o: o.item() if hasattr(o, 'item') else str(o)).encode()
        if gz and len(body) > 1024 and 'gzip' in self.headers.get('Accept-Encoding', ''):
            body = gzip.compress(body, 3)
            self.send_response(code); self.send_header('Content-Encoding', 'gzip')
        else:
            self.send_response(code)
        self.send_header('Content-Type', ctype); self.send_header('Content-Length', str(len(body))); self.send_header('Cache-Control', 'no-store')
        if getattr(self,'review_cookie',None):
            self.send_header('Set-Cookie',self.review_cookie)
            self.review_cookie=None
        self.end_headers(); self.wfile.write(body)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        parts = [urllib.parse.unquote(x) for x in u.path.strip('/').split('/')]
        if any(('/' in x) or ('\\' in x) or x.startswith('..') or ('\x00' in x) for x in parts):      # %2F / ..: no path tricks inside one part
            return self.send(404, b'not found', 'text/plain')
        try:
            if u.path in ('/auth/login','/auth/callback'):
                try:
                    with R.database() as db:
                        dest=R.discord_login(self,db,q,u.path.endswith('callback'))
                except HTTPError as err:
                    print('Discord sign-in:', urllib.parse.urlsplit(err.url).path, 'HTTP', err.code, flush=True)
                    return self.send(502,b'Discord rejected the sign-in request. Start again from the Scoreboard.','text/plain')
                except (URLError, TimeoutError) as err:
                    print('Discord sign-in:', type(err).__name__, flush=True)
                    return self.send(502,b'Could not reach Discord. Start again from the Scoreboard.','text/plain')
                except Exception as err:
                    print('Discord sign-in:', u.path, type(err).__name__, str(err)[:120], flush=True)
                    return self.send(400,b'Discord sign-in unavailable or expired. Open the site in the same browser you sign in with (not the Discord app browser), allow cookies, wait for Swipe to load, then retry.','text/plain')
                self.send_response(303)
                self.send_header('Location',dest)
                self.send_header('Cache-Control','no-store')
                self.send_header('Content-Length','0')
                if getattr(self,'review_cookie',None):
                    self.send_header('Set-Cookie',self.review_cookie)
                    self.review_cookie=None
                self.end_headers()
                return
            if u.path == '/' or u.path == '/index.html':
                return self.send(200, open(os.path.join(HERE, 'index.html'), 'rb').read(), 'text/html; charset=utf-8')
            if parts[0] == 'static':
                f = os.path.join(HERE, os.path.basename(parts[1]))
                if not os.path.isfile(f):
                    f = os.path.join(SITE, os.path.basename(parts[1]))
                if not f.endswith(('.js', '.css', '.json', '.svg', '.png', '.ico')) or not os.path.isfile(f):          # never the Python source
                    return self.send(404, b'not found', 'text/plain')
                ct = 'application/javascript' if f.endswith('.js') else 'text/css' if f.endswith('.css') else 'application/json' if f.endswith('.json') else 'application/octet-stream'
                return self.send(200, open(f, 'rb').read(), ct)
            if parts[0] == 'emoticons' and len(parts) == 2:                       # badge pictures (emoticons/): public
                f = os.path.join(R.EMOTICONS, os.path.basename(parts[1]))
                if not f.lower().endswith(R.EMOTICON_EXT) or not os.path.isfile(f):
                    return self.send(404, b'no emoticon', 'text/plain')
                ct = {'.svg':'image/svg+xml','.gif':'image/gif','.webp':'image/webp','.jpg':'image/jpeg','.jpeg':'image/jpeg'}.get(os.path.splitext(f)[1].lower(),'image/png')
                return self.send(200, open(f, 'rb').read(), ct)
            if u.path == '/play':                                # the link people share: it outlives the server's changing address
                self.send_response(302)
                self.send_header('Location', '/#/fight')
                self.send_header('Content-Length', '0')
                self.end_headers()
                return
            if parts[0] == 'fastdl' and len(parts) == 3 and parts[1] == 'maps':      # the game servers' renamed maps
                from spycoach.app import fight
                return fight.download(self, parts[2])
            if parts[0] == 'assets':
                f = os.path.normpath(os.path.join(HERE, 'assets', *parts[1:]))
                if not f.startswith(os.path.join(HERE, 'assets')) or not os.path.exists(f):
                    return self.send(404, b'no asset', 'text/plain')
                return self.send(200, open(f, 'rb').read(), 'application/octet-stream', gz=True)
            if parts[0] == 'jslib':
                f = os.path.normpath(os.path.join(HERE, 'jslib', *parts[1:]))
                if not f.startswith(os.path.join(HERE, 'jslib')) or not os.path.exists(f):
                    return self.send(404, b'no file', 'text/plain')
                return self.send(200, open(f, 'rb').read(), 'application/javascript', gz=True)
            if parts[0] != 'api':
                return self.send(404, b'not found', 'text/plain')
            r = parts[1]
            if r == 'fight':                                      # the fight servers: public
                from spycoach.app import fight
                if len(parts) == 4 and parts[2] == 'stream' and parts[3].isdigit():
                    return fight.stream(self, int(parts[3]))
                return self.send(200, fight.status())
            if r in ('account','recognitions','review-card','review-history','review-read'):
                if r=='review-card':
                    Q.index(S.fights)
                with R.database() as db:
                    if r=='account':
                        result=R.account(db,self)
                    else:
                        user=R.session(db,self)
                        if not user:
                            return self.send(401,dict(error='refresh your session'))
                        if r=='recognitions':
                            result=R.stats(db,user)
                            result['benchmark']=jload(os.path.join(D, 'recognition_progress.json'))
                        elif r=='review-read':
                            key=q.get('key',[''])[0]
                            card=db.execute('SELECT c.* FROM clips c JOIN votes v USING(key) WHERE c.key=? AND v.who=?',
                                            (key,user['id'])).fetchone()
                            if not card:
                                return self.send(403,dict(error='Save your answer to see the detector read.'))
                            result=evidence_for_card(card)
                            context=R.review_context(db,user['id'],key,result['read'])
                            result=dict(result,**context,impact=R.review_impact(db,user['id']))
                        elif r=='review-history':
                            try:
                                result=R.history(db,user['id'],q.get('before',[None])[0])
                            except ValueError:
                                return self.send(400,dict(error='invalid history cursor'))
                            for item in result['items']:
                                item['name']=S.players.get(item['subject'],{}).get('name')
                                item['map']=S.corpus_by.get(item['stem'],{}).get('map')
                        else:
                            no_spy=q.get('nospy',['0'])[0]=='1'          # the Swipe filter "Spies: hidden"
                            cards=Q.get_card(db,user['id'],q.get('key',[None])[0],q.get('skip',[''])[0].split(',')[-100:],
                                             defer=swipe_filter(no_spy,[x for x in q.get('pl',[''])[0].split(',') if x][-60:]),group_ok=(lambda f,o:swipe_group_ok(f,o) and not involves_spy_clip(o['stem'],o['a'],o['b'],o['s'],o['e'])) if no_spy else swipe_group_ok,clip_end=clip_end)
                            db.commit()
                            result=[]
                            for card in cards or []:
                                pt=get_pt(card['stem'])
                                a,b,s=card['a'],card['b'],card['s']
                                if max(a,b)>=len(pt.cols) or not 0<=s<len(pt.grid):
                                    continue
                                card['e']=clip_end(card)
                                cls = pt.A['cls'][s, b]
                                if np.isfinite(cls) and 1 <= cls <= 9:
                                    card['cls'] = int(cls)
                                card['name']=pt.cols[b]['name']
                                card['enemy']=pt.cols[a]['name']
                                card['map']=pt.meta['map']
                                card['spy_duel']=is_spy_duel(pt,a,b,s)
                                result.append(card)
                return self.send(200,result)
            if r == 'profile' and len(parts) == 3:                                # public reviewer profile (signed-in reviewers only)
                with R.database() as db:
                    p = R.profile(db, parts[2])
                return self.send(200 if p else 404, p or dict(error='unknown reviewer'))
            if r not in ('demo','map','mesh','weapon'):
                with R.database() as db:
                    if not R.allowed(db,self):
                        return self.send(403,dict(error='permission required'))
            if r == 'corpus':
                return self.send(200, S.corpus, gz=True)
            if r == 'players':
                return self.send(200, search_players(q.get('q', [''])[0], int(q.get('limit', ['60'])[0]), int(q.get('offset', ['0'])[0]), q.get('sort', ['hours'])[0], q.get('lv', [''])[0]))
            if r == 'player':
                p = profile(parts[2], q.get('vs', [None])[0])
                return self.send(200 if p else 404, p or dict(error='unknown player'), gz=True)
            if r == 'demo' and len(parts) == 3:
                return self.send(200, demo_meta(parts[2]), gz=True)
            if r == 'demo' and parts[3] == 'tracks':
                return self.send(200, tracks_bytes(parts[2]), 'application/octet-stream', gz=True)
            if r == 'map':
                p = os.path.join(G.OUT, parts[2] + '.json')
                if not os.path.exists(p):
                    G.build(parts[2])
                return self.send(200, open(p, 'rb').read() if os.path.exists(p) else b'null', gz=True)
            if r == 'weapon':                                   # /api/weapon/<class file>/<item index>: the weapon's world model (tools/weapons.py, cached)
                from tools import weapons as WP
                return self.send(200, WP.get(parts[2], parts[3]), 'application/octet-stream', gz=True)
            if r == 'mesh':
                mp = os.path.join(G.OUT, parts[2] + '.mesh')
                if not os.path.exists(mp):
                    G.build_mesh(parts[2])
                return self.send(200, open(mp, 'rb').read() if os.path.exists(mp) else b'', 'application/octet-stream', gz=True)
            if r == 'pmoments':
                return self.send(200, player_moments(parts[2], q.get('kind', [None])[0], q.get('cls', [None])[0]), gz=True)
            if r == 'moments':
                return self.send(200, moments_for(parts[2], int(parts[3])), gz=True)
            if r == 'dlevels':
                from spycoach.app.moments import demo_levels as moments_demo_levels
                a = int(parts[3]); out = {str(k): v for k, v in moments_demo_levels(moments_for(parts[2], a)).items()}
                pt = get_pt(parts[2])
                for i, c in enumerate(pt.cols):                           # no read in this demo: his overall verdict (all demos), marked overall=True
                    if i == a or c['team'] == pt.cols[a]['team'] or not c['sid']:
                        continue
                    known = CONFIRMED_PROFILES.get(c['sid'])
                    if known:
                        out.setdefault(str(i), {})['confirmed'] = known
                    if out.get(str(i), {}).get('level'):
                        continue
                    v = verdict(c['sid'], c['cls'])
                    if v and v['code'] != 'multiple' and v['src'] != 'confirmed':
                        out.setdefault(str(i), {}).update(level=v['code'], sure=v['sure'], n=0, why=[], overall=True, src=v['src'])
                return self.send(200, out, gz=True)
            if r == 'options':
                return self.send(200, options_for(parts[2], int(parts[3]), int(parts[4]), int(parts[5])), gz=True)
            if r == 'reaction' and len(parts) == 7:
                from spycoach.app.reaction_coach import clip_reaction

                stem = parts[2]
                pt = get_pt(stem)
                a, b, start, end = map(int, parts[3:])
                return self.send(200, clip_reaction(pt, a, b, start, end, get_pstate(stem)))
            if r == 'intent':
                return self.send(200, intent_for(parts[2], int(parts[3]), int(parts[4])), gz=True)
            if r == 'pair':
                return self.send(200, pair_series(parts[2], int(parts[3]), int(parts[4])), gz=True)
            if r == 'demolevels':
                return self.send(200, demo_levels(parts[2]), gz=True)
            if r == 'fights':
                return self.send(200, fights_for(parts[2], q.get('cls', [None])[0], q.get('vs', [None])[0], stem=q.get('stem', [None])[0]), gz=True)
            if r == 'review':
                return self.send(200, review_for(parts[2], int(parts[3]), int(parts[4]), int(parts[5])), gz=True)
            if r == 'session':
                return self.send(200, session_summary(parts[2]))
            if r == 'cstrafe':
                return self.send(200, S.cstrafe, gz=True)
            if r == 'textbook':                                  # textbook movement through the level detector (cstrafe/textbook.py)
                return self.send(200, jload(os.path.join(FINDINGS, 'V4', 'textbook.json'), {}), gz=True)
            if r == 'aiinfo':
                v3 = {k: jload(os.path.join(FINDINGS, 'V3', f), None) for k, f in (('worker', 'ai3_worker.json'), ('control', 'ai3_control_train.json'), ('manager', 'ai3_manager.json'), ('eval', 'ai3_eval.json'))}
                for k in ('worker', 'control', 'manager'):
                    if v3[k]:
                        v3[k].pop('history', None)
                return self.send(200, dict(S.ai, v3=v3))
            if r == 'ai':
                try:
                    from spycoach.app import ai_api
                except ImportError as e:                       # the models live in the private spybot package
                    return self.send(503, dict(error='AI advisor not installed (%s)' % e))
                return self.send(200, ai_api.advise(get_pt(parts[2]), get_events(parts[2]), int(parts[3]), int(parts[4]), int(parts[5])))
            if r == 'feedback':
                vs = q.get('vs', [None])[0]
                return self.send(200, feedback_list(q.get('stem', [None])[0], int(vs) if vs not in (None, '') else None), gz=True)
            if r == 'swipe':
                return self.send(200, swipe_batch(min(20, int(q.get('n', ['8'])[0])), [x for x in q.get('skip', [''])[0].split(',') if x]))
            if r == 'inbox':
                return self.send(200, inbox())
            if r == 'job':
                return self.send(200, JOBS.get(parts[2]) or dict(state='none'))
            return self.send(404, dict(error='no route'))
        except Exception as e:  # noqa
            import traceback; traceback.print_exc()
            return self.send(500, dict(error='%s: %s' % (type(e).__name__, e)))

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        parts = u.path.strip('/').split('/')
        if any(('..' in x) or ('\\' in x) or ('%2f' in x.lower()) for x in parts):
            return self.send(404, b'not found', 'text/plain')
        try:
            if self.headers.get('Origin') and urllib.parse.urlsplit(self.headers['Origin']).netloc!=self.headers.get('Host'):
                return self.send(403,dict(error='origin mismatch'))
            with R.database() as db:
                user=R.session(db,self)
                if parts in (['api','recognize'],['api','grant'],['api','undo-review'],['api','badge'],['api','trash'],['api','review-note']):
                    if not user:
                        return self.send(401,dict(error='refresh your session'))
                    size=int(self.headers.get('Content-Length',0))
                    max_size=4096 if parts[1] in ('recognize','review-note') else 1024
                    if self.headers.get_content_type()!='application/json' or not 0<size<=max_size:
                        self.close_connection=True
                        return self.send(400,dict(error='invalid request'))
                    try:
                        body=json.loads(self.rfile.read(size))
                    except (ValueError,UnicodeError):
                        body=None
                    if not isinstance(body,dict):
                        return self.send(400,dict(error='invalid request'))
                    if parts[1]=='undo-review':
                        try:
                            removed=R.undo(db,user['id'],body.get('key'),body.get('at'))
                        except ValueError as err:
                            return self.send(400,dict(error=str(err)))
                        db.commit()
                        return self.send(200,dict(ok=True,removed=removed))
                    if parts[1]=='review-note':
                        key,cue_id=body.get('key'),body.get('cue')
                        if not isinstance(key,str) or (cue_id is not None and not isinstance(cue_id,str)):
                            return self.send(400,dict(error='Invalid encounter or cue.'))
                        card=db.execute('SELECT c.* FROM clips c JOIN votes v USING(key) WHERE c.key=? AND v.who=?',
                                        (key,user['id'])).fetchone()
                        if not card:
                            return self.send(403,dict(error='Save your answer to leave feedback.'))
                        cue=next((c for c in evidence_for_card(card)['cues'] if c['id']==cue_id),None) if cue_id else None
                        if cue_id and not cue:
                            return self.send(409,dict(error='This movement cue changed. Reopen the encounter to review it.'))
                        try:
                            R.save_review_note(db,user['id'],key,body.get('note',''),cue,body.get('flagged',True))
                        except ValueError as err:
                            return self.send(400,dict(error=str(err)))
                    elif parts[1]=='grant':
                        if user['role']!='admin':
                            return self.send(403,dict(error='admin required'))
                        if body.get('role') not in ('expert','member') or not str(body.get('id','')).isdigit():
                            return self.send(400,dict(error='invalid grant'))
                        if not R.set_role(db,body['id'],body['role']):
                            return self.send(404,dict(error='reviewer unavailable'))
                    elif parts[1]=='trash':
                        try:
                            scope='demo' if body.get('stem') else 'clip'
                            R.trash(db,user['id'],user['role'],scope,body.get('stem') or body.get('key'),restore=bool(body.get('restore')))
                        except ValueError as err:
                            return self.send(403 if str(err) in ('experts only','only the admin can trash a whole demo') else 400,dict(error=str(err)))
                    elif parts[1]=='badge':
                        if user['role']!='admin':
                            return self.send(403,dict(error='admin required'))
                        who=str(body.get('id',''))
                        try:
                            if body.get('remove'):
                                R.remove_badge(db,who,str(body.get('slug','')))
                            else:
                                R.assign_badge(db,user['id'],who,body.get('label'),body.get('icon',''),body.get('image',''))
                        except ValueError as err:
                            return self.send(400,dict(error=str(err)))
                    else:
                        try:
                            saved_at=R.vote(db,user['id'],body.get('key'),body.get('answer'),
                                            note=body.get('note',''),varies=body.get('varies',False),level3=body.get('level3'))
                        except ValueError as err:
                            return self.send(400,dict(error=str(err)))
                        db.commit()
                        return self.send(200,dict(ok=True,at=saved_at))
                    db.commit()
                    return self.send(200,dict(ok=True))
                if not R.allowed(db,self):
                    self.close_connection=True
                    return self.send(403,dict(error='permission required'))
            if parts[:2] == ['api', 'upload']:
                n = int(self.headers.get('Content-Length') or 0)
                r = upload(urllib.parse.unquote(parts[2]) if len(parts) > 2 else '', self.rfile, n)
                if r.get('ok') and not r.get('exists'):
                    r['job'] = start_analyse(r['stem'])
                return self.send(200, r)
            if parts[:2] == ['api', 'uploadpart']:                           # chunked upload (tf2.top: Cloudflare's 100 MB body limit)
                qq = urllib.parse.parse_qs(u.query); g = lambda k: (qq.get(k) or [''])[0]
                n = int(self.headers.get('Content-Length') or 0)
                r = upload_part(urllib.parse.unquote(parts[2]) if len(parts) > 2 else '', g('id'), int(g('i') or -1), int(g('n') or 0), int(g('size') or 0), self.rfile, n)
                if r.get('ok') and 'stem' in r and not r.get('exists'):
                    r['job'] = start_analyse(r['stem'])
                return self.send(200, r)
            if parts[:2] == ['api', 'feedback']:
                n = int(self.headers.get('Content-Length') or 0)
                if n <= 0 or n > 4096:
                    return self.send(400, dict(ok=False, error='bad size'))
                body = json.loads(self.rfile.read(n).decode('utf-8', 'replace'))
                who = self.headers.get('CF-Connecting-IP') or self.client_address[0]
                return self.send(200, feedback_add(body if isinstance(body, dict) else {}, who))
            if parts[:2] == ['api', 'ingest']:                               # a demo already in the inbox folder
                return self.send(200, dict(ok=True, stem=parts[2], job=start_analyse(parts[2])))
            return self.send(404, dict(error='no route'))
        except Exception as e:  # noqa
            return self.send(500, dict(error='%s: %s' % (type(e).__name__, e)))


# ---------------------------------------------------------------- feedback: "that reading is wrong, it was level X / can't tell" on any level reading
FEEDBACK = os.path.join(D, 'feedback.jsonl')
FB_SAYS = ('right', 'wrong', '3', '0', '1', '1i', '3/1', '3/4', '4', '4.1', '4.2', '4.3', 'cant_tell', 'not_a_fight')
FB_KINDS = ('demo_level', 'moment', 'why', 'demo_player', 'swipe')
_fb_lock = threading.Lock()
_fb_rate = {}                                                       # visitor -> recent submit times (memory only; nothing about the visitor is stored)


def feedback_add(body, visitor):
    """append one flag. body: {stem, a, vs, b, kind, shown, says, note}. Returns the stored row (with names) or an error."""
    import time, hashlib
    now = time.time()
    k = hashlib.sha1(visitor.encode()).hexdigest()[:16]
    rec = [t for t in _fb_rate.get(k, []) if now - t < 600]
    if len(rec) >= (300 if body.get('kind') == 'swipe' else 40):                # the Swipe page is made for quick answers
        return dict(ok=False, error='too many flags in 10 minutes, try later')
    try:
        stem = safe_stem(str(body.get('stem', '')))
        a, vs, b = int(body.get('a', -1)), int(body.get('vs', -1)), int(body.get('b', -1))
        kind, says = str(body.get('kind', '')), str(body.get('says', ''))
        shown = str(body.get('shown', ''))[:40]
        note = str(body.get('note', ''))[:500].strip()
        e_ = int(body.get('e', -1))
    except Exception:  # noqa
        return dict(ok=False, error='bad request')
    if kind not in FB_KINDS or says not in FB_SAYS:
        return dict(ok=False, error='unknown kind / answer')
    if not os.path.exists(os.path.join(P.OUT, stem + '.npz')):
        return dict(ok=False, error='unknown demo')
    pt = get_pt(stem)
    nm = lambda c: pt.cols[c]['name'] if 0 <= c < len(pt.cols) else None
    sid = lambda c: pt.cols[c]['sid'] if 0 <= c < len(pt.cols) else None
    row = dict(ts=int(now), stem=stem, a=a, vs=vs, b=b, t_s=round(b * pt.block_s, 1) if b >= 0 else None, kind=kind, shown=shown, says=says, note=note,
               a_name=nm(a), vs_name=nm(vs), vs_sid=sid(vs), vs_cls=int(pt.cols[vs]['cls']) if 0 <= vs < len(pt.cols) else None)
    if e_ >= 0:
        row['e'] = e_
    with _fb_lock:
        if os.path.exists(FEEDBACK) and os.path.getsize(FEEDBACK) > 50 << 20:
            return dict(ok=False, error='feedback store full')
        with open(FEEDBACK, 'a') as f:
            f.write(json.dumps(row, ensure_ascii=False) + '\n')
    _fb_rate[k] = rec + [now]
    return dict(ok=True, row=row)


# ---------------------------------------------------------------- Swipe page: the fights whose level reading is the least sure, one trimmed clip at a time
SWIPE_CLIP_S = 8.0
_FAMW = {'0': '0', '1': '1', '3': '3', '3j': '3', '4': '4', '4.1': '4', '4.2': '4'}


@lru_cache(maxsize=1)
def swipe_pool():
    """[(score, row index)] over every fight with a level reading, most unsure first. Unsure = the fight's own windows split between levels, the player's level in that
    demo is not clear, or this fight reads differently from his level in that demo. Short fights (2-10 s) are preferred: they fit one clip."""
    from cstrafe.profiles import profile as prof
    t = S.fights
    if t is None or len(t) == 0:
        return []
    t = t[t['mode'].notna()]
    out = []
    for (stem, a, cls), g in t.groupby(['stem', 'a', 'a_cls']):
        sid = g.a_sid.iloc[0]
        here = prof(g, sid, cls, stem=stem) if sid else {}
        lab, state = here.get('label'), here.get('state')
        for i, r in g.iterrows():
            fam = {}
            for c, f in _FAMW.items():
                fam[f] = fam.get(f, 0) + int(r.get('n_' + c, 0) or 0)
            tot = sum(fam.values())
            top = max(fam.values()) / tot if tot else 1.0
            sc = (1.0 - top) + (0.5 if state in ('unsure', 'mixed', None) else 0.0)
            base = (lab or '').split(' + ')[0].replace('3/', '').replace('4.3/', '')
            if lab and _FAMW.get(r['mode'] if r['mode'] != '1i' else '1', r['mode']) != _FAMW.get(base.replace(' inside', ''), base):
                sc += 0.3
            if not (2.0 <= r.dur <= 10.0):
                sc -= 0.3
            out.append((round(sc, 3), int(i)))
    out.sort(key=lambda x: -x[0])
    return out


def swipe_counts():
    n = {}
    for r in feedback_list(limit=10 ** 7):
        if r.get('kind') == 'swipe':
            k = '%s:%s:%s:%s' % (r['stem'], r['vs'], r['a'], r['b'])
            n[k] = n.get(k, 0) + 1
    return n


def swipe_batch(n=8, skip=(), seed=None):
    """n cards from the most unsure ~3000 fights (random among them, so two people do not get the same order); none that 2 people already answered.
    card: the clip (watched from the enemy's eyes: a = enemy, vs = him), what the app read, his level in that demo and his other fights there."""
    import random
    from cstrafe.profiles import profile as prof
    pool = swipe_pool()[:3000]
    if not pool:
        return []
    done = swipe_counts(); skip = set(skip)
    rng = random.Random(seed)
    idx = [i for _, i in pool]
    rng.shuffle(idx)
    t = S.fights
    out = []
    for i in idx:
        r = t.loc[i]
        key = '%s:%d:%d:%d' % (r.stem, r.a, r.b, r.s0)
        if key in skip or done.get(key, 0) >= 2:
            continue
        g = t[(t.stem == r.stem) & (t.a == r.a)]
        sid = r.a_sid
        here = prof(g, sid, int(r.a_cls), stem=r.stem) if sid else {}
        bs = float(r.dur) / max(int(r.s1 - r.s0), 1)
        e = int(min(r.s1, r.s0 + round(SWIPE_CLIP_S / bs)))
        other = [dict(t_s=float(o.t_s), s0=int(o.s0), e=int(min(o.s1, o.s0 + round(SWIPE_CLIP_S / bs))), b=int(o.b), vs_name=o.b_name, level=o['mode'] if isinstance(o['mode'], str) else None, dur=float(o.dur))
                 for _, o in g.sort_values('s0').iterrows() if int(o.s0) != int(r.s0)][:12]
        out.append(dict(key=key, stem=r.stem, map=r['map'], a=int(r.b), vs=int(r.a), s0=int(r.s0), e=e, dur=float(r.dur), t_s=float(r.t_s),
                        name=r.a_name, cls=int(r.a_cls), enemy=r.b_name, enemy_cls=int(r.b_cls), read=r['mode'], why=fight_reason(r),
                        here=dict(label=here.get('label'), state=here.get('state'), fights=here.get('n_fights')), other=other))
        if len(out) >= n:
            break
    return out


def feedback_list(stem=None, vs=None, limit=1000):
    if not os.path.exists(FEEDBACK):
        return []
    rows = []
    for l in open(FEEDBACK, encoding='utf-8'):
        try:
            r = json.loads(l)
        except Exception:  # noqa
            continue
        if stem and r.get('stem') != stem:
            continue
        if vs is not None and r.get('vs') != vs:
            continue
        rows.append(r)
    return rows[-limit:][::-1]



def serve(port=8765, host='127.0.0.1'):
    os.makedirs(INBOX, exist_ok=True)
    srv = ThreadingHTTPServer((host, port), H)
    def warm():                                                        # the level filter of the player list needs every verdict once
        try:
            for sid in leveled_sids():
                verdict(sid, None)
            print('verdicts warm', flush=True)
            swipe_pool()
            print('swipe queue warm', flush=True)
        except Exception as e:  # noqa
            print('warm failed:', e, flush=True)
    threading.Thread(target=Q.sample_all, daemon=True).start()
    threading.Thread(target=warm, daemon=True).start()
    print('SpyCoach on http://%s:%d  (drop .dem files into %s and press "ingest")' % (host, port, INBOX), flush=True)
    srv.serve_forever()


if __name__ == '__main__':
    serve(int(sys.argv[1]) if len(sys.argv) > 1 else 8765)
