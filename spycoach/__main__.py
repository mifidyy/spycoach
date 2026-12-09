import argparse
import sys


def main():
    parser = argparse.ArgumentParser(
        prog='spycoach', description='Demo analysis, circle-strafing study and AI advisor for TF2 spy play.'
    )
    commands = parser.add_subparsers(dest='cmd', required=True)
    serve_cmd = commands.add_parser('serve', help='local app: browse any demo, watch it, look up any player')
    serve_cmd.add_argument('--port', type=int, default=8765)
    serve_cmd.add_argument('--host', default='127.0.0.1')
    ingest_cmd = commands.add_parser('ingest', help='parse demos (paths) into the corpus')
    ingest_cmd.add_argument('demos', nargs='+')
    overlay_cmd = commands.add_parser('overlay', help='annotated video for a POV clip that has a demo')
    overlay_cmd.add_argument('clip')
    overlay_cmd.add_argument('--demo')
    overlay_cmd.add_argument('--out')
    overlay_cmd.add_argument('--offset-s', type=float)
    overlay_cmd.add_argument('--hfov', type=float)
    args = parser.parse_args()
    if args.cmd == 'serve':
        from spycoach.app.server import serve

        serve(args.port, args.host)
    elif args.cmd == 'ingest':
        import os, shutil
        from spycoach.app import server

        os.makedirs(server.INBOX, exist_ok=True)
        for path in args.demos:
            dest = os.path.join(server.INBOX, os.path.basename(path))
            if os.path.abspath(path) != os.path.abspath(dest):
                shutil.copy(path, dest)
            print(os.path.basename(path), server.ingest(os.path.splitext(os.path.basename(path))[0]))
    elif args.cmd == 'overlay':
        from spycoach.overlay import run

        print('wrote', run(args.clip, args.demo, args.out, args.offset_s, args.hfov))


if __name__ == '__main__':
    main()
