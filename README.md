# SpyCoach

A web app for reviewing Team Fortress 2 spy fights from demo files: which circle-strafing level each opponent plays, every stab and missed chance to jump to, and a 2D/3D replay of any moment. It runs at [tf2.top](https://tf2.top).

## Features

- **Players**: a scouting report for any player in the corpus: level per class, how sure that is, the stab that fits, and links to every stab, swing and death in every demo.
- **Viewer**: replay any moment on a 2D map or in 3D with real game models, movement arrows, and scripted "what could you have done here" techniques.
- **Demos**: upload a `.dem` file; it is parsed, tracked and its fights are read automatically.
- **Swipe and Scoreboard**: reviewers sign in with Discord and label short clips, which are used to check and train the level recognition.
- **Study, Bot and Glossary pages**: results of the circle-strafing study and of the bot, and hover definitions for every tutorial term.

See [docs/USER_GUIDE.md](docs/USER_GUIDE.md) for a tour of the pages.

## Requirements

- Python 3.11 or newer (developed on 3.14)
- [spycore](https://github.com/mifidyy/spycore) (the shared library) with its Rust parser built
- Built data in `$TF2SPY_DATA` (see the spycore README)
- Optional: a local TF2 install, to extract the 3D models; `ffmpeg` for clip overlays; Google Chrome and Node.js for UI screenshots

## Installation

```bash
# next to each other: spycore/  spycoach/  data/
python -m venv .venv && . .venv/bin/activate
pip install -e ../spycore -e '.[dev]'
python -m tools.extract_models      # once: TF2 models for the 3D view, from your TF2 install (not committed: Valve's files)
python -m tools.extract_vm          # view model
python -m tools.extract_anims       # animations
python -m tools.weapon_names        # item names for the viewer
python -m spycoach.app.moments      # once: the cross-demo index behind "Jump to"
```

The data location comes from spycore (`TF2SPY_DATA`, default `../data`). Files the app serves from there:

| Path | Used for |
|---|---|
| `$TF2SPY_DATA/demo/` | corpus, tracks, fights, maps, review database (`recognition.sqlite`, override `SPYCOACH_REVIEW_DB`) |
| `$TF2SPY_DATA/findings/` | Study and Bot page numbers |
| `$TF2SPY_DATA/emoticons/` | reviewer badge pictures (override `SPYCOACH_EMOTICONS`) |
| `$TF2SPY_DATA/site/` | the bot's exported network for the fight page (optional) |

## Usage

```bash
python -m spycoach serve                 # http://127.0.0.1:8765
python -m spycoach ingest foo.dem        # add a demo (or drop it into $TF2SPY_DATA/demo/inbox/ and press ingest)
python -m spycoach overlay clip.mp4 --demo foo.dem   # annotated video of a POV clip
```

Settings (environment variables): `SPYCOACH_MAX_UPLOAD_MB` (default 400), `DISCORD_CLIENT_ID`, `DISCORD_REDIRECT_URI` and `SPYCOACH_ADMIN_DISCORD_ID` for reviewer sign-in, `SPYBOT_LIVE` / `SPYBOT_PUBLIC` / `SPYBOT_FASTDL` for the live fight-server page.

The AI advisor route (`/api/ai/...`) needs the private bot package. Without it the route answers 503 and everything else works.

## Project layout

```
spycoach/
  __main__.py     command line: serve, ingest, overlay
  overlay.py      annotated video for a POV clip
  app/            server.py (stdlib HTTP server and API), moments, review, recognition (Swipe), plain-JS front end
tools/            TF2 asset extraction (VPK, MDL, VTF), deploy and backup scripts, review-question bot, UI screenshots
docs/             architecture, user guide
```

## Development

```bash
pytest                                                   # spycoach/app and tools tests
node tools/ui_shot.mjs 'http://127.0.0.1:8765/#/players' out.png   # headless screenshot, prints console errors
```

Deployment: `tools/deploy.sh` copies spycore, spycoach and the data the app reads to a server (`SPYCOACH_DEPLOY_HOST`, `SPYCOACH_DEPLOY_DIR`); `tools/spycoach.service` is an example systemd unit. Details in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

`spycoach/app/jslib/` contains three.js and its OrbitControls (MIT license, vendored).

## License

Copyright (C) 2026 mifidyy. Licensed under the [GNU General Public License v3.0](LICENSE). Vendored third-party files keep their own licenses.

Third-party code and credits: [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
