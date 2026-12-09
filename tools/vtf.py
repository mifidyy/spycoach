"""Valve VTF texture reader: the largest mip of a single-frame 2D texture as an RGB(A) uint8 array. Formats: DXT1, DXT3,
DXT5, RGBA8888, BGRA8888, RGB888, BGR888.
Used only to colour the extracted models (a colour per vertex sampled at its UV); Valve's files are read, never
modified."""

import struct
import numpy as np

FMT = {0: 'RGBA8888', 2: 'RGB888', 3: 'BGR888', 12: 'BGRA8888', 13: 'DXT1', 14: 'DXT3', 15: 'DXT5'}


def _565(c):
    c = c.astype(np.uint32)
    return np.stack([((c >> 11) & 31) * 255 // 31, ((c >> 5) & 63) * 255 // 63, (c & 31) * 255 // 31], -1).astype(
        np.int32
    )


def _dxt_color(blk):
    """blk: (n, 8) uint8 DXT colour blocks -> (n, 16, 3)"""
    c0 = blk[:, 0].astype(np.uint16) | (blk[:, 1].astype(np.uint16) << 8)
    c1 = blk[:, 2].astype(np.uint16) | (blk[:, 3].astype(np.uint16) << 8)
    a, b = _565(c0), _565(c1)
    four = (c0 > c1)[:, None]
    # palette: (n, 4, 3)
    pal = np.stack([a, b, np.where(four, (2 * a + b) // 3, (a + b) // 2), np.where(four, (a + 2 * b) // 3, 0)], 1)
    bits = blk[:, 4:8].astype(np.uint32)
    bits = bits[:, 0] | (bits[:, 1] << 8) | (bits[:, 2] << 16) | (bits[:, 3] << 24)
    idx = (bits[:, None] >> (2 * np.arange(16))[None]) & 3
    return np.take_along_axis(pal, idx[:, :, None].astype(np.int64).repeat(3, 2), 1)


def _blocks_to_image(px, w, h, ch):
    bw, bh = max(1, (w + 3) // 4), max(1, (h + 3) // 4)
    img = px.reshape(bh, bw, 4, 4, ch).transpose(0, 2, 1, 3, 4).reshape(bh * 4, bw * 4, ch)
    return img[:h, :w]


def read(data):
    assert data[:4] == b'VTF\0', 'not a VTF'
    w, h = struct.unpack_from('<2H', data, 16)
    fmt = FMT.get(struct.unpack_from('<i', data, 52)[0])
    if fmt is None:
        raise ValueError('unsupported VTF format %d' % struct.unpack_from('<i', data, 52)[0])
    if fmt.startswith('DXT'):
        bs = 8 if fmt == 'DXT1' else 16
        n = max(1, (w + 3) // 4) * max(1, (h + 3) // 4)
        blk = np.frombuffer(data[len(data) - n * bs :], np.uint8).reshape(n, bs)
        rgb = _dxt_color(blk[:, bs - 8 :])
        if fmt == 'DXT5':
            a0, a1 = blk[:, 0].astype(np.int32), blk[:, 1].astype(np.int32)
            ab = np.zeros(n, np.uint64)
            for k in range(6):
                ab |= blk[:, 2 + k].astype(np.uint64) << np.uint64(8 * k)
            ai = ((ab[:, None] >> (3 * np.arange(16, dtype=np.uint64))[None]) & np.uint64(7)).astype(np.int64)
            six = (a0 > a1)[:, None]
            pal = (
                [a0, a1]
                + [
                    np.where(a0 > a1, ((7 - k) * a0 + (k - 1) * a1) // 7, ((5 - k) * a0 + (k - 1) * a1) // 5)
                    for k in range(2, 6)
                ]
                + [np.where(a0 > a1, (2 * a0 + 5 * a1) // 7, 0), np.where(a0 > a1, (a0 + 6 * a1) // 7, 255)]
            )
            pal = np.stack(pal, 1)
            alpha = np.take_along_axis(pal, ai, 1)
            del six
        else:
            alpha = np.full((n, 16), 255)
        px = np.concatenate([rgb, alpha[:, :, None]], -1).clip(0, 255).astype(np.uint8)
        return _blocks_to_image(px, w, h, 4)
    bpp = {'RGBA8888': 4, 'BGRA8888': 4, 'RGB888': 3, 'BGR888': 3}[fmt]
    img = np.frombuffer(data[len(data) - w * h * bpp :], np.uint8).reshape(h, w, bpp)
    if fmt.startswith('BGR'):
        img = img[:, :, [2, 1, 0] + ([3] if bpp == 4 else [])]
    if bpp == 3:
        img = np.concatenate([img, np.full((h, w, 1), 255, np.uint8)], -1)
    return img


def sample(img, uv):
    """colour at each uv (Source UVs: v down from the top, wrapping)"""
    h, w = img.shape[:2]
    x = (np.mod(uv[:, 0], 1.0) * (w - 1)).round().astype(int)
    y = (np.mod(uv[:, 1], 1.0) * (h - 1)).round().astype(int)
    return img[y, x, :3]
