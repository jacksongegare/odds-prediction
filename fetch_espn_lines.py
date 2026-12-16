"""Free historical NBA player prop lines from ESPN's public odds feed (no key, no Odds API credits).

ESPN's core API keeps the sportsbook player props it showed for each game:
  2024-25: ESPN BET, every game (main line with over and under prices, plus alternate lines)
  2025-26: ESPN BET for the first weeks only; DraftKings after that, without props
  2026-27: DraftKings main lines with both prices
Each prop has an opening and a closing (last pregame) line and price. These are real sportsbook lines, so
`nba_sim.py backtest --lines espn` can grade the sim against what the market actually posted instead of
stand-in lines. Unofficial feed: it can change or disappear without notice.

Usage:  python3 fetch_espn_lines.py --seasons 2025 2026 2027      (resumes where it left off; ~15 min a season)
        python3 fetch_espn_lines.py --sport nfl --seasons 2024 2025 2026   (-> data/nflverse/espn_lines_nfl.csv)
        python3 fetch_espn_lines.py --live                        (today's games: DraftKings lines right now)
        python3 fetch_espn_lines.py --live --date 2026-12-17
Output: data/nba/espn_lines_<season>.csv, or data/nba/espn_lines_live.csv for --live
(nba_sim.py predict reads the live file and prices every prop off DraftKings' line, not the sim alone.)
"""
import argparse, json, os, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

BASE = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events/{g}/competitions/{g}/odds"
NFL_BASE = "https://sports.core.api.espn.com/v2/sports/football/leagues/nfl/events/{g}/competitions/{g}/odds"
NFL_TYPES = {"Total Passing Yards (incl. overtime)": "pass_yds", "Total Rushing Yards (incl. overtime)": "rush_yds",
             "Total Receiving Yards (incl. overtime)": "rec_yds", "Total Receptions (incl. overtime)": "receptions",
             "Total Passing Touchdowns (incl. overtime)": "pass_tds",
             "Longest Reception (incl. overtime)": "rec_long", "Longest Rush (incl. overtime)": "rush_long",
             "Total Rushing Plus Receiving Yards (incl. overtime)": "rush_rec_yds",
             "Total Passing Attempts (incl. overtime)": "pass_att", "Total Pass Completions (incl. overtime)": "pass_cmp",
             "Total Carries (incl. overtime)": "carries"}
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"}
TYPES = {"Total Points": "pts", "Total Rebounds": "reb", "Total Assists": "ast", "Total 3-Point Field Goals": "fg3m",
         "Total Points, Rebounds, and Assists": "pra", "Total Points and Rebounds": "pr",
         "Total Points and Assists": "pa", "Total Assists and Rebounds": "ra"}
PROVIDERS = {"58": "espnbet", "100": "draftkings"}   # 59 = ESPN BET live (in-game) odds: skipped


def get(url, tries=3):
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return {}
            time.sleep(1 + 2 * k)
        except Exception:
            time.sleep(1 + 2 * k)
    return None


def _price(x):
    try:
        s = str(x).strip()
        return 100.0 if s.lower() == "even" else float(s)
    except (TypeError, ValueError):
        return None


def main_lines(items, types=None):
    """Main over/under line per (athlete, stat) from a provider's propBets items."""
    types = types or TYPES
    by = {}
    for i in items:
        stat = types.get((i.get("type") or {}).get("name"))
        ref = (i.get("athlete") or {}).get("$ref", "")
        if not stat or "/athletes/" not in ref:
            continue
        pid = int(ref.split("/athletes/")[1].split("?")[0])
        by.setdefault((pid, stat), []).append(i)
    rows = []
    for (pid, stat), xs in by.items():
        cur = [x for x in xs if isinstance(x.get("current"), dict)]
        over = [x for x in cur if "over" in x["current"]]
        under = [x for x in cur if "under" in x["current"]]
        if over and under:            # ESPN BET: sides are labeled
            o, u = over[0], under[0]
        else:                         # DraftKings: two entries at the same line, over listed first
            pair = [x for x in cur if "target" in x["current"]]
            if len(pair) != 2 or pair[0]["current"]["target"]["value"] != pair[1]["current"]["target"]["value"]:
                continue
            o, u = pair
        od, ud = o.get("odds", {}), u.get("odds", {})
        rows.append({
            "pid": pid, "stat": stat,
            "line": float(o["current"]["target"]["value"]),
            "over": _price((od.get("american") or {}).get("value")), "under": _price((ud.get("american") or {}).get("value")),
            "line_open": float(((o.get("open") or {}).get("target") or {}).get("value", "nan")),
            "over_open": _price((od.get("american") or {}).get("open")), "under_open": _price((ud.get("american") or {}).get("open")),
            "updated": o.get("lastUpdated", "")})
    return rows


def fetch_game(g, sport="nba"):
    base, types = (NFL_BASE, NFL_TYPES) if sport == "nfl" else (BASE, TYPES)
    d = get(base.format(g=g))
    if d is None:
        return None            # network trouble: retry on the next run
    out = []
    for it in d.get("items", []):
        pv = str((it.get("provider") or {}).get("id"))
        if pv not in PROVIDERS or "propBets" not in it:
            continue
        items, page = [], 1
        while True:
            pb = get(base.format(g=g) + f"/{pv}/propBets?limit=1000&page={page}")
            if pb is None:
                return None
            items += pb.get("items", [])
            if page >= int(pb.get("pageCount", 1) or 1):
                break
            page += 1
        for r in main_lines(items, types):
            r.update(game_id=int(g), book=PROVIDERS[pv])
            out.append(r)
    return out


SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={d}"


def fetch_live(args):
    """DraftKings lines for every game on a date (default: today, US Eastern) that hasn't started."""
    import datetime as dt
    from zoneinfo import ZoneInfo
    day = dt.date.fromisoformat(args.date) if args.date else dt.datetime.now(ZoneInfo("America/New_York")).date()
    sb = get(SCOREBOARD.format(d=day.strftime("%Y%m%d"))) or {}
    games = [(e["id"], e.get("name", ""), e["status"]["type"].get("state", "")) for e in sb.get("events", [])]
    todo = [g for g, _, st in games if st == "pre"]
    print(f"{day}: {len(games)} games, {len(todo)} not started yet", flush=True)
    rows = []
    with ThreadPoolExecutor(args.workers) as ex:
        for g, r in zip(todo, ex.map(fetch_game, todo)):
            rows += r or []
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    out = os.path.join(args.nba, "espn_lines_live.csv")
    L = pd.DataFrame(rows)
    if not len(L):
        print("No sportsbook props posted yet; try again closer to tip-off."); return
    L["pulled_at"], L["date"] = now, day.isoformat()
    L.to_csv(out, index=False)
    print(f"{len(L)} DraftKings props for {L.game_id.nunique()} games -> {out}")


def fetch_nfl(args):
    """NFL: every finished regular-season game in nflverse's games.csv (its `espn` column is ESPN's event id)."""
    g = pd.read_csv(os.path.join(args.nfl, "games.csv"))
    g = g[g.season.isin(args.seasons) & g.result.notna() & g.espn.notna()]
    out = os.path.join(args.nfl, "espn_lines_nfl.csv")
    done_f = out + ".done"
    done = set(open(done_f).read().split()) if os.path.exists(done_f) else set()
    todo = [(str(int(e)), gid) for e, gid in zip(g.espn, g.game_id) if str(int(e)) not in done]
    print(f"NFL {args.seasons}: {len(todo)} games to fetch", flush=True)
    with ThreadPoolExecutor(args.workers) as ex, open(done_f, "a") as df:
        for (e, gid), rows in zip(todo, ex.map(lambda t: fetch_game(t[0], "nfl"), todo)):
            if rows is None:
                continue
            if rows:
                d = pd.DataFrame(rows).assign(nfl_game_id=gid)
                d.to_csv(out, mode="a", header=not os.path.exists(out), index=False)
            df.write(e + "\n"); df.flush()
    L = pd.read_csv(out).drop_duplicates(["game_id", "pid", "stat", "book"], keep="last")
    L.to_csv(out, index=False)
    print(f"{len(L)} NFL props from {L.game_id.nunique()} games -> {out}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seasons", nargs="+", type=int)
    ap.add_argument("--live", action="store_true", help="today's games (or --date), before tip-off")
    ap.add_argument("--date", help="with --live: YYYY-MM-DD (US Eastern)")
    ap.add_argument("--sport", choices=["nba", "nfl"], default="nba")
    ap.add_argument("--nba", default="data/nba")
    ap.add_argument("--nfl", default="data/nflverse")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args()
    if args.live:
        return fetch_live(args)
    if not args.seasons:
        ap.error("--seasons or --live")
    if args.sport == "nfl":
        return fetch_nfl(args)
    for s in args.seasons:
        sf = os.path.join(args.nba, f"schedule_{s}.parquet")
        if not os.path.exists(sf):
            print(f"{s}: no schedule ({sf}); run fetch_nba.py --seasons {s}"); continue
        sch = pd.read_parquet(sf)
        sch = sch[sch.status_type_completed.astype(bool) & sch.season_type.isin([2, 5])]
        out = os.path.join(args.nba, f"espn_lines_{s}.csv")
        done_f = out + ".done"
        done = set(open(done_f).read().split()) if os.path.exists(done_f) else set()
        todo = [str(g) for g in sch.game_id if str(g) not in done]
        print(f"{s}: {len(todo)} games to fetch ({len(done)} done before)", flush=True)
        n = 0
        with ThreadPoolExecutor(args.workers) as ex, open(done_f, "a") as df:
            for g, rows in zip(todo, ex.map(fetch_game, todo)):
                if rows is None:
                    continue
                if rows:
                    pd.DataFrame(rows).to_csv(out, mode="a", header=not os.path.exists(out), index=False)
                df.write(g + "\n"); df.flush()
                n += 1
                if n % 100 == 0:
                    print(f"  {n}/{len(todo)}", flush=True)
        if os.path.exists(out):
            L = pd.read_csv(out).drop_duplicates(["game_id", "pid", "stat", "book"], keep="last")
            L.to_csv(out, index=False)
            print(f"{s}: {len(L)} props from {L.game_id.nunique()} games -> {out}")


if __name__ == "__main__":
    main()
