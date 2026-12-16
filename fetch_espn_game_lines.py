"""Free historical NBA game lines (spread, total, moneyline) from ESPN's public odds feed. Experiment helper.

Same feed as fetch_espn_lines.py (no key, no Odds API credits). For each finished game it saves the closing
(last pregame) and opening line from DraftKings, else ESPN BET, else the first pregame provider ESPN lists.

Usage:  python3 fetch_espn_game_lines.py --seasons 2025 2026 2027
Output: data/nba/espn_game_lines_<season>.csv   (home_spread is from the home team's side, e.g. -2.5)
"""
import argparse, json, os, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

BASE = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events/{g}/competitions/{g}/odds"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"}
PREFER = ["100", "58"]          # DraftKings, ESPN BET
LIVE = {"59"}                   # ESPN BET live odds: skip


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


def num(x):
    try:
        s = str(x).strip().lower()
        return 100.0 if s == "even" else float(s.replace("+", "")) if s not in ("", "none", "off") else None
    except (TypeError, ValueError):
        return None


def am(d, *path):
    for p in path:
        d = (d or {}).get(p)
    return num(d)


def fetch_game(g):
    d = get(BASE.format(g=g))
    if d is None:
        return None
    items = [i for i in d.get("items", []) if str((i.get("provider") or {}).get("id")) not in LIVE]
    if not items:
        return []
    items.sort(key=lambda i: PREFER.index(str(i["provider"]["id"])) if str(i["provider"]["id"]) in PREFER else 9)
    it = items[0]
    h, a = it.get("homeTeamOdds") or {}, it.get("awayTeamOdds") or {}
    spread = num(it.get("spread"))            # ESPN gives the home team's spread
    row = {"game_id": int(g), "book": (it.get("provider") or {}).get("name"),
           "home_spread": spread, "total": num(it.get("overUnder")),
           "home_ml": num(h.get("moneyLine")), "away_ml": num(a.get("moneyLine")),
           "home_spread_odds": num(h.get("spreadOdds")), "away_spread_odds": num(a.get("spreadOdds")),
           "over_odds": am(it, "close", "over", "american"), "under_odds": am(it, "close", "under", "american"),
           "home_spread_open": am(h, "open", "pointSpread", "american"),
           "total_open": am(it, "open", "total", "american"),
           "home_ml_open": am(h, "open", "moneyLine", "american"), "away_ml_open": am(a, "open", "moneyLine", "american")}
    if row["over_odds"] is None:
        row["over_odds"], row["under_odds"] = num(it.get("overOdds")), num(it.get("underOdds"))
    if row["total_open"] is None:
        row["total_open"] = am(it, "open", "total", "alternateDisplayValue")
    return [row]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--seasons", nargs="+", type=int, required=True)
    ap.add_argument("--nba", default="data/nba")
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()
    for s in args.seasons:
        sch = pd.read_parquet(os.path.join(args.nba, f"schedule_{s}.parquet"))
        sch = sch[sch.status_type_completed.astype(bool) & sch.season_type.isin([2, 5])]
        out = os.path.join(args.nba, f"espn_game_lines_{s}.csv")
        have = set(pd.read_csv(out).game_id.astype(str)) if os.path.exists(out) else set()
        todo = [str(g) for g in sch.game_id if str(g) not in have]
        print(f"{s}: {len(todo)} games to fetch", flush=True)
        rows = []
        with ThreadPoolExecutor(args.workers) as ex:
            for n, r in enumerate(ex.map(fetch_game, todo), 1):
                if r:
                    rows += r
                if n % 200 == 0:
                    print(f"  {n}/{len(todo)}", flush=True)
        if rows:
            pd.DataFrame(rows).to_csv(out, mode="a", header=not os.path.exists(out), index=False)
        L = pd.read_csv(out).drop_duplicates("game_id", keep="last")
        L.to_csv(out, index=False)
        print(f"{s}: {len(L)} games with lines -> {out}")


if __name__ == "__main__":
    main()
