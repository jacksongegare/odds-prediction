"""Experiment: a plain team-rating NBA model against game lines (the fair comparison to the props sim).

Same idea as exp_game_lines_nfl.py: before each game day, each team gets an offense and a defense rating from
points scored and allowed (opponent-adjusted, home edge fit from the data, recent games count more), and
predicted score = league average + offense + opponent defense +/- half the home edge. No future data is used.

Usage:  python3 exp_game_lines_nba_team.py [--half-life 40] [--ridge 5]
Output: data/exp_game_lines_nba_team.csv, graded by exp_game_lines_report.py
"""
import argparse
from math import erf, sqrt
import numpy as np
import pandas as pd

import nba_sim as M


def ncdf(x):
    return 0.5 * (1 + erf(x / sqrt(2)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seasons", nargs="+", type=int, default=[2025, 2026, 2027])
    ap.add_argument("--half-life", type=float, default=40.0, help="days")
    ap.add_argument("--ridge", type=float, default=5.0)
    ap.add_argument("--margin-sd", type=float, default=13.0)
    ap.add_argument("--total-sd", type=float, default=18.5)
    ap.add_argument("--out", default="data/exp_game_lines_nba_team.csv")
    args = ap.parse_args()
    D = M.load_data(M.NBA_DIR, sorted(set(args.seasons) | {min(args.seasons) - 1}))
    tg = D["tg"]
    lines = pd.concat([pd.read_csv(f"data/nba/espn_game_lines_{s}.csv") for s in args.seasons]).set_index("game_id")
    teams = sorted(set(tg.team))
    ix = {t: i for i, t in enumerate(teams)}
    T = len(teams)
    ev = tg[tg.season.isin(args.seasons) & tg.game_id.isin(lines.index) & (tg.home == 1)]
    out = []
    for t_now, day in ev.groupby("t"):
        h = tg[(tg.t < t_now) & (tg.t >= t_now - 400)]
        w = 0.5 ** ((t_now - h.t.values) / args.half_life)
        n = len(h)
        X = np.zeros((n, 2 * T + 2))
        X[:, 0] = 1
        X[np.arange(n), 1 + h.team.map(ix).values] = 1
        X[np.arange(n), 1 + T + h.opp.map(ix).values] = 1
        X[:, -1] = np.where(h.home.values == 1, 0.5, -0.5)
        y = h.pts.values * 48 / h.mins.values          # per regulation game, so overtime doesn't inflate ratings
        lam = np.full(2 * T + 2, args.ridge); lam[0] = lam[-1] = 0
        beta = np.linalg.solve(X.T @ (X * w[:, None]) + np.diag(lam), X.T @ (w * y))
        mu, off, dfn, hfa = beta[0], beta[1:T + 1], beta[T + 1:2 * T + 1], beta[-1]
        for r in day.itertuples():
            hi, ai = ix[r.team], ix[r.opp]
            ph, pa = mu + off[hi] + dfn[ai] + hfa / 2, mu + off[ai] + dfn[hi] - hfa / 2
            L = lines.loc[r.game_id]
            m, tot = ph - pa, ph + pa
            out.append({"season": r.season, "game_id": r.game_id, "home": r.team, "away": r.opp,
                        "home_pts": r.pts, "away_pts": r.o_pts, "sim_home": ph, "sim_away": pa,
                        "sim_margin": m, "sim_total": tot,
                        "p_home_cover": ncdf((m + L.home_spread) / args.margin_sd),
                        "p_over": ncdf((tot - L.total) / args.total_sd), "p_home_win": ncdf(m / args.margin_sd),
                        **{c: L[c] for c in ["home_spread", "total", "home_ml", "away_ml", "home_spread_odds",
                                             "away_spread_odds", "over_odds", "under_odds"]}})
    o = pd.DataFrame(out)
    o.to_csv(args.out, index=False)
    print(f"{len(o)} games -> {args.out}")


if __name__ == "__main__":
    main()
