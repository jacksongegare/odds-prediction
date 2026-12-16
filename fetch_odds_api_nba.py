"""Pull NBA player-prop lines from The Odds API (every pick'em site: PrizePicks, Underdog, DraftKings Pick6, ParlayPlay, plus Fliff). Uses the same .env key as
fetch_odds_api.py (ODDS_API_KEY=... next to this script).

Usage:
  python3 fetch_odds_api_nba.py --list                       # tonight's games + credits left (free)
  python3 fetch_odds_api_nba.py                              # tonight's games, 5 default markets
  python3 fetch_odds_api_nba.py --max-events 1               # one game, to check cost
  python3 fetch_odds_api_nba.py --team LAL --out data/nba_props_lal.csv
  python3 fetch_odds_api_nba.py --date tomorrow
  python3 fetch_odds_api_nba.py --markets player_points player_points_rebounds_assists   # cheaper: 2 markets
  python3 fetch_odds_api_nba.py --game-lines                 # also spreads + totals for the slate (2 credits, one call)

Default markets: points, rebounds, assists, threes, pts+reb+ast.
Credit cost per game = (markets that come back) x (regions); listing up to 10 bookmakers counts as one region.
A full 8-game night with 5 markets is about 40 credits; the free plan has 500 a month. Empty responses are free.
"""
import argparse, csv, datetime as dt, json, os, sys, urllib.error, urllib.parse, urllib.request
from zoneinfo import ZoneInfo

BASE = "https://api.the-odds-api.com/v4/sports/basketball_nba"
DEFAULT_MARKETS = ["player_points", "player_rebounds", "player_assists", "player_threes", "player_points_rebounds_assists"]
# Every pick'em site in The Odds API's us_dfs region. Up to 10 bookmakers count as one region, so pulling
# all of them costs the same credits as PrizePicks alone. dabble_us_dfs is on paid plans only: add it with --bookmakers.
# Fliff (us2 region, American odds instead of pick'em multipliers) rides in the same request: tested 2026-12-16,
# fliff + prizepicks on one NBA game cost 5 credits, the same as the DFS sites alone. Drop it with --bookmakers.
DEFAULT_BOOKS = ["prizepicks", "underdog", "pick6", "parlayplay", "fliff"]
STAT_NAMES = {
    "player_points": "Points", "player_rebounds": "Rebounds", "player_assists": "Assists", "player_threes": "3-PT Made",
    "player_points_rebounds_assists": "Pts+Rebs+Asts", "player_points_rebounds": "Pts+Rebs",
    "player_points_assists": "Pts+Asts", "player_rebounds_assists": "Rebs+Asts",
    "player_blocks": "Blocks", "player_steals": "Steals", "player_turnovers": "Turnovers",
}
ABBR = {"ATL": "Hawks", "BOS": "Celtics", "BKN": "Nets", "CHA": "Hornets", "CHI": "Bulls", "CLE": "Cavaliers",
        "DAL": "Mavericks", "DEN": "Nuggets", "DET": "Pistons", "GS": "Warriors", "GSW": "Warriors", "HOU": "Rockets",
        "IND": "Pacers", "LAC": "Clippers", "LAL": "Lakers", "MEM": "Grizzlies", "MIA": "Heat", "MIL": "Bucks",
        "MIN": "Timberwolves", "NO": "Pelicans", "NOP": "Pelicans", "NY": "Knicks", "NYK": "Knicks", "OKC": "Thunder",
        "ORL": "Magic", "PHI": "76ers", "PHX": "Suns", "POR": "Trail Blazers", "SAC": "Kings", "SA": "Spurs", "SAS": "Spurs",
        "TOR": "Raptors", "UTAH": "Jazz", "UTA": "Jazz", "WSH": "Wizards", "WAS": "Wizards"}
ET = ZoneInfo("America/New_York")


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


def et_date(iso):
    return dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(ET).date()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--markets", nargs="+", default=DEFAULT_MARKETS)
    ap.add_argument("--bookmakers", nargs="+", default=DEFAULT_BOOKS)
    ap.add_argument("--date", default="today", help="today, tomorrow, all, or YYYY-MM-DD (US Eastern game date)")
    ap.add_argument("--max-events", type=int, default=None)
    ap.add_argument("--list", action="store_true", help="only list games (free)")
    ap.add_argument("--team", nargs="+", help="only games involving these teams, e.g. --team LAL or --team Lakers Celtics")
    ap.add_argument("--game-lines", action="store_true", help="also save spreads and totals for the slate (2 credits)")
    ap.add_argument("--out", default="data/nba_odds_props.csv")
    args = ap.parse_args()
    key = load_key()

    events, (_, remaining) = get("/events", {"apiKey": key})
    today = dt.datetime.now(ET).date()
    if args.date != "all":
        want = today if args.date == "today" else today + dt.timedelta(days=1) if args.date == "tomorrow" else dt.date.fromisoformat(args.date)
        events = [e for e in events if et_date(e["commence_time"]) == want]
    print(f"{len(events)} games ({args.date}). Credits remaining: {remaining}")
    if args.list:
        for e in events:
            t = dt.datetime.fromisoformat(e["commence_time"].replace("Z", "+00:00")).astimezone(ET)
            print(f"  {t:%a %b %d %I:%M %p} ET  {e['away_team']} @ {e['home_team']}")
        return
    if args.team:
        keys = [ABBR.get(t.upper(), t).lower() for t in args.team]
        events = [e for e in events if any(k in e["home_team"].lower() or k in e["away_team"].lower() for k in keys)]
        print(f"{len(events)} game(s) match {args.team}")
        if not events:
            sys.exit("No game matches. Use --list (and --date) to see games.")
    events = events[: args.max_events] if args.max_events else events

    if args.game_lines:
        data, (cost, remaining) = get("/odds", {"apiKey": key, "regions": "us", "markets": "spreads,totals",
                                               "oddsFormat": "american", "bookmakers": "draftkings,fanduel"})
        ids = {e["id"] for e in events}
        gl = []
        for g in data:
            if ids and g["id"] not in ids:
                continue
            row = {"game": f"{g['away_team']} @ {g['home_team']}", "start_time": g["commence_time"], "home_spread": None, "total": None}
            for b in g.get("bookmakers", []):
                for m in b.get("markets", []):
                    for o in m.get("outcomes", []):
                        if m["key"] == "spreads" and o["name"] == g["home_team"] and row["home_spread"] is None:
                            row["home_spread"] = o.get("point")
                        if m["key"] == "totals" and row["total"] is None:
                            row["total"] = o.get("point")
            gl.append(row)
        if gl:
            f = os.path.join(os.path.dirname(args.out) or ".", "nba_game_lines.csv")
            with open(f, "w", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=list(gl[0])); w.writeheader(); w.writerows(gl)
            print(f"  spreads/totals for {len(gl)} games -> {f} (cost {cost}, remaining {remaining})")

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
                        "player_name": o.get("description"), "stat_type": STAT_NAMES.get(m["key"], m["key"]),
                        "market": m["key"], "line_score": o.get("point"), "side": o.get("name"), "price": o.get("price"), "multiplier": o.get("multiplier"),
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
