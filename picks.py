"""Rank player props by expected value against DraftKings prices.

Reads the predictions that `nba_sim.py predict` and `sim.py predict` write (no new simulation). Each prediction row
carries DraftKings' line and, for the NBA, its over/under prices. ESPN's feed has no NFL prop prices, so NFL props are
scored at an assumed -110 and marked "est. price" (pass TDs are skipped): check the real price in the DraftKings app before you bet.

Usage:
  python3 picks.py                      # every upcoming NBA + NFL prop, best EV first, one per player
  python3 picks.py --sport nfl --top 15
  python3 picks.py --min-ev 0.04        # only bets the model rates at +4% EV or better
  python3 picks.py --all-legs           # every positive-EV prop, not just each player's strongest

How a pick is scored
  p = the sim's chance of the side, already calibrated against real lines by predict (no extra shrink here).
  EV per $1 = p_win * (decimal price - 1) - p_lose. Kelly is quarter-Kelly, capped at 2% of bankroll.

Backtest (flat 1 unit, trained on two seasons, tested on the current one, 2026-12-18):
  NFL 2026: about +4% to +6% ROI at an assumed -110/-115.  NBA 2026-27: about -5% to -9% ROI at real DraftKings
  closing prices. NBA picks are listed anyway, by choice; treat them as unproven.
"""
import argparse, datetime as dt, glob, json, os

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")
SPORTS = {"nba": "nba_predictions", "nfl": "predictions"}
ASSUMED_PRICE = -110
STAT_LABEL = {"pts": "Points", "reb": "Rebounds", "ast": "Assists", "fg3m": "3PM", "pra": "PRA", "pr": "Pts+Reb",
              "pa": "Pts+Ast", "ra": "Reb+Ast", "pass_yds": "Pass Yds", "rush_yds": "Rush Yds", "rec_yds": "Rec Yds",
              "receptions": "Receptions", "pass_tds": "Pass TDs", "rush_tds": "Rush TDs", "rec_tds": "Rec TDs",
              "rush_rec_tds": "Rush+Rec TDs", "anytime_td": "Anytime TD", "rec_long": "Long Rec", "rush_long": "Long Rush"}


def implied(price):
    price = float(price)
    return -price / (-price + 100) if price < 0 else 100 / (price + 100)


def decimal(price):
    price = float(price)
    return 1 + (100 / -price if price < 0 else price / 100)


def dk_prices(v):
    """(over, under) American prices from a prediction row's `books` JSON, or (None, None)."""
    if isinstance(v, str) and v.startswith("["):
        try:
            for b in json.loads(v):
                if b.get("book") == "draftkings" and b.get("price_over") is not None and b.get("price_under") is not None:
                    return float(b["price_over"]), float(b["price_under"])
        except ValueError:
            pass
    return None, None


def load_predictions(sport, include_started=False):
    frames = []
    for f in sorted(glob.glob(os.path.join(DATA, SPORTS[sport], "predictions_*.csv"))):
        d = pd.read_csv(f)
        if len(d):
            d["src"], d["src_mtime"] = os.path.basename(f), os.path.getmtime(f)
            frames.append(d)
    if not frames:
        return pd.DataFrame()
    pr = pd.concat(frames, ignore_index=True)
    pr["start"] = pd.to_datetime(pr.start_time, utc=True, errors="coerce")
    if not include_started:
        pr = pr[pr.start > pd.Timestamp.now(tz="UTC")]
    pr = pr.sort_values("src_mtime").drop_duplicates(["player", "stat"], keep="last")   # newest run wins
    pr["sport"] = sport.upper()
    return pr


def score(pr):
    rows = []
    for r in pr.itertuples():
        po, pu, push = float(r.p_over), float(r.p_under), float(getattr(r, "p_push", 0) or 0)
        q = str(getattr(r, "questionable", "") or "")
        q = "" if q in ("nan", "False", "0", "0.0") else "Q"
        news = getattr(r, "news", "")
        news = news if isinstance(news, str) else ""
        px_o, px_u = dk_prices(getattr(r, "books", None))
        est = px_o is None
        if est:
            if r.stat == "pass_tds":
                continue   # pass TD lines are priced far from -110 (often -200 or worse): an assumed price is meaningless
            px_o = px_u = ASSUMED_PRICE
        for side, p, px in (("OVER", po, px_o), ("UNDER", pu, px_u)):
            lose = max(1 - p - push, 0)
            dec = decimal(px)
            ev = p * (dec - 1) - lose
            p_c = p / max(p + lose, 1e-9)
            kelly = max((p_c * (dec - 1) - (1 - p_c)) / (dec - 1), 0) / 4
            rows.append(dict(sport=r.sport, player=r.player, team=r.team, opp=r.opp, stat=r.stat, line=r.line,
                             side=side, price=f"{int(px):+d}", price_est=est, p=p_c, breakeven=implied(px),
                             ev=ev, kelly=min(kelly, 0.02), q=q, sim_mean=r.sim_mean, start=r.start, src=r.src,
                             news=news))
    out = pd.DataFrame(rows)
    return out.sort_values("ev", ascending=False) if len(out) else out


def cmd_rank(args):
    frames = [load_predictions(s, args.include_started) for s in (["nba", "nfl"] if args.sport == "all" else [args.sport])]
    frames = [f for f in frames if len(f)]
    if not frames:
        raise SystemExit("No upcoming predictions. Run nba_sim.py predict / sim.py predict first.")
    out = score(pd.concat(frames, ignore_index=True))
    if not args.keep_q:
        out = out[out.q == ""]
    out = out[out.ev > args.min_ev]
    # never both sides of a prop; by default one prop per player (a player's props hit or miss together)
    out = out.drop_duplicates(["player", "stat"])
    if not args.all_legs:
        out = out.drop_duplicates(["player"])
    print(f"{len(out)} props with EV above {args.min_ev:+.0%} (one per player{'' if not args.all_legs else ', all legs'}).")
    print("NFL prices are estimated at -110 (ESPN has none): check DraftKings before betting. NBA is unproven in "
          "backtests.\n")
    for r in out.head(args.top).itertuples():
        when = r.start.tz_convert("America/Chicago").strftime("%a %I:%M %p")
        px = r.price + (" est." if r.price_est else "")
        print(f"  {r.sport} {when}  {r.player} ({r.team}) {r.side.title()} {r.line:g} {STAT_LABEL.get(r.stat, r.stat):11s}"
              f"  {px:>9s}  p {r.p:.1%}  EV {r.ev:+.1%}  stake {r.kelly:.1%}")
    os.makedirs(os.path.join(DATA, "picks"), exist_ok=True)
    f = os.path.join(DATA, "picks", f"picks_{args.sport}_{dt.datetime.now():%Y-%m-%d_%H%M}.csv")
    out.drop(columns=["src"]).to_csv(f, index=False)
    print(f"\nSaved {f}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sport", default="all", choices=["all", "nba", "nfl"])
    ap.add_argument("--min-ev", type=float, default=0.0, help="only picks with EV per $1 above this, e.g. 0.04")
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--keep-q", action="store_true", help="keep questionable players")
    ap.add_argument("--all-legs", action="store_true", help="every positive-EV prop, not just each player's best")
    ap.add_argument("--include-started", action="store_true", help="also games that already started")
    cmd_rank(ap.parse_args())


if __name__ == "__main__":
    main()
