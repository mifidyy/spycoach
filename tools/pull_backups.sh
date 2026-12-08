#!/usr/bin/env bash
# Second copy of the server backups on this PC (another disk).
# usage: SPYCOACH_DEPLOY_HOST=user@host [SPYCOACH_BACKUP_COPY=~/Backups/spycoach-server] tools/pull_backups.sh
set -euo pipefail
H=${SPYCOACH_DEPLOY_HOST:?set SPYCOACH_DEPLOY_HOST (ssh target)}
OUT=${SPYCOACH_BACKUP_COPY:-$HOME/Backups/spycoach-server}
mkdir -p "$OUT"
rsync -aH --delete "$H:${SPYCOACH_BACKUPS:-/root/backups/spycoach}/" "$OUT/"
du -sh "$OUT"
