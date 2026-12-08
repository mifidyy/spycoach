#!/usr/bin/env bash
# Daily backup on the server (run by a timer as root).
# What cannot be rebuilt from the PC: uploads, feedback, recognition votes and indexes.
# Snapshots: $SPYCOACH_BACKUPS/<YYYY-MM-DD_HHMM>/ with hard links to the previous one (unchanged files cost no space); 14 kept.
# The PC pulls them with tools/pull_backups.sh (a second copy on another disk).
# usage: SPYCOACH_DATA=/opt/spycoach/data/demo backup_server.sh
set -euo pipefail
SRC=${SPYCOACH_DATA:?set SPYCOACH_DATA to the server data folder TF2SPY_DATA/demo}
DST=${SPYCOACH_BACKUPS:-/root/backups/spycoach}
PY=${SPYCOACH_PYTHON:-python3}
KEEP=14
mkdir -p "$DST"
NOW=$(date +%Y-%m-%d_%H%M)
PREV=$(ls -1d "$DST"/20* 2>/dev/null | tail -1 || true)
LINK=(); [ -n "$PREV" ] && LINK=(--link-dest="$PREV")
mkdir -p "$DST/$NOW"
rsync -a "${LINK[@]}" \
  --include='inbox/***' --include='feedback.jsonl' --include='corpus.json' --include='dlevels_index.pkl' --include='moments_index.pkl' \
  --include='players_index.json' --include='players_links.json' --include='players_stats.json' --exclude='*' \
  "$SRC/" "$DST/$NOW/"
if [ -f "$SRC/recognition.sqlite" ]; then
  tmp=$(mktemp -d "$DST/.recognition.XXXXXX")
  trap 'rm -f "$tmp/recognition.sqlite"; rmdir "$tmp"' EXIT
  "$PY" - "$SRC/recognition.sqlite" "$tmp/recognition.sqlite" <<'PY'
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

with closing(sqlite3.connect(Path(sys.argv[1]).as_uri() + "?mode=ro", uri=True)) as source:
    with closing(sqlite3.connect(sys.argv[2])) as snapshot:
        source.backup(snapshot)
PY
  mv "$tmp/recognition.sqlite" "$DST/$NOW/recognition.sqlite"
fi
# keep the newest $KEEP snapshots
ls -1d "$DST"/20* | head -n -"$KEEP" | xargs -r rm -rf
echo "backup $DST/$NOW: $(du -sh "$DST/$NOW" | cut -f1) (all snapshots $(du -sh "$DST" | cut -f1))"
