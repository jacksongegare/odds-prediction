"""Pull PrizePicks (+ the other pick'em sites and Fliff) and DraftKings prop lines about 6 hours before each game,
once per game. NBA and NFL. Meant to run every 15 minutes from launchd; also works by hand.

Each run lists the upcoming games (free on The Odds API) and, for every game that starts within the next
--hours (default 6) and hasn't been pulled yet:
  - pulls that one game's pick'em lines from The Odds API (costs credits: ~1 per market that comes back),
  - pulls that game's DraftKings lines from ESPN's free feed.
Each source is recorded in data/lines/pulled.json once it returns rows, and never pulled again for that game.
An empty response (lines not posted yet) costs nothing and is retried on the next run. A game that has started is
never pulled (pregame lines only). If the Mac was asleep at the 6-hour mark, the next run after it wakes pulls the
game late, as long as it hasn't started.

Output, per sport and US Eastern game date (same columns as the regular fetchers):
  data/lines/<sport>/<YYYY-MM-DD>/odds_props.csv   pick'em + Fliff lines (use with predict --props)
  data/lines/<sport>/<YYYY-MM-DD>/dk_lines.csv     DraftKings lines (fetch_espn_lines.py --live format)
  data/lines/scheduler.log                         what the automatic runs did

Usage:
  python3 pull_lines.py status                 # upcoming games, when each gets pulled, what's done (free)
  python3 pull_lines.py run                    # pull every game that is due now (what launchd runs)
  python3 pull_lines.py run --dry-run          # show what would be pulled, spend nothing
  python3 pull_lines.py run --now --team LAL   # pull a game now even if it's more than 6 hours out
  python3 pull_lines.py mark --date today      # record games as pulled without pulling (e.g. pulled by hand)
  python3 pull_lines.py install | uninstall    # turn the every-15-minutes launchd job on or off

Credits: NBA 5 markets ~5 per game, NFL 9 markets ~9 per game (fewer if some markets aren't posted). Runs stop
spending when credits left would fall under --reserve (default 30), so a manual pull always has some room.
"""
import argparse, contextlib, csv, datetime as dt, fcntl, json, os, subprocess, sys, urllib.parse
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fetch_odds_api as nfl_api            # noqa: E402
import fetch_odds_api_nba as nba_api        # noqa: E402

ET = ZoneInfo("America/New_York")
CT = ZoneInfo("America/Chicago")
OUT = os.path.join(HERE, "data", "lines")
RECORD = os.path.join(OUT, "pulled.json")
LABEL = "com.oddsprediction.pull-lines"
PLIST = os.path.expanduser(f"~/Library/LaunchAgents/{LABEL}.plist")
SPORTS = {"nba": nba_api, "nfl": nfl_api}
ESPN_SB = {"nba": "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={d}",
           "nfl": "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard?dates={d}"}


def now_utc():
    return dt.datetime.now(dt.timezone.utc)


def parse(iso):
    return dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))


def log(msg):
    print(f"{dt.datetime.now(CT):%Y-%m-%d %H:%M:%S} CT  {msg}", flush=True)


def load_record():
    if os.path.exists(RECORD):
        with open(RECORD) as f:
            return json.load(f)
    return {}


def save_record(rec):
    os.makedirs(OUT, exist_ok=True)
    tmp = RECORD + ".tmp"
    with open(tmp, "w") as f:
        json.dump(rec, f, indent=1, sort_keys=True)
    os.replace(tmp, RECORD)


def api_get(mod, path, params):
    """The fetchers' get() exits on HTTP/network errors; turn that into None so one bad game doesn't stop the run."""
    try:
        return mod.get(path, params)
    except SystemExit as e:
        log(f"  Odds API error: {e}")
        return None, (None, None)


def list_events(sport, key):
    data, (_, remaining) = api_get(SPORTS[sport], "/events", {"apiKey": key})
    return data or [], (int(remaining) if remaining not in (None, "") else None)


def game_label(e):
    return f"{e['away_team']} @ {e['home_team']}"


def day_dir(sport, start):
    d = os.path.join(OUT, sport, parse(start).astimezone(ET).date().isoformat())
    os.makedirs(d, exist_ok=True)
    return d


def merge_csv(path, rows, key_fn):
    """Replace this game's rows in a per-day file, keep the other games' rows."""
    old = []
    if os.path.exists(path):
        with open(path, newline="") as f:
            old = list(csv.DictReader(f))
    keys = {key_fn(r) for r in rows}
    old = [r for r in old if key_fn(r) not in keys]
    allrows = old + rows
    fields = list(rows[0])
    for r in old:
        fields += [k for k in r if k not in fields]
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(allrows)


def pull_odds(sport, e, key):
    """One game's pick'em + Fliff lines. Returns (rows saved, credits used, books) or None when nothing came back."""
    mod = SPORTS[sport]
    data, (cost, remaining) = api_get(mod, f"/events/{e['id']}/odds", {
        "apiKey": key, "bookmakers": ",".join(mod.DEFAULT_BOOKS), "markets": ",".join(mod.DEFAULT_MARKETS),
        "oddsFormat": "american", "includeMultipliers": "true"})
    if data is None:
        return None
    stamp = now_utc().isoformat(timespec="seconds")
    rows, books = [], set()
    for b in data.get("bookmakers", []):
        books.add(b["key"])
        for m in b.get("markets", []):
            for o in m.get("outcomes", []):
                r = {"player_name": o.get("description")}
                if sport == "nfl":
                    r.update(team="", position="")
                r.update({"stat_type": mod.STAT_NAMES.get(m["key"], m["key"]), "market": m["key"],
                          "line_score": o.get("point"), "side": o.get("name"), "price": o.get("price"),
                          "multiplier": o.get("multiplier"), "bookmaker": b["key"], "game": game_label(e),
                          "start_time": e["commence_time"], "pulled_at": stamp})
                rows.append(r)
    log(f"  {sport.upper()} {game_label(e)}: Odds API cost {cost}, credits left {remaining}, {len(rows)} rows "
        f"from {sorted(books) or 'no books'}")
    if not rows:
        return None
    merge_csv(os.path.join(day_dir(sport, e["commence_time"]), "odds_props.csv"), rows,
              lambda r: (r["game"], r["start_time"]))
    return len(rows), int(cost or 0), sorted(books), (int(remaining) if remaining else None)


def espn_event_id(sport, e):
    """Match an Odds API game to ESPN's event id by date and team nicknames."""
    import fetch_espn_lines as espn
    start = parse(e["commence_time"])
    for day in {start.astimezone(ET).date(), start.astimezone(dt.timezone.utc).date()}:
        sb = espn.get(ESPN_SB[sport].format(d=day.strftime("%Y%m%d"))) or {}
        for ev in sb.get("events", []):
            comp = (ev.get("competitions") or [{}])[0]
            teams = {c.get("homeAway"): (c.get("team") or {}).get("name", "") for c in comp.get("competitors", [])}
            if teams.get("home") and teams.get("away") and e["home_team"].endswith(teams["home"]) \
                    and e["away_team"].endswith(teams["away"]):
                return ev["id"], ev["status"]["type"].get("state", "")
    return None, None


def pull_dk(sport, e):
    """One game's DraftKings lines from ESPN (free). Returns rows saved, or None to retry later."""
    import fetch_espn_lines as espn
    gid, state = espn_event_id(sport, e)
    if not gid:
        log(f"  {sport.upper()} {game_label(e)}: no ESPN match yet for DraftKings lines")
        return None
    if state and state != "pre":
        log(f"  {sport.upper()} {game_label(e)}: ESPN says the game is {state}; skipping DraftKings")
        return None
    rows = espn.fetch_game(gid, sport)
    rows = [r for r in (rows or []) if r.get("book") == "draftkings"] or rows
    if not rows:
        log(f"  {sport.upper()} {game_label(e)}: no DraftKings props posted yet (free, will retry)")
        return None
    stamp = now_utc().isoformat(timespec="seconds")
    date = parse(e["commence_time"]).astimezone(ET).date().isoformat()
    for r in rows:
        r.update(pulled_at=stamp, date=date, game=game_label(e), start_time=e["commence_time"])
    merge_csv(os.path.join(day_dir(sport, e["commence_time"]), "dk_lines.csv"), rows, lambda r: str(r["game_id"]))
    log(f"  {sport.upper()} {game_label(e)}: {len(rows)} DraftKings props (ESPN game {gid})")
    return len(rows)


NFL_ABBR = {"ARI": "Cardinals", "ATL": "Falcons", "BAL": "Ravens", "BUF": "Bills", "CAR": "Panthers", "CHI": "Bears",
            "CIN": "Bengals", "CLE": "Browns", "DAL": "Cowboys", "DEN": "Broncos", "DET": "Lions", "GB": "Packers",
            "HOU": "Texans", "IND": "Colts", "JAX": "Jaguars", "KC": "Chiefs", "LV": "Raiders", "LAC": "Chargers",
            "LA": "Rams", "LAR": "Rams", "MIA": "Dolphins", "MIN": "Vikings", "NE": "Patriots", "NO": "Saints",
            "NYG": "Giants", "NYJ": "Jets", "PHI": "Eagles", "PIT": "Steelers", "SF": "49ers", "SEA": "Seahawks",
            "TB": "Buccaneers", "TEN": "Titans", "WAS": "Commanders"}


def team_match(sport, e, teams):
    abbr = nba_api.ABBR if sport == "nba" else NFL_ABBR
    keys = [abbr.get(t.upper(), t).lower() for t in teams]
    return any(k in e["home_team"].lower() or k in e["away_team"].lower() for k in keys)


@contextlib.contextmanager
def run_lock():
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, ".lock"), "w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            log("Another pull is running; skipping this one.")
            sys.exit(0)
        yield


def cmd_run(args):
    key = nba_api.load_key()
    with run_lock():
        rec, t = load_record(), now_utc()
        window = dt.timedelta(hours=args.hours)
        for sport in args.sports:
            mod = SPORTS[sport]
            events, remaining = list_events(sport, key)
            due = []
            for e in events:
                start = parse(e["commence_time"])
                if start <= t:
                    continue                         # started: pregame lines only
                if args.team and not team_match(sport, e, args.team):
                    continue
                if not args.now and start - t > window:
                    continue
                r = rec.get(e["id"], {})
                if r.get("odds") and r.get("dk"):
                    continue
                due.append(e)
            if not due:
                continue
            log(f"{sport.upper()}: {len(due)} game(s) due. Credits left {remaining}")
            for e in due:
                r = rec.setdefault(e["id"], {"sport": sport, "game": game_label(e), "start": e["commence_time"]})
                r["start"] = e["commence_time"]
                need_odds, need_dk = not r.get("odds"), not r.get("dk")
                if args.dry_run:
                    parts = ([f"pick'em ~{len(mod.DEFAULT_MARKETS)} credits"] if need_odds else []) + \
                        (["DraftKings (free)"] if need_dk else [])
                    log(f"  would pull {game_label(e)} ({parse(e['commence_time']).astimezone(CT):%a %I:%M %p} CT): "
                        + " + ".join(parts))
                    continue
                if need_odds:
                    est = len(mod.DEFAULT_MARKETS)
                    if remaining is not None and remaining - est < args.reserve:
                        log(f"  {game_label(e)}: skipping pick'em pull, {remaining} credits left and reserve is "
                            f"{args.reserve}")
                    else:
                        got = pull_odds(sport, e, key)
                        if got:
                            n, cost, books, left = got
                            r["odds"] = {"at": now_utc().isoformat(timespec="seconds"), "rows": n, "cost": cost,
                                         "books": books}
                            remaining = left if left is not None else (remaining or 0) - cost
                            if "prizepicks" not in books:
                                log(f"  note: PrizePicks had no lines for {game_label(e)} at pull time")
                if need_dk:
                    n = pull_dk(sport, e)
                    if n:
                        r["dk"] = {"at": now_utc().isoformat(timespec="seconds"), "rows": n}
                save_record(rec)
        # forget games more than two weeks old
        old = [k for k, v in rec.items() if parse(v["start"]) < t - dt.timedelta(days=14)]
        for k in old:
            rec.pop(k)
        if old:
            save_record(rec)


def cmd_status(args):
    key = nba_api.load_key()
    rec, t = load_record(), now_utc()
    for sport in args.sports:
        events, remaining = list_events(sport, key)
        events = [e for e in events if parse(e["commence_time"]) > t]
        events = events[: args.limit]
        print(f"{sport.upper()}: {len(events)} upcoming shown. Credits left {remaining}")
        for e in events:
            start = parse(e["commence_time"])
            r = rec.get(e["id"], {})
            pull_at = (start - dt.timedelta(hours=args.hours)).astimezone(CT)
            def desc(src):
                v = r.get(src)
                if not v:
                    return "not yet"
                return "marked done" if v.get("marked") else f"pulled {parse(v['at']).astimezone(CT):%a %I:%M %p}"
            state = [f"pick'em {desc('odds')}", f"DK {desc('dk')}"]
            print(f"  {start.astimezone(CT):%a %b %d %I:%M %p} CT  {game_label(e):45s} pull from {pull_at:%a %I:%M %p}  "
                  f"[{', '.join(state)}]")


def cmd_mark(args):
    """Record games as pulled without spending anything (e.g. you already pulled them by hand)."""
    key = nba_api.load_key()
    with run_lock():
        rec = load_record()
        today = dt.datetime.now(ET).date()
        want = today if args.date == "today" else today + dt.timedelta(days=1) if args.date == "tomorrow" \
            else dt.date.fromisoformat(args.date)
        for sport in args.sports:
            events, _ = list_events(sport, key)
            for e in events:
                if parse(e["commence_time"]).astimezone(ET).date() != want:
                    continue
                if args.team and not team_match(sport, e, args.team):
                    continue
                r = rec.setdefault(e["id"], {"sport": sport, "game": game_label(e), "start": e["commence_time"]})
                for src in args.sources:
                    if not r.get(src):
                        r[src] = {"at": now_utc().isoformat(timespec="seconds"), "marked": args.note}
                print(f"  marked {sport.upper()} {game_label(e)}: {', '.join(args.sources)}")
        save_record(rec)


def cmd_install(args):
    os.makedirs(OUT, exist_ok=True)
    py = sys.executable if sys.executable.startswith("/usr/bin") else "/usr/bin/python3"
    argv = [py, os.path.join(HERE, "pull_lines.py"), "run", "--sports", *args.sports,
            "--hours", str(args.hours), "--reserve", str(args.reserve)]
    log_path = os.path.join(OUT, "scheduler.log")
    items = "".join(f"\n    <string>{a}</string>" for a in argv)
    plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{LABEL}</string>
  <key>ProgramArguments</key>
  <array>{items}
  </array>
  <key>WorkingDirectory</key><string>{HERE}</string>
  <key>StartInterval</key><integer>{args.every * 60}</integer>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>{log_path}</string>
  <key>StandardErrorPath</key><string>{log_path}</string>
</dict>
</plist>
"""
    os.makedirs(os.path.dirname(PLIST), exist_ok=True)
    uid = os.getuid()
    subprocess.run(["launchctl", "bootout", f"gui/{uid}/{LABEL}"], capture_output=True)
    with open(PLIST, "w") as f:
        f.write(plist)
    res = subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", PLIST], capture_output=True, text=True)
    if res.returncode:
        sys.exit(f"launchctl bootstrap failed: {res.stderr.strip()}")
    print(f"Installed {PLIST}: runs `pull_lines.py run` every {args.every} min (and when the Mac wakes).")
    print(f"Log: {log_path}")


def cmd_uninstall(args):
    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"], capture_output=True)
    if os.path.exists(PLIST):
        os.remove(PLIST)
    print("Uninstalled the launchd job.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")

    def common(p):
        p.add_argument("--sports", nargs="+", choices=list(SPORTS), default=["nba", "nfl"])
        p.add_argument("--hours", type=float, default=6.0, help="pull this many hours before start (default 6)")
        return p

    p = common(sub.add_parser("run", help="pull every game that is due"))
    p.add_argument("--reserve", type=int, default=30, help="don't let a pull take credits below this (default 30)")
    p.add_argument("--dry-run", action="store_true", help="show what would be pulled; spend nothing")
    p.add_argument("--now", action="store_true", help="ignore the 6-hour window (use with --team)")
    p.add_argument("--team", nargs="+")
    p = common(sub.add_parser("status", help="upcoming games and pull state (free)"))
    p.add_argument("--limit", type=int, default=20)
    p = common(sub.add_parser("mark", help="record games as pulled without pulling"))
    p.add_argument("--date", default="today", help="today, tomorrow or YYYY-MM-DD (US Eastern)")
    p.add_argument("--team", nargs="+")
    p.add_argument("--sources", nargs="+", choices=["odds", "dk"], default=["odds", "dk"])
    p.add_argument("--note", default="marked by hand")
    p = common(sub.add_parser("install", help="turn on the launchd job"))
    p.add_argument("--reserve", type=int, default=30)
    p.add_argument("--every", type=int, default=15, help="minutes between checks (default 15)")
    common(sub.add_parser("uninstall", help="turn off the launchd job"))
    args = ap.parse_args()
    if not args.cmd:
        ap.print_help()
        return
    {"run": cmd_run, "status": cmd_status, "mark": cmd_mark, "install": cmd_install,
     "uninstall": cmd_uninstall}[args.cmd](args)


if __name__ == "__main__":
    main()
