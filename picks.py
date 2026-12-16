"""Rank player props by expected edge: the sims' probabilities against PrizePicks payouts and DraftKings odds.

Reads the predictions that `nba_sim.py predict` and `sim.py predict` already write (no new simulation), plus the
props files they came from (for sportsbook prices). Nothing here changes the other scripts or their files.

Usage:
  python3 picks.py                         # every upcoming NBA + NFL prop, PrizePicks and DraftKings, best first
  python3 picks.py --sport nba --top 15
  python3 picks.py --format power2         # rank PrizePicks legs against a 2-pick Power Play instead of 6-pick Flex
  python3 picks.py --shrink 1              # trust the sim fully (default 0.35: 35% sim, 65% market)
  python3 picks.py --center                # cancel the sim's slate-wide lean to unders (check it with calibrate)
  python3 picks.py calibrate               # after grading real-line picks: how much to trust the sim

DraftKings Sportsbook prices: pull them with the existing fetcher, then predict on that file, e.g.
  python3 fetch_odds_api_nba.py --bookmakers prizepicks draftkings --out data/nba_odds_props.csv
  python3 nba_sim.py predict --props data/nba_odds_props.csv
  python3 picks.py --sport nba
(DraftKings is in The Odds API's "us" region, so adding it doubles the credits per game.)

How a pick is scored
  PrizePicks: every leg in a slip pays the same, so a leg is worth playing when its chance of hitting beats the
    break-even rate of the slip type (e.g. 6-pick Flex ~54.2%). Edge = p - break-even.
  DraftKings Sportsbook: break-even is the implied probability of the price you bet (vig included).
    Edge = p - break-even; EV = expected profit per $1. Kelly stake is shown at quarter-Kelly, capped at 2%.
  p is the sim's probability pulled toward the market by --shrink: toward 50% for PrizePicks (its lines sit near
    the median) and toward the no-vig price for DraftKings. 0.35 is a starting guess, not a fitted number:
    run `picks.py calibrate` once you've graded a few hundred real-line picks.
"""
import argparse, datetime as dt, glob, json, math, os, re, sys, unicodedata

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from book_lines import DFS_BOOKS   # one list of pick'em sites for the sims, the map and this script

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data")

# PrizePicks base payouts (prizepicks.com/help-center/payouts, checked 2026-12-16). Your slip screen can differ:
# same-game legs, demons/goblins and promos change the rate. {legs: {number correct: multiplier}}
PP_PAYOUTS = {
    "power2": {2: 3}, "power3": {3: 6}, "power4": {4: 10}, "power5": {5: 20}, "power6": {6: 37.5},
    "flex3": {3: 3, 2: 1}, "flex4": {4: 6, 3: 1.5}, "flex5": {5: 10, 4: 2, 3: 0.4}, "flex6": {6: 25, 5: 2, 4: 0.4},
}
LABEL = {"prizepicks": "PrizePicks", "pick6": "DK Pick6", "draftkings": "DraftKings", "fanduel": "FanDuel", "fliff": "Fliff"}
STAT_LABEL = {"pts": "Points", "reb": "Rebounds", "ast": "Assists", "fg3m": "3PM", "pra": "PRA", "pr": "Pts+Reb",
              "pa": "Pts+Ast", "ra": "Reb+Ast", "pass_yds": "Pass Yds", "rush_yds": "Rush Yds", "rec_yds": "Rec Yds",
              "receptions": "Receptions", "pass_tds": "Pass TDs", "rush_tds": "Rush TDs", "rec_tds": "Rec TDs",
              "rush_rec_tds": "Rush+Rec TDs", "anytime_td": "Anytime TD", "rec_long": "Long Rec", "rush_long": "Long Rush"}
# props-file market/stat name -> sim stat (same maps as nba_sim.py and sim.py)
MARKET_TO_STAT = {
    "player_points": "pts", "player_rebounds": "reb", "player_assists": "ast", "player_threes": "fg3m",
    "player_points_rebounds_assists": "pra", "player_points_rebounds": "pr", "player_points_assists": "pa",
    "player_rebounds_assists": "ra",
    "player_pass_yds": "pass_yds", "player_rush_yds": "rush_yds", "player_reception_yds": "rec_yds",
    "player_rec_yds": "rec_yds", "player_receptions": "receptions", "player_pass_tds": "pass_tds",
    "player_rush_tds": "rush_tds", "player_reception_tds": "rec_tds", "player_rush_reception_tds": "rush_rec_tds",
    "player_anytime_td": "anytime_td", "player_reception_longest": "rec_long", "player_rush_longest": "rush_long",
}
SPORTS = {"nba": "nba_predictions", "nfl": "predictions"}


# ---------------------------------------------------------------- math

def slip_ev(ps, table):
    """Expected return per $1 of a pick'em slip: exact, legs independent (Poisson binomial)."""
    dist = [1.0]
    for p in ps:
        nxt = [0.0] * (len(dist) + 1)
        for k, q in enumerate(dist):
            nxt[k] += q * (1 - p); nxt[k + 1] += q * p
        dist = nxt
    return sum(dist[k] * m for k, m in table.items() if k < len(dist)), sum(dist[k] for k in table if k < len(dist))


def breakeven(table):
    """Per-leg hit rate where the slip breaks even, all legs equal."""
    n = max(table)
    lo, hi = 0.3, 0.9
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if slip_ev([mid] * n, table)[0] < 1 else (lo, mid)
    return (lo + hi) / 2


def implied(price):
    price = float(price)
    return -price / (-price + 100) if price < 0 else 100 / (price + 100)


def decimal(price):
    price = float(price)
    return 1 + (100 / -price if price < 0 else price / 100)


def norm(s):
    s = unicodedata.normalize("NFKD", str(s)).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z ]", " ", s)
    s = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b", "", s)
    return re.sub(r"\s+", " ", s).strip()


# ---------------------------------------------------------------- loading

def load_predictions(sport, include_started=False):
    files = sorted(glob.glob(os.path.join(DATA, SPORTS[sport], "predictions_*.csv")))
    frames = []
    for f in files:
        d = pd.read_csv(f)
        if not len(d):
            continue
        d["src"], d["src_mtime"] = os.path.basename(f), os.path.getmtime(f)
        frames.append(d)
    if not frames:
        return pd.DataFrame()
    pr = pd.concat(frames, ignore_index=True)
    pr["start"] = pd.to_datetime(pr.start_time, utc=True, errors="coerce")
    if not include_started:
        pr = pr[pr.start > pd.Timestamp.now(tz="UTC")]
    # newest file wins for each (player, stat, line)
    pr = pr.sort_values("src_mtime").drop_duplicates(["player", "stat", "line"], keep="last")
    pr["sport"] = sport.upper()
    return pr


def load_prices():
    """(player, stat, line, book, side) -> American price, from every props file in data/."""
    look = {}
    files = [f for f in glob.glob(os.path.join(DATA, "*.csv")) if "props" in os.path.basename(f)]
    for f in sorted(files, key=os.path.getmtime):   # newer files overwrite older
        try:
            d = pd.read_csv(f)
        except Exception:
            continue
        if not {"player_name", "line_score", "side", "price", "bookmaker"} <= set(d.columns):
            continue
        key = d.get("market", d.get("stat_type")).astype(str).str.lower()
        d["stat"] = key.map(MARKET_TO_STAT)
        d = d[d.stat.notna() & d.price.notna() & ~d.bookmaker.isin(DFS_BOOKS)]
        for r in d.itertuples():
            look[(norm(r.player_name), r.stat, float(r.line_score), r.bookmaker, str(r.side).lower())] = float(r.price)
    return look


def books_of(v):
    if isinstance(v, str) and v.startswith("["):
        try:
            return json.loads(v)
        except ValueError:
            pass
    return [{"book": "prizepicks"}]


# ---------------------------------------------------------------- ranking

def center(pr):
    """Remove the slate-wide over/under lean per sport and stat, so picks rank on relative value only."""
    pr = pr.copy()
    tot = pr.p_over + pr.p_under
    po = pr.p_over / tot
    shift = po.groupby([pr.sport, pr.stat]).transform("mean") - 0.5
    po = (po - shift).clip(0.01, 0.99)
    pr["p_over"], pr["p_under"] = po * tot, (1 - po) * tot
    return pr


def score(pr, prices, args):
    if args.center:
        pr = center(pr)
    pp_be = breakeven(PP_PAYOUTS[args.format])
    rows = []
    for r in pr.itertuples():
        po, pu, push = float(r.p_over), float(r.p_under), float(getattr(r, "p_push", 0) or 0)
        q = str(getattr(r, "questionable", "") or "")
        q = "" if q in ("nan", "False", "0", "0.0") else "Q"
        # predictions from nba_sim.py with DraftKings pricing are already calibrated against real lines: no extra shrink
        priced = str(getattr(r, "priced", "") or "")
        sh = 1.0 if priced in ("DraftKings+sim", "sim only") else args.shrink
        dk = getattr(r, "dk_line", float("nan"))
        dk = float(dk) if dk == dk and dk is not None else None
        note = ("no DK line" if priced == "sim only" else
                f"DK at {dk:g}: confirm this line is still up" if dk is not None and abs(float(r.line) - dk) >= 1.5 else "")
        for b in books_of(getattr(r, "books", None)):
            book = b["book"]
            if book == "prizepicks" or (book == "pick6" and args.pick6_breakeven):
                # pick'em: a push voids the leg, so use the chance of hitting given it isn't a push
                for side, p in (("OVER", po), ("UNDER", pu)):
                    raw = p / max(po + pu, 1e-9)
                    adj = 0.5 + sh * (raw - 0.5)
                    be = pp_be if book == "prizepicks" else args.pick6_breakeven
                    rows.append(dict(sport=r.sport, player=r.player, team=r.team, opp=r.opp, stat=r.stat,
                                     line=r.line, side=side, book=LABEL.get(book, book), price="", p_sim=raw, anchor=0.5,
                                     p=adj, breakeven=be, edge=adj - be, ev=None, kelly=None, q=q,
                                     sim_mean=r.sim_mean, start=r.start, src=r.src, note=note))
            elif book not in DFS_BOOKS:
                k = (norm(r.player), r.stat, float(r.line), book)
                po_px, pu_px = prices.get(k + ("over",)), prices.get(k + ("under",))
                fair_o = fair_u = None
                if po_px is not None and pu_px is not None:
                    io, iu = implied(po_px), implied(pu_px)
                    fair_o, fair_u = io / (io + iu), iu / (io + iu)
                for side, p, px, fair in (("OVER", po, po_px, fair_o), ("UNDER", pu, pu_px, fair_u)):
                    if px is None:
                        continue
                    lose = max(1 - p - push, 0)
                    raw_c = p / max(p + lose, 1e-9)                       # chance of winning, given no push
                    anchor = fair if fair is not None else implied(px)
                    adj_c = anchor + sh * (raw_c - anchor)
                    p_win, p_lose = adj_c * (1 - push), (1 - adj_c) * (1 - push)
                    dec = decimal(px)
                    be = implied(px)
                    ev = p_win * (dec - 1) - p_lose
                    kelly = max((adj_c * (dec - 1) - (1 - adj_c)) / (dec - 1), 0) / 4
                    rows.append(dict(sport=r.sport, player=r.player, team=r.team, opp=r.opp, stat=r.stat,
                                     line=r.line, side=side, book=LABEL.get(book, book), price=f"{int(px):+d}",
                                     p_sim=raw_c, anchor=anchor, p=adj_c, breakeven=be, edge=adj_c - be, ev=ev,
                                     kelly=min(kelly, 0.02), q=q, sim_mean=r.sim_mean, start=r.start, src=r.src, note=note))
    out = pd.DataFrame(rows)
    if not len(out):
        return out, pp_be
    # a model that disagrees hugely with a posted line is usually missing news (minutes, injury), not finding value
    old_style = out.note == ""
    out["check"] = np.where(out.note != "", out.note,
                            np.where(((out.p_sim - out.anchor).abs() > 0.25) & old_style & (args.shrink < 1), "check news", ""))
    return out.sort_values(["edge", "p"], ascending=False), pp_be


def build_slips(cands, n_max=6):
    """Best PrizePicks slip of each size from the top legs: one leg per player, 2+ teams, at most 2 per game."""
    legs, per_game, players = [], {}, set()
    for r in cands.itertuples():
        g = tuple(sorted((r.team, r.opp)))
        if r.player in players or per_game.get(g, 0) >= 2:
            continue
        legs.append(r); players.add(r.player); per_game[g] = per_game.get(g, 0) + 1
        if len(legs) == n_max:
            break
    slips = []
    for name, table in PP_PAYOUTS.items():
        n = max(table)
        use = legs[:n]
        if len(use) < n or len({r.team for r in use}) < 2:
            continue
        ev, p_cash = slip_ev([r.p for r in use], table)
        slips.append(dict(slip=name, legs=use, ev=ev - 1, p_cash=p_cash))
    return sorted(slips, key=lambda s: -s["ev"])


def fmt_pick(r):
    st = STAT_LABEL.get(r.stat, r.stat)
    return f"{r.player} ({r.team}) {r.side.title()} {r.line:g} {st}"


def cmd_rank(args):
    prices = load_prices()
    frames = []
    for sport in (["nba", "nfl"] if args.sport == "all" else [args.sport]):
        p = load_predictions(sport, args.include_started)
        if len(p):
            frames.append(p)
    if not frames:
        sys.exit("No upcoming predictions. Run `nba_sim.py predict` / `sim.py predict` first (after fetching lines).")
    pr = pd.concat(frames, ignore_index=True)
    newest = dt.datetime.fromtimestamp(pr.src_mtime.max())
    age_h = (dt.datetime.now() - newest).total_seconds() / 3600
    out, pp_be = score(pr, prices, args)
    if not len(out):
        sys.exit("Predictions found, but none on PrizePicks or a sportsbook with prices.")

    print(f"\nPredictions: {pr.src.nunique()} file(s), newest {newest:%a %b %d %I:%M %p}"
          + (f"  ** {age_h:.0f} hours old: re-run the injury fetch and predict before betting **" if age_h > 6 else ""))
    if "priced" in pr and pr.priced.notna().any():
        print("NBA probabilities come priced off DraftKings' lines (nba_sim.py predict); --shrink only applies to older files and NFL.")
    print(f"Trust in sim (--shrink): {args.shrink:g}.  PrizePicks break-even per leg:  "
          + "  ".join(f"{k} {breakeven(v):.1%}" for k, v in PP_PAYOUTS.items()))

    # best side only, one row per (player, stat, line, book)
    best = out.drop_duplicates(["player", "stat", "line", "book"], keep="first")
    plus = best[best.edge > args.min_edge]
    if not args.keep_q:
        plus = plus[plus.q != "Q"]
    if not args.all_legs:
        # one prop per player per site: his strongest. A player's props hit or miss together (same-direction legs
        # correlate +0.13 to +0.49 against real lines), and his best prop hit more often than his others in all three
        # seasons tested (2024-25: 62.9% vs 60.0%; 2025-26: 60.8% vs 60.2%; 2026-27: 61.0% vs 58.7%, at 57.7%+).
        plus = plus.sort_values(["edge", "p"], ascending=False).drop_duplicates(["player", "book"], keep="first")
    print(f"\n{len(plus)} of {len(best)} props beat break-even by more than {args.min_edge:.0%} "
          f"(PrizePicks vs {args.format}; DraftKings vs its price).\n")

    pp = plus[plus.book == "PrizePicks"].head(args.top)
    if len(pp):
        print(f"PRIZEPICKS  (break-even {pp_be:.1%} for {args.format})")
        print(f"  {'#':>2}  {'pick':<44}{'sim':>6}{'used':>6}{'edge':>7}  {'sim avg':>7}  note")
        for i, r in enumerate(pp.itertuples(), 1):
            print(f"  {i:>2}  {fmt_pick(r):<44}{r.p_sim:>6.0%}{r.p:>6.0%}{r.edge:>+7.1%}  {r.sim_mean:>7}  {r.sport} {r.check}")
    sb = plus[~plus.book.isin(["PrizePicks", "DK Pick6"])].head(args.top)
    if len(sb):
        print("\nSPORTSBOOK")
        print(f"  {'#':>2}  {'pick':<44}{'book':<11}{'price':>6}{'used':>6}{'b/e':>6}{'EV/$1':>7}{'stake':>7}  note")
        for i, r in enumerate(sb.itertuples(), 1):
            print(f"  {i:>2}  {fmt_pick(r):<44}{r.book:<11}{r.price:>6}{r.p:>6.0%}{r.breakeven:>6.0%}"
                  f"{r.ev:>+7.1%}{r.kelly:>6.1%}  {r.sport} {r.check}")
    elif not any(b not in DFS_BOOKS for b in {k[3] for k in prices}):
        print("\n(No DraftKings Sportsbook prices in data/ yet. See the top of this file for the one-line fetch.)")
    p6 = plus[plus.book == "DK Pick6"].head(args.top)
    if len(p6):
        print("\nDK PICK6")
        for i, r in enumerate(p6.itertuples(), 1):
            print(f"  {i:>2}  {fmt_pick(r):<44}{r.p:>6.0%}{r.edge:>+7.1%}  {r.sport} {r.check}")

    slips = [s for s in build_slips(plus[(plus.book == "PrizePicks") & (plus.check == "")]) if s["ev"] > 0]
    if slips:
        print("\nSUGGESTED PRIZEPICKS SLIPS  (legs assumed independent; check the payout PrizePicks shows you)")
        for s in slips[:3]:
            print(f"  {s['slip']:<7} EV {s['ev']:+.1%} per $1, cashes {s['p_cash']:.0%} of the time: "
                  + "; ".join(fmt_pick(r) for r in s["legs"]))

    os.makedirs(os.path.join(DATA, "picks"), exist_ok=True)
    f = os.path.join(DATA, "picks", f"picks_{args.sport}_{dt.datetime.now():%Y-%m-%d_%H%M}.csv")
    best.drop(columns=["src"]).to_csv(f, index=False)
    print(f"\nAll {len(best)} scored props -> {os.path.relpath(f, HERE)}")
    print("These are estimates, not guarantees. Bet only what you can afford to lose, and grade every pick.")


def cmd_calibrate(args):
    """Fit --shrink on graded predictions against real lines (files written by predict, graded by grade)."""
    frames = []
    for sport, sub in SPORTS.items():
        for f in glob.glob(os.path.join(DATA, sub, "predictions_*.csv")):
            d = pd.read_csv(f)
            if "result" in d:
                d = d[d.result.isin(["HIT", "miss"])]
                frames.append(d.assign(sport=sport))
    g = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    if not len(g):
        sys.exit("No graded real-line picks yet. After games: `nba_sim.py grade --pred <file>` (or sim.py grade).")
    p = g[["p_over", "p_under"]].max(axis=1) / (g.p_over + g.p_under)
    y = (g.result == "HIT").astype(float)
    print(f"{len(g)} graded picks against real lines; hit {y.mean():.1%}, sim said {p.mean():.1%} on average.")
    best = None
    for k in [i / 20 for i in range(0, 21)]:
        q = (0.5 + k * (p - 0.5)).clip(0.01, 0.99)
        ll = -(y * q.map(math.log) + (1 - y) * (1 - q).map(math.log)).mean()
        print(f"  shrink {k:4.2f}: log loss {ll:.4f}")
        if best is None or ll < best[1]:
            best = (k, ll)
    under = g.pick == "UNDER"
    for name, m in (("UNDER", under), ("OVER", ~under)):
        if m.sum():
            print(f"  {name} picks: {m.sum():>4}, hit {y[m].mean():.1%}, sim said {p[m].mean():.1%}")
    print(f"\nBest --shrink: {best[0]:.2f}" + ("  (fewer than 300 picks: treat as noisy)" if len(g) < 300 else ""))
    for lo, hi in [(.5, .55), (.55, .6), (.6, .65), (.65, .7), (.7, 1.01)]:
        m = (p >= lo) & (p < hi)
        if m.sum():
            print(f"  sim {lo:.0%}-{min(hi, 1):.0%}: {m.sum():>4} picks, hit {y[m].mean():.1%}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", nargs="?", default="rank", choices=["rank", "calibrate"])
    ap.add_argument("--sport", default="all", choices=["all", "nba", "nfl"])
    ap.add_argument("--format", default="flex6", choices=list(PP_PAYOUTS), help="PrizePicks slip to rank legs against")
    ap.add_argument("--center", action="store_true",
                    help="cancel the sim's overall lean to unders/overs on this slate (see calibrate's over/under split)")
    ap.add_argument("--shrink", type=float, default=0.35, help="1 = trust the sim fully, 0 = trust the line fully")
    ap.add_argument("--min-edge", type=float, default=0.0, help="only show picks beating break-even by this much")
    ap.add_argument("--top", type=int, default=20)
    ap.add_argument("--keep-q", action="store_true", help="keep questionable players")
    ap.add_argument("--all-legs", action="store_true",
                    help="list every prop that beats break-even, not just each player's strongest one")
    ap.add_argument("--pick6-breakeven", type=float, help="per-leg break-even for your Pick6 slip, e.g. 0.55")
    ap.add_argument("--include-started", action="store_true", help="also games that already started")
    args = ap.parse_args()
    cmd_calibrate(args) if args.cmd == "calibrate" else cmd_rank(args)


if __name__ == "__main__":
    main()
