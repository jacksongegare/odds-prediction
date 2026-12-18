"""Write web/public data for the phone site: every upcoming prop with the model's best side, priced against DraftKings.

Usage:  python3 export_web.py [--out public/data.json]
Reads the same predictions picks.py reads (data/nba_predictions, data/predictions). For each player and stat it keeps
only the side with the higher EV (never both sides). Props with negative EV are kept so the site can show them on
request; the site hides them by default.
"""
import argparse, datetime as dt, json, math, os

import pandas as pd

import picks

HERE = os.path.dirname(os.path.abspath(__file__))

# Flat 1-unit ROI backtest (train on the two previous seasons, test on the current one), see README.
BACKTEST = {
    "NFL": {"season": "2026", "roi": "+4% to +6%", "hit": "about 56%", "bets": "1,200-2,000",
            "note": "Prices assumed at -110/-115 (ESPN has no NFL prop prices)."},
    "NBA": {"season": "2026-27", "roi": "-5% to -9%", "hit": "about 53%", "bets": "500-1,600",
            "note": "At real DraftKings closing prices. The model has not beaten the vig."},
}


def clean(v):
    if v is None or (isinstance(v, float) and (math.isnan(v) or math.isinf(v))):
        return None
    return v


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(HERE, "public", "data.json"))
    args = ap.parse_args()

    frames = [picks.load_predictions(s) for s in ("nba", "nfl")]
    frames = [f for f in frames if len(f)]
    rows = []
    if frames:
        pr = pd.concat(frames, ignore_index=True)
        sc = picks.score(pr)
        if len(sc):
            sc = sc.sort_values("ev", ascending=False).drop_duplicates(["sport", "player", "stat"])
            for r in sc.itertuples():
                rows.append({
                    "sport": r.sport, "player": r.player, "team": r.team, "opp": r.opp,
                    "stat": picks.STAT_LABEL.get(r.stat, r.stat), "line": float(r.line), "side": r.side.title(),
                    "price": r.price, "priceEst": bool(r.price_est), "p": round(float(r.p), 4),
                    "breakeven": round(float(r.breakeven), 4), "ev": round(float(r.ev), 4),
                    "stake": round(float(r.kelly), 4), "q": r.q == "Q",
                    "proj": clean(round(float(r.sim_mean), 1)) if pd.notna(r.sim_mean) else None,
                    "start": r.start.isoformat().replace("+00:00", "Z"),
                    # the sim far from the posted line usually means news it doesn't know (minutes, injury)
                    "check": bool(r.news or (pd.notna(r.sim_mean) and float(r.line) >= 3
                                  and abs(float(r.sim_mean) - float(r.line)) / float(r.line) > 0.45)),
                    # e.g. the team's lead back has no DraftKings props (likely out; the sim still has him)
                    "news": r.news or None,
                })
    rows.sort(key=lambda x: -x["ev"])
    last = os.path.join(HERE, "data", "lines", ".last_refresh")
    lines_at = open(last).read().strip() if os.path.exists(last) else None
    out = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "linesPulled": lines_at,
           "picks": rows, "backtest": BACKTEST}
    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(out, f, separators=(",", ":"))
    print(f"{len(rows)} props ({sum(1 for r in rows if r['ev'] > 0)} with positive EV) -> {args.out}")


if __name__ == "__main__":
    main()
