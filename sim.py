"""Monte Carlo game simulator for NFL player props (pass yds, rush yds, rec yds, receptions).

Each game is simulated play-volume first, then play-by-play outcomes:
  1. Team targets and carries are drawn together (correlated by game script), using each
     offense's recent volume and what the opponent's defense allows.
  2. Targets and carries are split among the active players by their recent shares, with
     game-to-game noise (Dirichlet-multinomial).
  3. Each target is caught with the player's (shrunk) catch rate, adjusted for the defense.
     Each catch and each carry gets a yardage drawn from that player's own past plays,
     blended with his position's league pool, then shifted for the defense.
  4. The QB's passing yards are the sum of his receivers' yards, so every prop in a game
     comes out of the same simulated game and stays consistent.
  5. Weather: wind over 10 mph, cold under 40 F and rain/snow cut targets, catch rate and yards per
     catch and add carries (effects fit on 2016-2023 games). Live forecasts come from Open-Meteo.
  6. Injuries: players listed Out or Doubtful on the nflverse injury report are removed. Everyone else
     from the last two games gets a chance of playing (by usage and Questionable status); when one sits
     in a simulation, his targets and carries go to teammates. Props are void if a player sits, so his
     probabilities count only the simulations where he plays.
  7. Offensive line: each OL starter listed Out/Doubtful lowers yards per carry, carries and yards per catch.
  8. A calibration step (fit on 2024 only) pulls overconfident probabilities toward 50%.
All inputs are nflverse play-by-play before the game, weighted toward recent weeks.

Props covered: pass/rush/receiving yards, receptions, pass TDs, rush TDs, receiving TDs, rush+rec TDs,
anytime TD, longest reception, longest rush.

Commands (run from the odds-prediction folder):
  python3 sim.py backtest --seasons 2024 2025      # vs real DraftKings/ESPN BET closing lines; pregame info only
  python3 sim.py backtest --seasons 2024 2025 --lines proxy    # vs stand-in lines instead (inflated hit rates)
  python3 sim.py backtest --seasons 2024 2025 --actives actual   # cheat: knows exactly who played
  python3 sim.py predict --props data/lines/nfl/latest_props.csv [--out "Player A, Player B"] [--play "Player C"]
  python3 sim.py grade   --pred data/predictions/<file>.csv   # after the games, adds results
"""
import argparse, datetime as dt, glob, os, re, sys
import numpy as np
from book_lines import anchor_to_market, attach_books, drop_started, line_move, load_line_moves, merge_lines, newest_per_prop, pick_headline, players_out
import pandas as pd

NFL_DIR = "data/nflverse"
HALF_LIFE = 8.0          # weeks; recent games count more
OFFSEASON_GAP = 10       # extra weeks of age between seasons
N_SIMS = 10000
STATS = ["pass_yds", "rush_yds", "rec_yds", "receptions",
         "pass_tds", "rush_tds", "rec_tds", "rush_rec_tds", "anytime_td", "rec_long", "rush_long"]
# Stand-in lines in the backtest use only games with this much of a role: (column, minimum).
ROLE_GAMES = {"pass_yds": ("attempts", 15), "pass_tds": ("attempts", 15),
              "rush_yds": ("carries", 5), "rush_long": ("carries", 5),
              "rec_yds": ("targets", 2), "receptions": ("targets", 2), "rec_long": ("targets", 2)}
FIXED_LINES = {"pass_tds": 1.5, "rush_tds": 0.5, "rec_tds": 0.5, "rush_rec_tds": 0.5, "anytime_td": 0.5}

# Shrinkage strengths and priors
K_TEAM_GAMES = 4.0       # team volume: pseudo-games toward league average
K_DEF_TGT = 250.0        # defense catch-rate / yards-per-catch: pseudo-targets
K_DEF_CAR = 250.0
K_SHARE_GAMES = 0.5      # player share: pseudo-games toward position prior
K_CATCH = 40.0           # player catch rate: pseudo-targets
K_YDS_TGT = 40.0         # player yards pool weight n/(n+K) vs position pool
K_YDS_CAR = 60.0
TGT_PRIOR = {"WR": 0.05, "TE": 0.04, "RB": 0.03, "FB": 0.01}
CAR_PRIOR = {"RB": 0.25, "QB": 0.06, "FB": 0.03, "WR": 0.01, "TE": 0.0}
KAPPA_TGT = 30.0         # Dirichlet concentration: higher = steadier shares game to game
KAPPA_CAR = 10.0
PASS_EFF_SD = 0.10       # team-game passing efficiency shock (weather, matchup on the day)
RUSH_EFF_SD = 0.30

# Weather effects per team-game, fit on 2016-2023 outdoor games (before any backtest season), with
# team-season offense and defense averages removed. wind10 = mph above 10, cold = degrees below 40 F,
# precip = rain or snow at kickoff. Units: targets/carries per game, catch rate, yards per catch/carry.
WX_COEF = {
    "targets":    {"wind10": -0.10,   "cold": -0.017,  "precip": -1.5},
    "carries":    {"wind10": +0.03,   "cold": +0.020,  "precip": +1.4},
    "catch":      {"wind10": -0.0014, "cold": -0.0012, "precip": -0.032},
    "ypcmp":      {"wind10": -0.029,  "cold": -0.005,  "precip": -0.17},
    "ypcar":      {"wind10": -0.011,  "cold": -0.003,  "precip": 0.0},
}
# Offensive line injuries, fit on 2019-2023 and confirmed on the 2024-2025 backtest. "olmiss" = sum of
# usual snap share of the team's OL starters (>=50% snaps over their last 4 games) listed Out/Doubtful.
# Per missing starter: -0.15 yards per carry, -0.5 carries, -0.17 yards per catch.
# (Missing defenders, including DL/LB against the run, showed no measurable effect, so they are not used.)
WX_COEF["ypcar"]["olmiss"] = -0.155
WX_COEF["carries"]["olmiss"] = -0.48
WX_COEF["ypcmp"]["olmiss"] = -0.17
# Home field, fit on 2016-2023 with team-season offense/defense removed and confirmed on the 2024-2025
# backtest. Units are home-minus-away; the sim gives the home team +half and the away team -half.
# Home teams run about 0.6 more times, catch ~1% more passes, and gain ~0.1 more yards per catch and carry.
for _k, _v in {"targets": 0.0, "carries": 0.641, "catch": 0.011, "ypcmp": 0.101, "ypcar": 0.091}.items():
    WX_COEF[_k]["home"] = _v
OL_POS = ("T", "G", "C", "OL", "OT", "OG")
# Chance a listed player actually suits up and records a stat, fit on 2023 (before the backtest).
# Key: (injury status, games he appeared in out of the team's last 2, usage tier by touch share).
PLAY_PROB = {
    ("Questionable", 1): [0.25, 0.43, 0.47, 0.70], ("Questionable", 2): [0.55, 0.53, 0.64, 0.72],
    ("none", 1): [0.43, 0.52, 0.57, 0.57], ("none", 2): [0.72, 0.79, 0.90, 0.95],
}
USAGE_TIERS = [0.03, 0.08, 0.15]   # touch-share cut points for the 4 tiers above
# A team's lead RB (carry share) or lead WR/TE (target share) at or above this share, with no DraftKings props while
# at least NO_PROPS_MIN_TEAMMATES teammates have some, gets his position-mates' props flagged "check news"
NO_PROPS_SHARE, NO_PROPS_MIN_TEAMMATES = 0.15, 5


def play_prob(R, pid, pos, status, n_recent):
    s_t, s_c, _ = player_params(R, pid, pos)
    tier = int(np.searchsorted(USAGE_TIERS, max(s_t, s_c), side="right"))
    key = ("Questionable" if status == "Questionable" else "none", 2 if n_recent >= 2 else 1)
    p_appear = PLAY_PROB[key][tier]
    # PLAY_PROB counts "recorded a stat"; an active low-usage player can also get 0 touches, which the
    # sim already produces, so convert to the chance he is active: p_appear / P(at least one touch)
    lam = s_t * R["lg_tgt"] + s_c * R["lg_car"]
    return float(min(1.0, p_appear / max(1.0 - np.exp(-lam), 1e-6)))


# Post-hoc calibration: logit(p_cal) = intercept[stat] + SLOPE * logit(p_sim). A slope under 1 pulls calls toward 50%.
# Yards, receptions and longest plays: fit against REAL sportsbook lines (ESPN BET / DraftKings via fetch_espn_lines.py,
# 27k props in 2024, 2025 and 2026). Against real lines the raw sim is far too sure of itself: slope 0.2 beat a coin
# flip in all three seasons, while the old slope (0.78, fit on stand-in lines) lost to a coin flip in all three.
# TDs keep the old fit (stand-in lines at 0.5/1.5); ESPN doesn't keep TD lines with prices to test them.
CALIB_SLOPE = {"pass_yds": 0.2, "rec_yds": 0.2, "receptions": 0.2, "rush_yds": 0.2, "rec_long": 0.2, "rush_long": 0.2,
               "pass_tds": 0.701, "rush_tds": 0.701, "rec_tds": 0.701, "rush_rec_tds": 0.701, "anytime_td": 0.701}
CALIB_INTERCEPT = {"pass_tds": 0.141, "rush_tds": -0.091, "rec_tds": -0.218, "rush_rec_tds": -0.153, "anytime_td": -0.153}


def calibrate(p, stat):
    p = np.clip(np.asarray(p, dtype=float), 1e-3, 1 - 1e-3)
    z = CALIB_INTERCEPT.get(stat, 0.0) + CALIB_SLOPE.get(stat, 1.0) * np.log(p / (1 - p))
    return 1 / (1 + np.exp(-z))


TEAM_COORDS = {  # home stadium lat, lon
    "ARI": (33.5276, -112.2626), "ATL": (33.7554, -84.4008), "BAL": (39.2780, -76.6227), "BUF": (42.7738, -78.7870),
    "CAR": (35.2258, -80.8528), "CHI": (41.8623, -87.6167), "CIN": (39.0955, -84.5161), "CLE": (41.5061, -81.6995),
    "DAL": (32.7473, -97.0945), "DEN": (39.7439, -105.0201), "DET": (42.3400, -83.0456), "GB": (44.5013, -88.0622),
    "HOU": (29.6847, -95.4107), "IND": (39.7601, -86.1639), "JAX": (30.3239, -81.6373), "KC": (39.0489, -94.4839),
    "LV": (36.0909, -115.1833), "LAC": (33.9535, -118.3392), "LA": (33.9535, -118.3392), "MIA": (25.9580, -80.2389),
    "MIN": (44.9737, -93.2577), "NE": (42.0909, -71.2643), "NO": (29.9511, -90.0812), "NYG": (40.8135, -74.0745),
    "NYJ": (40.8135, -74.0745), "PHI": (39.9008, -75.1675), "PIT": (40.4468, -80.0158), "SF": (37.4030, -121.9700),
    "SEA": (47.5952, -122.3316), "TB": (27.9759, -82.5033), "TEN": (36.1665, -86.7713), "WAS": (38.9078, -76.8645),
}
INTL_COORDS = {  # neutral-site stadium_id -> lat, lon
    "LON00": (51.5560, -0.2796), "LON01": (51.4560, -0.3415), "LON02": (51.6043, -0.0664), "GER00": (48.2188, 11.6247),
    "MUN01": (48.2188, 11.6247), "FRA00": (50.0686, 8.6455), "MEX00": (19.3029, -99.1505), "SAO00": (-23.5453, -46.4742),
    "RIO00": (-22.9122, -43.2302), "MAD01": (40.4531, -3.6883), "PAR00": (48.9244, 2.3601), "MEL00": (-37.8200, 144.9834),
    "DUB00": (53.3352, -6.2285),
}

TEAM_NAMES = {
    "Arizona Cardinals": "ARI", "Atlanta Falcons": "ATL", "Baltimore Ravens": "BAL", "Buffalo Bills": "BUF",
    "Carolina Panthers": "CAR", "Chicago Bears": "CHI", "Cincinnati Bengals": "CIN", "Cleveland Browns": "CLE",
    "Dallas Cowboys": "DAL", "Denver Broncos": "DEN", "Detroit Lions": "DET", "Green Bay Packers": "GB",
    "Houston Texans": "HOU", "Indianapolis Colts": "IND", "Jacksonville Jaguars": "JAX", "Kansas City Chiefs": "KC",
    "Las Vegas Raiders": "LV", "Los Angeles Chargers": "LAC", "Los Angeles Rams": "LA", "Miami Dolphins": "MIA",
    "Minnesota Vikings": "MIN", "New England Patriots": "NE", "New Orleans Saints": "NO", "New York Giants": "NYG",
    "New York Jets": "NYJ", "Philadelphia Eagles": "PHI", "Pittsburgh Steelers": "PIT", "San Francisco 49ers": "SF",
    "Seattle Seahawks": "SEA", "Tampa Bay Buccaneers": "TB", "Tennessee Titans": "TEN", "Washington Commanders": "WAS",
}
TEAM_FIX = {"JAC": "JAX", "LAR": "LA", "WSH": "WAS", "LVR": "LV", "OAK": "LV", "SD": "LAC", "STL": "LA"}
MARKET_TO_STAT = {
    "player_pass_yds": "pass_yds", "player_rush_yds": "rush_yds", "player_reception_yds": "rec_yds",
    "player_rec_yds": "rec_yds", "player_receptions": "receptions",
    "pass yards": "pass_yds", "rush yards": "rush_yds", "receiving yards": "rec_yds", "receptions": "receptions",
    "player_pass_tds": "pass_tds", "player_rush_tds": "rush_tds", "player_reception_tds": "rec_tds",
    "player_rush_reception_tds": "rush_rec_tds", "player_anytime_td": "anytime_td",
    "player_reception_longest": "rec_long", "player_rush_longest": "rush_long",
    "pass tds": "pass_tds", "rush tds": "rush_tds", "rec tds": "rec_tds", "receiving tds": "rec_tds",
    "rush+rec tds": "rush_rec_tds", "longest reception": "rec_long", "longest rush": "rush_long",
}


def tindex(season, week):
    return season * (22 + OFFSEASON_GAP) + week


# ---------------------------------------------------------------- data

def load_data(nfl_dir, seasons):
    cols = ["game_id", "season", "week", "season_type", "posteam", "defteam", "home_team", "away_team",
            "play_type", "pass_attempt", "rush_attempt", "sack", "two_point_attempt", "complete_pass",
            "receiving_yards", "rushing_yards", "passer_player_id", "receiver_player_id", "rusher_player_id",
            "roof", "temp", "wind", "weather", "pass_touchdown", "rush_touchdown"]
    frames = []
    for s in seasons:
        f = os.path.join(nfl_dir, f"pbp_{s}.parquet")
        if os.path.exists(f):
            frames.append(pd.read_parquet(f, columns=cols))
    if not frames:
        sys.exit(f"No pbp files in {nfl_dir}. Run fetch_nflverse.py first.")
    p = pd.concat(frames, ignore_index=True)
    p = p[(p.two_point_attempt.fillna(0) == 0) & p.posteam.notna()]
    p["t"] = tindex(p.season, p.week)

    tg = p[(p.play_type == "pass") & (p.sack.fillna(0) == 0) & p.receiver_player_id.notna()]
    tg = pd.DataFrame({"game_id": tg.game_id, "t": tg.t, "team": tg.posteam, "opp": tg.defteam,
                       "player": tg.receiver_player_id, "passer": tg.passer_player_id,
                       "catch": tg.complete_pass.fillna(0).astype(int),
                       "yds": tg.receiving_yards.fillna(0).where(tg.complete_pass == 1, 0.0),
                       "td": tg.pass_touchdown.fillna(0).where(tg.complete_pass == 1, 0.0)})
    ru = p[(p.play_type == "run") & (p.rush_attempt == 1) & p.rusher_player_id.notna()]
    ru = pd.DataFrame({"game_id": ru.game_id, "t": ru.t, "team": ru.posteam, "opp": ru.defteam,
                       "player": ru.rusher_player_id, "yds": ru.rushing_yards.fillna(0),
                       "td": ru.rush_touchdown.fillna(0)})

    games = p.drop_duplicates("game_id")[["game_id", "season", "week", "season_type", "t", "home_team", "away_team",
                                          "roof", "temp", "wind", "weather"]]
    wx = {}
    for g in games.itertuples():
        outdoor = g.roof in ("outdoors", "open")
        w = str(g.weather or "").lower()
        precip = outdoor and bool(re.search(r"rain|snow|shower|drizzle|sleet|flurr", w)) and not re.search(r"chance|no rain", w)
        temp, wind = g.temp, g.wind
        if pd.isna(temp) or pd.isna(wind):   # some seasons leave temp/wind empty; read them from the text
            tx = _wx_from_text(g.weather) or {}
            temp = tx.get("temp") if pd.isna(temp) else temp
            wind = tx.get("wind") if pd.isna(wind) else wind
        wx[g.game_id] = weather_features(g.roof, temp, wind, precip)
    tt = tg.groupby(["game_id", "team"]).size().rename("targets")
    tc = ru.groupby(["game_id", "team"]).size().rename("carries")
    team_games = pd.concat([tt, tc], axis=1).fillna(0).reset_index()
    team_games = team_games.merge(games[["game_id", "t"]], on="game_id")
    opp = pd.concat([games.rename(columns={"home_team": "team", "away_team": "opp"}),
                     games.rename(columns={"away_team": "team", "home_team": "opp"})])[["game_id", "team", "opp"]]
    team_games = team_games.merge(opp, on=["game_id", "team"])

    wcols = ["player_id", "player_display_name", "position", "season", "week", "season_type", "game_id", "team",
             "opponent_team", "attempts", "completions", "passing_yards", "carries", "rushing_yards",
             "targets", "receptions", "receiving_yards", "passing_tds", "rushing_tds", "receiving_tds"]
    wk = []
    for s in seasons:
        f = os.path.join(nfl_dir, f"player_week_{s}.parquet")
        if os.path.exists(f):
            wk.append(pd.read_parquet(f, columns=wcols))
    wk = pd.concat(wk, ignore_index=True)
    wk["t"] = tindex(wk.season, wk.week)
    wk = wk.rename(columns={"passing_yards": "pass_yds", "rushing_yards": "rush_yds", "receiving_yards": "rec_yds",
                            "passing_tds": "pass_tds", "rushing_tds": "rush_tds", "receiving_tds": "rec_tds"})
    for c in ("pass_tds", "rush_tds", "rec_tds"):
        wk[c] = wk[c].fillna(0)
    wk["rush_rec_tds"] = wk.rush_tds + wk.rec_tds
    wk["anytime_td"] = wk.rush_rec_tds
    # nflverse player_week sometimes lacks game_id; rebuild it from team + week
    if wk.game_id.isna().any():
        gk = opp.merge(games[["game_id", "season", "week"]], on="game_id")
        wk = wk.drop(columns="game_id").merge(gk[["game_id", "season", "week", "team"]],
                                              on=["season", "week", "team"], how="left")
    # longest reception / rush per player-game (not in the weekly file)
    lr = tg[tg.catch == 1].groupby(["player", "game_id"]).yds.max().rename("rec_long")
    lu = ru.groupby(["player", "game_id"]).yds.max().rename("rush_long")
    wk = wk.merge(lr, left_on=["player_id", "game_id"], right_index=True, how="left") \
           .merge(lu, left_on=["player_id", "game_id"], right_index=True, how="left")
    wk[["rec_long", "rush_long"]] = wk[["rec_long", "rush_long"]].fillna(0)
    return {"tg": tg, "ru": ru, "games": games, "team_games": team_games, "wk": wk, "wx": wx}


def weather_features(roof, temp, wind, precip):
    if roof not in ("outdoors", "open"):
        return {"wind10": 0.0, "cold": 0.0, "precip": 0.0}
    temp = 60.0 if temp is None or pd.isna(temp) else float(temp)
    wind = 0.0 if wind is None or pd.isna(wind) else float(wind)
    return {"wind10": max(wind - 10.0, 0.0), "cold": max(40.0 - temp, 0.0), "precip": float(bool(precip))}


def ol_missing(nfl_dir, seasons, min_pct=0.5):
    """{(season, week, team): summed usual snap share of OL starters listed Out/Doubtful that week}."""
    sc = [pd.read_parquet(f) for s in seasons for f in [os.path.join(nfl_dir, f"snap_counts_{s}.parquet")] if os.path.exists(f)]
    inj = load_injuries(nfl_dir, seasons)
    if not sc or not len(inj):
        return {}
    sc = pd.concat(sc, ignore_index=True)
    sc = sc[(sc.game_type == "REG") & sc.position.isin(OL_POS)]
    sc["team"] = sc.team.replace(TEAM_FIX)
    sc["key"] = sc.player.map(norm)
    inj = inj[inj.report_status.isin(["Out", "Doubtful"]) & inj.position.isin(OL_POS)].copy()
    inj["key"] = inj.full_name.map(norm)
    out = {}
    for (season, team), g in sc.groupby(["season", "team"]):
        piv = g.pivot_table(index="key", columns="week", values="offense_pct", aggfunc="max").fillna(0)
        weeks = sorted(piv.columns)
        ti = inj[(inj.season == season) & (inj.team == team)]
        for w in sorted(set(ti.week)):
            prev = [x for x in weeks if x < w][-4:]
            if not prev:
                continue
            avg = piv[prev].mean(axis=1)
            keys = set(ti[ti.week == w].key) & set(avg.index)
            out[(season, int(w), team)] = float(sum(avg[k] for k in keys if avg[k] >= min_pct))
    return out


def game_adjust(wx, olmiss, home=0.0):
    """home: +0.5 home team, -0.5 away team, 0 at a neutral site."""
    a = dict(wx) if wx else {"wind10": 0.0, "cold": 0.0, "precip": 0.0}
    a["olmiss"] = olmiss or 0.0
    a["home"] = home
    return a


NEUTRAL_SITES = set()


def load_neutral(nfl_dir):
    f = os.path.join(nfl_dir, "games.csv")
    if os.path.exists(f):
        g = pd.read_csv(f, usecols=["game_id", "location"])
        NEUTRAL_SITES.update(g.loc[g.location.eq("Neutral"), "game_id"])


def home_side(game_id, team, home_team):
    if game_id in NEUTRAL_SITES:
        return 0.0
    return 0.5 if TEAM_FIX.get(team, team) == TEAM_FIX.get(home_team, home_team) else -0.5


def wx_delta(wx, key):
    if not wx:
        return 0.0
    return sum(WX_COEF[key][f] * wx.get(f, 0.0) for f in WX_COEF[key])


# ---------------------------------------------------------------- ratings (all from plays before t_now)

def decay(t, t_now):
    return 0.5 ** ((t_now - t) / HALF_LIFE)


def shrunk_effect(df, key, val, w, k, league):
    g = df.assign(_wx=w * (df[val] - league), _w=w).groupby(key)[["_wx", "_w"]].sum()
    return (g._wx / (g._w + k)).to_dict()


def build_ratings(D, t_now):
    R = {}
    tgm = D["team_games"][D["team_games"].t < t_now]
    w = decay(tgm.t, t_now)
    R["lg_tgt"] = np.average(tgm.targets, weights=w)
    R["lg_car"] = np.average(tgm.carries, weights=w)
    R["off_tgt"] = shrunk_effect(tgm, "team", "targets", w, K_TEAM_GAMES, R["lg_tgt"])
    R["off_car"] = shrunk_effect(tgm, "team", "carries", w, K_TEAM_GAMES, R["lg_car"])
    R["def_tgt"] = shrunk_effect(tgm, "opp", "targets", w, K_TEAM_GAMES, R["lg_tgt"])
    R["def_car"] = shrunk_effect(tgm, "opp", "carries", w, K_TEAM_GAMES, R["lg_car"])
    # residual covariance of (targets, carries) around the matchup expectation
    e_t = R["lg_tgt"] + tgm.team.map(R["off_tgt"]).fillna(0) + tgm.opp.map(R["def_tgt"]).fillna(0)
    e_c = R["lg_car"] + tgm.team.map(R["off_car"]).fillna(0) + tgm.opp.map(R["def_car"]).fillna(0)
    res = np.vstack([tgm.targets - e_t, tgm.carries - e_c])
    R["vol_cov"] = np.cov(res, aweights=w)

    tg = D["tg"][D["tg"].t < t_now]
    ru = D["ru"][D["ru"].t < t_now]
    wt, wr = decay(tg.t, t_now), decay(ru.t, t_now)
    R["lg_catch"] = np.average(tg.catch, weights=wt)
    cmp_ = tg[tg.catch == 1]
    R["lg_ypc"] = np.average(cmp_.yds, weights=decay(cmp_.t, t_now))
    R["lg_ypcar"] = np.average(ru.yds, weights=wr)
    R["def_catch"] = shrunk_effect(tg, "opp", "catch", wt, K_DEF_TGT, R["lg_catch"])
    R["def_ypc"] = shrunk_effect(cmp_, "opp", "yds", decay(cmp_.t, t_now), K_DEF_TGT * R["lg_catch"], R["lg_ypc"])
    R["def_ypcar"] = shrunk_effect(ru, "opp", "yds", wr, K_DEF_CAR, R["lg_ypcar"])

    # players: positions, shares, catch rates, yardage pools
    wk = D["wk"][D["wk"].t < t_now]
    pos = wk.sort_values("t").groupby("player_id").position.last()
    R["pos"] = pos.to_dict()
    R["name"] = wk.sort_values("t").groupby("player_id").player_display_name.last().to_dict()
    played = wk[["player_id", "game_id", "team", "t"]].dropna(subset=["game_id"]).drop_duplicates(["player_id", "game_id"])
    ptg = tg.groupby(["player", "game_id"]).size().rename("pt")
    pcr = ru.groupby(["player", "game_id"]).size().rename("pc")
    pl = played.merge(ptg, left_on=["player_id", "game_id"], right_index=True, how="left") \
               .merge(pcr, left_on=["player_id", "game_id"], right_index=True, how="left") \
               .merge(tgm[["game_id", "team", "targets", "carries"]], on=["game_id", "team"], how="inner").fillna(0)
    pl["w"] = decay(pl.t, t_now)
    agg = pl.assign(a=pl.w * pl.pt, b=pl.w * pl.targets, c=pl.w * pl.pc, d=pl.w * pl.carries) \
            .groupby("player_id")[["a", "b", "c", "d", "w"]].sum()
    R["share_raw"] = agg
    R["games_w"] = agg.w.to_dict()
    R["avg_team_tgt"], R["avg_team_car"] = R["lg_tgt"], R["lg_car"]

    tw = tg.assign(w=wt, c=wt * tg.catch, pos=tg.player.map(R["pos"]).fillna("WR"))
    R["catch_raw"] = tw.groupby("player")[["c", "w"]].sum().rename(columns={"w": "n"})
    pc = tw.groupby("pos")[["c", "w"]].sum()
    R["pos_catch"] = (pc.c / pc.w).to_dict()

    # yardage pools: last ~2 seasons of plays, decay weights as sampling probabilities
    recent = t_now - 2 * (22 + OFFSEASON_GAP)
    cm = cmp_[cmp_.t >= recent]
    rr = ru[ru.t >= recent]
    R["rec_pool"] = {k: (g.yds.values, decay(g.t.values, t_now), g.td.values) for k, g in cm.groupby("player")}
    R["rush_pool"] = {k: (g.yds.values, decay(g.t.values, t_now), g.td.values) for k, g in rr.groupby("player")}
    cm_pos = cm.player.map(R["pos"]).fillna("WR")
    rr_pos = rr.player.map(R["pos"]).fillna("RB")
    R["rec_pos_pool"] = {k: (g.yds.values, g.td.values) for k, g in cm.groupby(cm_pos)}
    R["rush_pos_pool"] = {k: (g.yds.values, g.td.values) for k, g in rr.groupby(rr_pos)}
    # QB pass attempts recency, to pick a starter
    pa = tg.assign(w=wt).groupby("passer").w.sum()
    R["qb_w"] = pa.to_dict()
    return R


def player_params(R, pid, pos):
    a = R["share_raw"].loc[pid] if pid in R["share_raw"].index else None
    kt = K_SHARE_GAMES * R["avg_team_tgt"]
    kc = K_SHARE_GAMES * R["avg_team_car"]
    tp, cp = TGT_PRIOR.get(pos, 0.02), CAR_PRIOR.get(pos, 0.0)
    if a is not None:
        s_t = (a.a + kt * tp) / (a.b + kt)
        s_c = (a.c + kc * cp) / (a.d + kc)
    else:
        s_t, s_c = tp, cp
    if pos == "QB":
        s_t = 0.0
    pc = R["pos_catch"].get(pos, R["lg_catch"])
    if pid in R["catch_raw"].index:
        c = R["catch_raw"].loc[pid]
        pc = (c.c + K_CATCH * pc) / (c.n + K_CATCH)
    return s_t, s_c, pc


# ---------------------------------------------------------------- simulation

def draw_plays(rng, n_events, own, pos_pool, k, shift=0.0):
    """For each sim, draw n_events[i] plays (yards and TD together) from the player's own past plays,
    blended with his position pool. Returns (total yards, TDs, longest play), each shape (N,)."""
    N = n_events.shape[0]
    m = int(n_events.max()) if N else 0
    if m == 0:
        z = np.zeros(N)
        return z, z.copy(), z.copy()
    pv, pt = pos_pool
    pi = rng.integers(0, len(pv), size=(N, m))
    yv, tv = pv[pi], pt[pi]
    if own is not None and len(own[0]):
        vals, w, tds = own
        p_own = len(vals) / (len(vals) + k)
        oi = rng.choice(len(vals), size=(N, m), p=w / w.sum())
        use = rng.random((N, m)) < p_own
        yv = np.where(use, vals[oi], yv)
        tv = np.where(use, tds[oi], tv)
    yv = yv + shift
    mask = np.arange(m)[None, :] < n_events[:, None]
    return (yv * mask).sum(1), (tv * mask).sum(1), np.where(mask, yv, 0.0).max(1).clip(0)


def sim_team(rng, R, team, opp, actives, qb, N, wx=None):
    """actives: list of (player_id, position). Returns {pid: {stat: array}}."""
    mu = np.array([R["lg_tgt"] + R["off_tgt"].get(team, 0) + R["def_tgt"].get(opp, 0) + wx_delta(wx, "targets"),
                   R["lg_car"] + R["off_car"].get(team, 0) + R["def_car"].get(opp, 0) + wx_delta(wx, "carries")])
    vol = rng.multivariate_normal(mu, R["vol_cov"], size=N)
    n_tgt = np.clip(np.rint(vol[:, 0]), 5, None).astype(int)
    n_car = np.clip(np.rint(vol[:, 1]), 3, None).astype(int)

    pids, s_t, s_c, pcs, poss, pplay = [], [], [], [], [], []
    for a_ in actives:
        pid, pos = a_[0], a_[1]
        if pos == "QB" and pid != qb:
            continue
        a, b, c = player_params(R, pid, pos)
        pids.append(pid); s_t.append(a); s_c.append(b); pcs.append(c); poss.append(pos)
        pplay.append(1.0 if pid == qb or len(a_) < 3 else a_[2])
    s_t, s_c = np.array(s_t), np.array(s_c)
    out = {pid: {k: np.zeros(N) for k in STATS} for pid in pids}
    if not pids:
        return out
    # availability: each uncertain player is in or out per simulation; his share goes to teammates
    avail = rng.random((N, len(pids))) < np.array(pplay)[None, :]

    def split(alpha, idx, n):
        g = rng.gamma(alpha[idx][None, :], size=(N, idx.sum())) * avail[:, idx]
        tot = g.sum(1, keepdims=True)
        g = np.where(tot > 0, g / np.where(tot > 0, tot, 1), 1.0 / idx.sum())
        alloc = np.zeros((N, len(pids)), dtype=int)
        alloc[:, idx] = rng.multinomial(n, g)
        return alloc

    pass_eff = np.exp(rng.normal(0, PASS_EFF_SD, N) - PASS_EFF_SD ** 2 / 2)
    rush_eff = np.exp(rng.normal(0, RUSH_EFF_SD, N) - RUSH_EFF_SD ** 2 / 2)
    d_catch = R["def_catch"].get(opp, 0.0) + wx_delta(wx, "catch")
    d_ypc = R["def_ypc"].get(opp, 0.0) + wx_delta(wx, "ypcmp")
    d_ypcar = R["def_ypcar"].get(opp, 0.0) + wx_delta(wx, "ypcar")

    team_pass, team_ptd = np.zeros(N), np.zeros(N)
    if s_t.sum() > 0:
        alpha = s_t / s_t.sum() * KAPPA_TGT
        idx = alpha > 0
        alloc = split(alpha, idx, n_tgt)
        for j, pid in enumerate(pids):
            if not idx[j]:
                continue
            p = float(np.clip(pcs[j] + d_catch, 0.05, 0.98))
            catches = rng.binomial(alloc[:, j], p)
            yds, tds, lng = draw_plays(rng, catches, R["rec_pool"].get(pid),
                                       R["rec_pos_pool"].get(poss[j], R["rec_pos_pool"]["WR"]), K_YDS_TGT, d_ypc)
            yds = yds * pass_eff
            out[pid]["receptions"] = catches.astype(float)
            out[pid]["rec_yds"] = yds
            out[pid]["rec_tds"] = tds
            out[pid]["rec_long"] = lng * pass_eff
            team_pass += yds
            team_ptd += tds
    if qb in out:
        out[qb]["pass_yds"] = team_pass
        out[qb]["pass_tds"] = team_ptd

    if s_c.sum() > 0:
        alpha = s_c / s_c.sum() * KAPPA_CAR
        idx = alpha > 0
        alloc = split(alpha, idx, n_car)
        for j, pid in enumerate(pids):
            if not idx[j]:
                continue
            c = alloc[:, j]
            pool = R["rush_pos_pool"].get(poss[j], R["rush_pos_pool"]["RB"])
            yds, tds, lng = draw_plays(rng, c, R["rush_pool"].get(pid), pool, K_YDS_CAR, d_ypcar)
            out[pid]["rush_yds"] = yds * rush_eff
            out[pid]["rush_tds"] = tds
            out[pid]["rush_long"] = lng * rush_eff
    for pid in out:
        out[pid]["rush_rec_tds"] = out[pid]["rush_tds"] + out[pid]["rec_tds"]
        out[pid]["anytime_td"] = out[pid]["rush_rec_tds"]
    for j, pid in enumerate(pids):
        out[pid]["_played"] = avail[:, j]
    for pid in out:
        out[pid]["_exp_tgt"] = float((s_t / max(s_t.sum(), 1e-9))[pids.index(pid)] * mu[0])
        out[pid]["_exp_car"] = float((s_c / max(s_c.sum(), 1e-9))[pids.index(pid)] * mu[1])
    return out


def pick_qb(R, actives):
    qbs = [a[0] for a in actives if a[1] == "QB"]
    if not qbs:
        return None
    return max(qbs, key=lambda q: R["qb_w"].get(q, 0.0))


# ---------------------------------------------------------------- backtest

def backtest(args):
    seasons = sorted(set(args.seasons) | {min(args.seasons) - 1})
    D = load_data(args.nfl, seasons)
    load_neutral(args.nfl)
    rng = np.random.default_rng(args.seed)
    wk = D["wk"]
    games = D["games"][(D["games"].season.isin(args.seasons)) & (D["games"].season_type == "REG")]
    inj = load_injuries(args.nfl, args.seasons) if args.actives == "report" else None   # "recent" = no injury report
    olm = ol_missing(args.nfl, sorted(set(args.seasons))) if args.actives == "report" else {}
    rows = []
    mkt = load_market_lines(args.nfl) if getattr(args, "lines", "espn") == "espn" else None
    if mkt is not None:
        games = games[games.game_id.isin(set(mkt.nfl_game_id))]
        mkt = {k: g for k, g in mkt.groupby(["nfl_game_id", "player_id"])}
    for (season, week), gw in games.groupby(["season", "week"]):
        if week < args.min_week:
            continue
        t_now = tindex(season, week)
        R = build_ratings(D, t_now)
        hist = wk[wk.t < t_now]
        for g in gw.itertuples():
            for team, opp in [(g.home_team, g.away_team), (g.away_team, g.home_team)]:
                act = wk[(wk.game_id == g.game_id) & (wk.team == team)]
                if args.actives in ("report", "recent"):
                    # what you'd know before kickoff: recent players minus Out/Doubtful on the injury report,
                    # each with a chance of playing; the evaluated player is conditioned on playing
                    rec = recent_players(hist, team)
                    st = injury_status(inj, season, week, team)
                    actives = [(i, R["pos"][i], play_prob(R, i, R["pos"][i], st.get(i), n)) for i, n in rec.items()
                               if R["pos"].get(i) in ("QB", "RB", "WR", "TE", "FB") and st.get(i) not in ("Out", "Doubtful")]
                else:
                    actives = [(r.player_id, R["pos"].get(r.player_id, r.position)) for r in act.itertuples()
                               if r.position in ("QB", "RB", "WR", "TE", "FB")]
                qb = pick_qb(R, actives)
                wx = D["wx"].get(g.game_id) if args.weather == "on" else None
                wx = game_adjust(wx, olm.get((season, week, team)), home_side(g.game_id, team, g.home_team))
                sims = sim_team(rng, R, team, opp, actives, qb, args.n_sims, wx)
                for r in act.itertuples():
                    if r.player_id not in sims:
                        continue
                    s = dict(sims[r.player_id])
                    pm = s["_played"]
                    if pm.sum() < 50:
                        continue
                    for k in STATS:
                        s[k] = s[k][pm]
                    ph = hist[hist.player_id == r.player_id].sort_values("t").tail(8)
                    if mkt is not None:
                        # real sportsbook lines: every prop the book posted that the sim covers
                        mk = mkt.get((g.game_id, r.player_id))
                        for m in (mk.itertuples() if mk is not None else []):
                            if m.stat not in s or m.stat not in STATS:
                                continue
                            x = s[m.stat]
                            a = getattr(r, m.stat) if pd.notna(getattr(r, m.stat)) else 0.0
                            po, pu = (x > m.line).mean(), (x < m.line).mean()
                            rows.append({"season": season, "week": week, "game_id": g.game_id, "player_id": r.player_id,
                                         "player": r.player_display_name, "team": team, "opp": opp, "stat": m.stat,
                                         "line": m.line, "actual": a, "sim_mean": x.mean(), "sim_median": np.median(x),
                                         "p_over": po / max(po + pu, 1e-9), "naive_p_over": 0.5, "mkt_p_over": m.mkt_p_over,
                                         "line_open": m.line_open, "book": m.book,
                                         "pit": (x < a).mean() + 0.5 * (x == a).mean()})
                        continue
                    for stat in STATS:
                        if not eligible(stat, r.player_id, qb, s, ph):
                            continue
                        vals = ph[stat].values
                        # Stand-in line from games where he had a real role, so a backup who just got
                        # promoted isn't handed a line near 0 (books set lines off the current role).
                        role = ROLE_GAMES.get(stat)
                        if role:
                            col, n = role
                            vals = ph.loc[ph[col].fillna(0) >= n, stat].values
                            if len(vals) < 3:
                                continue
                        line = FIXED_LINES.get(stat, np.floor(np.median(vals)) + 0.5)
                        x = s[stat]
                        rows.append({"season": season, "week": week, "game_id": g.game_id, "player_id": r.player_id,
                                     "player": r.player_display_name, "team": team, "opp": opp, "stat": stat,
                                     "line": line, "actual": getattr(r, stat) if pd.notna(getattr(r, stat)) else 0.0,
                                     "sim_mean": x.mean(), "sim_median": np.median(x), "p_over": (x > line).mean(),
                                     "naive_p_over": ((vals > line).sum() + 1) / (len(vals) + 2),
                                     "pit": (x < (getattr(r, stat) or 0)).mean() + 0.5 * (x == (getattr(r, stat) or 0)).mean()})
        print(f"  {season} week {week}: {len(rows)} props so far", flush=True)
    bt = pd.DataFrame(rows)
    os.makedirs("data", exist_ok=True)
    out = args.out or f"data/backtest_{'_'.join(map(str, args.seasons))}.csv"
    bt.to_csv(out, index=False)
    report(bt)
    print(f"\nRow-level results -> {out}")
    if args.out:
        return
    try:
        export_site(args, quiet=True)
    except Exception as e:   # the map is a bonus
        print(f"  (map site not updated: {e})")


def load_injuries(nfl_dir, seasons):
    fr = [pd.read_parquet(f) for s in seasons for f in [os.path.join(nfl_dir, f"injuries_{s}.parquet")] if os.path.exists(f)]
    if not fr:
        print("  (no injury files found; run fetch_nflverse.py again to get them)")
        return pd.DataFrame(columns=["season", "week", "team", "gsis_id", "full_name", "report_status"])
    i = pd.concat(fr, ignore_index=True)
    i["team"] = i.team.replace(TEAM_FIX)
    return i


def injured_out(inj, season, week, team, statuses=("Out", "Doubtful")):
    if inj is None or not len(inj):
        return set()
    m = (inj.season == season) & (inj.week == week) & (inj.team == team) & inj.report_status.isin(statuses)
    return set(inj.loc[m, "gsis_id"].dropna())


def recent_players(hist, team, n_games=2):
    """{player_id: games appeared in, out of the team's last n_games}, for players still on the team."""
    th = hist[hist.team == team]
    last = th.drop_duplicates("game_id").sort_values("t").tail(n_games).game_id
    cnt = th[th.game_id.isin(last)].drop_duplicates(["player_id", "game_id"]).player_id.value_counts()
    latest = hist[hist.player_id.isin(cnt.index)].sort_values("t").groupby("player_id").team.last()
    return {i: int(n) for i, n in cnt.items() if latest.get(i) == team}


def injury_status(inj, season, week, team):
    if inj is None or not len(inj):
        return {}
    m = (inj.season == season) & (inj.week == week) & (inj.team == team)
    return dict(zip(inj.loc[m, "gsis_id"], inj.loc[m, "report_status"]))


def _implied(p):
    p = np.asarray(p, dtype=float)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(p < 0, -p / (-p + 100), 100 / (p + 100))


def load_market_lines(nfl_dir):
    """Real sportsbook closing lines saved by `fetch_espn_lines.py --sport nfl`, keyed to nflverse player ids."""
    f = os.path.join(nfl_dir, "espn_lines_nfl.csv")
    if not os.path.exists(f):
        sys.exit("No real lines yet. Run: python3 fetch_espn_lines.py --sport nfl --seasons 2024 2025 2026"
                 " (or backtest with --lines proxy for stand-in lines)")
    L = pd.read_csv(f).dropna(subset=["line"])
    ok = (L.over.abs() >= 100) & (L.under.abs() >= 100)       # ESPN keeps NFL lines but usually not their prices
    io, iu = _implied(L.over.where(ok, -110)), _implied(L.under.where(ok, -110))
    L["mkt_p_over"] = io / (io + iu)
    ids = pd.read_parquet(os.path.join(nfl_dir, "players.parquet"), columns=["gsis_id", "espn_id"]).dropna()
    ids["espn_id"] = pd.to_numeric(ids.espn_id, errors="coerce")
    L = L.merge(ids.rename(columns={"gsis_id": "player_id", "espn_id": "pid"}), on="pid")
    return L.drop_duplicates(["nfl_game_id", "player_id", "stat"])


def eligible(stat, pid, qb, s, ph):
    if len(ph) < 4:
        return False
    if stat in ("pass_yds", "pass_tds"):
        return pid == qb and (ph.attempts.fillna(0) >= 15).sum() >= 3
    if stat in ("rush_yds", "rush_long", "rush_tds"):
        return s["_exp_car"] >= 7
    if stat == "anytime_td":
        return False   # identical to rush_rec_tds at 0.5; tested there
    if stat == "rush_rec_tds":
        return s["_exp_car"] >= 7 or s["_exp_tgt"] >= 3.5
    return s["_exp_tgt"] >= 3.5


def report(bt):
    bt = bt.copy()
    bt["over"] = (bt.actual > bt.line).astype(int)
    bt["p_raw"] = bt.p_over
    bt["p_over"] = [float(calibrate(p, s)) for p, s in zip(bt.p_raw, bt.stat)]
    eps = 1e-4
    def ll(p, y):
        p = np.clip(p, eps, 1 - eps)
        return -np.mean(y * np.log(p) + (1 - y) * np.log(1 - p))
    which = ("real sportsbook closing lines (ESPN BET / DraftKings)" if "mkt_p_over" in bt
             else "stand-in lines (median of player's last 8 games rounded to .5; TDs: 0.5, pass TDs: 1.5)")
    print(f"\n=== Over/under accuracy vs {which} ===")
    print("(sim = calibrated probabilities; raw = before calibration. Lower is better.)")
    print(f"{'stat':<11}{'props':>7}{'over%':>7}{'brier sim':>11}{'brier naive':>12}{'brier 50/50':>12}{'logloss sim':>12}{'logloss raw':>12}{'logloss naive':>14}")
    for stat, g in list(bt.groupby("stat")) + [("ALL", bt)]:
        print(f"{stat:<11}{len(g):>7}{g.over.mean():>7.1%}{np.mean((g.p_over - g.over) ** 2):>11.4f}"
              f"{np.mean((g.naive_p_over - g.over) ** 2):>12.4f}{np.mean((0.5 - g.over) ** 2):>12.4f}"
              f"{ll(g.p_over, g.over):>12.4f}{ll(g.p_raw, g.over):>12.4f}{ll(g.naive_p_over, g.over):>14.4f}")
    if (bt.season == 2024).any():
        print("Note: the calibration was fit on 2024, so only the 2025+ rows are a fair test of it.")

    print("\n=== Calibration: when the sim says X% over, how often did it go over? ===")
    bins = [0, .3, .4, .45, .5, .55, .6, .7, 1.0001]
    bt["bin"] = pd.cut(bt.p_over, bins, right=False)
    cal = bt.groupby("bin", observed=True).agg(props=("over", "size"), sim_says=("p_over", "mean"), actual=("over", "mean"))
    for b, r in cal.iterrows():
        print(f"  P(over) {str(b):<16} n={int(r.props):>5}   sim avg {r.sim_says:6.1%}   actual {r.actual:6.1%}")

    print("\n=== Picks: take the side the sim favors when its probability is at least X ===")
    side_p = np.maximum(bt.p_over, 1 - bt.p_over)
    hit = np.where(bt.p_over >= 0.5, bt.over, 1 - bt.over)
    for th in [0.55, 0.60, 0.65, 0.70]:
        m = side_p >= th
        if m.sum():
            print(f"  >= {th:.0%}: {m.sum():>5} picks, hit {hit[m].mean():6.1%}  (sim expected {side_p[m].mean():5.1%})")
    print("  (A DraftKings prop at -110 breaks even at 52.4%; at -115, 53.5%.)")

    print("\n=== Full-distribution check (PIT): share of actual results in each sim decile; ideal is 10% each ===")
    for stat, g in bt.groupby("stat"):
        h = np.histogram(g.pit, bins=np.linspace(0, 1, 11))[0] / len(g)
        print(f"  {stat:<11}" + " ".join(f"{v:5.1%}" for v in h) + f"   bias(mean actual - sim mean) {np.mean(g.actual - g.sim_mean):+.1f}")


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
    if "side" in pp:   # anytime TD comes as Yes/No with no line: keep the Yes row, line 0.5
        yes_no = pp.side.astype(str).str.lower().isin(["yes", "no"])
        pp = pp[~(yes_no & (pp.side.astype(str).str.lower() == "no"))]
        pp.loc[yes_no, "line_score"] = pp.loc[yes_no, "line_score"].fillna(0.5)
    pp = pp[pp.stat.notna() & pp.player_name.notna() & pp.line_score.notna()]
    pp = pp[~pp.player_name.str.contains(r"\+", na=False)]
    if "odds_type" in pp:   # PrizePicks feed: keep standard lines
        pp = pp[pp.odds_type.fillna("standard") == "standard"]
    return attach_books(pp)   # one row per distinct line, with the sites that post it


def load_schedule(nfl_dir):
    f = os.path.join(nfl_dir, "games.csv")
    if not os.path.exists(f):
        print("  (no schedule file; run fetch_nflverse.py again. Matchups will come from the props file, no weather.)")
        return None
    g = pd.read_csv(f)
    for c in ("home_team", "away_team"):
        g[c] = g[c].replace(TEAM_FIX)
    return g


def live_market_lines(nfl_dir, games, max_age_min=45):
    """DraftKings lines (free, from ESPN) for this week's games: {(nflverse player id, stat): (line, P(over))}.
    ESPN rarely keeps NFL prices, so P(over) at DraftKings' own line is taken as 50%."""
    f = os.path.join(nfl_dir, "espn_lines_live.csv")
    ids = [str(int(e)) for e in games.espn.dropna()] if games is not None and "espn" in games else []
    if not ids:
        return {}
    L, fresh = pd.DataFrame(), False
    if os.path.exists(f):
        L = pd.read_csv(f)
        age = (pd.Timestamp.now(tz="UTC") - pd.to_datetime(L.pulled_at.iloc[0], utc=True)).total_seconds() / 60 if len(L) else 1e9
        fresh = age <= max_age_min and set(L.game_id.astype(str)) >= set(ids)
    if not fresh:
        try:
            import fetch_espn_lines as FL
            rows = []
            for e in ids:
                rows += FL.fetch_game(e, "nfl") or []
            L = pd.DataFrame(rows)
            if len(L):
                L["pulled_at"] = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
                L.to_csv(f, index=False)
        except Exception as e:
            print(f"  (couldn't pull DraftKings lines: {e})")
            return {}
    if not len(L):
        print("No DraftKings lines posted on ESPN yet for this week.")
        return {}
    L["over"], L["under"] = pd.to_numeric(L.over, errors="coerce"), pd.to_numeric(L.under, errors="coerce")
    ok = (L.over.abs() >= 100) & (L.under.abs() >= 100)
    io, iu = _implied(L.over.where(ok, -110)), _implied(L.under.where(ok, -110))
    L["q"] = io / (io + iu)
    pl = pd.read_parquet(os.path.join(nfl_dir, "players.parquet"), columns=["gsis_id", "espn_id"]).dropna()
    pl["espn_id"] = pd.to_numeric(pl.espn_id, errors="coerce")
    L = L.merge(pl.rename(columns={"espn_id": "pid"}), on="pid")
    print(f"DraftKings lines: {len(L)} props for {L.game_id.nunique()} games (ESPN)")
    return {(r.gsis_id, r.stat): (float(r.line), float(r.q)) for r in L.itertuples()}


def upcoming_games(sched):
    if sched is None:
        return None, None
    today = dt.date.today().isoformat()
    up = sched[(sched.gameday >= today) & sched.home_score.isna()]
    if not len(up):
        return None, None
    season = int(up.season.min())
    up = up[up.season == season]
    week = int(up.week.min())
    return up[up.week == week], (season, week)


def forecast_weather(game):
    """Open-Meteo hourly forecast (free, no key) at the stadium around kickoff, times in US Eastern."""
    import json, urllib.parse, urllib.request
    coords = INTL_COORDS.get(str(game.stadium_id)) or TEAM_COORDS.get(game.home_team)
    if coords is None:
        return None
    q = urllib.parse.urlencode({
        "latitude": coords[0], "longitude": coords[1], "timezone": "America/New_York",
        "hourly": "temperature_2m,wind_speed_10m,wind_direction_10m,precipitation,precipitation_probability",
        "temperature_unit": "fahrenheit", "wind_speed_unit": "mph", "precipitation_unit": "inch",
        "start_date": game.gameday, "end_date": game.gameday})
    try:
        with urllib.request.urlopen("https://api.open-meteo.com/v1/forecast?" + q, timeout=20) as r:
            h = json.load(r)["hourly"]
    except Exception as e:
        print(f"  weather lookup failed for {game.away_team} @ {game.home_team}: {e}")
        return None
    hour = int(str(game.gametime or "13:00").split(":")[0])
    idx = [i for i, t in enumerate(h["time"]) if hour <= int(t[11:13]) <= hour + 3]
    if not idx:
        return None
    pick = lambda k: [h[k][i] for i in idx if h[k][i] is not None]
    temp = float(np.mean(pick("temperature_2m"))) if pick("temperature_2m") else None
    wind = float(np.mean(pick("wind_speed_10m"))) if pick("wind_speed_10m") else None
    rain = sum(pick("precipitation")) if pick("precipitation") else 0.0
    prob = max(pick("precipitation_probability")) if pick("precipitation_probability") else 0
    wdir = pick("wind_direction_10m")[0] if pick("wind_direction_10m") else None
    return {"temp": temp, "wind": wind, "precip": rain >= 0.04 or prob >= 60, "precip_in": rain, "precip_prob": prob,
            "wind_dir": wdir}


def predict(args):
    seasons = range(dt.date.today().year - 2, dt.date.today().year + 2)
    D = load_data(args.nfl, seasons)
    load_neutral(args.nfl)
    wk = D["wk"]
    t_now = wk.t.max() + 1
    R = build_ratings(D, t_now)
    rng = np.random.default_rng(args.seed)
    pp = drop_started(load_props(args.props), args.include_started)
    if not len(pp):
        sys.exit(f"{args.props} has no lines for games that haven't started. Pull fresh lines (pull_lines.py run --now) "
                 "or pass the right file with --props.")
    want = {TEAM_FIX.get(t.upper(), t.upper()) for t in (args.team or [])}
    file_out = players_out()
    out_names = {norm(x) for x in (args.out or "").split(",") + file_out if x.strip()}
    if file_out:
        print(f"players_out.txt: {', '.join(file_out)} (treated as out)")
    in_names = {norm(x) for x in (args.play or "").split(",") if x.strip()}
    sched_up, sw = upcoming_games(load_schedule(args.nfl))
    team_game = {}
    if sched_up is not None:
        for g in sched_up.itertuples():
            team_game[g.home_team] = g
            team_game[g.away_team] = g
        print(f"Upcoming: {sw[0]} week {sw[1]}, {len(sched_up)} games")

    # injury report for the upcoming week
    inj_out, inj_q = set(), {}
    if sw and not args.no_injuries:
        inj = load_injuries(args.nfl, [sw[0]])
        wkinj = inj[(inj.season == sw[0]) & (inj.week == sw[1])]
        if len(wkinj):
            inj_out = set(wkinj.loc[wkinj.report_status.isin(["Out", "Doubtful"]), "gsis_id"].dropna())
            q = wkinj[wkinj.report_status == "Questionable"]
            inj_q = dict(zip(q.gsis_id, q.full_name))
            print(f"Injury report week {sw[1]}: {len(inj_out)} Out/Doubtful (removed), {len(inj_q)} Questionable (kept)")
        else:
            print(f"No injury report yet for week {sw[1]} (teams post Wed-Fri). Use --out for known injuries.")

    olm = ol_missing(args.nfl, [sw[0]]) if sw and not args.no_injuries else {}
    ol_notes = []
    latest = wk.sort_values("t").groupby("player_id").tail(1)
    latest_team = latest.set_index("player_id").team
    by_name = {}
    for r in latest.itertuples():
        by_name.setdefault(norm(r.player_display_name), []).append(r)
    pp["key"] = pp.player_name.map(norm)

    def prop_teams(row):
        g = getattr(row, "game", None)
        if isinstance(g, str) and "@" in g:
            a, h = [x.strip() for x in g.split("@")]
            return {TEAM_NAMES.get(a, a), TEAM_NAMES.get(h, h)}
        t = TEAM_FIX.get(str(getattr(row, "team", "")), str(getattr(row, "team", "")))
        o = TEAM_FIX.get(str(getattr(row, "description", "")), str(getattr(row, "description", "")))
        return {t, o} - {"", "nan", "None"}

    games, unmatched = {}, []
    for r in pp.itertuples():
        teams = prop_teams(r)
        if want and teams and not (teams & want):
            continue
        c = by_name.get(r.key, [])
        if len(c) > 1:
            c = sorted([x for x in c if x.team in teams] or c, key=lambda x: -x.t)
        if not c:
            unmatched.append(r.player_name); continue
        m = c[0]
        g = team_game.get(m.team)
        if g is not None and (len(teams) != 2 or teams == {g.home_team, g.away_team}):
            gk = (g.away_team, g.home_team)
        elif len(teams) == 2 and m.team in teams:
            gk = tuple(sorted(teams))
        else:
            unmatched.append(f"{r.player_name} (team {m.team} not in game {sorted(teams)})"); continue
        if want and not (set(gk) & want):
            continue
        games.setdefault(gk, []).append((r, m.player_id, m.team))

    results, wx_rows, no_props_lead = [], [], []
    market = None
    for gk, plist in games.items():
        g = team_game.get(gk[1]) if team_game.get(gk[1]) is not None and team_game[gk[1]].away_team == gk[0] else None
        wx, wxtxt = None, "no schedule"
        if g is not None:
            if g.roof not in ("outdoors", "open"):
                wx, wxtxt = weather_features(g.roof, None, None, False), f"{g.roof}"
            elif not args.no_weather:
                f = forecast_weather(g)
                if f:
                    wx = weather_features(g.roof, f["temp"], f["wind"], f["precip"])
                    wxtxt = f"{f['temp']:.0f}F, wind {f['wind']:.0f} mph, precip {f['precip_prob']}%"
                else:
                    wxtxt = "outdoors, forecast unavailable"
        wx_rows.append(f"  {gk[0]} @ {gk[1]}: {wxtxt}")
        for team in gk:
            opp = gk[1] if team == gk[0] else gk[0]
            rec = recent_players(wk, team)
            for _, pid, tm in plist:
                if tm == team and pid not in rec:
                    rec[pid] = 2 if pid in latest_team.index else 1
            prop_pids = {pid for _, pid, tm in plist if tm == team}
            actives = []
            for i, n in rec.items():
                nm = norm(R["name"].get(i, ""))
                if latest_team.get(i) != team or R["pos"].get(i) not in ("QB", "RB", "WR", "TE", "FB") or nm in out_names:
                    continue
                if nm in in_names:
                    actives.append((i, R["pos"][i], 1.0)); continue
                if i in inj_out:
                    continue
                actives.append((i, R["pos"][i], play_prob(R, i, R["pos"][i], "Questionable" if i in inj_q else None, n)))
            # DraftKings posts props for a team's lead back and lead receiver. When it has none for him while his
            # teammates have theirs, the book likely has him out (retirement, personal, late news the report
            # missed); the sim still gives him his usual volume, so flag his position-mates' props.
            no_props = {}
            if len(prop_pids) >= NO_PROPS_MIN_TEAMMATES:
                for grp, k in ((("RB",), 1), (("WR", "TE"), 0)):
                    cands = [(player_params(R, a[0], a[1])[k], a[0]) for a in actives if a[1] in grp and a[2] >= 0.5]
                    if cands:
                        share, lead = max(cands)
                        if share >= NO_PROPS_SHARE and lead not in prop_pids:
                            nm = R["name"].get(lead, lead)
                            no_props_lead.append(f"  {team}: {nm} ({R['pos'][lead]}, {share:.0%} share)")
                            for gp in grp:
                                no_props[gp] = f"{nm} has no DraftKings props: if he is out, this projection is too low"
            prop_qbs = [pid for r, pid, tm in plist if tm == team and r.stat == "pass_yds" and pid in {a[0] for a in actives}]
            qb = prop_qbs[0] if prop_qbs else pick_qb(R, actives)
            olv = olm.get((sw[0], sw[1], team), 0.0) if sw else 0.0
            if olv:
                ol_notes.append(f"  {team}: {olv:.1f} OL starter(s) out")
            sims = sim_team(rng, R, team, opp, actives, qb, args.n_sims, game_adjust(wx, olv, home_side(g.game_id, team, g.home_team) if g is not None else 0.0))
            if market is None:
                market = {} if args.no_market else live_market_lines(args.nfl, sched_up)
            for r, pid, tm in plist:
                if tm != team:
                    continue
                if pid not in sims:
                    why = "Out/Doubtful on injury report; --play to override" if pid in inj_out else "listed out or not active"
                    unmatched.append(f"{r.player_name} ({why})"); continue
                x = sims[pid][r.stat][sims[pid]["_played"]]   # props are void if he sits, so condition on playing
                line = float(r.line_score)
                po, pu = (x > line).mean(), (x < line).mean()
                push = max(1.0 - po - pu, 0.0)
                # whole-number lines can push, and a pushed pick is dropped from the entry,
                # so show over/under given no push
                po = po / max(po + pu, 1e-9)
                p_sim = po
                mk = market.get((pid, r.stat))
                if not args.no_calibration:
                    po = float(calibrate(po, r.stat))
                    if mk is not None and mk[0] != line:
                        # DraftKings posts this prop at another line: its line is the market's median, the sim
                        # supplies the shape between the two lines, then the sim's own (shrunk) tilt on top
                        p_book = float(np.clip(anchor_to_market(x, mk[0], mk[1], line), 1e-3, 1 - 1e-3))
                        po = float(1 / (1 + np.exp(-(np.log(p_book / (1 - p_book)) + np.log(po / (1 - po))))))
                pu = 1 - po
                results.append({"player": r.player_name, "team": team, "opp": opp, "stat": r.stat, "line": line,
                                "p_sim": round(p_sim, 3), "dk_line": mk[0] if mk else np.nan,
                                "priced": "DraftKings+sim" if mk else "sim only",
                                "sim_mean": round(x.mean(), 1), "sim_median": float(np.median(x)),
                                "p_over": round(po, 3), "p_under": round(pu, 3), "p_push": round(push, 3),
                                "pick": "OVER" if po > pu else "UNDER", "edge": round(max(po, pu), 3),
                                "questionable": "Q" if pid in inj_q else "", "weather": wxtxt,
                                "news": no_props.get(R["pos"].get(pid), ""),
                                "player_id": pid, "start_time": getattr(r, "start_time", ""),
                                "season": sw[0] if sw else int(wk.season.max()), "week": sw[1] if sw else None,
                                "books": getattr(r, "books", "")})
    if not results:
        sys.exit("No props could be simulated. Unmatched: " + ", ".join(unmatched[:20]))
    res = pd.DataFrame(results).sort_values("edge", ascending=False)
    os.makedirs("data/predictions", exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M")
    f = f"data/predictions/predictions_{stamp}.csv"
    res.to_csv(f, index=False)
    pd.set_option("display.width", 160)
    print("\nGame conditions:\n" + "\n".join(wx_rows + ol_notes) + "\n")
    res["sim_median"] = res.sim_median.round(1)
    print(res[["player", "team", "opp", "stat", "line", "sim_mean", "sim_median", "p_over", "p_under", "pick", "questionable"]].to_string(index=False))
    n_u = (res.pick == "UNDER").mean()
    if n_u >= 0.7:
        print(f"\n{n_u:.0%} unders: yardage is right-skewed (a few big games pull the average up), so when a line sits "
              "near a player's average, the median (and the under) is usually on the other side.")
    if inj_q and any(res.questionable == "Q"):
        print("\nQ = Questionable. The sim assumes they play; if one is ruled out, re-run with --out.")
    if no_props_lead:
        print("\nLead players with no DraftKings props while teammates have theirs (if one is out, add him to "
              "players_out.txt or re-run with --out):\n" + "\n".join(no_props_lead))
    if unmatched:
        print("\nSkipped:", "; ".join(sorted(set(unmatched))))
    print(f"\nSaved -> {f}\nAfter the games, refresh nflverse and run: python3 sim.py grade --pred {f}")
    try:
        export_site(args)
    except Exception as e:   # the map is a bonus; never lose a prediction run over it
        print(f"  (map site not updated: {e})")


def grade(args):
    res = pd.read_csv(args.pred)
    seasons = sorted(res.season.unique())
    wk = load_data(args.nfl, seasons)["wk"]
    week = args.week or (int(res.week.dropna().iloc[0]) if "week" in res and res.week.notna().any() else int(wk.week.max()))
    wk = wk[wk.week == week]
    res["actual"] = [wk.loc[wk.player_id == r.player_id, r.stat].sum() if (wk.player_id == r.player_id).any() else np.nan
                     for r in res.itertuples()]
    res["result"] = np.where(res.actual.isna(), "no data",
                             np.where(res.actual == res.line, "push",
                                      np.where((res.actual > res.line) == (res.pick == "OVER"), "HIT", "miss")))
    res.to_csv(args.pred, index=False)
    g = res[res.result.isin(["HIT", "miss"])]
    print(res[["player", "stat", "line", "pick", "edge", "actual", "result"]].to_string(index=False))
    if len(g):
        print(f"\nWeek {week}: {(g.result == 'HIT').sum()}/{len(g)} hit ({(g.result == 'HIT').mean():.1%}). "
              f"Picks at >=58%: {(g[g.edge >= .58].result == 'HIT').mean():.1%} of {(g.edge >= .58).sum()}")
    try:
        export_site(args, quiet=True)
    except Exception as e:
        print(f"  (map site not updated: {e})")


SITE_DIR = "site"
SKILL_POS = ("QB", "RB", "WR", "TE", "FB")


def _num(v, nd=None):
    try:
        v = float(v)
        if np.isnan(v):
            return None
        return round(v, nd) if nd is not None else v
    except (TypeError, ValueError):
        return None


def _graded(p_over, p_under, line, actual):
    """pick side, edge and result for one prop."""
    pick = "OVER" if p_over > p_under else "UNDER"
    res = None
    if actual is not None and not np.isnan(actual):
        res = "push" if actual == line else ("HIT" if (actual > line) == (pick == "OVER") else "miss")
    return pick, max(p_over, p_under), res


COMPASS = {d: i * 22.5 for i, d in enumerate("N NNE NE ENE E ESE SE SSE S SSW SW WSW W WNW NW NNW".split())}


def _wx_from_text(text):
    """nflverse pbp weather text, e.g. 'Rain Temp: 33° F, Humidity: 97%, Wind: NE 19 mph' -> dict (wind_dir: from, degrees)."""
    if not isinstance(text, str) or not text.strip():
        return None
    low = text.lower()
    if "controlled climate" in low or "indoor" in low:
        return {"indoor": True}
    m = re.search(r"temp:\s*(-?\d+)", low)
    w = re.search(r"wind:\s*([nsew]{1,3})?\s*(\d+)\s*mph", low)
    return {"temp": float(m.group(1)) if m else None, "wind": float(w.group(2)) if w else None,
            "wind_dir": COMPASS.get((w.group(1) or "").upper()) if w else None,
            "precip": bool(re.search(r"rain|snow|shower|drizzle|sleet|flurr", low)) and not re.search(r"chance|no rain", low),
            "snow": bool(re.search(r"snow|flurr|sleet", low)) and "chance" not in low,
            "cond": text.split("Temp:")[0].strip() or None, "source": "recorded"}


def _wx_from_string(text):
    """the weather column sim.py predict writes: '38F, wind 10 mph, precip 7%'."""
    if not isinstance(text, str):
        return None
    m = re.search(r"(-?\d+)F, wind (\d+) mph(?:, precip (\d+)%)?", text)
    if not m:
        return None
    prob = int(m.group(3)) if m.group(3) else None
    temp = float(m.group(1))
    return {"temp": temp, "wind": float(m.group(2)), "wind_dir": None, "precip_prob": prob,
            "precip": prob is not None and prob >= 60, "snow": prob is not None and prob >= 60 and temp <= 33, "source": "forecast"}


def _wx_label(wx):
    parts = [f"{wx['temp']:.0f}F" if wx.get("temp") is not None else None,
             f"wind {wx['wind']:.0f} mph" if wx.get("wind") is not None else None,
             f"precip {wx['precip_prob']}%" if wx.get("precip_prob") is not None else None]
    s = ", ".join(p for p in parts if p)
    return f"{wx['cond']}, {s}" if wx.get("cond") else s


def _pbp_weather(nfl_dir, season):
    f = os.path.join(nfl_dir, f"pbp_{season}.parquet")
    if not os.path.exists(f):
        return {}
    p = pd.read_parquet(f, columns=["game_id", "weather"]).drop_duplicates("game_id")
    return dict(zip(p.game_id, p.weather))


def _site_week(rows, season, week, kind, pr, inj, args, et, pbw=None):
    """One week's games for the map. pr: that week's props (columns as in predictions csv)."""
    order = {"Out": 0, "Doubtful": 1, "Questionable": 2}
    wi = inj[(inj.season == season) & (inj.week == week) & inj.report_status.isin(list(order))] if len(inj) else inj
    games = []
    for g in rows.sort_values(["gameday", "gametime"]).itertuples():
        coords = INTL_COORDS.get(str(g.stadium_id)) or TEAM_COORDS.get(g.home_team)
        t = str(g.gametime if isinstance(g.gametime, str) else "13:00")
        kick = dt.datetime.fromisoformat(f"{g.gameday}T{t}").replace(tzinfo=et)
        roof = g.roof if isinstance(g.roof, str) else "unknown"
        gp = pr[((pr.team == g.away_team) & (pr.opp == g.home_team)) | ((pr.team == g.home_team) & (pr.opp == g.away_team))] if len(pr) else pr
        weather, wx = None, None
        outdoor = roof in ("outdoors", "open")
        if kind == "backtest" and roof != "dome" and roof != "closed":
            wx = _wx_from_text((pbw or {}).get(g.game_id))
            if wx and wx.get("indoor"):
                wx, weather = None, "closed"
            elif wx and not outdoor and roof != "unknown":
                wx = None
        elif kind == "live" and outdoor:
            if not getattr(args, "no_weather", False):
                f = forecast_weather(g)
                if f and f["temp"] is not None:
                    wx = {"temp": f["temp"], "wind": f["wind"], "wind_dir": f.get("wind_dir"), "precip_prob": f["precip_prob"],
                          "precip": bool(f["precip"]), "snow": bool(f["precip"]) and f["temp"] <= 33, "source": "forecast"}
            if wx is None and len(gp) and "weather" in gp:
                wx = _wx_from_string(gp.weather.iloc[0])
        if wx:
            weather = _wx_label(wx)
        elif weather is None and roof in ("dome", "closed"):
            weather = roof
        injuries = {}
        for team in (g.away_team, g.home_team):
            ti = wi[wi.team == team] if len(wi) else wi
            rs = sorted(ti.itertuples(), key=lambda r: (r.position not in SKILL_POS, order.get(r.report_status, 3), r.full_name)) if len(ti) else []
            injuries[team] = [{"name": r.full_name, "pos": r.position, "status": r.report_status,
                               "injury": r.report_primary_injury if isinstance(r.report_primary_injury, str) else ""} for r in rs]
        props, groups = [], {}
        for r in (gp.sort_values("edge", ascending=False).itertuples() if len(gp) else []):
            groups.setdefault((r.player, r.stat), []).append(r)
        for rs in groups.values():
            r = pick_headline(rs)
            p = {"player": r.player, "team": r.team, "stat": r.stat, "line": _num(r.line), "mean": _num(r.sim_mean, 1),
                 "median": _num(getattr(r, "sim_median", None), 1), "p_over": _num(r.p_over, 3), "p_under": _num(r.p_under, 3),
                 "pick": r.pick, "edge": _num(r.edge, 3)}
            if getattr(r, "questionable", "") == "Q":
                p["q"] = True
            if kind == "live":
                p["updated"] = dt.datetime.fromtimestamp(r.src_mtime).astimezone().isoformat(timespec="minutes")
            if isinstance(getattr(r, "result", None), str) and r.result in ("HIT", "miss", "push"):
                p["actual"], p["result"] = _num(r.actual), r.result
            mv = line_move(MOVES, (int(g.espn) if g.espn == g.espn else ''), r.player, r.stat, r.pick, r.line, norm)
            if mv:
                p["move"] = mv
            props.append(merge_lines(p, rs, _num))
        games.append({
            "id": f"{g.away_team}@{g.home_team}", "away": g.away_team, "home": g.home_team,
            "kickoff": kick.isoformat(), "stadium": g.stadium, "roof": roof,
            "lat": coords[0] if coords else None, "lon": coords[1] if coords else None,
            "spread": _num(g.spread_line), "total": _num(g.total_line),
            "away_ml": _num(g.away_moneyline), "home_ml": _num(g.home_moneyline),
            "away_score": _num(g.away_score), "home_score": _num(g.home_score),
            "weather": weather, "wx": wx, "injury_report": bool(len(wi)), "injuries": injuries, "props": props})
    return {"week": int(week), "kind": kind, "games": games}


def _backtest_props(season):
    """Graded sim picks for past weeks, from the newest data/backtest_*.csv that covers this season."""
    for f in sorted(glob.glob("data/backtest_*.csv"), key=os.path.getmtime, reverse=True):
        bt = pd.read_csv(f)
        bt = bt[bt.season == season]
        if not len(bt):
            continue
        bt = bt[bt.stat != "anytime_td"].copy()
        po = np.array([float(calibrate(p, s)) for p, s in zip(bt.p_over, bt.stat)])
        bt["p_over"], bt["p_under"] = po, 1 - po   # whole-number real lines can push; _graded marks those
        g = [_graded(o, u, l, a) for o, u, l, a in zip(bt.p_over, bt.p_under, bt.line, bt.actual)]
        bt["pick"], bt["edge"], bt["result"] = [x[0] for x in g], [x[1] for x in g], [x[2] for x in g]
        return bt, os.path.basename(f)
    return pd.DataFrame(), None


MOVES = {}


def export_site(args, quiet=False):
    """Write site/data.js for the map site: every week of the season. The upcoming week shows the latest
    sim predictions against real lines; past weeks show the backtest's graded picks; later weeks, the schedule."""
    global MOVES
    MOVES = load_line_moves("nfl", norm)   # DraftKings line moves from pull_lines.py
    import json
    from zoneinfo import ZoneInfo
    sched = load_schedule(args.nfl)
    sched_up, sw = upcoming_games(sched)
    if sched is None:
        print("  site: no schedule; run fetch_nflverse.py --seasons <year>")
        return None
    season = sw[0] if sw else int(sched.season.max())
    live_week = sw[1] if sw else None
    reg = sched[(sched.season == season) & (sched.game_type == "REG")]

    # live predictions: every predictions file for the upcoming week, newest file wins per (player, stat)
    preds = []
    for f in sorted(glob.glob("data/predictions/predictions_*.csv"), key=os.path.getmtime):
        d = pd.read_csv(f)
        if "week" in d and "season" in d:
            d = d[(d.season == season) & (d.week == live_week)]
        if len(d):
            d["src_file"], d["src_mtime"] = os.path.basename(f), os.path.getmtime(f)
            preds.append(d)
    # newest file wins per (player, stat); keep every site's line from it
    pr = newest_per_prop(pd.concat(preds, ignore_index=True), ["player", "stat"]) if preds else pd.DataFrame()
    bt, bt_file = _backtest_props(season)
    inj = load_injuries(args.nfl, [season]) if not getattr(args, "no_injuries", False) else pd.DataFrame()
    et = ZoneInfo("America/New_York")
    pbw = _pbp_weather(args.nfl, season)

    weeks = []
    for week in sorted(reg.week.unique()):
        rows = reg[reg.week == week]
        if live_week is not None and week == live_week:
            weeks.append(_site_week(rows, season, week, "live", pr, inj, args, et))
        elif live_week is None or week < live_week:
            wb = bt[bt.week == week] if len(bt) else bt
            weeks.append(_site_week(rows, season, week, "backtest", wb, inj, args, et, pbw))
        else:
            weeks.append(_site_week(rows, season, week, "future", pd.DataFrame(), pd.DataFrame(), args, et))
    data = {"season": int(season), "live_week": int(live_week) if live_week else None,
            "generated": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
            "files": sorted(pr.src_file.unique().tolist()) if len(pr) else [], "backtest_file": bt_file,
            "weeks": weeks}
    os.makedirs(SITE_DIR, exist_ok=True)
    out = os.path.join(SITE_DIR, "data.js")
    with open(out, "w") as fh:
        fh.write("// Written by: python3 sim.py site  (also after sim.py predict, grade and backtest). Don't edit by hand.\n")
        fh.write("window.ODDS_DATA = " + json.dumps(data, separators=(",", ":"), default=str) + ";\n")
    n_live = sum(1 for w in weeks if w["kind"] == "live" for g in w["games"] if g["props"])
    n_bt = sum(1 for w in weeks if w["kind"] == "backtest" and any(g["props"] for g in w["games"]))
    print(f"Site data -> {out}  ({len(weeks)} weeks; {n_bt} graded backtest weeks; {n_live} live games with predictions)")
    if not len(bt) and live_week and live_week > 1:
        print(f"  (past weeks have no graded picks yet: python3 sim.py backtest --seasons {season})")
    if getattr(args, "open", False):
        import webbrowser
        webbrowser.open("file://" + os.path.abspath(os.path.join(SITE_DIR, "index.html")))
    elif not quiet:
        print(f"Open the map: open {os.path.join(SITE_DIR, 'index.html')}")
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backtest"); b.add_argument("--seasons", nargs="+", type=int, default=[2024, 2025])
    b.add_argument("--min-week", type=int, default=1); b.add_argument("--out")
    b.set_defaults(n_sims=3000)
    b.add_argument("--weather", choices=["on", "off"], default="on")
    b.add_argument("--lines", choices=["espn", "proxy"], default="espn",
                   help="espn (default): grade against real sportsbook closing lines (fetch_espn_lines.py --sport nfl); "
                        "proxy: stand-in lines (median of last 8 games; TDs 0.5/1.5), which inflate hit rates")
    b.add_argument("--actives", choices=["actual", "report", "recent"], default="report",
                   help="actual = players who really played (clean calibration test); "
                        "report = last 2 games minus Out/Doubtful on the injury report (what you know pregame)")
    p = sub.add_parser("predict"); p.add_argument("--props", default="data/lines/nfl/latest_props.csv")
    p.add_argument("--out", help='comma-separated players who are out, e.g. "Puka Nacua, Kyren Williams"')
    p.add_argument("--play", help="comma-separated players to keep even though the injury report lists them Out/Doubtful")
    p.add_argument("--no-weather", action="store_true", help="skip the weather forecast")
    p.add_argument("--no-calibration", action="store_true", help="show raw sim probabilities")
    p.add_argument("--include-started", action="store_true",
                   help="also predict games that already kicked off (their lines are in-game lines)")
    p.add_argument("--team", nargs="+", help="only games involving these teams (nflverse codes), e.g. --team SF")
    p.add_argument("--no-injuries", action="store_true", help="ignore the nflverse injury report")
    p.add_argument("--no-market", action="store_true", help="don't pull DraftKings lines from ESPN")
    g = sub.add_parser("grade"); g.add_argument("--pred", required=True); g.add_argument("--week", type=int)
    w = sub.add_parser("site", help="rebuild site/data.js for the map from the schedule and saved predictions")
    w.add_argument("--open", action="store_true", help="open the map in your browser afterwards")
    w.add_argument("--no-weather", action="store_true", help="skip forecasts for games without predictions")
    w.add_argument("--no-injuries", action="store_true")
    for s in (b, p, g, w):
        s.add_argument("--nfl", default=NFL_DIR); s.add_argument("--seed", type=int, default=7)
        s.add_argument("--n-sims", type=int, default=s.get_default("n_sims") or N_SIMS)
    args = ap.parse_args()
    {"backtest": backtest, "predict": predict, "grade": grade, "site": export_site}[args.cmd](args)


if __name__ == "__main__":
    main()
