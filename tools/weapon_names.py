"""defindex -> English item name (items_game.txt + resource/tf_english.txt, read-only) -> spycoach/app/weapon_names.json (shipped with the app: the server has no game files).
usage: .venv/bin/python -m tools.weapon_names"""
import json, os, re
from tools import items as IT
from tools.vpk import TF

OUT = os.path.join(os.path.dirname(__file__), '..', 'spycoach', 'app', 'weapon_names.json')


def english():
    raw = open(os.path.join(TF, 'resource', 'tf_english.txt'), 'rb').read()
    text = raw.decode('utf-16') if raw[:2] in (b'\xff\xfe', b'\xfe\xff') else raw.decode('utf-8', 'replace')
    return {k.lower(): v for k, v in re.findall(r'"([^"\n]+)"\s+"((?:[^"\\]|\\.)*)"', text)}


def main():
    en = english(); sch = IT.schema(); out = {}
    for did, it in sch.get('items', {}).items():
        if not did.isdigit() or not isinstance(it, dict):
            continue
        it = IT._resolve(it, sch.get('prefabs', {}))                  # stock items take their name from a prefab
        if not str(it.get('item_class', '')).startswith('tf_weapon'):
            continue
        name = it.get('item_name', '')
        name = en.get(name.lstrip('#').lower(), '') if name.startswith('#') else name
        if name and not name.startswith('#'):
            out[did] = name.replace('\\"', '"')
    json.dump(out, open(OUT, 'w'), indent=0, ensure_ascii=False, sort_keys=True)
    print(len(out), 'names;', {k: out.get(k) for k in ('4', '225', '727', '356', '7', '423')})


if __name__ == '__main__':
    main()
