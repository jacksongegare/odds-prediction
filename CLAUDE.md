# CLAUDE.md

Player-prop prediction for NFL and NBA pick'em sites (PrizePicks, Underdog, DraftKings Pick6, ParlayPlay, plus Fliff).
Monte Carlo game simulators price each prop, anchored to DraftKings' lines, and the results feed offline map sites
and a ranked picks list. README.md has the full detail and the backtest numbers; this file is the short version.

## Rules (read first)

- **Never read, print, edit or commit secrets**: `.env` (ODDS_API_KEY, KALSHI_KEY_ID) and `kalshi_key.pem`. They
  are gitignored; keep it that way. Don't `cat` them, even to debug.
- **`kalshi.py` is read-only.** It only sends signed GET requests. Never add order placement, cancels or any
  POST/PUT/DELETE to it.
- **Predict skips games that already started** (both sims and picks.py). A late re-run must not replace pregame
  picks with in-game lines. Only pass `--include-started` when the user asks.
- **One prop per player by default** in picks.py (the player's strongest leg; `--all-legs` shows the rest).
  A player's props hit or miss together.
- **Never pair the over and the under of the same player** in a slip or picks list.
- Don't disturb a live NBA slate: games usually tip around 6 PM Central. Don't rewrite tonight's prediction or
  picks files or rebuild the site mid-slate unless asked.
- **The sites show DraftKings lines only** (Jackson, 2026-12-17): predict defaults to pull_lines.py's DK props.
  PrizePicks via The Odds API is opt-in (`pull_lines.py run --now --team X --sources odds`, `--props <file>`).
- Odds API credits are limited (free plan, 500/month). Prefer `--list` (free), `--team`, `--max-events 1` or fewer
  `--markets` when testing.
- Seasons are named by the year they end (NBA 2027 = 2026-27).

## Layout

| Path | What it is |
|---|---|
| `sim.py` | NFL sim: `backtest`, `predict`, `grade`, `site` (writes `site/data.js`) |
| `nba_sim.py` | NBA sim: `backtest`, `predict`, `grade`, `site` (writes `site-nba/data.js`) |
| `picks.py` | Ranks legs vs PrizePicks break-even (`--sport nba|nfl|all`), writes `data/picks/` |
| `kalshi.py` | Read-only Kalshi: `scan`, `log`, `positions` |
| `fetch_nflverse.py` | NFL pbp, weekly stats, injuries, schedule (parquet) -> `data/nflverse/` |
| `fetch_nba.py` | NBA box scores, schedule, ESPN injury report -> `data/nba/` |
| `fetch_odds_api.py`, `fetch_odds_api_nba.py` | Pick'em + Fliff lines from The Odds API (one request, all books) |
| `fetch_espn_lines.py` | DraftKings/ESPN BET prop lines (free); `--live` for today, `--seasons` for history |
| `fetch_espn_game_lines.py`, `exp_game_lines_*.py` | Spread/total/ML experiments (no edge found vs closing lines) |
| `pull_lines.py` | DraftKings lines per game 48/24/6 h before start (free, launchd every 15 min), line moves, optional PrizePicks -> `data/lines/` |
| `book_lines.py` | Shared book-line helpers |
| `site-src/`, `site-src-nba/` | React + Vite sources for the maps |
| `site/`, `site-nba/` | Built single-file maps (`index.html` tracked; `data.js` is generated, gitignored) |
| `data/predictions/`, `data/nba_predictions/`, `data/picks/`, `data/kalshi/` | Track record (tracked) |
| `data/nflverse/`, `data/nba/`, `data/*.csv`, `backups/` | Large or regenerable (gitignored) |

Python 3.9 (macOS built-in), `pandas` and `pyarrow` (see requirements.txt).

## Nightly NBA flow

```
python3 fetch_nba.py --seasons 2027                 # last night's box scores + today's injuries
python3 pull_lines.py status                        # DK lines pulled automatically 48/24/6 h before each game (free)
python3 nba_sim.py predict                          # reads data/lines/nba/latest_props.csv (DraftKings lines)
python3 picks.py --sport nba                        # best leg per player, priced off DraftKings
python3 nba_sim.py site                             # rebuild site-nba/data.js (predict also does this)
# next morning, after fetch_nba.py:
python3 nba_sim.py grade --pred data/nba_predictions/<file>.csv
```

Useful predict flags: `--team LAL`, `--out "Name, Name"`, `--play "Name"`, `--date YYYY-MM-DD`, `--no-refresh`.
picks.py flags legs whose site line is 1.5+ from DraftKings' (likely stale) and leaves them out of slips.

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
