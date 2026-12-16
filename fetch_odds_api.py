"""Pull NFL player-prop lines from The Odds API (every pick'em site: PrizePicks, Underdog, DraftKings Pick6, ParlayPlay, plus Fliff).

Key: put ODDS_API_KEY=... in a .env file next to this script (never commit/share it),
or export ODDS_API_KEY in your shell.

Usage:
  python3 fetch_odds_api.py --list                 # list upcoming games (free, no credits)
  python3 fetch_odds_api.py                        # all upcoming games, default markets
  python3 fetch_odds_api.py --max-events 1         # one game, to check cost
  python3 fetch_odds_api.py --team 49ers           # only games with a team matching "49ers" (or SF)
  python3 fetch_odds_api.py --bookmakers prizepicks --markets player_pass_yds player_rush_yds

Default markets: yards, receptions, pass TDs, rush+rec TDs, anytime TD, longest reception, longest rush.
Credit cost per game = (markets that come back) x (regions). Listing up to 10 bookmakers
counts as one region. The free plan has 500 credits/month.
"""
import argparse, csv, datetime as dt, json, os, sys, urllib.error, urllib.parse, urllib.request

BASE = "https://api.the-odds-api.com/v4/sports/americanfootball_nfl"
DEFAULT_MARKETS = ["player_pass_yds", "player_rush_yds", "player_reception_yds", "player_receptions",
                   "player_pass_tds", "player_rush_reception_tds", "player_anytime_td",
                   "player_reception_longest", "player_rush_longest"]
# Every pick'em site in The Odds API's us_dfs region. Up to 10 bookmakers count as one region, so pulling
# all of them costs the same credits as PrizePicks alone. dabble_us_dfs is on paid plans only: add it with --bookmakers.
# Fliff (us2 region, American odds instead of pick'em multipliers) rides in the same request: tested 2026-12-16,
# fliff + prizepicks on one NBA game cost 5 credits, the same as the DFS sites alone. Drop it with --bookmakers.
DEFAULT_BOOKS = ["prizepicks", "underdog", "pick6", "parlayplay", "fliff"]
STAT_NAMES = {
    "player_pass_yds": "Pass Yards", "player_pass_tds": "Pass TDs", "player_pass_attempts": "Pass Attempts",
    "player_pass_completions": "Pass Completions", "player_rush_yds": "Rush Yards",
    "player_rush_attempts": "Rush Attempts", "player_reception_yds": "Receiving Yards",
    "player_receptions": "Receptions", "player_rush_reception_yds": "Rush+Rec Yards",
    "player_pass_interceptions": "Interceptions", "player_rush_tds": "Rush TDs", "player_reception_tds": "Rec TDs",
    "player_rush_reception_tds": "Rush+Rec TDs", "player_anytime_td": "Anytime TD",
    "player_reception_longest": "Longest Reception", "player_rush_longest": "Longest Rush",
}

def load_key():
    if os.environ.get("ODDS_API_KEY"):
        return os.environ["ODDS_API_KEY"].strip()
    env = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if os.path.exists(env):
        for line in open(env):
            k, _, v = line.strip().partition("=")
            if k == "ODDS_API_KEY" and v:
                return v.strip().strip('"').strip("'")
    sys.exit("No API key. Add ODDS_API_KEY=yourkey to a .env file next to this script.")

def get(path, params):
    url = f"{BASE}{path}?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(url, timeout=30) as r:
            h = r.headers
            return json.load(r), (h.get("x-requests-last"), h.get("x-requests-remaining"))
    except urllib.error.HTTPError as e:
        sys.exit(f"Odds API returned HTTP {e.code}: {e.read().decode()[:300]}")
    except urllib.error.URLError as e:
        sys.exit(f"Could not reach The Odds API: {e.reason}")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--markets", nargs="+", default=DEFAULT_MARKETS)
    ap.add_argument("--bookmakers", nargs="+", default=DEFAULT_BOOKS)
    ap.add_argument("--max-events", type=int, default=None)
    ap.add_argument("--list", action="store_true", help="only list games (free)")
    ap.add_argument("--team", nargs="+", help='only games involving these teams, e.g. --team SF or --team 49ers Chargers')
    ap.add_argument("--out", default="data/odds_api_props.csv")
    args = ap.parse_args()
    key = load_key()

    events, (_, remaining) = get("/events", {"apiKey": key})
    print(f"{len(events)} upcoming games. Credits remaining: {remaining}")
    if args.list:
        for e in events:
            print(f"  {e['commence_time']}  {e['away_team']} @ {e['home_team']}")
        return
    if args.team:
        abbr = {"ARI": "Cardinals", "ATL": "Falcons", "BAL": "Ravens", "BUF": "Bills", "CAR": "Panthers", "CHI": "Bears",
                "CIN": "Bengals", "CLE": "Browns", "DAL": "Cowboys", "DEN": "Broncos", "DET": "Lions", "GB": "Packers",
                "HOU": "Texans", "IND": "Colts", "JAX": "Jaguars", "KC": "Chiefs", "LV": "Raiders", "LAC": "Chargers",
                "LA": "Rams", "LAR": "Rams", "MIA": "Dolphins", "MIN": "Vikings", "NE": "Patriots", "NO": "Saints",
                "NYG": "Giants", "NYJ": "Jets", "PHI": "Eagles", "PIT": "Steelers", "SF": "49ers", "SEA": "Seahawks",
                "TB": "Buccaneers", "TEN": "Titans", "WAS": "Commanders"}
        keys = [abbr.get(t.upper(), t).lower() for t in args.team]
        events = [e for e in events if any(k in e["home_team"].lower() or k in e["away_team"].lower() for k in keys)]
        print(f"{len(events)} game(s) match {args.team}")
        if not events:
            sys.exit("No upcoming game matches. Use --list to see games.")
    events = events[: args.max_events] if args.max_events else events

    rows, now = [], dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    books_seen = set()
    for e in events:
        data, (cost, remaining) = get(f"/events/{e['id']}/odds", {
            "apiKey": key, "bookmakers": ",".join(args.bookmakers),
            "markets": ",".join(args.markets), "oddsFormat": "american", "includeMultipliers": "true",
        })
        print(f"  {e['away_team']} @ {e['home_team']}: cost {cost}, remaining {remaining}")
        for b in data.get("bookmakers", []):
            books_seen.add(b["key"])
            for m in b.get("markets", []):
                for o in m.get("outcomes", []):
                    rows.append({
                        "player_name": o.get("description"), "team": "", "position": "",
                        "stat_type": STAT_NAMES.get(m["key"], m["key"]), "market": m["key"],
                        "line_score": o.get("point"), "side": o.get("name"), "price": o.get("price"), "multiplier": o.get("multiplier"),
                        "bookmaker": b["key"], "game": f"{e['away_team']} @ {e['home_team']}",
                        "start_time": e["commence_time"], "pulled_at": now,
                    })
    if not rows:
        sys.exit("No props came back (lines may not be posted yet). Empty responses cost nothing.")
    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    with open(args.out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0])); w.writeheader(); w.writerows(rows)
    print(f"Saved {len(rows)} rows from {sorted(books_seen)} -> {args.out}. Credits remaining: {remaining}")

if __name__ == "__main__":
    main()
