"""Experiment: could a team-level NFL model beat game lines (spread, total, moneyline)?

sim.py simulates player volume and yards, not team scores, so this builds the team-level piece in the same style:
before each week, every team gets an offense and a defense rating from its past games (points scored and allowed,
adjusted for the opponents faced and home field), with recent weeks counting more (sim.py's 8-week half-life and
10-week offseason gap). Predicted score for each side = league average + its offense + the opponent's defense +
home edge. Margin and total get normal spreads (13.5 and 13 points) to turn them into chances.

Graded against nflverse's closing lines (games.csv: spread_line, total_line, moneylines, with prices).
Nothing is fit on the graded games: every prediction uses only games before that week.

Usage:  python3 exp_game_lines_nfl.py [--start 2006] [--half-life 8] [--ridge 3]
Output: data/exp_game_lines_nfl.csv (one row per game)
"""
import argparse
import numpy as np
import pandas as pd
from math import erf, sqrt


def ncdf(x):
    return 0.5 * (1 + np.vectorize(erf)(np.asarray(x) / sqrt(2)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", type=int, default=2006, help="first graded season (the season before is warm-up)")
    ap.add_argument("--half-life", type=float, default=8.0)
    ap.add_argument("--gap", type=float, default=10.0)
    ap.add_argument("--ridge", type=float, default=3.0, help="pseudo-games pulling each rating toward 0")
    ap.add_argument("--margin-sd", type=float, default=13.5)
    ap.add_argument("--total-sd", type=float, default=13.0)
    ap.add_argument("--out", default="data/exp_game_lines_nfl.csv")
    args = ap.parse_args()

    g = pd.read_csv("data/nflverse/games.csv")
    g = g[g.result.notna() & (g.season >= args.start - 1)].copy()
    g = g.sort_values(["season", "week", "gameday"]).reset_index(drop=True)
    # one time axis in weeks, with an offseason gap
    g["tw"] = (g.season - g.season.min()) * (22 + args.gap) + g.week
    teams = sorted(set(g.home_team) | set(g.away_team))
    ix = {t: i for i, t in enumerate(teams)}
    T = len(teams)
    # two rows per game: points scored by `off` against `dfn`
    rows = []
    for r in g.itertuples():
        neutral = 1 if r.location == "Neutral" else 0
        rows.append((r.Index, r.tw, ix[r.home_team], ix[r.away_team], 0 if neutral else 1, r.home_score))
        rows.append((r.Index, r.tw, ix[r.away_team], ix[r.home_team], 0 if neutral else -1, r.away_score))
    tr = pd.DataFrame(rows, columns=["gi", "tw", "off", "dfn", "home", "pts"])

    out = []
    for (season, week), wk in g[g.season >= args.start].groupby(["season", "week"], sort=False):
        tw = wk.tw.iloc[0]
        h = tr[tr.tw < tw]
        w = 0.5 ** ((tw - h.tw.values) / args.half_life)
        keep = w > 0.01
        h, w = h[keep], w[keep]
        n = len(h)
        X = np.zeros((n, 2 * T + 2))
        X[:, 0] = 1.0
        X[np.arange(n), 1 + h.off.values] = 1.0
        X[np.arange(n), 1 + T + h.dfn.values] = 1.0
        X[:, -1] = h.home.values * 0.5          # coefficient = full home edge in margin terms / 2 per side
        lam = np.full(2 * T + 2, args.ridge)
        lam[0] = 0.0
        lam[-1] = 0.0
        A = X.T @ (X * w[:, None]) + np.diag(lam)
        b = X.T @ (w * h.pts.values)
        beta = np.linalg.solve(A, b)
        mu, off, dfn, hfa = beta[0], beta[1:T + 1], beta[T + 1:2 * T + 1], beta[-1]
        for r in wk.itertuples():
            hi, ai = ix[r.home_team], ix[r.away_team]
            hs = 0 if r.location == "Neutral" else 0.5
            ph = mu + off[hi] + dfn[ai] + hs * hfa
            pa = mu + off[ai] + dfn[hi] - hs * hfa
            margin, total = ph - pa, ph + pa
            out.append({"season": season, "week": week, "game_id": r.game_id, "home": r.home_team, "away": r.away_team,
                        "home_pts": r.home_score, "away_pts": r.away_score,
                        "sim_home": ph, "sim_away": pa, "sim_margin": margin, "sim_total": total, "hfa": hfa,
                        # nflverse spread_line: points the home team is favored by (+ = home favorite)
                        "home_spread": -r.spread_line, "total": r.total_line,
                        "p_home_cover": float(ncdf((margin - r.spread_line) / args.margin_sd)),
                        "p_over": float(ncdf((total - r.total_line) / args.total_sd)),
                        "p_home_win": float(ncdf(margin / args.margin_sd)),
                        "home_ml": r.home_moneyline, "away_ml": r.away_moneyline,
                        "home_spread_odds": r.home_spread_odds, "away_spread_odds": r.away_spread_odds,
                        "over_odds": r.over_odds, "under_odds": r.under_odds})
    o = pd.DataFrame(out)
    o.to_csv(args.out, index=False)
    print(f"{len(o)} games {o.season.min()}-{o.season.max()} -> {args.out}")


if __name__ == "__main__":
    main()
