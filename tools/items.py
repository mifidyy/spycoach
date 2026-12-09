"""items_game.txt (the game's item schema, read-only): item definition index -> world model of the weapon, with prefab
inheritance.
model(defindex, cls) -> 'models/weapons/c_models/c_xxx/c_xxx.mdl' or None. Class names as in the schema ('scout',
'demoman', ...)."""

import os, re
from functools import lru_cache
from tools.vpk import TF

PATH = os.path.join(TF, 'scripts', 'items', 'items_game.txt')
TOK = re.compile(r'"((?:[^"\\]|\\.)*)"|(\{)|(\})|//[^\n]*|([^\s{}"]+)')


def parse_kv(text):
    """KeyValues -> nested dicts (a key seen twice keeps the first value; enough for items / prefabs)"""
    stack, cur, key = [], {}, None
    for m in TOK.finditer(text):
        s, ob, cb, bare = m.groups()
        if ob:
            d = {}
            if key is not None and key not in cur:
                cur[key] = d
            stack.append(cur)
            cur = d
            key = None
        elif cb:
            cur = stack.pop() if stack else cur
            key = None
        elif s is not None or bare is not None:
            t = s if s is not None else bare
            if key is None:
                key = t
            else:
                cur.setdefault(key, t)
                key = None
    return cur


@lru_cache(1)
def schema():
    kv = parse_kv(open(PATH, encoding='utf-8', errors='replace').read())
    return kv.get('items_game', kv)


def _resolve(d, prefabs, depth=0):
    """the item's own keys over its prefabs' keys (prefab = space-separated list, prefabs can have prefabs)"""
    out = {}
    if depth < 8:
        for p in reversed(str(d.get('prefab', '')).split()):
            if p in prefabs:
                out.update(_resolve(prefabs[p], prefabs, depth + 1))
    out.update({k: v for k, v in d.items() if k != 'prefab'})
    return out


def model(defindex, cls=None):
    S = schema()
    it = S.get('items', {}).get(str(int(defindex)))
    if not it:
        return None
    r = _resolve(it, S.get('prefabs', {}))
    pc = r.get('model_player_per_class')
    if isinstance(pc, dict) and cls and pc.get(cls):
        return pc[cls]
    if isinstance(pc, dict) and pc.get('basename') and cls:
        return pc['basename'].replace('%s', cls)
    m = r.get('model_player') or r.get('model_world')
    return m if isinstance(m, str) and m.endswith('.mdl') else None
