# Odds Prediction: data pulls

Run in Terminal on your Mac (works with the built-in Python 3.9):

```
cd ~/Documents/odds-prediction
python3 -m pip install --user -r requirements.txt
python3 fetch_nflverse.py --seasons 2024 2025 2026   # pbp + weekly player stats + player IDs
```

**Prop lines via The Odds API** (licensed; PrizePicks' own feed returns 403):

```
python3 fetch_odds_api.py --list            # free: upcoming games + credits left
python3 fetch_odds_api.py --max-events 1    # one game (~4 credits)
python3 fetch_odds_api.py                   # every upcoming game
```

**Every pick'em site at once:** both fetchers pull PrizePicks, Underdog, DraftKings Pick6 and ParlayPlay in the same
request (The Odds API's `us_dfs` sites). Up to 10 bookmakers count as one region, so this costs the same credits as
PrizePicks alone. Dabble is on paid plans only (`--bookmakers prizepicks underdog pick6 parlayplay dabble_us_dfs`).
The sim runs each distinct line once, and on both maps each prop lists every site's line ranked by the sim's chance
of hitting there, best first ("Best line on any site" sorts the whole game that way). Multipliers other than 1x show
next to the site, since a better line can come with a smaller payout.

**Fliff** rides in the same request (bookmaker key `fliff`, The Odds API's us2 region). Tested 2026-12-16: Fliff plus
PrizePicks on one NBA game cost 5 credits, the same as the pick'em sites alone, because the bookmakers list counts as
one region. Fliff posts American odds, not multipliers, so the maps show its price on the sim's pick (e.g. Under -145)
and `picks.py` scores it like a sportsbook (EV against that price). Leave it out with `--bookmakers prizepicks underdog pick6 parlayplay`.

Your key lives in `.env` (`ODDS_API_KEY=...`) in this folder only. Don't share or commit it.

- **nflverse** (nflfastR data): parquet files from github.com/nflverse/nflverse-data releases.
  Tested 2026-12-15: 2026 pbp has 36,071 plays through week 14; weekly stats have 14,349 player-weeks.
- **PrizePicks** lines come through The Odds API. The old direct-feed scripts (fetch_prizepicks.py, join_check.py,
  lines_template.csv) were retired on 2026-12-16; copies are in backups/pre-audit-20261216/project.tgz.

## Game simulator (sim.py)

Monte Carlo sim of each game: team targets and carries (correlated by game script, adjusted for
the opponent), split among active players by recent shares, then each catch and carry gets a
yardage drawn from that player's own past plays, adjusted for the defense. QB passing yards are
the sum of his receivers' yards, so all props in a game come from the same simulated game.

It also uses:
- **Weather**: wind over 10 mph, temperature under 40 F and rain/snow lower targets, catch rate and
  yards per catch and add carries. The effect sizes were fit on 2016-2023 outdoor games. Live forecasts
  come from Open-Meteo (free, no key) at the stadium around kickoff. Domes and closed roofs are neutral.
- **Injury report**: players listed Out or Doubtful for the upcoming week are removed and their
  usage goes to teammates. Everyone else from the last two games gets a chance of playing based on
  usage and Questionable status, so a WR5 who may sit doesn't soak up targets. Questionable players are marked Q.
- **Calibration**: yards, receptions and longest plays are refit against real sportsbook lines (ESPN BET/DraftKings,
  27k props from 2024-26: `python3 fetch_espn_lines.py --sport nfl --seasons 2024 2025 2026`, then
  `python3 sim.py backtest --seasons 2026`; real lines are the default). The raw sim is far too confident against real lines: the old
  correction (fit on stand-in lines) lost to a coin flip in all three seasons; `0.2 * logit(sim)` beats it in all three.
  The sim's side hits 52-53% of real lines, below pick'em break-even. `predict` also pulls DraftKings' lines (free,
  ESPN; no prices for NFL) and, when a site's line differs, starts from DraftKings' line. TDs keep the old correction
  (`--no-calibration` shows raw sim numbers).
- **Touchdowns and longest plays**: each simulated catch and carry is drawn from the player's real
  past plays with its TD flag, so pass TDs, rush TDs, receiving TDs, rush+rec TDs, anytime TD,
  longest reception and longest rush all come out of the same simulated game.
- **Schedule** (nflverse games.csv): which week is next, kickoff time, roof, stadium.

```
python3 fetch_nflverse.py --seasons 2023 2024 2025 2026   # one-time: adds injuries + schedule, 2023 warm-up
python3 sim.py backtest --seasons 2024 2025                 # vs real closing lines, pregame info only (~1-2 min)

# each week, before kickoff
python3 fetch_nflverse.py --seasons 2026        # refresh stats, injury report, schedule
python3 fetch_odds_api.py                       # pregame lines
python3 sim.py predict --out "Player A"         # --out: extra players to sit; --play: keep someone the report lists Out
python3 sim.py grade --pred data/predictions/<file>.csv   # after the games, after refreshing nflverse
```

One game only (e.g. Thursday night): `python3 fetch_odds_api.py --team SF --out data/props_sf.csv`
then `python3 sim.py predict --props data/props_sf.csv --team SF`.

Backtests grade against real sportsbook closing lines by default (ESPN BET / DraftKings, saved by
`fetch_espn_lines.py --sport nfl`). Only games ESPN kept props for are graded, and the only TD prop is pass TDs
(no anytime/rush/receiving TD lines). There are no historical PrizePicks lines, so this is the closest
free stand-in for what a pick'em site posted. `--lines proxy` grades against the old stand-in lines instead
(player's median of his last 8 games; TDs 0.5, pass TDs 1.5); hit rates against those are far higher than
you will get against real lines. Run predict on pregame lines only (in-game lines move with the score), and grade every week
to build a real track record.

## Game map (site/index.html)

A map of the mainland US with every game this week at its stadium. Click a game for its props, the sim's
over/under odds, spread and total, conditions and injury report. It's one file that runs offline.

```
python3 sim.py site --open     # rebuild the map data and open it in your browser
```

`sim.py predict`, `grade` and `backtest` rewrite `site/data.js` on their own, so after a run just reload
the page. There's a tab for every week of the season: the upcoming week shows live predictions against real
lines, past weeks show the backtest's graded picks, later weeks show the schedule.

Past weeks come from `python3 sim.py backtest --seasons 2026` (pregame info only: stats before the game, that
week's injury report, recorded kickoff weather). They're graded against the real sportsbook closing lines ESPN
kept for each game (past PrizePicks lines aren't saved anywhere free). With `--lines proxy` they'd show stand-in
lines instead (each player's median of his previous 8 games; TDs 0.5, pass TDs 1.5); TD props are left out of
the hit rates by default since unders at 0.5 are easy calls; there's a switch to include them.
The Odds API's historical odds endpoint (paid plan) could supply real past lines. Predictions from every run this week are merged (newest line wins per player and stat), so a
`--team SF` run doesn't wipe the other games. Games without lines yet show as hollow dots.

To change the design, edit `site-src/` (React + GSAP + Lenis + React Bits) and rebuild:
`cd site-src && npm install && npx vite build && cp dist/index.html ../site/index.html`.
Pieces both maps use (React Bits effects, HoloLayer, fonts.css, futuristic.css) live in `site-shared/` and are
imported as `@shared/...`; a change there shows up in both maps once each is rebuilt.

---

# NBA: props simulator and map (nba_sim.py, site-nba/)

Same setup as the NFL tools, in separate files; nothing above changes. Seasons are named by the year they end (2027 = 2026-27).

```
python3 fetch_nba.py --seasons 2025 2026 2027      # one-time: box scores, team boxes, schedule (+ ESPN injury report)
python3 nba_sim.py backtest --seasons 2027         # grade every game so far vs real closing lines; rebuilds the map
python3 nba_sim.py site --open                     # open the map

# game day
python3 fetch_nba.py --seasons 2027                # last night's box scores + today's injury report
python3 fetch_odds_api_nba.py --list               # free: tonight's games and credits left
python3 fetch_odds_api_nba.py                      # every pick'em site's lines, ~5 credits a game (5 markets)
python3 nba_sim.py predict                         # re-pulls injuries + DraftKings lines (free, ESPN) if 45+ min old
# predict (both sims) skips games that already started, so a late re-run doesn't replace their pregame picks;
# --include-started keeps them.
python3 picks.py --sport nba                       # legs that beat PrizePicks' break-even, priced off DraftKings
python3 nba_sim.py grade --pred data/nba_predictions/<file>.csv   # next morning, after fetch_nba.py
```

Saving credits (free plan, 500/month): `--markets player_points player_points_rebounds_assists` (2 a game),
`--team LAL` for one game, `--max-events 1`. `--game-lines` adds spreads and totals for the whole slate for 2 credits.

**Data (free, no key):** box scores and schedule come from hoopR / sportsdataverse (ESPN data rebuilt daily, published
as parquet on GitHub, like nflverse). The injury report is ESPN's public feed (unofficial; can change). nba_api /
stats.nba.com wasn't needed and often blocks scripted requests, so it isn't used.

**The sim:** game pace from both teams, minutes from each player's recent games (short memory), shots, threes, free
throws, rebounds and assists per minute (long memory), shooting percentages shrunk toward his position, a team
shooting shock so teammates run hot or cold together, and the opponent's defense. When rotation players are out,
60% of their minutes and half of their shots/boards/assists go to teammates who play. A 6% chance a player's night
ends early (injury, fouls) gives the left tail. Props cover points, rebounds, assists, threes, PRA, plus Pts+Reb,
Pts+Ast and Reb+Ast.

**Pricing off DraftKings (since 2026-12-16).** `predict` reads DraftKings' current line and price for each prop
(free from ESPN's odds feed: `python3 fetch_espn_lines.py --live`, which predict runs for you), takes the book's
no-vig chance as the starting point, moves it to the pick'em site's line along the sim's distribution when the lines
differ, and lets the sim tilt it slightly:
`logit(p) = -0.023 + 0.98 * logit(book) + 0.09 * logit(sim)`, plus `0.18 * logit(sim)` more on rebound lines of 4.5
or less (fit on 2024-25, tested on 2025-26 and 2026-27). Low rebound lines (guards and wings) are the sim's best
spot: its 60%+ calls there hit 59% in all three seasons vs 54.5% for the book. Points and combos are its worst
(50-53%), and big-man rebound lines of 7.5+ hit 48-55%; skipping those didn't hold up in all three seasons.
Props DraftKings doesn't post get the sim alone, shrunk hard toward 50% (`0.29 * logit(sim)`). New columns in the
predictions file: `dk_line`, `dk_p_over`, `p_sim` (raw sim), `priced`. `picks.py` uses these as-is (no `--shrink`)
and flags legs where the site's line is 1.5+ away from DraftKings' ("confirm this line is still up": usually a
stale or alternate line); those legs are left out of suggested slips. It lists one prop per player (his strongest; `--all-legs`
shows all): a player's props hit or miss together, and his best one hit more often than his others in all three seasons.

**Backtests against real lines** (`python3 fetch_espn_lines.py --seasons 2025 2026 2027` once, then
`python3 nba_sim.py backtest --seasons 2027`; real lines are the default). ESPN's feed keeps the sportsbook props it showed for
each game: ESPN BET for all of 2024-25 and the first ~300 games of 2025-26, DraftKings for 2026-27 (opening and
closing line and price). Log loss, lower is better; a coin flip is 0.6931:

| season | real props | book's no-vig price | sim alone (old way) | book + sim tilt | sim's "60%+" picks hit |
|---|---|---|---|---|---|
| 2024-25 (fit) | 99.6k | 0.6867 | 0.7038 | 0.6863* | 55.1% |
| 2025-26 (test) | 24.4k | 0.6891 | 0.7042 | 0.6887 | 55% |
| 2026-27 (test) | 36.5k | 0.6885 | 0.7013 | 0.6880 | 55.4% |

*fit on 2026-27, tested on 2024-25. The sim on its own does worse than a coin flip against real lines: when it says
65-70% it hits 54-57% (your Dec 15 slate: 44/88, 60%+ picks 54%). Where DraftKings prices a prop as a coin flip, the
sim's 60%+ calls hit 51-52%. The book's own price is the best single predictor; the sim adds a small, consistent
amount on top (most for assists, threes and rebounds). Book + sim picks at 57.7%+ hit ~60% in the test seasons, but
only if a pick'em site posts DraftKings' line at even money: the edge is sites lagging the book, not the sim.

Retested against real lines (2024-25 fit, 2025-26 and 2026-27 test): shot-volume momentum and missing players'
usage still help; a shorter or longer memory for rates, minutes memory, wider minutes, a bigger early-exit tail,
and stronger shrinkage toward position averages didn't beat the current settings in all three seasons.

The old stand-in-line backtest (`--lines proxy`; median of the player's previous 10 games) is still there as an
opt-in, but its hit rates (~69% at 60%+) were an artifact of weak stand-in lines. Real lines are the default.

**Map (site-nba/index.html):** every game at its arena (Toronto included; Paris, Manchester and Mexico City listed
under "Abroad"), a tab per week (Monday-Sunday) and day tabs inside it. Finished games show graded picks: your real
lines if you predicted them, otherwise the backtest against real closing lines (book + sim tilt). Upcoming games show the latest predictions; Q marks
questionable/day-to-day players. To change the design: `cd site-src-nba && npm install && npx vite build && cp dist/index.html ../site-nba/index.html`. Shared pieces are in `site-shared/` (see the NFL map above).

## Kalshi (read-only)

`kalshi.py` logs your Kalshi NBA/NFL trades as picks, grades them when markets settle, and compares each price
(implied %) with the sim. It only sends GET requests; it can't trade. Setup and usage are at the top of the file.

- `python3 kalshi.py scan` (no key): open Kalshi player props where the sim and the price disagree, after fees.
- `python3 kalshi.py log`: pull new fills into `data/kalshi/kalshi_picks.csv`, grade settled ones, print record, P&L and sim-vs-price log loss.
- `python3 kalshi.py positions`: open positions with current bid and the sim's number.
- Key: `KALSHI_KEY_ID` in `.env`, private key in `kalshi_key.pem` (both gitignored).
