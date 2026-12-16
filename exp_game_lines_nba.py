"""Experiment: can the NBA props sim beat game lines (spread, total, moneyline)?

For every finished game it runs nba_sim's own player simulation for both teams (pregame ratings only, same active
roster rule as `nba_sim.py backtest`), adds the players' points into team scores, and compares the simulated
margin, total and win chance with ESPN's closing lines (fetch_espn_game_lines.py). nba_sim.py is imported, not changed.

Usage:  python3 exp_game_lines_nba.py --seasons 2025 2026 2027 [--n-sims 2000]
Output: data/exp_game_lines_nba.csv (one row per game) and a summary printed by exp_game_lines_report.py
"""
import argparse, os, sys, time
import numpy as np
import pandas as pd

import nba_sim as M


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seasons", nargs="+", type=int, default=[2025, 2026, 2027])
    ap.add_argument("--n-sims", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default="data/exp_game_lines_nba.csv")
    args = ap.parse_args()
    O = dict(M.OPTS)
    seasons = sorted(set(args.seasons) | {min(args.seasons) - 1})
    D = M.load_data(M.NBA_DIR, seasons)
    lines = pd.concat([pd.read_csv(f"data/nba/espn_game_lines_{s}.csv") for s in args.seasons])
    lines = lines.set_index("game_id")
    rng = np.random.default_rng(args.seed)
    pl, box, tg = D["pl"], D["box"], D["tg"]
    ev = box[box.season.isin(args.seasons) & box.game_id.isin(lines.index)]
    dates = sorted(ev.t.unique())
    rows, t0 = [], time.time()
    for i, t_now in enumerate(dates):
        R = M.build_ratings(D, t_now, O)
        bh = box[box.t < t_now]
        for gid, gb in ev[ev.t == t_now].groupby("game_id"):
            teams = gb.team.unique()
            if len(teams) != 2:
                continue
            pts, info = {}, {}
            for team in teams:
                opp = [x for x in teams if x != team][0]
                ids = gb[gb.team == team].pid.tolist()
                actives = [(p, M.play_prob(bh, team, p)) for p in ids if p in R["P"].index]
                home = int(gb[gb.team == team].home.iloc[0])
                prev = bh[bh.team == team].t.max()
                ctx = {"home": home, "b2b": bool(pd.notna(prev) and t_now - prev == 1),
                       "missing": M.missing_rotation(R, bh, team, set(ids))}
                sims = M.sim_team(rng, R, team, opp, actives, args.n_sims, O, ctx)
                pts[team] = sum(s["pts"] for s in sims.values()) if sims else None
                info[team] = home
            if any(v is None for v in pts.values()):
                continue
            h = [t for t in teams if info[t] == 1]
            if len(h) != 1:
                continue
            h = h[0]; a = [t for t in teams if t != h][0]
            act = tg[(tg.game_id == gid)].set_index("team").pts
            L = lines.loc[gid]
            hs, as_ = pts[h].astype(float), pts[a].astype(float)
            margin, total = hs - as_, hs + as_
            sp, tot = L.home_spread, L.total
            cov = margin + sp                      # home covers if > 0
            p_cov = (cov > 0).mean() / max(((cov > 0) | (cov < 0)).mean(), 1e-9)
            p_over = (total > tot).mean() / max(((total > tot) | (total < tot)).mean(), 1e-9)
            p_hw = (margin > 0).mean() + 0.5 * (margin == 0).mean()   # ties go to OT: split
            rows.append({"season": int(gb.season.iloc[0]), "game_id": gid, "date": gb.date.iloc[0].date().isoformat(),
                         "home": h, "away": a, "home_pts": act.get(h), "away_pts": act.get(a),
                         "sim_home": hs.mean(), "sim_away": as_.mean(), "sim_margin": margin.mean(), "sim_total": total.mean(),
                         "sim_margin_sd": margin.std(), "sim_total_sd": total.std(),
                         "p_home_cover": p_cov, "p_over": p_over, "p_home_win": p_hw,
                         **{c: L[c] for c in ["book", "home_spread", "total", "home_ml", "away_ml", "home_spread_odds",
                                              "away_spread_odds", "over_odds", "under_odds", "home_spread_open", "total_open"]}})
        if i % 50 == 0:
            print(f"  {i}/{len(dates)} days, {len(rows)} games, {time.time() - t0:.0f}s", flush=True)
    out = pd.DataFrame(rows)
    out.to_csv(args.out, index=False)
    print(f"{len(out)} games -> {args.out}")


if __name__ == "__main__":
    main()
