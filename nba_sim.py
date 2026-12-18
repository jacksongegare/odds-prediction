"""Monte Carlo game simulator for NBA player props (points, rebounds, assists, threes, PRA and combos).

Each game is simulated possession-volume first, then player by player:
  1. Game pace (possessions) comes from both teams' recent pace, with a game-level shock shared by everyone.
  2. Minutes: each active player's recent minutes (recent games count most) with game-to-game noise. When
     rotation players are out, the team's 240 minutes are spread over who is left.
  3. Shots: field-goal attempts per minute, share from three, free-throw attempts, then makes from the
     player's shooting percentages (shrunk toward his position), with a team shooting shock so teammates
     run hot or cold together. Points = 2s + 3s + free throws.
  4. Rebounds and assists per minute, scaled for pace and the opponent.
  5. Opponent defense: what each defense allows per possession (attempts, 3-point share, shooting
     percentages, free throws, rebounds, assists), relative to the league, shrunk toward average.
  6. Momentum: a player's shot volume (attempts and share from three) over his last 4 games, against his
     long-run rate, gets half weight. Rebound/assist streaks, a shooting "hot hand" and team win streaks
     were tested and didn't help.
  7. Usage: when a team is missing players, the shots, free throws, rebounds and assists they would have
     taken go partly to the teammates who play.
  8. Pricing: against real sportsbook lines the sim alone is overconfident, so predict starts from DraftKings' no-vig
     price (free from ESPN, fetch_espn_lines.py) and lets the sim tilt it slightly (MARKET_BLEND below).
All inputs are ESPN box scores (hoopR) from before the game, weighted toward recent games.

Commands (run from the odds-prediction folder):
  python3 nba_sim.py backtest --seasons 2026 2027     # vs real DraftKings/ESPN BET closing lines; pregame info only
  python3 nba_sim.py predict --props data/nba_odds_props.csv [--out "Player A, Player B"] [--play "Player C"]
  python3 nba_sim.py grade   --pred data/nba_predictions/<file>.csv
  python3 nba_sim.py site --open
Seasons are named by the year they end: 2027 = 2026-27.
"""
import argparse, datetime as dt, glob, json, os, re, sys
import numpy as np
from book_lines import anchor_to_market, attach_books, drop_started, line_move, load_line_moves, merge_lines, newest_per_prop, pick_headline, players_out
import pandas as pd

NBA_DIR = "data/nba"
PRED_DIR = "data/nba_predictions"
SITE_DIR = "site-nba"
N_SIMS = 10000
EPOCH = pd.Timestamp("2000-01-01")
STATS = ["pts", "reb", "ast", "fg3m", "pra", "pr", "pa", "ra"]
CORE = ["pts", "reb", "ast", "fg3m", "pra"]          # what the backtest grades and the site shows by default
COMBOS = {"pra": ("pts", "reb", "ast"), "pr": ("pts", "reb"), "pa": ("pts", "ast"), "ra": ("reb", "ast")}
STAT_LABEL = {"pts": "Points", "reb": "Rebounds", "ast": "Assists", "fg3m": "3-pointers made", "pra": "Pts+Reb+Ast",
              "pr": "Pts+Reb", "pa": "Pts+Ast", "ra": "Reb+Ast"}
MARKET_TO_STAT = {
    "player_points": "pts", "player_rebounds": "reb", "player_assists": "ast", "player_threes": "fg3m",
    "player_points_rebounds_assists": "pra", "player_points_rebounds": "pr", "player_points_assists": "pa",
    "player_rebounds_assists": "ra",
    # PrizePicks feed names
    "points": "pts", "rebounds": "reb", "assists": "ast", "3-pt made": "fg3m", "pts+rebs+asts": "pra",
    "pts+rebs": "pr", "pts+asts": "pa", "rebs+asts": "ra",
}

# Model settings. Each "add-on" can be switched off with --set name=0 to re-run the comparison.
OPTS = {
    "hl_days": 150.0,        # rates: half-life in days (tested 30-250; long memory wins for rates)
    "hl_min_days": 12.0,     # minutes: shorter half-life, roles change fast
    "k_min": 60.0,           # per-minute rates: pseudo-minutes toward the position average
    "k_p2": 120.0, "k_p3": 250.0, "k_ft": 60.0,   # shooting %: pseudo-attempts
    "k_team": 10.0,          # team pace/defense: pseudo-games toward league average
    "pace_sd": 0.045,        # game pace shock (log scale)
    "eff_sd": 0.035,         # team shooting shock (log scale)
    "min_sd_floor": 3.0,
    "r_fga": 15.0, "r_fta": 4.0, "r_reb": 8.0, "r_ast": 6.0,   # gamma-Poisson dispersion (higher = closer to Poisson)
    "defense": 1.0,          # add-on: opponent defense factors (0 = off)
    "redistribute": 0.6,     # add-on: minutes of rotation players who are out go to teammates (0 = off)
    "usage": 0.5,            # add-on: missing players' shots/reb/ast go to teammates (0 = off, 1 = all of it)
    "ast_link": 0.0,         # add-on: assists rise and fall with the team's made shots in that sim
    "blowout": 0.0,          # add-on: lopsided matchups cut starters' minutes
    "rest": 0.0,             # add-on: back-to-back (second night) minutes and shooting dip
    "home": 0.0,             # add-on: home/road shooting edge
    "early_exit": 0.06,      # add-on: chance a player's night ends early (injury, fouls, ejection): fat left tail
    "min_sd_mult": 1.3,      # scale on each player's minutes spread
    "hot": 0.5,              # add-on: shot-volume momentum, last 4 games' shots and threes per minute vs baseline (half weight)
}

# Post-hoc calibration (fit on the 2025 backtest: logit(p_cal) = a[stat] + b * logit(p_sim)). Filled in below.
CALIB_SLOPE = {}
CALIB_INTERCEPT = {}

# Pricing against real sportsbook lines (fit on 99,579 ESPN BET props from 2024-25; checked on 2025-26 and 2026-27,
# see `backtest --lines espn`). logit(p) = a + b_mkt * logit(book's no-vig chance) + b_sim * logit(sim's chance).
# The book carries almost all the information: the sim adds a small tilt that helped in every season tested.
MARKET_BLEND = (-0.023, 0.984, 0.089)
# Low rebound lines (4.5 or less: mostly guards and wings) are where the sim knows the most that the book doesn't:
# its 60%+ calls there hit 59% in all three seasons while the book said 54.5%. Extra sim weight on those props
# (fit on 2024-25; better log loss on 2025-26, 2026-27, and fit on 2026-27 tested on 2024-25).
SMALL_REB = (4.5, 0.18)
# No sportsbook line for the prop: the sim alone, shrunk hard toward 50% (it hit ~55% when it said 65% vs real lines).
SIM_ONLY = (-0.005, 0.294)


def _logit(p):
    p = np.clip(np.asarray(p, dtype=float), 1e-3, 1 - 1e-3)
    return np.log(p / (1 - p))


def market_blend(p_mkt, p_sim, stat=None, line=None):
    a, bm, bs = MARKET_BLEND
    zs = _logit(p_sim)
    z = a + bm * _logit(p_mkt) + bs * zs
    if stat is not None and line is not None:
        small = (np.asarray(stat) == "reb") & (np.asarray(line, dtype=float) <= SMALL_REB[0])
        z = z + SMALL_REB[1] * zs * small
    return 1 / (1 + np.exp(-z))


def sim_only(p_sim):
    a, b = SIM_ONLY
    return 1 / (1 + np.exp(-(a + b * _logit(p_sim))))

# Arenas: team -> (arena, city, lat, lon). Team codes follow ESPN.
ARENAS = {
    "ATL": ("State Farm Arena", "Atlanta, GA", 33.7573, -84.3963),
    "BOS": ("TD Garden", "Boston, MA", 42.3662, -71.0621),
    "BKN": ("Barclays Center", "Brooklyn, NY", 40.6826, -73.9754),
    "CHA": ("Spectrum Center", "Charlotte, NC", 35.2251, -80.8392),
    "CHI": ("United Center", "Chicago, IL", 41.8807, -87.6742),
    "CLE": ("Rocket Arena", "Cleveland, OH", 41.4965, -81.6882),
    "DAL": ("American Airlines Center", "Dallas, TX", 32.7905, -96.8103),
    "DEN": ("Ball Arena", "Denver, CO", 39.7487, -105.0077),
    "DET": ("Little Caesars Arena", "Detroit, MI", 42.3411, -83.0553),
    "GS": ("Chase Center", "San Francisco, CA", 37.7680, -122.3877),
    "HOU": ("Toyota Center", "Houston, TX", 29.7508, -95.3621),
    "IND": ("Gainbridge Fieldhouse", "Indianapolis, IN", 39.7640, -86.1555),
    "LAC": ("Intuit Dome", "Inglewood, CA", 33.9447, -118.3416),
    "LAL": ("Crypto.com Arena", "Los Angeles, CA", 34.0430, -118.2673),
    "MEM": ("FedExForum", "Memphis, TN", 35.1382, -90.0506),
    "MIA": ("Kaseya Center", "Miami, FL", 25.7814, -80.1870),
    "MIL": ("Fiserv Forum", "Milwaukee, WI", 43.0451, -87.9172),
    "MIN": ("Target Center", "Minneapolis, MN", 44.9795, -93.2761),
    "NO": ("Smoothie King Center", "New Orleans, LA", 29.9490, -90.0821),
    "NY": ("Madison Square Garden", "New York, NY", 40.7505, -73.9934),
    "OKC": ("Paycom Center", "Oklahoma City, OK", 35.4634, -97.5151),
    "ORL": ("Kia Center", "Orlando, FL", 28.5392, -81.3839),
    "PHI": ("Xfinity Mobile Arena", "Philadelphia, PA", 39.9012, -75.1720),
    "PHX": ("Mortgage Matchup Center", "Phoenix, AZ", 33.4457, -112.0712),
    "POR": ("Moda Center", "Portland, OR", 45.5316, -122.6668),
    "SAC": ("Golden 1 Center", "Sacramento, CA", 38.5802, -121.4997),
    "SA": ("Frost Bank Center", "San Antonio, TX", 29.4270, -98.4375),
    "TOR": ("Scotiabank Arena", "Toronto, ON", 43.6435, -79.3791),
    "UTAH": ("Delta Center", "Salt Lake City, UT", 40.7683, -111.9011),
    "WSH": ("Capital One Arena", "Washington, DC", 38.8981, -77.0209),
}
CITY_COORDS = {  # neutral sites and anything not a home arena, by "City, ST" or city
    "Las Vegas, NV": (36.1029, -115.1784), "Indianapolis, IN": (39.7640, -86.1555), "Mexico City": (19.4033, -99.0957),
    "Paris": (48.8386, 2.3786), "Manchester": (53.4880, -2.2446), "London": (51.5030, 0.0032), "Berlin": (52.5079, 13.4436),
    "Abu Dhabi": (24.4846, 54.6050), "Austin, TX": (30.2849, -97.7341), "Seattle, WA": (47.6221, -122.3540),
    "Kansas City, MO": (39.0975, -94.5800), "Montreal": (45.4961, -73.5693), "Vancouver": (49.2778, -123.1089),
    "Tampa, FL": (27.9427, -82.4518), "Louisville, KY": (38.2577, -85.7537), "Omaha, NE": (41.2626, -95.9277),
}
TEAM_FIX = {"GSW": "GS", "NYK": "NY", "NOP": "NO", "SAS": "SA", "UTA": "UTAH", "WAS": "WSH", "PHO": "PHX", "BRK": "BKN", "CHO": "CHA"}


# ---------------------------------------------------------------- data

def tday(d):
    return (pd.to_datetime(d) - EPOCH).dt.days if hasattr(d, "dt") or isinstance(d, pd.Series) else (pd.Timestamp(d) - EPOCH).days


def load_data(nba_dir, seasons):
    fr = [pd.read_parquet(f) for s in seasons for f in [os.path.join(nba_dir, f"player_box_{s}.parquet")] if os.path.exists(f)]
    if not fr:
        sys.exit(f"No box scores in {nba_dir}. Run: python3 fetch_nba.py --seasons {' '.join(map(str, seasons))}")
    p = pd.concat(fr, ignore_index=True)
    p = p[p.season_type.isin([2, 5])]       # regular season + play-in
    p = p.rename(columns={"athlete_id": "pid", "athlete_display_name": "name", "team_abbreviation": "team",
                          "opponent_team_abbreviation": "opp", "minutes": "min", "points": "pts", "rebounds": "reb",
                          "assists": "ast", "three_point_field_goals_made": "fg3m", "three_point_field_goals_attempted": "fg3a",
                          "field_goals_made": "fgm", "field_goals_attempted": "fga", "free_throws_made": "ftm",
                          "free_throws_attempted": "fta", "offensive_rebounds": "oreb", "defensive_rebounds": "dreb",
                          "turnovers": "tov", "steals": "stl", "blocks": "blk", "athlete_position_abbreviation": "pos"})
    p["team"] = p.team.replace(TEAM_FIX)
    p["opp"] = p.opp.replace(TEAM_FIX)
    p["date"] = pd.to_datetime(p.game_date)
    p["t"] = (p.date - EPOCH).dt.days
    p["home"] = (p.home_away == "home").astype(int)
    p["pos"] = p.pos.fillna("F").replace({"": "F", "PG": "G", "SG": "G", "SF": "F", "PF": "F", "G-F": "G", "F-G": "F", "F-C": "C", "C-F": "C"})
    p.loc[~p.pos.isin(["G", "F", "C"]), "pos"] = "F"
    num = ["min", "pts", "reb", "ast", "fg3m", "fg3a", "fgm", "fga", "ftm", "fta", "oreb", "dreb", "tov", "stl", "blk"]
    for c in num:
        p[c] = pd.to_numeric(p[c], errors="coerce").fillna(0.0)
    p["played"] = (~p.did_not_play.fillna(False).astype(bool)) & (p["min"] > 0)
    p["starter"] = p.starter.fillna(False).astype(bool)
    p["fg2a"] = p.fga - p.fg3a
    p["fg2m"] = p.fgm - p.fg3m
    for k, parts in COMBOS.items():
        p[k] = sum(p[x] for x in parts)
    p = p.sort_values(["t", "game_id"]).reset_index(drop=True)
    box = p[["game_id", "season", "t", "date", "team", "opp", "pid", "name", "pos", "played", "starter", "min", "reason", "home"]].copy()
    pl = p[p.played].copy()

    # team games: sums over players, possessions, and what the opponent did against them
    tg = pl.groupby(["game_id", "season", "t", "team", "opp", "home"], as_index=False)[
        ["min", "pts", "reb", "ast", "fga", "fgm", "fg3a", "fg3m", "fg2a", "fg2m", "fta", "ftm", "oreb", "dreb", "tov"]].sum()
    tg["poss"] = tg.fga - tg.oreb + tg.tov + 0.44 * tg.fta
    tg["mins"] = (tg["min"] / 5).clip(lower=48).round()   # 48 regulation, 53 one OT, ...
    tg["pace"] = tg.poss * 48 / tg.mins
    o = tg.rename(columns={c: "o_" + c for c in tg.columns if c not in ("game_id", "season", "t")})
    tg = tg.merge(o, left_on=["game_id", "team"], right_on=["game_id", "o_opp"], suffixes=("", "_x"))
    tg = tg.drop(columns=[c for c in tg.columns if c.endswith("_x")])
    tg["gpace"] = (tg.poss + tg.o_poss) / 2 * 48 / tg.mins
    return {"pl": pl, "box": box, "tg": tg}


def load_schedule(nba_dir, seasons=None):
    files = sorted(glob.glob(os.path.join(nba_dir, "schedule_*.parquet")))
    if seasons:
        files = [f for f in files if int(re.findall(r"(\d{4})", f)[-1]) in set(seasons)]
    if not files:
        return None
    s = pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
    s = s[s.season_type.isin([2, 5])].copy()
    s["home"] = s.home_abbreviation.replace(TEAM_FIX)
    s["away"] = s.away_abbreviation.replace(TEAM_FIX)
    s["tip"] = pd.to_datetime(s.date, utc=True)
    s["date_et"] = s.tip.dt.tz_convert("America/New_York").dt.date
    return s.sort_values("tip").reset_index(drop=True)


# ---------------------------------------------------------------- ratings

def _wmean(df, cols, w, by):
    x = df[cols].multiply(w, axis=0)
    x["_w"] = w
    g = x.groupby(df[by]).sum()
    return g[cols].div(g["_w"], axis=0), g["_w"]


def build_ratings(D, t_now, O=OPTS):
    pl = D["pl"]
    h = pl[(pl.t < t_now) & (pl.t >= t_now - 500)]
    tg = D["tg"]
    th = tg[(tg.t < t_now) & (tg.t >= t_now - 500)]
    R = {"t": t_now}
    age = (t_now - h.t).values
    w = 0.5 ** (age / O["hl_days"])
    wm = 0.5 ** (age / O["hl_min_days"])

    # league baselines (last ~season, by position)
    recent = h[age < 200] if (age < 200).sum() > 2000 else h
    pos_tot = recent.groupby("pos")[["min", "fga", "fg3a", "fg3m", "fg2a", "fg2m", "fta", "ftm", "reb", "ast"]].sum()
    prior = pd.DataFrame({
        "fga_pm": pos_tot.fga / pos_tot["min"], "s3": pos_tot.fg3a / pos_tot.fga, "fta_pm": pos_tot.fta / pos_tot["min"],
        "reb_pm": pos_tot.reb / pos_tot["min"], "ast_pm": pos_tot.ast / pos_tot["min"],
        "p2": pos_tot.fg2m / pos_tot.fg2a, "p3": pos_tot.fg3m / pos_tot.fg3a, "pft": pos_tot.ftm / pos_tot.fta})
    R["prior"] = prior

    # players: weighted sums
    cols = ["min", "fga", "fg3a", "fg3m", "fg2a", "fg2m", "fta", "ftm", "reb", "ast"]
    x = h[cols].multiply(w, axis=0)
    x["pid"] = h.pid.values
    S = x.groupby("pid").sum()
    pos = h.groupby("pid").pos.last()
    pr = prior.reindex(pos.values).set_index(pos.index)
    k = O["k_min"]
    P = pd.DataFrame(index=S.index)
    P["pos"] = pos
    P["fga_pm"] = (S.fga + k * pr.fga_pm) / (S["min"] + k)
    P["fta_pm"] = (S.fta + k * pr.fta_pm) / (S["min"] + k)
    P["reb_pm"] = (S.reb + k * pr.reb_pm) / (S["min"] + k)
    P["ast_pm"] = (S.ast + k * pr.ast_pm) / (S["min"] + k)
    P["s3"] = (S.fg3a + 30 * pr.s3) / (S.fga + 30)
    P["p2"] = (S.fg2m + O["k_p2"] * pr.p2) / (S.fg2a + O["k_p2"])
    P["p3"] = (S.fg3m + O["k_p3"] * pr.p3) / (S.fg3a + O["k_p3"])
    P["pft"] = (S.ftm + O["k_ft"] * pr.pft) / (S.fta + O["k_ft"])
    # minutes: short half-life mean and spread
    mm = pd.DataFrame({"pid": h.pid.values, "w": wm, "m": h["min"].values, "m2": h["min"].values ** 2})
    mm["wm"], mm["wm2"] = mm.w * mm.m, mm.w * mm.m2
    G = mm.groupby("pid")[["w", "wm", "wm2"]].sum()
    P["min_mu"] = G.wm / G.w
    P["min_sd"] = np.sqrt(np.maximum(G.wm2 / G.w - P.min_mu ** 2, 0)).clip(lower=O["min_sd_floor"])
    last = h.groupby("pid").tail(1).set_index("pid")
    P["team"], P["last_t"], P["name"] = last.team, last.t, last.name
    P["n"] = h.groupby("pid").size()
    # pace context of the games the rates came from: player's team pace
    R["P"] = P
    # momentum: last 4 games' shot volume vs the long-run rate, shrunk (60 pseudo-minutes)
    l4 = h.groupby("pid").tail(4).groupby("pid")[["min", "fga", "fg3a"]].sum().reindex(P.index).fillna(0)
    P["hot_fga"] = ((l4.fga + 60 * P.fga_pm) / (l4["min"] + 60)) / P.fga_pm.clip(lower=1e-6)
    P["hot_s3"] = ((l4.fg3a + 30 * P.s3) / (l4.fga + 30)) / P.s3.clip(lower=1e-6)

    # teams: pace, offense volume, defense allowed (decayed, shrunk)
    ta = (t_now - th.t).values
    tw = 0.5 ** (ta / O["hl_days"])
    lgT = th[ta < 200] if (ta < 200).sum() > 200 else th
    L = {"pace": lgT.gpace.mean(), "fga_pp": lgT.fga.sum() / lgT.poss.sum(), "s3": lgT.fg3a.sum() / lgT.fga.sum(),
         "p2": lgT.fg2m.sum() / lgT.fg2a.sum(), "p3": lgT.fg3m.sum() / lgT.fg3a.sum(), "fta_pp": lgT.fta.sum() / lgT.poss.sum(),
         "reb_pp": lgT.reb.sum() / lgT.poss.sum(), "ast_fgm": lgT.ast.sum() / lgT.fgm.sum()}
    R["L"] = L
    tcols = ["gpace", "poss", "fga", "fta", "reb", "ast", "fgm", "pts", "o_pts", "o_fga", "o_poss", "o_fg3a", "o_fg2a", "o_fg2m", "o_fg3m",
             "o_fta", "o_ast", "o_fgm", "mins"]
    tx = th[tcols].multiply(tw, axis=0)
    tx["_w"] = tw
    tx["team"] = th.team.values
    TS = tx.groupby("team").sum()
    n = TS["_w"]
    sh = n / (n + O["k_team"])
    T = pd.DataFrame(index=TS.index)
    T["pace"] = L["pace"] + (TS.gpace / n - L["pace"]) * sh
    T["fga_pg"] = TS.fga / TS.mins * 48     # per 48 minutes
    T["fta_pg"] = TS.fta / TS.mins * 48
    T["reb_pg"] = TS.reb / TS.mins * 48
    T["ast_pg"] = TS.ast / TS.mins * 48
    T["fga_pp"] = TS.fga / TS.poss
    T["pace_raw"] = TS.gpace / n
    # defense: what opponents did against this team, relative to league
    T["d_fga"] = 1 + ((TS.o_fga / TS.o_poss) / L["fga_pp"] - 1) * sh
    T["d_s3"] = 1 + ((TS.o_fg3a / TS.o_fga) / L["s3"] - 1) * sh
    T["d_p2"] = 1 + ((TS.o_fg2m / TS.o_fg2a) / L["p2"] - 1) * sh
    T["d_p3"] = 1 + ((TS.o_fg3m / TS.o_fg3a) / L["p3"] - 1) * (TS["_w"] / (TS["_w"] + 3 * O["k_team"]))
    T["d_fta"] = 1 + ((TS.o_fta / TS.o_poss) / L["fta_pp"] - 1) * sh
    T["d_ast"] = 1 + ((TS.o_ast / TS.o_fgm) / L["ast_fgm"] - 1) * sh
    # rebounds: your rebounds per possession when facing this team (their misses and their boards)
    rg = th.assign(rw=th.reb * tw, pw=th.poss * tw).groupby("opp")[["rw", "pw"]].sum()
    rr = rg.rw / rg.pw
    T["d_reb"] = 1 + ((rr / L["reb_pp"]) - 1).reindex(T.index).fillna(0) * sh
    # net rating for blowouts: points per 100 poss margin
    ng = th.assign(mw=(th.pts - th.o_pts) / th.poss * 100 * tw, w=tw).groupby("team")[["mw", "w"]].sum()
    nr = ng.mw / ng.w
    T["net"] = nr * sh
    R["T"] = T
    return R


# ---------------------------------------------------------------- simulation

def _nb(rng, mean, r):
    """gamma-Poisson draw with mean `mean` (array) and shape r."""
    lam = mean * rng.gamma(r, 1.0 / r, size=mean.shape)
    return rng.poisson(np.maximum(lam, 0))


def sim_team(rng, R, team, opp, actives, N, O=OPTS, ctx=None):
    """actives: list of (pid, p_play). Returns {pid: {stat: array(N)}, '_played': bool array}."""
    P, T, L = R["P"], R["T"], R["L"]
    ids = [a[0] for a in actives if a[0] in P.index]
    if not ids:
        return {}
    pp = np.array([a[1] for a in actives if a[0] in P.index])
    X = P.loc[ids]
    k = len(ids)
    ctx = ctx or {}
    tm = T.loc[team] if team in T.index else None
    op = T.loc[opp] if opp in T.index else None
    pace_t = tm.pace if tm is not None else L["pace"]
    pace_o = op.pace if op is not None else L["pace"]
    exp_pace = pace_t + pace_o - L["pace"]
    d = (lambda c: (op[c] if op is not None else 1.0) ** O["defense"])

    # game-level draws
    pace = exp_pace * np.exp(rng.normal(0, O["pace_sd"], N))
    ot = rng.random(N) < 0.06
    tmin = np.where(ot, 265.0, 240.0)
    eff = np.exp(rng.normal(0, O["eff_sd"], N))
    if O["home"]:
        eff = eff * (1 + 0.006 * O["home"] * (1 if ctx.get("home") else -1))
    if O["rest"] and ctx.get("b2b"):
        eff = eff * (1 - 0.01 * O["rest"])

    played = rng.random((N, k)) < pp
    mu = X.min_mu.values.copy()
    sd = X.min_sd.values
    if O["rest"] and ctx.get("b2b"):
        mu = mu * (1 - 0.02 * O["rest"])
    if O["redistribute"] and ctx.get("missing"):
        # minutes of rotation players who are out tonight go to teammates: same position first, by current role
        pos = X.pos.values
        for mpos, mmin in ctx["missing"]:
            wgt = pp * mu * np.where(pos == mpos, 2.0, 1.0)
            mu = mu + O["redistribute"] * mmin * wgt / max(wgt.sum(), 1e-9)
        mu = np.minimum(mu, 42.0)
    mins = np.clip(mu + sd * O["min_sd_mult"] * rng.standard_normal((N, k)), 0, 48) * played
    if O["early_exit"]:
        cut = rng.random((N, k)) < O["early_exit"]
        mins = np.where(cut, mins * rng.uniform(0.1, 0.8, (N, k)), mins)
    if O["blowout"] and tm is not None and op is not None:
        margin = (tm.net - op.net) * exp_pace / 100 + (2.5 if ctx.get("home") else -2.5) + rng.normal(0, 12.5, N)
        cut = np.clip((np.abs(margin) - 12) / 20, 0, 0.35) * O["blowout"]   # starters lose up to 35%
        heavy = (mu >= 28).astype(float)
        light = 1 - heavy
        lost = (mins * heavy[None, :] * cut[:, None]).sum(1)
        mins = mins * (1 - heavy[None, :] * cut[:, None])
        bench = mins * light[None, :]
        mins = mins + bench / np.maximum(bench.sum(1, keepdims=True), 1e-9) * lost[:, None]
    mins = mins * (tmin / 240.0)[:, None]
    pr = (pace / pace_t)[:, None]          # pace relative to what this team usually plays at

    # usage: team totals per 48 vs what the players who play would produce on their own
    def u(rate_col, team_col):
        if not O["usage"] or tm is None:
            return 1.0
        have = (pp * mu * X[rate_col].values).sum()     # team total per 48 game minutes (240 player-minutes)
        target = tm[team_col]
        return float(np.clip((target / max(have, 1e-9)) ** O["usage"], 0.8, 1.35))
    u_fga, u_fta, u_reb, u_ast = u("fga_pm", "fga_pg"), u("fta_pm", "fta_pg"), u("reb_pm", "reb_pg"), u("ast_pm", "ast_pg")

    hot_v, hot_3 = 1.0, 1.0
    if O["hot"]:
        hot_v, hot_3 = X.hot_fga.values ** O["hot"], X.hot_s3.values ** O["hot"]
    fga = _nb(rng, mins * X.fga_pm.values * pr * d("d_fga") * u_fga * hot_v, O["r_fga"])
    s3 = np.clip(X.s3.values * d("d_s3") * hot_3, 0, 0.95)
    fg3a = rng.binomial(fga, s3)
    fg2a = fga - fg3a
    p3 = np.clip(X.p3.values * d("d_p3") * eff[:, None], 0.01, 0.8)
    p2 = np.clip(X.p2.values * d("d_p2") * eff[:, None], 0.05, 0.85)
    fg3m = rng.binomial(fg3a, p3)
    fg2m = rng.binomial(fg2a, p2)
    fta = _nb(rng, mins * X.fta_pm.values * pr * d("d_fta") * u_fta, O["r_fta"])
    ftm = rng.binomial(fta, np.clip(X.pft.values, 0.3, 0.97))
    pts = 2 * fg2m + 3 * fg3m + ftm
    reb = _nb(rng, mins * X.reb_pm.values * pr * d("d_reb") * u_reb, O["r_reb"])
    ast_mean = mins * X.ast_pm.values * pr * d("d_ast") * u_ast
    if O["ast_link"]:
        fgm_team = (fg2m + fg3m).sum(1, keepdims=True)
        exp_fgm = (mins * X.fga_pm.values * pr * u_fga * ((1 - s3) * p2.mean(0) + s3 * p3.mean(0))).sum(1, keepdims=True)
        ast_mean = ast_mean * (fgm_team / np.maximum(exp_fgm, 1)) ** O["ast_link"]
    ast = _nb(rng, ast_mean, O["r_ast"])
    out = {}
    for j, pid in enumerate(ids):
        s = {"pts": pts[:, j], "reb": reb[:, j], "ast": ast[:, j], "fg3m": fg3m[:, j], "min": mins[:, j]}
        for c, parts in COMBOS.items():
            s[c] = sum(s[x] for x in parts)
        s["_played"] = played[:, j]
        s["_exp_min"] = float(mu[j])
        out[pid] = s
    return out


def play_prob(box_hist, team, pid, n=5):
    """Share of the team's last n games (with him on the active roster) that he got on the floor; shrunk."""
    b = box_hist[(box_hist.pid == pid) & (box_hist.team == team)].tail(n)
    if not len(b):
        return 0.5
    return float((b.played.sum() + 1) / (len(b) + 1.3))


def calibrate(p, stat):
    """stat: one stat name or an array of them (one per p)."""
    p = np.clip(np.asarray(p, dtype=float), 1e-3, 1 - 1e-3)
    if isinstance(stat, str):
        a, b = CALIB_INTERCEPT.get(stat, 0.0), CALIB_SLOPE.get(stat, 1.0)
    else:
        st = pd.Series(np.asarray(stat))
        a = st.map(CALIB_INTERCEPT).fillna(0.0).values
        b = st.map(CALIB_SLOPE).fillna(1.0).values
    z = a + b * np.log(p / (1 - p))
    return 1 / (1 + np.exp(-z))


def proxy_line(vals):
    return float(np.floor(np.median(vals)) + 0.5)


# ---------------------------------------------------------------- backtest

def missing_rotation(R, box_hist, team, available, n_games=5):
    """Rotation players (played in 2+ of the team's last n games, still on the team) who aren't available tonight:
    [(pos, expected minutes)]."""
    tb = box_hist[box_hist.team == team]
    last = tb.drop_duplicates("game_id").tail(n_games).game_id
    cnt = tb[tb.game_id.isin(last) & tb.played].pid.value_counts()
    P = R["P"]
    out = []
    for pid, n in cnt.items():
        if n >= 2 and pid not in available and pid in P.index and P.at[pid, "team"] == team and P.at[pid, "min_mu"] >= 10:
            out.append((P.at[pid, "pos"], float(P.at[pid, "min_mu"])))
    return out


def backtest(args):
    O = dict(OPTS); O.update(args.opts)
    seasons = sorted(set(args.seasons) | {min(args.seasons) - 1})
    D = load_data(args.nba, seasons)
    rng = np.random.default_rng(args.seed)
    pl, box = D["pl"], D["box"]
    ev = box[box.season.isin(args.seasons)]
    dates = sorted(ev.t.unique())[::args.every]
    mkt = load_market_lines(args.nba, args.seasons) if getattr(args, "lines", "espn") == "espn" else None
    if mkt is not None:
        ev = ev[ev.game_id.isin(set(mkt.game_id))]
        dates = sorted(ev.t.unique())[::args.every]
        mkt = {k: g for k, g in mkt.groupby(["game_id", "pid"])}
    rows = []
    for t_now in dates:
        R = build_ratings(D, t_now, O)
        bh = box[box.t < t_now]
        hist = pl[pl.t < t_now]
        gday = ev[ev.t == t_now]
        for gid, gb in gday.groupby("game_id"):
            teams = gb.team.unique()
            if len(teams) != 2:
                continue
            for team in teams:
                opp = [x for x in teams if x != team][0]
                ids = gb[gb.team == team].pid.tolist()   # active roster: injured/inactive players aren't in ESPN's box
                actives = [(i, play_prob(bh, team, i)) for i in ids if i in R["P"].index]
                home = int(gb[gb.team == team].home.iloc[0])
                prev = bh[bh.team == team].t.max()
                ctx = {"home": home, "b2b": bool(pd.notna(prev) and t_now - prev == 1),
                       "missing": missing_rotation(R, bh, team, set(ids))}
                sims = sim_team(rng, R, team, opp, actives, args.n_sims, O, ctx)
                act = pl[(pl.game_id == gid) & (pl.team == team)]
                for r in act.itertuples():
                    if r.pid not in sims:
                        continue
                    s = sims[r.pid]
                    pm = s["_played"]
                    if mkt is not None:
                        # real sportsbook lines: grade every prop the book posted, whatever the sim expects
                        mk = mkt.get((gid, r.pid))
                        if mk is None or pm.sum() < 50:
                            continue
                        ph = hist[hist.pid == r.pid].tail(10)
                        for m in mk.itertuples():
                            x = s[m.stat][pm]
                            a = getattr(r, m.stat)
                            vals = ph[m.stat].values
                            po, pu = (x > m.line).mean(), (x < m.line).mean()
                            rows.append({"season": r.season, "date": r.date.date().isoformat(), "game_id": gid, "pid": r.pid,
                                         "player": r.name, "team": team, "opp": opp, "stat": m.stat, "line": m.line, "actual": a,
                                         "minutes": r.min, "exp_min": round(s["_exp_min"], 1),
                                         "sim_mean": x.mean(), "sim_median": float(np.median(x)), "p_over": po / max(po + pu, 1e-9),
                                         "naive_p_over": ((vals > m.line).sum() + 1) / (len(vals) + 2) if len(vals) else 0.5,
                                         "mkt_p_over": m.mkt_p_over, "line_open": m.line_open, "book": m.book,
                                         "mkt_p_open": m.mkt_p_open,
                                         "p_open_anchor": anchor_to_market(x, m.line_open, m.mkt_p_open, m.line)
                                         if m.line_open != m.line and np.isfinite(m.mkt_p_open) else m.mkt_p_open,
                                         "pit": (x < a).mean() + 0.5 * (x == a).mean()})
                        continue
                    if pm.sum() < 50 or s["_exp_min"] < args.min_minutes:
                        continue
                    ph = hist[hist.pid == r.pid].tail(10)
                    if len(ph) < 5 or (t_now - ph.t.iloc[-1]) > 60:
                        continue
                    for stat in CORE if not args.all_stats else STATS:
                        x = s[stat][pm]
                        vals = ph[stat].values
                        line = proxy_line(vals)
                        a = getattr(r, stat)
                        rows.append({"season": r.season, "date": r.date.date().isoformat(), "game_id": gid, "pid": r.pid,
                                     "player": r.name, "team": team, "opp": opp, "stat": stat, "line": line, "actual": a,
                                     "minutes": r.min, "exp_min": round(s["_exp_min"], 1),
                                     "sim_mean": x.mean(), "sim_median": float(np.median(x)), "p_over": (x > line).mean(),
                                     "naive_p_over": ((vals > line).sum() + 1) / (len(vals) + 2),
                                     "pit": (x < a).mean() + 0.5 * (x == a).mean()})
        if args.verbose:
            print(f"  {pd.Timestamp(EPOCH + pd.Timedelta(days=int(t_now))).date()}: {len(rows)} props so far", flush=True)
    bt = pd.DataFrame(rows)
    os.makedirs("data", exist_ok=True)
    out = args.out or f"data/nba_backtest_{'_'.join(map(str, args.seasons))}.csv"
    bt.to_csv(out, index=False)
    report(bt, calib=not args.no_calibration)
    print(f"\nRow-level results -> {out}")
    if not args.out:
        try:
            export_site(args, quiet=True)
        except Exception as e:   # the map is a bonus
            print(f"  (map site not updated: {e})")
    return bt


def _implied(p):
    p = np.asarray(p, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(p < 0, -p / (-p + 100), 100 / (p + 100))


def load_market_lines(nba_dir, seasons):
    """Real sportsbook closing lines saved by fetch_espn_lines.py, with the book's no-vig chance of the over."""
    fr = [pd.read_csv(f) for s in seasons for f in [os.path.join(nba_dir, f"espn_lines_{s}.csv")] if os.path.exists(f)]
    if not fr:
        sys.exit(f"No real lines in {nba_dir}. Run: python3 fetch_espn_lines.py --seasons {' '.join(map(str, seasons))}"
                 " (or backtest with --lines proxy for stand-in lines)")
    L = pd.concat(fr, ignore_index=True).dropna(subset=["line", "over", "under"])
    L = L[(L.over.abs() >= 100) & (L.under.abs() >= 100)]
    io, iu = _implied(L.over), _implied(L.under)
    L["mkt_p_over"] = io / (io + iu)
    ok = (L.over_open.abs() >= 100) & (L.under_open.abs() >= 100)
    io, iu = _implied(L.over_open.where(ok, -100)), _implied(L.under_open.where(ok, -100))
    L["mkt_p_open"] = np.where(ok & L.line_open.notna(), io / (io + iu), np.nan)
    L["pid"] = L.pid.astype(float)
    return L.drop_duplicates(["game_id", "pid", "stat"])


def report(bt, calib=True):
    bt = bt.copy()
    bt["over"] = (bt.actual > bt.line).astype(int)
    bt["p_raw"] = bt.p_over
    if calib:
        bt["p_over"] = calibrate(bt.p_raw.values, bt.stat.values)
    eps = 1e-4
    def ll(p, y):
        p = np.clip(p, eps, 1 - eps)
        return -np.mean(y * np.log(p) + (1 - y) * np.log(1 - p))
    which = ("real sportsbook closing lines (ESPN BET / DraftKings)" if "mkt_p_over" in bt
             else "stand-in lines (median of player's last 10 games rounded to .5)")
    print(f"\n=== Over/under accuracy vs {which}. Lower is better. ===")
    print(f"{'stat':<7}{'props':>8}{'over%':>7}{'brier sim':>11}{'brier naive':>12}{'logloss sim':>12}{'logloss raw':>12}{'logloss naive':>14}")
    for stat, g in list(bt.groupby("stat")) + [("ALL", bt)]:
        print(f"{stat:<7}{len(g):>8}{g.over.mean():>7.1%}{np.mean((g.p_over - g.over) ** 2):>11.4f}"
              f"{np.mean((g.naive_p_over - g.over) ** 2):>12.4f}"
              f"{ll(g.p_over, g.over):>12.4f}{ll(g.p_raw, g.over):>12.4f}{ll(g.naive_p_over, g.over):>14.4f}")
    print("\n=== Calibration: when the sim says X% over, how often did it go over? ===")
    bins = [0, .3, .4, .45, .5, .55, .6, .7, 1.0001]
    bt["bin"] = pd.cut(bt.p_over, bins, right=False)
    cal = bt.groupby("bin", observed=True).agg(props=("over", "size"), sim_says=("p_over", "mean"), actual=("over", "mean"))
    for b, r in cal.iterrows():
        print(f"  P(over) {str(b):<16} n={int(r.props):>6}   sim avg {r.sim_says:6.1%}   actual {r.actual:6.1%}")
    print("\n=== Picks: take the side the sim favors when its probability is at least X ===")
    side_p = np.maximum(bt.p_over, 1 - bt.p_over)
    hit = np.where(bt.p_over >= 0.5, bt.over, 1 - bt.over)
    for th in [0.55, 0.60, 0.65, 0.70]:
        m = side_p >= th
        if m.sum():
            print(f"  >= {th:.0%}: {m.sum():>6} picks, hit {hit[m].mean():6.1%}  (sim expected {side_p[m].mean():5.1%})")
    print("  (A DraftKings prop at -110 breaks even at 52.4%; at -115, 53.5%.)")
    if "mkt_p_over" in bt:
        y = bt.over.values
        pm = bt.mkt_p_over.values
        pb = market_blend(pm, bt.p_raw.values, bt.stat.values, bt.line.values)
        ps = sim_only(bt.p_raw.values)
        print("\n=== Against the sportsbook (real lines). Log loss, lower is better; a coin flip is 0.6931 ===")
        print(f"  book's no-vig price {ll(pm, y):.4f}   sim alone (shrunk) {ll(ps, y):.4f}   book + sim tilt {ll(pb, y):.4f}"
              f"   sim raw {ll(bt.p_raw.values, y):.4f}")
        print("  Picks from book + sim (the side it favors, at least X):")
        side_b = np.maximum(pb, 1 - pb); hit_b = np.where(pb >= 0.5, y, 1 - y)
        for th in [0.542, 0.56, 0.577, 0.60]:
            m = side_b >= th
            if m.sum():
                print(f"    >= {th:.1%}: {m.sum():>6} picks, hit {hit_b[m].mean():6.1%}")
        print("  (Hit rates only. At DraftKings' own prices these lost money in the 2026-27 test: see picks.py.)")
        flat = np.abs(pm - 0.5) < 0.025
        if flat.sum():
            hs = np.where(bt.p_raw.values >= 0.5, y, 1 - y)
            m = flat & (np.maximum(bt.p_raw.values, 1 - bt.p_raw.values) >= 0.6)
            print(f"  Where the book is a coin flip, the sim's 60%+ calls hit {hs[m].mean():.1%} ({m.sum()} props).")
    print("\n=== Full-distribution check (PIT): share of actual results in each sim decile; ideal is 10% each ===")
    for stat, g in bt.groupby("stat"):
        h = np.histogram(g.pit, bins=np.linspace(0, 1, 11))[0] / len(g)
        print(f"  {stat:<6}" + " ".join(f"{v:5.1%}" for v in h) + f"   bias(actual - sim mean) {np.mean(g.actual - g.sim_mean):+.2f}")
    return bt


# ---------------------------------------------------------------- live predictions

def norm(name):
    import unicodedata
    if not isinstance(name, str):
        return ""
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[.'\-]", "", s)
    s = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b", "", s)
    return re.sub(r"\s+", " ", s).strip()


def load_props(path):
    pp = pd.read_csv(path)
    key = pp.get("market", pp.get("stat_type")).astype(str)
    pp["stat"] = key.map(lambda m: MARKET_TO_STAT.get(m, MARKET_TO_STAT.get(m.lower())))
    pp = pp[pp.stat.notna() & pp.player_name.notna() & pp.line_score.notna()]
    pp = pp[~pp.player_name.str.contains(r"\+", na=False)]
    if "odds_type" in pp:   # PrizePicks feed: keep standard lines
        pp = pp[pp.odds_type.fillna("standard") == "standard"]
    return attach_books(pp)   # one row per distinct line, with the sites that post it


def team_names(sched):
    """'Los Angeles Lakers' / 'Lakers' / 'LAL' -> 'LAL'."""
    m = {}
    for side in ("home", "away"):
        for full, short, ab in zip(sched[f"{side}_display_name"], sched[f"{side}_name"], sched[side]):
            m[full], m[short], m[ab] = ab, ab, ab
    m.update({k: v for k, v in TEAM_FIX.items()})
    return m


def load_injuries(nba_dir):
    f = os.path.join(nba_dir, "injuries_current.csv")
    if not os.path.exists(f):
        return pd.DataFrame(columns=["team", "athlete_id", "player", "pos", "status", "injury", "detail", "pulled_at"])
    i = pd.read_csv(f, dtype={"athlete_id": str})
    i["team"] = i.team.replace(TEAM_FIX)
    return i


def inj_class(status):
    s = str(status).lower()
    if s in ("out", "doubtful") or "out" in s or "suspen" in s:
        return "out"
    if "question" in s or "day-to-day" in s or "game time" in s:
        return "q"
    return "ok"   # probable, available


def upcoming_slate(sched, date=None):
    """Games on `date` (US Eastern), or the next date with unplayed games."""
    if sched is None:
        return None, None
    if date:
        d = dt.date.fromisoformat(date)
    else:
        todo = sched[~sched.status_type_completed.astype(bool) & (sched.tip >= pd.Timestamp.now(tz="UTC") - pd.Timedelta(hours=4))
                     & (sched.season == sched.season.max())]
        if not len(todo):
            return None, None
        d = todo.date_et.iloc[0]
    return sched[sched.date_et == d], d


def _age_hours(path, col="pulled_at"):
    try:
        t = pd.to_datetime(pd.read_csv(path, usecols=[col])[col].iloc[0], utc=True)
        return (pd.Timestamp.now(tz="UTC") - t).total_seconds() / 3600
    except Exception:
        return float("inf")


def refresh_live_inputs(nba_dir, gdate, max_age_min=45, no_injuries=False, no_market=False):
    """Re-pull the injury report and DraftKings lines when they're older than `max_age_min` minutes. Both are free.
    Late scratches move lines; the book reacts in minutes, so stale inputs are the easiest way to lose a pick."""
    if not no_injuries:
        f = os.path.join(nba_dir, "injuries_current.csv")
        if _age_hours(f) * 60 > max_age_min:
            try:
                from fetch_nba import fetch_injuries
                fetch_injuries(f)
            except Exception as e:
                print(f"  (couldn't refresh the injury report: {e})")
    if not no_market:
        f = os.path.join(nba_dir, "espn_lines_live.csv")
        stale = _age_hours(f) * 60 > max_age_min
        try:
            stale = stale or str(pd.read_csv(f, usecols=["date"]).date.iloc[0]) != gdate.isoformat()
        except Exception:
            stale = True
        if stale:
            try:
                import fetch_espn_lines as FL
                FL.fetch_live(argparse.Namespace(date=gdate.isoformat(), nba=nba_dir, workers=6))
            except Exception as e:
                print(f"  (couldn't refresh DraftKings lines: {e})")


def predict(args):
    O = dict(OPTS); O.update(args.opts)
    sched = load_schedule(args.nba)
    games, gdate = upcoming_slate(sched, args.date)
    if games is None or not len(games):
        sys.exit("No upcoming games in the schedule. Run: python3 fetch_nba.py --seasons <current season>")
    season = int(games.season.iloc[0])
    D = load_data(args.nba, [season - 2, season - 1, season])
    t_now = (pd.Timestamp(gdate) - EPOCH).days
    R = build_ratings(D, t_now, O)
    P, box = R["P"], D["box"]
    bh = box[box.t < t_now]
    rng = np.random.default_rng(args.seed)
    names = team_names(sched)
    pp = drop_started(load_props(args.props), args.include_started)
    if not len(pp):
        sys.exit(f"{args.props} has no lines for games that haven't started. Pull fresh lines (pull_lines.py run --now) "
                 "or pass the right file with --props.")
    want = {names.get(t.upper(), names.get(t, t.upper())) for t in (args.team or [])}
    print(f"Slate: {gdate:%a %b %d}, {len(games)} games. Ratings use box scores through {pd.Timestamp(EPOCH + pd.Timedelta(days=int(D['pl'].t.max()))).date()}.")

    if not args.no_refresh:
        refresh_live_inputs(args.nba, gdate, no_injuries=args.no_injuries, no_market=args.no_market)
    inj = pd.DataFrame() if args.no_injuries else load_injuries(args.nba)
    inj_out, inj_q = set(), {}
    if len(inj):
        for r in inj.itertuples():
            c = inj_class(r.status)
            key = str(r.athlete_id)
            if c == "out":
                inj_out.add(key)
            elif c == "q":
                inj_q[key] = r.player
        print(f"Injury report (pulled {str(inj.pulled_at.iloc[0])[:16]} UTC): {len(inj_out)} Out/Doubtful (removed), {len(inj_q)} Questionable or day-to-day (kept, may sit)")
    else:
        print("No injury report on file (fetch_nba.py pulls it). Use --out for known injuries.")
    market = {}
    mf = os.path.join(args.nba, "espn_lines_live.csv")
    if not args.no_market and os.path.exists(mf):
        ml = pd.read_csv(mf)
        ml = ml[(ml.date == gdate.isoformat()) & (ml.over.abs() >= 100) & (ml.under.abs() >= 100)]
        if len(ml):
            io, iu = _implied(ml.over), _implied(ml.under)
            ml = ml.assign(q=io / (io + iu))
            market = {(int(r.pid), r.stat): (float(r.line), float(r.q)) for r in ml.itertuples()}
            age = (pd.Timestamp.now(tz="UTC") - pd.to_datetime(ml.pulled_at.iloc[0])).total_seconds() / 3600
            print(f"DraftKings lines: {len(market)} props (pulled {age:.1f} h ago){'  ** stale: re-run fetch_espn_lines.py --live **' if age > 3 else ''}")
    if not market and not args.no_market:
        print("No DraftKings lines for this slate (python3 fetch_espn_lines.py --live). Every prop is priced off the sim "
              "alone, shrunk hard toward 50%: expect few or no playable picks.")
    file_out = players_out()
    out_names = {norm(x) for x in (args.out or "").split(",") + file_out if x.strip()}
    if file_out:
        print(f"players_out.txt: {', '.join(file_out)} (treated as out)")
    in_names = {norm(x) for x in (args.play or "").split(",") if x.strip()}

    by_name = {}
    for pid, r in P[P.last_t >= t_now - 120].iterrows():
        by_name.setdefault(norm(r["name"]), []).append(pid)
    team_game = {}
    for g in games.itertuples():
        team_game[g.home] = g
        team_game[g.away] = g

    plist, unmatched = {}, []
    for r in pp.itertuples():
        teams = set()
        if isinstance(getattr(r, "game", None), str) and "@" in r.game:
            teams = {names.get(x.strip(), x.strip()) for x in r.game.split("@")}
        c = by_name.get(norm(r.player_name), [])
        if len(c) > 1:
            c = sorted([x for x in c if P.at[x, "team"] in teams] or c, key=lambda x: -P.at[x, "last_t"])
        if not c:
            unmatched.append(r.player_name); continue
        pid = c[0]
        tm = P.at[pid, "team"]
        if teams and tm not in teams:
            # traded: trust the game the line is for
            other = [x for x in teams if x in team_game]
            if len(teams) == 2 and len(other) == 2:
                unmatched.append(f"{r.player_name} (last played for {tm}; line is for {' @ '.join(sorted(teams))})"); continue
        g = team_game.get(tm)
        if g is None:
            unmatched.append(f"{r.player_name} ({tm} not on the {gdate} slate)"); continue
        if want and not ({g.home, g.away} & want):
            continue
        plist.setdefault(g.game_id, []).append((r, pid, tm))

    results = []
    for gid, items in plist.items():
        g = games[games.game_id == gid].iloc[0]
        for team in (g.away, g.home):
            opp = g.home if team == g.away else g.away
            # roster: players who last played for this team in the last 3 weeks
            roster = P[(P.team == team) & (P.last_t >= t_now - 21)].index.tolist()
            roster += [pid for _, pid, tm in items if tm == team and pid not in roster]
            avail, actives = [], []
            for pid in roster:
                nm = norm(P.at[pid, "name"])
                if nm in out_names:
                    continue
                if nm in in_names:
                    actives.append((pid, 1.0)); avail.append(pid); continue
                if str(pid) in inj_out:
                    continue
                p = play_prob(bh, team, pid)
                if str(pid) in inj_q:
                    p *= 0.6
                actives.append((pid, p)); avail.append(pid)
            prev = bh[bh.team == team].t.max()
            ctx = {"home": int(team == g.home), "b2b": bool(pd.notna(prev) and t_now - prev == 1),
                   "missing": missing_rotation(R, bh, team, set(avail))}
            sims = sim_team(rng, R, team, opp, actives, args.n_sims, O, ctx)
            for r, pid, tm in items:
                if tm != team:
                    continue
                if pid not in sims:
                    why = "Out on the injury report; --play to override" if str(pid) in inj_out else "listed out"
                    unmatched.append(f"{r.player_name} ({why})"); continue
                x = sims[pid][r.stat][sims[pid]["_played"]]   # props are void if he sits
                line = float(r.line_score)
                po, pu = (x > line).mean(), (x < line).mean()
                push = max(1.0 - po - pu, 0.0)
                p_sim = po / max(po + pu, 1e-9)
                mk = market.get((int(pid), r.stat))
                if mk is not None:
                    p_book = anchor_to_market(x, mk[0], mk[1], line, rng)   # the book's chance, moved to this site's line
                    po = float(market_blend(p_book, p_sim, r.stat, line))
                else:
                    p_book = np.nan
                    po = float(sim_only(p_sim))
                if args.no_calibration:
                    po = p_sim
                pu = 1 - po
                results.append({"player": r.player_name, "team": team, "opp": opp, "stat": r.stat, "line": line,
                                "sim_mean": round(float(x.mean()), 1), "sim_median": float(np.median(x)),
                                "p_over": round(po, 3), "p_under": round(pu, 3), "p_push": round(push, 3),
                                "pick": "OVER" if po > pu else "UNDER", "edge": round(max(po, pu), 3),
                                "p_sim": round(p_sim, 3), "dk_line": mk[0] if mk else np.nan,
                                "dk_p_over": round(mk[1], 3) if mk else np.nan,
                                "p_book_here": round(float(p_book), 3) if mk else np.nan,
                                "priced": "DraftKings+sim" if mk else "sim only",
                                "questionable": "Q" if str(pid) in inj_q else "", "exp_min": round(sims[pid]["_exp_min"], 1),
                                "pid": pid, "game_id": gid, "date": gdate.isoformat(), "season": season,
                                "start_time": getattr(r, "start_time", ""), "books": getattr(r, "books", "")})
    if not results:
        sys.exit("No props could be simulated. Unmatched: " + ", ".join(unmatched[:20]))
    res = pd.DataFrame(results).sort_values("edge", ascending=False)
    os.makedirs(PRED_DIR, exist_ok=True)
    f = os.path.join(PRED_DIR, f"predictions_{dt.datetime.now():%Y-%m-%d_%H%M}.csv")
    res.to_csv(f, index=False)
    pd.set_option("display.width", 170)
    res["sim_median"] = res.sim_median.round(1)
    print(res[["player", "team", "opp", "stat", "line", "sim_mean", "exp_min", "dk_line", "dk_p_over", "p_sim", "p_over", "p_under",
               "pick", "questionable"]].to_string(index=False))
    print("\np_over/p_under: DraftKings' no-vig chance at this line (moved along the sim's distribution when the lines differ),"
          "\ntilted slightly by the sim (p_sim). Without a DraftKings line the sim alone is shrunk hard toward 50%.")
    if inj_q and any(res.questionable == "Q"):
        print("\nQ = Questionable or day-to-day. Props are void if he sits; if he's ruled out, re-run with --out so teammates get his minutes.")
    if unmatched:
        print("\nSkipped:", "; ".join(sorted(set(map(str, unmatched)))))
    print(f"\nSaved -> {f}\nAfter the games, refresh data (fetch_nba.py) and run: python3 nba_sim.py grade --pred {f}")
    try:
        export_site(args)
    except Exception as e:   # the map is a bonus; never lose a prediction run over it
        print(f"  (map site not updated: {e})")


def grade_rows(res, pl, final_ids):
    """Fill `actual` and `result` on prediction rows from the box scores: HIT / miss / push, or void when the game
    is final and the player didn't play (the sites refund those). Rows for games not finished stay as they were."""
    res = res.copy()
    look = pl.set_index(["game_id", "pid"])
    act, out = [], []
    old_a = res["actual"] if "actual" in res else pd.Series(np.nan, index=res.index)
    old_r = res["result"] if "result" in res else pd.Series(None, index=res.index, dtype=object)
    for r, oa, orr in zip(res.itertuples(), old_a, old_r):
        k = (r.game_id, r.pid)
        if k in look.index and pd.notna(r.line):
            a = float(look.at[k, r.stat])
            act.append(a)
            out.append("push" if a == r.line else ("HIT" if (a > r.line) == (r.pick == "OVER") else "miss"))
        elif r.game_id in final_ids:
            act.append(np.nan)
            out.append("void")
        else:
            act.append(oa)
            out.append(orr)
    res["actual"], res["result"] = act, out
    return res


def grade(args):
    res = pd.read_csv(args.pred)
    seasons = sorted({int(s) for s in res.season.unique()})
    pl = load_data(args.nba, seasons)["pl"]
    sched = load_schedule(args.nba, seasons)
    done = set(sched.loc[sched.status_type_completed.astype(bool), "game_id"]) if sched is not None else set()
    res = grade_rows(res, pl[pl.game_id.isin(res.game_id.unique())], done)
    res.to_csv(args.pred, index=False)
    g = res[res.result.isin(["HIT", "miss"])]
    print(res[["player", "stat", "line", "pick", "edge", "actual", "result"]].to_string(index=False))
    if len(g):
        print(f"\n{(g.result == 'HIT').sum()}/{len(g)} hit ({(g.result == 'HIT').mean():.1%}). "
              f"Picks at >=58%: {(g[g.edge >= .58].result == 'HIT').mean():.1%} of {(g.edge >= .58).sum()}")
    if (res.result == "void").any():
        print(f"{(res.result == 'void').sum()} void: the player didn't play.")
    if res.result.isna().any():
        print(f"{res.result.isna().sum()} props have no box score yet (game not finished, or hoopR hasn't updated).")
    try:
        export_site(args, quiet=True)
    except Exception as e:
        print(f"  (map site not updated: {e})")


# ---------------------------------------------------------------- map site

def _num(v, nd=None):
    try:
        v = float(v)
        if np.isnan(v):
            return None
        return round(v, nd) if nd is not None else v
    except (TypeError, ValueError):
        return None


def _graded(p_over, p_under, line, actual):
    pick = "OVER" if p_over > p_under else "UNDER"
    res = None
    if actual is not None and not np.isnan(actual):
        res = "push" if actual == line else ("HIT" if (actual > line) == (pick == "OVER") else "miss")
    return pick, max(p_over, p_under), res


def _backtest_props(season):
    """Graded sim picks for past games, from the newest data/nba_backtest_*.csv that covers this season."""
    for f in sorted(glob.glob("data/nba_backtest_*.csv"), key=os.path.getmtime, reverse=True):
        bt = pd.read_csv(f)
        bt = bt[bt.season == season].copy()
        if not len(bt):
            continue
        po = calibrate(bt.p_over.values, bt.stat.values)
        if "mkt_p_over" in bt:   # real lines: price it the way predict does, book's no-vig price + sim tilt
            pb = market_blend(bt.mkt_p_over.values, bt.p_over.values, bt.stat.values, bt.line.values)
            po = np.where(np.isfinite(pb), pb, po)
        bt["p_over"], bt["p_under"] = po, 1 - po   # whole-number real lines can push; _graded marks those
        g = [_graded(o, u, l, a) for o, u, l, a in zip(bt.p_over, bt.p_under, bt.line, bt.actual)]
        bt["pick"], bt["edge"], bt["result"] = [x[0] for x in g], [x[1] for x in g], [x[2] for x in g]
        return bt, os.path.basename(f)
    return pd.DataFrame(), None


def _venue(g):
    neutral = bool(g.neutral_site) if pd.notna(g.neutral_site) else False
    city = g.venue_address_city if isinstance(g.venue_address_city, str) else ""
    st = g.venue_address_state if isinstance(g.venue_address_state, str) else ""
    arena = g.venue_full_name if isinstance(g.venue_full_name, str) else ARENAS.get(g.home, ("", "", None, None))[0]
    if not neutral and g.home in ARENAS:
        a = ARENAS[g.home]
        return arena or a[0], f"{city}, {st}".strip(", ") or a[1], a[2], a[3], False
    c = CITY_COORDS.get(f"{city}, {st}") or CITY_COORDS.get(city)
    if c is None and g.home in ARENAS and not neutral:
        c = ARENAS[g.home][2:]
    return arena, f"{city}, {st}".strip(", "), c[0] if c else None, c[1] if c else None, neutral


def _absences(box):
    """{(game_id, team): [{name, pos, status, injury}]}: rotation players (2+ of the team's last 5 games) who
    weren't on the active roster, plus anyone in the box marked DNP for a non-coaching reason."""
    out = {}
    for team, tb in box.groupby("team"):
        gids = tb.drop_duplicates("game_id").sort_values("t").game_id.tolist()
        by_game = {gid: d for gid, d in tb.groupby("game_id")}
        last = {}
        for i, gid in enumerate(gids):
            d = by_game[gid]
            recent = gids[max(0, i - 5):i]
            cnt = {}
            for r in recent:
                for pid in by_game[r].loc[by_game[r].played, "pid"]:
                    cnt[pid] = cnt.get(pid, 0) + 1
            here = set(d.pid)
            lst = []
            for pid, n in cnt.items():
                if n >= 2 and pid not in here and pid in last:
                    lst.append({"name": last[pid][0], "pos": last[pid][1], "status": "Out", "injury": "Not on the active roster"})
            for r in d[(~d.played) & d.reason.notna()].itertuples():
                rs = str(r.reason)
                if rs and "COACH" not in rs.upper() and rs.strip():
                    lst.append({"name": r.name, "pos": r.pos, "status": "Out", "injury": rs.title()})
            out[(gid, team)] = lst
            for r in d.itertuples():
                last[r.pid] = (r.name, r.pos)
            # players traded away stop counting once they show up elsewhere
    return out


MOVES = {}


def export_site(args, quiet=False):
    """Write site-nba/data.js: every week of the season. Finished games show graded picks (real lines if you
    predicted them, otherwise the backtest against real sportsbook lines); upcoming games show the latest predictions."""
    global MOVES
    MOVES = load_line_moves("nba", norm)   # DraftKings line moves from pull_lines.py
    sched = load_schedule(args.nba)
    if sched is None:
        print("  site: no schedule; run fetch_nba.py --seasons <year>")
        return None
    now = pd.Timestamp.now(tz="UTC")
    season = int(sched.season.max())
    S = sched[sched.season == season].copy()
    todo = S[~S.status_type_completed.astype(bool) & (S.tip >= now - pd.Timedelta(hours=6))]
    first = S.date_et.min()
    monday = first - dt.timedelta(days=first.weekday())
    S["week"] = [(d - monday).days // 7 + 1 for d in S.date_et]
    live_date = todo.date_et.min() if len(todo) else None
    live_week = int((live_date - monday).days // 7 + 1) if live_date else None

    # live predictions: newest file wins per (game, player, stat)
    preds = []
    for f in sorted(glob.glob(os.path.join(PRED_DIR, "predictions_*.csv")), key=os.path.getmtime):
        d = pd.read_csv(f)
        if "season" in d:
            d = d[d.season == season]
        if len(d):
            d["src_file"], d["src_mtime"] = os.path.basename(f), os.path.getmtime(f)
            preds.append(d)
    # newest file wins per (game, player, stat); keep every site's line from it
    pr = newest_per_prop(pd.concat(preds, ignore_index=True), ["game_id", "player", "stat"]) if preds else pd.DataFrame()
    bt, bt_file = _backtest_props(season)
    D = load_data(args.nba, [season])
    if len(pr):   # grade real-line picks straight from the box scores, so finished nights need no grade run
        pr = grade_rows(pr, D["pl"], set(S.loc[S.status_type_completed.astype(bool), "game_id"]))
    absn = _absences(D["box"])
    inj = load_injuries(args.nba)
    lines = {}
    glf = os.path.join("data", "nba_game_lines.csv")
    if os.path.exists(glf):
        names = team_names(sched)
        for r in pd.read_csv(glf).itertuples():
            a, h = [names.get(x.strip(), x.strip()) for x in r.game.split("@")]
            lines[(a, h)] = (_num(r.home_spread), _num(r.total))

    weeks = []
    for wk, rows in S.groupby("week"):
        games = []
        for g in rows.sort_values("tip").itertuples():
            final = bool(g.status_type_completed)
            arena, city, lat, lon, neutral = _venue(g)
            gp = pr[pr.game_id == g.game_id] if len(pr) else pr
            real = len(gp) > 0
            if not real and final and len(bt):
                gp = bt[bt.game_id == g.game_id]
            props, groups = [], {}
            for r in (gp.sort_values("edge", ascending=False).itertuples() if len(gp) else []):
                multi = str(getattr(r, "books", "")).startswith("[")   # multi-site rows merge into one card per prop
                groups.setdefault((r.player, r.stat) if multi else (r.player, r.stat, r.line), []).append(r)
            for rs in groups.values():
                r = pick_headline(rs)
                p = {"player": r.player, "team": r.team, "stat": r.stat, "line": _num(r.line), "mean": _num(r.sim_mean, 1),
                     "median": _num(getattr(r, "sim_median", None), 1), "p_over": _num(r.p_over, 3), "p_under": _num(r.p_under, 3),
                     "pick": r.pick, "edge": _num(r.edge, 3)}
                if getattr(r, "questionable", "") == "Q":
                    p["q"] = True
                if real:
                    p["updated"] = dt.datetime.fromtimestamp(r.src_mtime).astimezone().isoformat(timespec="minutes")
                if isinstance(getattr(r, "result", None), str) and r.result in ("HIT", "miss", "push", "void"):
                    p["actual"], p["result"] = _num(r.actual), r.result
                mv = line_move(MOVES, g.game_id, r.player, r.stat, r.pick, r.line, norm)
                if mv:
                    p["move"] = mv
                props.append(merge_lines(p, rs, _num))
            injuries, inj_live = {}, False
            for team in (g.away, g.home):
                if final:
                    injuries[team] = absn.get((g.game_id, team), [])
                elif len(inj) and live_week is not None and wk == live_week:
                    ti = inj[inj.team == team]
                    inj_live = True
                    injuries[team] = [{"name": r.player, "pos": r.pos if isinstance(r.pos, str) else "",
                                       "status": "Out" if inj_class(r.status) == "out" and str(r.status).lower() != "doubtful" else str(r.status),
                                       "injury": " · ".join(x for x in [r.injury if isinstance(r.injury, str) else "",
                                                                        r.detail if isinstance(r.detail, str) else ""] if x)}
                                      for r in ti.itertuples()]
                else:
                    injuries[team] = []
            spread, total = lines.get((g.away, g.home), (None, None)) if not final else (None, None)
            games.append({
                "id": str(g.game_id), "away": g.away, "home": g.home, "kickoff": g.tip.isoformat(),
                "stadium": arena, "city": city, "neutral": neutral, "lat": lat, "lon": lon,
                "spread": -spread if spread is not None else None, "total": total,
                "away_score": _num(g.away_score) if final else None, "home_score": _num(g.home_score) if final else None,
                "final": final, "real_lines": real, "injury_report": final or inj_live, "injuries": injuries, "props": props})
        d0, d1 = rows.date_et.min(), rows.date_et.max()
        kind = "live" if live_week is not None and wk == live_week else ("backtest" if rows.status_type_completed.all() else "future")
        weeks.append({"week": int(wk), "kind": kind, "start": d0.isoformat(), "end": d1.isoformat(), "games": games})
    data = {"sport": "nba", "season": season, "season_label": f"{season - 1}-{str(season)[2:]}", "live_week": live_week,
            "generated": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "files": sorted(pr.src_file.unique().tolist()) if len(pr) else [], "backtest_file": bt_file,
            "injuries_pulled": str(inj.pulled_at.iloc[0]) if len(inj) else None, "weeks": weeks}
    os.makedirs(SITE_DIR, exist_ok=True)
    out = os.path.join(SITE_DIR, "data.js")
    with open(out, "w") as fh:
        fh.write("// Written by: python3 nba_sim.py site  (also after predict, grade and backtest). Don't edit by hand.\n")
        fh.write("window.ODDS_DATA = " + json.dumps(data, separators=(",", ":"), default=str) + ";\n")
    n_live = sum(1 for w in weeks for g in w["games"] if g["props"] and not g["final"])
    n_bt = sum(1 for w in weeks for g in w["games"] if g["props"] and g["final"])
    print(f"Site data -> {out}  ({len(weeks)} weeks; {n_bt} finished games with graded picks; {n_live} upcoming games with predictions)")
    if not len(bt):
        print(f"  (finished games have no graded picks yet: python3 nba_sim.py backtest --seasons {season})")
    if getattr(args, "open", False):
        import webbrowser
        webbrowser.open("file://" + os.path.abspath(os.path.join(SITE_DIR, "index.html")))
    elif not quiet:
        print(f"Open the map: open {os.path.join(SITE_DIR, 'index.html')}")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backtest"); b.add_argument("--seasons", nargs="+", type=int, default=[2026, 2027])
    b.add_argument("--out"); b.add_argument("--min-minutes", type=float, default=15.0)
    b.add_argument("--all-stats", action="store_true", help="also grade Pts+Reb, Pts+Ast, Reb+Ast")
    b.add_argument("--no-calibration", action="store_true"); b.add_argument("--verbose", action="store_true")
    b.add_argument("--every", type=int, default=1, help="only every Nth game day (quick tests)")
    b.add_argument("--lines", choices=["espn", "proxy"], default="espn",
                   help="espn (default): grade against real sportsbook closing lines from fetch_espn_lines.py; "
                        "proxy: stand-in lines (median of the player's last 10 games), which inflate hit rates")
    b.set_defaults(n_sims=2000)
    p = sub.add_parser("predict"); p.add_argument("--props", default="data/lines/nba/latest_props.csv")
    p.add_argument("--out", help='comma-separated players who are out, e.g. "LeBron James, Anthony Davis"')
    p.add_argument("--play", help="comma-separated players to keep even though the injury report lists them Out")
    p.add_argument("--date", help="slate date YYYY-MM-DD (default: next day with games)")
    p.add_argument("--team", nargs="+", help="only games involving these teams, e.g. --team LAL")
    p.add_argument("--no-calibration", action="store_true", help="show raw sim probabilities")
    p.add_argument("--include-started", action="store_true",
                   help="also predict games that already tipped (their lines are in-game lines)")
    p.add_argument("--no-injuries", action="store_true", help="ignore the ESPN injury report")
    p.add_argument("--no-market", action="store_true", help="ignore DraftKings lines (fetch_espn_lines.py --live)")
    p.add_argument("--no-refresh", action="store_true",
                   help="don't re-pull the injury report and DraftKings lines (by default they're refreshed when 45+ min old)")
    g = sub.add_parser("grade"); g.add_argument("--pred", required=True)
    w = sub.add_parser("site", help="rebuild site-nba/data.js from the schedule, backtest and saved predictions")
    w.add_argument("--open", action="store_true", help="open the map in your browser afterwards")
    for s in (b, p, g, w):
        s.add_argument("--nba", default=NBA_DIR); s.add_argument("--seed", type=int, default=7)
        s.add_argument("--n-sims", type=int, default=s.get_default("n_sims") or N_SIMS)
        s.add_argument("--set", dest="sets", nargs="*", default=[], help="model settings, e.g. --set usage=0 defense=0")
    args = ap.parse_args()
    args.opts = {k: float(v) for k, v in (x.split("=") for x in args.sets)}
    {"backtest": backtest, "predict": predict, "grade": grade, "site": export_site}[args.cmd](args)


if __name__ == "__main__":
    main()
