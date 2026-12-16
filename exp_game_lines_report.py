"""Grade the game-line experiments against closing lines.

Usage:  python3 exp_game_lines_report.py data/exp_game_lines_nba.csv [data/exp_game_lines_nfl.csv ...]

Spread and total: bet the side the model favors (optionally only when its chance clears a threshold), graded
against the closing line; pushes don't count. Break-even at -110 is 52.38%. ROI uses the posted price.
Moneyline: bet a side when the model's win chance beats the book's no-vig chance by the edge; ROI at the price.
"Info" is the slope from regressing (result - line) on (model - line): 0 means the model adds nothing to the line,
1 means the line should move all the way to the model.
"""
import sys
import numpy as np
import pandas as pd


def payout(odds):
    o = np.asarray(pd.to_numeric(odds, errors="coerce"), dtype=float)
    o = np.where(np.isfinite(o), o, -110.0)
    return np.where(o > 0, o / 100, 100 / np.abs(o))


def implied(o):
    o = np.asarray(pd.to_numeric(o, errors="coerce"), dtype=float)
    return np.where(o < 0, -o / (-o + 100), 100 / (o + 100))


def slope(x, y):
    x, y = np.asarray(x, float), np.asarray(y, float)
    m = np.isfinite(x) & np.isfinite(y)
    x, y = x[m], y[m]
    b = np.polyfit(x, y, 1)[0]
    res = y - np.polyval(np.polyfit(x, y, 1), x)
    se = np.sqrt(res.var() / ((x - x.mean()) ** 2).sum())
    return b, se


def side_bets(d, p, won_a, lost_a, odds_a, odds_b, thr):
    """p = model chance side A wins vs the line. Returns n, win rate, roi."""
    pick_a = p > 0.5
    conf = np.maximum(p, 1 - p)
    m = (conf >= thr) & ~(won_a == lost_a)          # drop pushes (both False)
    win = np.where(pick_a, won_a, lost_a)[m]
    pay = np.where(pick_a, payout(odds_a), payout(odds_b))[m]
    n = int(m.sum())
    if n == 0:
        return 0, np.nan, np.nan
    roi = (win * pay - (~win)).mean()
    return n, win.mean(), roi


def grade(path):
    d = pd.read_csv(path)
    d = d[d.home_pts.notna() & d.home_spread.notna() & d.total.notna()].copy()
    marg = d.home_pts - d.away_pts
    tot = d.home_pts + d.away_pts
    cov = marg + d.home_spread
    print(f"\n=== {path}: {len(d)} games, seasons {sorted(d.season.unique())}")
    # how good is each forecast on its own (mean abs error), model vs market
    print(f"Margin error (MAE): model {np.abs(marg - d.sim_margin).mean():.2f}  vs closing line {np.abs(marg + d.home_spread).mean():.2f}")
    print(f"Total  error (MAE): model {np.abs(tot - d.sim_total).mean():.2f}  vs closing line {np.abs(tot - d.total).mean():.2f}")
    b, se = slope(d.sim_margin + d.home_spread, cov)
    b2, se2 = slope(d.sim_total - d.total, tot - d.total)
    print(f"Info beyond the line: spread slope {b:+.3f} (se {se:.3f}), total slope {b2:+.3f} (se {se2:.3f})")
    for thr in [0.5, 0.55, 0.6]:
        n, wr, roi = side_bets(d, d.p_home_cover.values, (cov > 0).values, (cov < 0).values,
                               d.home_spread_odds, d.away_spread_odds, thr)
        n2, wr2, roi2 = side_bets(d, d.p_over.values, (tot > d.total).values, (tot < d.total).values,
                                  d.over_odds, d.under_odds, thr)
        print(f"  conf >= {thr:.2f}:  spread {n:5d} bets {wr:6.1%} ROI {roi:+6.1%}   |  total {n2:5d} bets {wr2:6.1%} ROI {roi2:+6.1%}"
              f"   (±{1.96 * np.sqrt(.25 / max(n, 1)):.1%} / ±{1.96 * np.sqrt(.25 / max(n2, 1)):.1%} noise)")
    # moneyline
    ph, pa = implied(d.home_ml), implied(d.away_ml)
    q = ph / (ph + pa)
    hw = (marg > 0).values
    ok = np.isfinite(q)
    print(f"Moneyline Brier: model {np.mean((d.p_home_win[ok] - hw[ok]) ** 2):.4f}  vs no-vig market {np.mean((q[ok] - hw[ok]) ** 2):.4f}")
    for e in [0.02, 0.05, 0.08]:
        edge = d.p_home_win.values - q
        bh, ba = ok & (edge > e), ok & (edge < -e)
        r = np.concatenate([np.where(hw[bh], payout(d.home_ml[bh]), -1), np.where(~hw[ba], payout(d.away_ml[ba]), -1)])
        print(f"  ML edge > {e:.0%}: {len(r):5d} bets, ROI {r.mean() if len(r) else np.nan:+6.1%}"
              f"  (dogs {int((bh & (q < .5)).sum() + (ba & (q > .5)).sum())})")
    print("By season (all spread / total picks):")
    for s, x in d.groupby("season"):
        m2, t2 = x.home_pts - x.away_pts, x.home_pts + x.away_pts
        c2 = m2 + x.home_spread
        n, wr, _ = side_bets(x, x.p_home_cover.values, (c2 > 0).values, (c2 < 0).values, x.home_spread_odds, x.away_spread_odds, .5)
        n2, wr2, _ = side_bets(x, x.p_over.values, (t2 > x.total).values, (t2 < x.total).values, x.over_odds, x.under_odds, .5)
        print(f"  {s}: spread {wr:6.1%} ({n})   total {wr2:6.1%} ({n2})")


if __name__ == "__main__":
    for p in sys.argv[1:]:
        grade(p)
