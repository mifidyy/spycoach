#!/usr/bin/env bash
# Deploy SpyCoach to a server: the code of spycore + spycoach, the parser binary, the extracted models,
# and ONLY the data the web app reads (~3.3 GB of the ~29 GB $TF2SPY_DATA/demo).
#
# Server layout ($SPYCOACH_DEPLOY_DIR):  spycore/  spycoach/  data/demo/  data/emoticons/  data/site/  .venv/
# The service runs with TF2SPY_DATA=$SPYCOACH_DEPLOY_DIR/data (see tools/spycoach.service).
#
# usage: SPYCOACH_DEPLOY_HOST=user@host SPYCOACH_DEPLOY_DIR=/opt/spycoach [SPYCOACH_DEPLOY_OWNER=spycoach] tools/deploy.sh [--code-only]
set -euo pipefail
cd "$(dirname "$0")/.."
H=${SPYCOACH_DEPLOY_HOST:?set SPYCOACH_DEPLOY_HOST (ssh target)}
DST=${SPYCOACH_DEPLOY_DIR:?set SPYCOACH_DEPLOY_DIR (install folder on the server)}
OWNER=${SPYCOACH_DEPLOY_OWNER:-spycoach}
CORE=${SPYCORE_DIR:-../spycore}
DATA=${TF2SPY_DATA:-../data}
RS="rsync -az --info=stats1 --chown=$OWNER:$OWNER"
LIST=$(mktemp); trap 'rm -f "$LIST"' EXIT

# code: every file git knows about or would add
git ls-files -z -co --exclude-standard > "$LIST"
$RS --mkpath --from0 --files-from="$LIST" ./ "$H:$DST/spycoach/"
git -C "$CORE" ls-files -z -co --exclude-standard > "$LIST"
$RS --mkpath --from0 --files-from="$LIST" "$CORE/" "$H:$DST/spycore/"
$RS --mkpath "$CORE/demo/parser_rs/target/release/spydump" "$H:$DST/spycore/demo/parser_rs/target/release/"
$RS --mkpath spycoach/app/assets/ "$H:$DST/spycoach/spycoach/app/assets/"     # extracted TF2 models (Valve's), see docs
[ -f spycoach/app/weapon_names.json ] && $RS spycoach/app/weapon_names.json "$H:$DST/spycoach/spycoach/app/"   # generated, not in git
$RS --mkpath "$DATA/demo/reaction/population.json" "$H:$DST/data/demo/reaction/population.json"   # coaching response counts
[ -d "$DATA/emoticons" ] && $RS --mkpath "$DATA/emoticons/" "$H:$DST/data/emoticons/"
[ -d "$DATA/site" ] && $RS --mkpath "$DATA/site/" "$H:$DST/data/site/"
[ "${1:-}" = "--code-only" ] && exit 0

# data the server reads
D=$DATA/demo; R=$DST/data/demo
$RS --mkpath --delete $D/ptrack/ "$H:$R/ptrack/"
$RS --mkpath --delete $D/engage4/ "$H:$R/engage4/"
$RS --mkpath $D/maps/ "$H:$R/maps/"
$RS --mkpath --include='*/' --include='events.jsonl' --include='pstate.bin' --include='classes.json' --exclude='*' $D/full/ "$H:$R/full/"
$RS $D/corpus.json $D/cstrafe_swings.pkl $D/players_index.json $D/players_links.json $D/players_stats.json $D/dlevels_index.pkl $D/moments_index.pkl \
    $D/index.csv "$H:$R/"
for f in ai_model.pt ai_split.json ai_worker.pt ai_manager.pt; do      # only used when the private spybot package is installed on the server
  [ -f "$D/$f" ] && $RS "$D/$f" "$H:$R/"
done
$RS --mkpath "$DATA/findings/" "$H:$DST/data/findings/"                 # results shown on the Study and Bot pages
