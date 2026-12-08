import argparse, sys


def main():
    ap = argparse.ArgumentParser(prog='spycoach', description='Demo analysis, circle-strafing study and AI advisor for TF2 spy play.')
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('serve', help='local app: browse any demo, watch it, look up any player'); s.add_argument('--port', type=int, default=8765); s.add_argument('--host', default='127.0.0.1')
    i = sub.add_parser('ingest', help='parse demos (paths) into the corpus'); i.add_argument('demos', nargs='+')
    o = sub.add_parser('overlay', help='annotated video for a POV clip that has a demo'); o.add_argument('clip'); o.add_argument('--demo'); o.add_argument('--out'); o.add_argument('--offset-s', type=float); o.add_argument('--hfov', type=float)
    a = ap.parse_args()
    if a.cmd == 'serve':
        from spycoach.app.server import serve
        serve(a.port, a.host)
    elif a.cmd == 'ingest':
        import os, shutil
        from spycoach.app import server
        os.makedirs(server.INBOX, exist_ok=True)
        for p in a.demos:
            dst = os.path.join(server.INBOX, os.path.basename(p))
            if os.path.abspath(p) != os.path.abspath(dst):
                shutil.copy(p, dst)
            print(os.path.basename(p), server.ingest(os.path.splitext(os.path.basename(p))[0]))
    elif a.cmd == 'overlay':
        from spycoach.overlay import run
        print('wrote', run(a.clip, a.demo, a.out, a.offset_s, a.hfov))


if __name__ == '__main__':
    main()
