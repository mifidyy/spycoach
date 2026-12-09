"""The fight servers (the spybot project): who is online, and what the bot is thinking, live.

The game servers write into one small memory folder. They only write the live state while `want` is fresh,
so nothing is spent when nobody is watching."""

import glob
import json
import os
import re
import threading
import time

LIVE = os.environ.get('SPYBOT_LIVE', '/run/spybot')
# 'relay' = the servers know their own address, else host; empty = not announced
PUBLIC = os.environ.get('SPYBOT_PUBLIC', '')
# folder with maps/tr_spy_claude*.bsp.bz2 for the game servers' downloads
FASTDL = os.environ.get('SPYBOT_FASTDL', '')
MAX_VIEWERS = 30
MAX_SECONDS = 600
viewers = 0
lock = threading.Lock()


def servers():
    out = []
    for f in sorted(glob.glob(os.path.join(LIVE, 'server-*.txt'))):
        try:
            people, at, mode, address = open(f).read().split()
            if time.time() - int(at) < 30:
                out.append(
                    dict(
                        port=int(re.findall(r'(\d+)\.txt$', f)[0]),
                        people=int(people),
                        mode=int(mode),
                        address=address if PUBLIC and address != '-' else None,
                    )
                )
        except (OSError, ValueError, IndexError):
            continue
    return out


def status():
    s = servers()
    for x in s:
        if PUBLIC not in ('', 'relay') and not x['address'] and x['mode'] == 1:
            x['address'] = '%s:%d' % (PUBLIC, x['port']) if ':' not in PUBLIC else PUBLIC
    return dict(public=bool(PUBLIC) and any(x['mode'] == 1 and x['address'] for x in s), servers=s, watching=viewers)


def want():
    try:
        with open(os.path.join(LIVE, 'want'), 'w') as f:
            f.write('1')
    except OSError:
        pass


def download(handler, name):
    f = os.path.join(FASTDL, 'maps', os.path.basename(name))
    if not re.fullmatch(r'tr_spy_claude\w*\.bsp\.bz2', name) or not os.path.isfile(f):
        return handler.send(404, b'not found', 'text/plain')
    handler.send_response(200)
    handler.send_header('Content-Type', 'application/x-bzip2')
    handler.send_header('Content-Length', str(os.path.getsize(f)))
    # Cloudflare keeps it, the home line does not carry it
    handler.send_header('Cache-Control', 'public, max-age=86400')
    handler.end_headers()
    with open(f, 'rb') as src:
        while chunk := src.read(1 << 16):
            handler.wfile.write(chunk)


def stream(handler, port):
    """Server-sent events, ten a second. One thread per viewer, capped."""
    global viewers
    with lock:
        if viewers >= MAX_VIEWERS:
            return handler.send(503, dict(error='too many people are watching right now'))
        viewers += 1
    try:
        handler.send_response(200)
        handler.send_header('Content-Type', 'text/event-stream')
        handler.send_header('Cache-Control', 'no-store')
        handler.send_header('X-Accel-Buffering', 'no')
        handler.send_header('Connection', 'close')
        handler.close_connection = True
        handler.end_headers()
        path = os.path.join(LIVE, 'live-%d.json' % port)
        start, seen, asked, spoke = time.time(), 0, 0.0, 0.0
        while time.time() - start < MAX_SECONDS:
            now = time.time()
            if now - asked > 2:
                want()
                asked = now
            text = None
            try:
                stamp = os.stat(path).st_mtime_ns
                if stamp != seen and now - stamp / 1e9 < 5:
                    text = open(path).read()
                    if not text.endswith('}\n'):  # caught it half written
                        text = None
                    else:
                        seen = stamp
            except OSError:
                pass
            if text:
                handler.wfile.write(b'data: ' + text.strip().encode() + b'\n\n')
                handler.wfile.flush()
                spoke = now
            elif now - spoke > 3:
                handler.wfile.write(b'event: idle\ndata: {}\n\n')
                handler.wfile.flush()
                spoke = now
            time.sleep(0.1)
    except (BrokenPipeError, ConnectionResetError, TimeoutError):
        pass
    finally:
        with lock:
            viewers -= 1
