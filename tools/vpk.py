"""Minimal VPK v2 reader (read-only). The game files are never modified: bytes are read from the archives and parsed
here."""

import os, struct

TF = os.path.expanduser('~/.local/share/Steam/steamapps/common/Team Fortress 2/tf')


class VPK:
    def __init__(self, dir_path):
        self.dir = dir_path
        self.base = dir_path.replace('_dir.vpk', '')
        f = open(dir_path, 'rb')
        sig, ver, tree = struct.unpack('<III', f.read(12))
        assert sig == 0x55AA1234 and ver in (1, 2), 'not a VPK'
        hdr = 12
        if ver == 2:
            f.read(16)
            hdr = 28
        data = f.read(tree)
        self.data_start = hdr + tree
        pos = 0
        self.entries = {}

        def cstr():
            nonlocal pos
            e = data.index(b'\0', pos)
            s = data[pos:e].decode('latin1')
            pos = e + 1
            return s

        while True:
            ext = cstr()
            if not ext:
                break
            while True:
                d = cstr()
                if not d:
                    break
                while True:
                    name = cstr()
                    if not name:
                        break
                    crc, pre, ai, eo, el, term = struct.unpack('<IHHIIH', data[pos : pos + 18])
                    pos += 18
                    preload = data[pos : pos + pre]
                    pos += pre
                    d2 = '' if d == ' ' else d
                    path = ((d2 + '/') if d2 else '') + ('' if name == ' ' else name) + '.' + ext
                    self.entries[path.lower()] = (ai, eo, el, preload)

    def read(self, path):
        ai, eo, el, pre = self.entries[path.lower()]
        if el == 0:
            return pre
        if ai == 0x7FFF:
            f = open(self.dir, 'rb')
            f.seek(self.data_start + eo)
        else:
            f = open('%s_%03d.vpk' % (self.base, ai), 'rb')
            f.seek(eo)
        return pre + f.read(el)

    def find(self, pattern):
        import re

        r = re.compile(pattern, re.I)
        return sorted(p for p in self.entries if r.search(p))


def tf2_misc():
    return VPK(os.path.join(TF, 'tf2_misc_dir.vpk'))


def tf2_textures():
    return VPK(os.path.join(TF, 'tf2_textures_dir.vpk'))
