#!/usr/bin/env bash
# One cloud refresh (GitHub Actions, every 15 minutes): pull DraftKings lines from ESPN, and when any line moved,
# re-run both sims and picks.py, then rebuild the site data. State lives in data/ (restored from the `data` branch).
set -uo pipefail
cd "$(dirname "$0")"
FORCE="${FORCE:-0}"

python3 pull_lines.py run --now --no-box || echo "line pull had errors"

# players_out.txt is in the hash so editing it re-runs the sims on the next refresh
hash_now=$( (cat data/lines/*/latest_props.csv 2>/dev/null | cut -d, -f1-6 | sort; cat players_out.txt 2>/dev/null) | sha1sum | cut -c1-12)
hash_old=$(cat data/lines/.last_hash 2>/dev/null || echo none)
echo "lines hash: $hash_old -> $hash_now"
date -u +%Y-%m-%dT%H:%M:%SZ > data/lines/.last_check
if [ "$hash_now" = "$hash_old" ] && [ "$FORCE" != "1" ] && [ "${STATS_REFRESHED:-0}" != "1" ]; then
  echo "No line moved since the last run: nothing to re-run."
  echo "changed=0" >> "${GITHUB_OUTPUT:-/dev/null}"
  exit 0
fi

python3 nba_sim.py predict || echo "NBA predict had errors"
python3 sim.py predict || echo "NFL predict had errors"
python3 picks.py --top 40 || echo "picks had errors"
echo "$hash_now" > data/lines/.last_hash
date -u +%Y-%m-%dT%H:%M:%SZ > data/lines/.last_refresh
python3 export_web.py --out public/data.json || echo "site data had errors"
echo "changed=1" >> "${GITHUB_OUTPUT:-/dev/null}"
