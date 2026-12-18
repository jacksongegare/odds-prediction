# CLAUDE.md

Player-prop prediction for NFL and NBA, priced against DraftKings (lines free from ESPN). No pick'em sites, no Kalshi.
Monte Carlo game simulators price each prop, anchored to DraftKings' lines, and the results feed offline map sites
and a ranked picks list. README.md has the full detail and the backtest numbers; this file is the short version.

## Rules (read first)

- **Never read, print, edit or commit secrets** (`.env`, `*.pem`). They are gitignored; keep it that way.
- **Predict skips games that already started** (both sims and picks.py). A late re-run must not replace pregame
  picks with in-game lines. Only pass `--include-started` when the user asks.
- **One prop per player by default** in picks.py (the player's strongest leg; `--all-legs` shows the rest).
  A player's props hit or miss together.
- **Never pair the over and the under of the same player** in a slip or picks list.
- Don't disturb a live NBA slate: games usually tip around 6 PM Central. Don't rewrite tonight's prediction or
  picks files or rebuild the site mid-slate unless asked.
- **DraftKings only** (Jackson, 2026-12-17): no PrizePicks, The Odds API, Fliff or Kalshi. Lines come free from ESPN.
- Success is flat 1-unit ROI against DraftKings prices: train on the two previous seasons, test on the current one.
- The sites show both NBA and NFL picks, even though NBA lost money in the backtest (Jackson's choice, 2026-12-17).
- Seasons are named by the year they end (NBA 2027 = 2026-27).

## Layout

| Path | What it is |
|---|---|
| `sim.py` | NFL sim: `backtest`, `predict`, `grade`, `site` (writes `site/data.js`) |
| `nba_sim.py` | NBA sim: `backtest`, `predict`, `grade`, `site` (writes `site-nba/data.js`) |
| `picks.py` | Ranks props by EV vs DraftKings prices (`--sport nba|nfl|all`, NFL at assumed -110), writes `data/picks/` |
| `fetch_nflverse.py` | NFL pbp, weekly stats, injuries, schedule (parquet) -> `data/nflverse/` |
| `fetch_nba.py` | NBA box scores, schedule, ESPN injury report -> `data/nba/` |
| `fetch_espn_lines.py` | DraftKings/ESPN BET prop lines (free); `--live` for today, `--seasons` for history |
| `pull_lines.py` | DraftKings lines per game 48/24/6 h before start (free, launchd every 15 min), line moves -> `data/lines/` |
| `book_lines.py` | Shared book-line helpers |
| `export_web.py`, `web/` | Phone site: `export_web.py` writes `public/data.json`; `web/` is the static site (no build step) |
| `cloud_refresh.sh`, `.github/workflows/refresh.yml` | Cloud job every 15 min: pull DK lines, re-run sims when a line moved, deploy to GitHub Pages. State lives on the `data` branch |
| `site-src/`, `site-src-nba/` | React + Vite sources for the maps |
| `site/`, `site-nba/` | Built single-file maps (`index.html` tracked; `data.js` is generated, gitignored) |
| `data/predictions/`, `data/nba_predictions/`, `data/picks/` | Track record (tracked) |
| `data/nflverse/`, `data/nba/`, `data/*.csv` | Large or regenerable (gitignored) |

Python 3.9 (macOS built-in), `pandas` and `pyarrow` (see requirements.txt).

## Nightly NBA flow

```
python3 fetch_nba.py --seasons 2027                 # last night's box scores + today's injuries
python3 pull_lines.py status                        # DK lines pulled automatically 48/24/6 h before each game (free)
python3 nba_sim.py predict                          # reads data/lines/nba/latest_props.csv (DraftKings lines)
python3 picks.py --sport nba                        # best EV per player vs DraftKings prices
python3 nba_sim.py site                             # rebuild site-nba/data.js (predict also does this)
# next morning, after fetch_nba.py:
python3 nba_sim.py grade --pred data/nba_predictions/<file>.csv
```

Players who are out but not on the injury report (retired, personal, late scratch): add them to `players_out.txt`
(both sims read it; editing it re-runs the cloud job). The NFL sim flags props as "Check news" when a team's lead
RB or WR/TE has no DraftKings props while teammates do.

Useful predict flags: `--team LAL`, `--out "Name, Name"`, `--play "Name"`, `--date YYYY-MM-DD`, `--no-refresh`.

## Weekly NFL flow (before kickoff)

```
python3 fetch_nflverse.py --seasons 2026            # stats, injury report, schedule
python3 pull_lines.py status                        # DK lines pulled automatically 48/24/6 h before each game (free)
python3 sim.py predict                              # reads data/lines/nfl/latest_props.csv; --out / --play for injuries
python3 picks.py --sport nfl
python3 sim.py grade --pred data/predictions/<file>.csv   # after the games, after refreshing nflverse
```

## Rebuilding the map designs

```
cd site-src && npm install && npx vite build && cp dist/index.html ../site/index.html
cd site-src-nba && npm install && npx vite build && cp dist/index.html ../site-nba/index.html
```

## Model notes

- The raw sims are overconfident against real lines. NBA pricing starts from DraftKings' no-vig price and lets the
  sim tilt it slightly (formula in README). NFL uses `0.2 * logit(sim)` and starts from DK's line when a site differs.
- Backtests grade against real sportsbook closing lines (ESPN BET / DraftKings, `--lines espn`) by default.
  `--lines proxy` brings back the stand-in lines (player's recent median); they inflate hit rates, so don't quote them.
