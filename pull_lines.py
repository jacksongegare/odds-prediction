"""Pull each game's DraftKings prop lines 2 days, 1 day and 6 hours before it starts (free, from ESPN), and track how
the lines move between those pulls. NBA and NFL. Meant to run every 15 minutes from launchd; also works by hand.
PrizePicks lines from The Odds API (costs credits) are optional: add --sources dk odds, or pull one game by hand.

Games come from ESPN's scoreboard (free, no key), 4 days ahead. For each game and each checkpoint (default 48, 24
and 6 hours before start) there is one DraftKings pull, made the first time a run lands in that checkpoint's
window (from the checkpoint until the next one). So a Mac that was asleep at the 24-hour mark pulls when it wakes,
as long as the 6-hour mark hasn't come. Each checkpoint is recorded in data/lines/pulled.json and never pulled
again. If DraftKings has no props up yet (common 2 days out for the NBA), runs retry for up to 2 hours, then record
the checkpoint as "not posted" and move on. A checkpoint whose whole window passed unpulled is recorded "missed".
Games that have started are never pulled (pregame lines only).

Once a day (5 AM-4 PM CT, retrying every 2 hours until last night's games are in), run also pulls NBA box scores
(fetch_nba.py) and rebuilds the NBA site, which grades every real-line pick on finished games.

Output, per sport and US Eastern game date:
  data/lines/<sport>/<YYYY-MM-DD>/dk_lines.csv        latest DraftKings lines (fetch_espn_lines.py --live format)
  data/lines/<sport>/<YYYY-MM-DD>/dk_history.csv      every pull, with its checkpoint
  data/lines/<sport>/<YYYY-MM-DD>/dk_moves.csv        per prop: line at each checkpoint, change, which side it favors
  data/lines/<sport>/<YYYY-MM-DD>/props_from_dk.csv   latest DK lines in the props format predict reads
  data/lines/<sport>/latest_props.csv                 those lines for every game not started yet (predict's default)
  data/lines/<sport>/<YYYY-MM-DD>/odds_props.csv      PrizePicks etc. from The Odds API, only if pulled
  data/lines/scheduler.log                            what the automatic runs did

Usage:
  python3 pull_lines.py status                   # upcoming games and which checkpoints are pulled (free)
  python3 pull_lines.py run                      # pull whatever is due now (what launchd runs)
  python3 pull_lines.py run --dry-run            # show what would be pulled
  python3 pull_lines.py run --now --team LAL     # extra DraftKings pull for a game right now
  python3 pull_lines.py run --now --team LAL --sources odds   # PrizePicks for one game now (~5 credits NBA, ~9 NFL)
  python3 pull_lines.py grade                    # NBA box scores + site rebuild now (run also does it once a day)
  python3 pull_lines.py moves                    # big DraftKings line moves for games that haven't started
  python3 pull_lines.py mark --date today        # record games as pulled without pulling
  python3 pull_lines.py install | uninstall      # turn the every-15-minutes launchd job on or off
"""
import argparse, contextlib, csv, datetime as dt, fcntl, glob, json, os, subprocess, sys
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
CHECKPOINTS = [48.0, 24.0, 6.0]
RETRY_EMPTY = dt.timedelta(hours=2)        # keep retrying an empty checkpoint this long, then record "not posted"
BOX_STATE = os.path.join(OUT, "box_refresh.json")
BOX_HOURS_CT = (5, 16)                     # daily box-score refresh + site rebuild only 5 AM-4 PM CT (never mid-slate)
BOX_RETRY = dt.timedelta(hours=2)          # hoopR rebuilds overnight; until last night's games are in, retry this often
NFL_ABBR = {"ARI": "Cardinals", "ATL": "Falcons", "BAL": "Ravens", "BUF": "Bills", "CAR": "Panthers", "CHI": "Bears",
            "CIN": "Bengals", "CLE": "Browns", "DAL": "Cowboys", "DEN": "Broncos", "DET": "Lions", "GB": "Packers",
            "HOU": "Texans", "IND": "Colts", "JAX": "Jaguars", "KC": "Chiefs", "LV": "Raiders", "LAC": "Chargers",
            "LA": "Rams", "LAR": "Rams", "MIA": "Dolphins", "MIN": "Vikings", "NE": "Patriots", "NO": "Saints",
            "NYG": "Giants", "NYJ": "Jets", "PHI": "Eagles", "PIT": "Steelers", "SF": "49ers", "SEA": "Seahawks",
            "TB": "Buccaneers", "TEN": "Titans", "WAS": "Commanders"}
# ESPN stat keys -> the Odds API market names that predict/picks read
DK_MARKET = {"nba": {"pts": "player_points", "reb": "player_rebounds", "ast": "player_assists", "fg3m": "player_threes",
                     "pra": "player_points_rebounds_assists", "pr": "player_points_rebounds",
                     "pa": "player_points_assists", "ra": "player_rebounds_assists"},
             "nfl": {"pass_yds": "player_pass_yds", "rush_yds": "player_rush_yds", "rec_yds": "player_reception_yds",
                     "receptions": "player_receptions", "pass_tds": "player_pass_tds",
                     "rec_long": "player_reception_longest", "rush_long": "player_rush_longest"}}


# ---------------------------------------------------------------- small helpers

def now_utc():
    return dt.datetime.now(dt.timezone.utc)


def stamp():
    return now_utc().isoformat(timespec="seconds")


def parse(iso):
    s = iso.replace("Z", "+00:00")
    if len(s) == 22 and s[16] == "+":          # ESPN's "2026-12-17T00:10Z" has no seconds
        s = s[:16] + ":00" + s[16:]
    return dt.datetime.fromisoformat(s)


def log(msg):
    print(f"{dt.datetime.now(CT):%Y-%m-%d %H:%M:%S} CT  {msg}", flush=True)


def cp_name(h):
    return f"{h:g}h"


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
    fields = list(rows[0])
    for r in old:
        fields += [k for k in r if k not in fields]
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(old + rows)


def append_csv(path, rows):
    new = not os.path.exists(path)
    fields = list(rows[0])
    if not new:
        with open(path, newline="") as f:
            fields = next(csv.reader(f))
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        if new:
            w.writeheader()
        w.writerows(rows)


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


# ---------------------------------------------------------------- games (ESPN, free)

def espn_games(sport, days=4):
    """Games on ESPN's scoreboard from yesterday through `days` days ahead (US Eastern dates)."""
    import fetch_espn_lines as espn
    today = dt.datetime.now(ET).date()
    seen = {}
    for k in range(-1, days + 1):
        day = today + dt.timedelta(days=k)
        sb = espn.get(ESPN_SB[sport].format(d=day.strftime("%Y%m%d")))
        for ev in (sb or {}).get("events", []):
            comp = (ev.get("competitions") or [{}])[0]
            t = {c.get("homeAway"): c.get("team") or {} for c in comp.get("competitors", [])}
            if "home" not in t or "away" not in t:
                continue
            seen[ev["id"]] = {"id": ev["id"], "sport": sport, "key": f"{sport}:{ev['id']}",
                              "home_team": t["home"].get("displayName", ""), "away_team": t["away"].get("displayName", ""),
                              "home_nick": t["home"].get("name", ""), "away_nick": t["away"].get("name", ""),
                              "commence_time": parse(ev["date"]).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                              "state": ev["status"]["type"].get("state", "")}
    return sorted(seen.values(), key=lambda g: g["commence_time"])


def game_label(g):
    return f"{g['away_team']} @ {g['home_team']}"


def team_match(g, teams):
    abbr = nba_api.ABBR if g["sport"] == "nba" else NFL_ABBR
    keys = [abbr.get(t.upper(), t).lower() for t in teams]
    return any(k in g["home_team"].lower() or k in g["away_team"].lower() for k in keys)


def windows(start, cps):
    """[(checkpoint name, opens, closes)] from the earliest checkpoint to tip-off."""
    cps = sorted(cps, reverse=True)
    out = []
    for i, h in enumerate(cps):
        close = start - dt.timedelta(hours=cps[i + 1]) if i + 1 < len(cps) else start
        out.append((cp_name(h), start - dt.timedelta(hours=h), close))
    return out


# ---------------------------------------------------------------- DraftKings (ESPN, free)

_NAMES = {}


def player_names(sport):
    """ESPN athlete id -> name, from the box scores (NBA) or nflverse players (NFL)."""
    if sport not in _NAMES:
        import pandas as pd
        m = {}
        try:
            if sport == "nba":
                for f in sorted(glob.glob(os.path.join(HERE, "data", "nba", "player_box_*.parquet"))):
                    d = pd.read_parquet(f, columns=["athlete_id", "athlete_display_name"]).dropna()
                    m.update(zip(d.athlete_id.astype(int), d.athlete_display_name))
            else:
                d = pd.read_parquet(os.path.join(HERE, "data", "nflverse", "players.parquet"),
                                    columns=["espn_id", "display_name"]).dropna()
                d["espn_id"] = pd.to_numeric(d.espn_id, errors="coerce")
                d = d.dropna()
                m.update(zip(d.espn_id.astype(int), d.display_name))
        except Exception as ex:
            log(f"  (couldn't load player names: {ex})")
        _NAMES[sport] = m
    return _NAMES[sport]


def dk_as_props(g, rows, at):
    """DraftKings lines in the props format predict reads (bookmaker 'draftkings', with DK's American prices)."""
    names, out = player_names(g["sport"]), []
    for r in rows:
        mk, name = DK_MARKET[g["sport"]].get(r["stat"]), names.get(int(r["pid"]))
        if not mk or not name:
            continue
        for side, px in (("Over", r.get("over")), ("Under", r.get("under"))):
            out.append({"player_name": name, "stat_type": mk, "market": mk, "line_score": r["line"], "side": side,
                        "price": px, "multiplier": None, "bookmaker": "draftkings",
                        "game": game_label(g), "start_time": g["commence_time"], "pulled_at": at})
    return out


def no_vig_over(over, under):
    def imp(a):
        return 100 / (a + 100) if a > 0 else -a / (-a + 100)
    try:
        over, under = float(over), float(under)
    except (TypeError, ValueError):
        return None
    if not (abs(over) >= 100 and abs(under) >= 100):
        return None
    o, u = imp(over), imp(under)
    return o / (o + u)


def big_move(d_line, line, d_p):
    """Big = the line moved 1+ (and 6%+ of the line, so 2+ yards on a 30-yard prop), or at the same line the
    no-vig over chance swung 6+ points."""
    return abs(d_line) >= max(1.0, 0.06 * abs(line)) or (d_line == 0 and d_p is not None and abs(d_p) >= 0.06)


def write_moves(d, sport, cps):
    """dk_moves.csv: per prop, DraftKings' opening line, its line at each checkpoint, open vs latest (d_line,
    d_p_over), and which side the move favors.
    move_favors = 'over' means the line went up (or the over got pricier at the same line): the market now leans
    over, so an over taken at the earlier line is easier to hit than it was, and an under is harder."""
    import pandas as pd
    h = pd.read_csv(os.path.join(d, "dk_history.csv")).sort_values("pulled_at")
    names = player_names(sport)
    out = []
    for (gid, pid, stat), x in h.groupby(["game_id", "pid", "stat"]):
        a, b = x.iloc[0], x.iloc[-1]
        # reference = DraftKings' opening line when ESPN has it (it predates our first pull), else our first pull
        has_open = pd.notna(a.get("line_open")) and pd.notna(a.get("over_open")) and pd.notna(a.get("under_open"))
        ref_line = float(a.line_open) if pd.notna(a.get("line_open")) else float(a.line)
        pa = no_vig_over(a.over_open, a.under_open) if has_open else no_vig_over(a.over, a.under)
        pb = no_vig_over(b.over, b.under)
        d_line = float(b.line) - ref_line
        d_p = pb - pa if pa is not None and pb is not None else None
        side = ("over" if d_line > 0 else "under") if d_line else ("over" if d_p > 0 else "under") if d_p else ""
        path = ([f"open {ref_line:g}"] if pd.notna(a.get("line_open")) else []) + \
            [f"{c} {v:g}" for c, v in zip(x.checkpoint, x.line.astype(float))]
        row = {"game": b.game, "start_time": b.start_time, "game_id": gid, "pid": pid,
               "player": names.get(int(pid), ""), "stat": stat}
        for h_ in sorted(cps, reverse=True):
            c = x[x.checkpoint == cp_name(h_)]
            row[f"line_{cp_name(h_)}"] = c.line.iloc[-1] if len(c) else None
        row.update({"open_line": a.get("line_open"), "first_line": a.line, "line": b.line,
                    "ref_p_over": round(pa, 3) if pa is not None else None,
                    "p_over": round(pb, 3) if pb is not None else None,
                    "d_line": d_line, "d_p_over": round(d_p, 3) if d_p is not None else None,
                    "path": " > ".join(path),
                    "first_at": a.pulled_at, "at": b.pulled_at, "pulls": len(x),
                    "move_favors": side, "big": bool(big_move(d_line, ref_line, d_p))})
        out.append(row)
    if out:
        with open(os.path.join(d, "dk_moves.csv"), "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(out[0]))
            w.writeheader()
            w.writerows(out)


def pull_dk(g, checkpoint, cps):
    """One DraftKings snapshot for a game. Returns the number of props saved (0 = none posted), None on network trouble."""
    import fetch_espn_lines as espn
    rows = espn.fetch_game(g["id"], g["sport"])
    if rows is None:
        log(f"  {game_label(g)}: couldn't reach ESPN, will retry")
        return None
    rows = [r for r in rows if r.get("book") == "draftkings"] or rows
    if not rows:
        return 0
    at = stamp()
    date = parse(g["commence_time"]).astimezone(ET).date().isoformat()
    for r in rows:
        r.update(pulled_at=at, date=date, game=game_label(g), start_time=g["commence_time"], checkpoint=checkpoint)
    d = day_dir(g["sport"], g["commence_time"])
    merge_csv(os.path.join(d, "dk_lines.csv"), rows, lambda r: str(r["game_id"]))
    append_csv(os.path.join(d, "dk_history.csv"), rows)
    write_moves(d, g["sport"], cps)
    props = dk_as_props(g, rows, at)
    if props:
        merge_csv(os.path.join(d, "props_from_dk.csv"), props, lambda r: (r["game"], r["start_time"]))
        write_latest(g["sport"])
    return len(rows)


def write_latest(sport):
    """data/lines/<sport>/latest_props.csv: the newest DraftKings lines for every game that hasn't started.
    This is what `nba_sim.py predict` / `sim.py predict` read by default."""
    import pandas as pd
    files = sorted(glob.glob(os.path.join(OUT, sport, "*", "props_from_dk.csv")))
    if not files:
        return
    d = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    d = d[pd.to_datetime(d.start_time, utc=True) > pd.Timestamp.now(tz="UTC")]
    d = d.assign(bookmaker="draftkings").drop(columns=["line_source"], errors="ignore")
    d.to_csv(os.path.join(OUT, sport, "latest_props.csv"), index=False)


# ---------------------------------------------------------------- PrizePicks etc. (The Odds API, credits)

def odds_event(g, key):
    """The Odds API's id for this game (its event list is free)."""
    mod = SPORTS[g["sport"]]
    try:
        events, (_, remaining) = mod.get("/events", {"apiKey": key})
    except SystemExit as e:
        log(f"  Odds API error: {e}")
        return None, None
    start = parse(g["commence_time"])
    for e in events:
        if e["home_team"].endswith(g["home_nick"]) and e["away_team"].endswith(g["away_nick"]) \
                and abs(parse(e["commence_time"]) - start) < dt.timedelta(hours=6):
            return e, int(remaining) if remaining else None
    return None, int(remaining) if remaining else None


def pull_odds(g, key, reserve):
    """One game's pick'em + Fliff lines. Returns rows saved (0 = none posted, free) or None if skipped/failed."""
    mod = SPORTS[g["sport"]]
    e, remaining = odds_event(g, key)
    if not e:
        log(f"  {game_label(g)}: not on The Odds API's list yet")
        return None
    if remaining is not None and remaining - len(mod.DEFAULT_MARKETS) < reserve:
        log(f"  {game_label(g)}: skipping PrizePicks, {remaining} credits left and the reserve is {reserve}")
        return None
    try:
        data, (cost, remaining) = mod.get(f"/events/{e['id']}/odds", {
            "apiKey": key, "bookmakers": ",".join(mod.DEFAULT_BOOKS), "markets": ",".join(mod.DEFAULT_MARKETS),
            "oddsFormat": "american", "includeMultipliers": "true"})
    except SystemExit as ex:
        log(f"  Odds API error: {ex}")
        return None
    at, rows, books = stamp(), [], set()
    for b in data.get("bookmakers", []):
        books.add(b["key"])
        for m in b.get("markets", []):
            for o in m.get("outcomes", []):
                r = {"player_name": o.get("description")}
                if g["sport"] == "nfl":
                    r.update(team="", position="")
                r.update({"stat_type": mod.STAT_NAMES.get(m["key"], m["key"]), "market": m["key"],
                          "line_score": o.get("point"), "side": o.get("name"), "price": o.get("price"),
                          "multiplier": o.get("multiplier"), "bookmaker": b["key"], "game": game_label(g),
                          "start_time": g["commence_time"], "pulled_at": at})
                rows.append(r)
    log(f"  {game_label(g)}: PrizePicks etc. {len(rows)} rows from {sorted(books) or 'no books'}, "
        f"cost {cost}, credits left {remaining}")
    if rows:
        merge_csv(os.path.join(day_dir(g["sport"], g["commence_time"]), "odds_props.csv"), rows,
                  lambda r: (r["game"], r["start_time"]))
    return len(rows)


# ---------------------------------------------------------------- commands

def cmd_run(args):
    key = nba_api.load_key() if "odds" in args.sources else None
    with run_lock():
        rec, t = load_record(), now_utc()
        for sport in args.sports:
            for g in espn_games(sport):
                start = parse(g["commence_time"])
                if start <= t or g["state"] != "pre":
                    continue                                  # pregame lines only
                if args.team and not team_match(g, args.team):
                    continue
                r = rec.setdefault(g["key"], {"sport": sport, "game": game_label(g)})
                r["start"] = g["commence_time"]
                dk = r.setdefault("dk", {})
                when = f"{start.astimezone(CT):%a %I:%M %p} CT"
                changed = False

                if "dk" in args.sources:
                    todo = []
                    for name, opens, closes in windows(start, args.checkpoints):
                        if name in dk or t < opens:
                            continue
                        if t >= closes:
                            dk[name] = {"missed": True, "at": stamp()}
                            changed = True
                        else:
                            todo.append((name, opens, closes))
                    if args.now:
                        todo.append((f"manual {dt.datetime.now(CT):%m-%d %H:%M}", t, start))
                    for name, opens, closes in todo:
                        if args.dry_run:
                            log(f"  would pull DraftKings {name} for {game_label(g)} ({when})")
                            continue
                        n = pull_dk(g, name, args.checkpoints)
                        if n:
                            dk[name] = {"at": stamp(), "props": n}
                            log(f"  {sport.upper()} {game_label(g)} ({when}): DraftKings {name} pull, {n} props")
                        elif n == 0:
                            first = parse(r.setdefault("dk_first_try", {}).setdefault(name, stamp()))
                        if n == 0 and (t - first >= RETRY_EMPTY or closes - t <= dt.timedelta(minutes=20)):
                            dk[name] = {"at": stamp(), "props": 0, "not_posted": True}
                            log(f"  {sport.upper()} {game_label(g)} ({when}): DraftKings {name}: no props posted")
                        changed = True

                if "odds" in args.sources and not r.get("odds") and (args.now or start - t <= dt.timedelta(hours=args.odds_hours)):
                    if args.dry_run:
                        log(f"  would pull PrizePicks for {game_label(g)} ({when}): ~{len(SPORTS[sport].DEFAULT_MARKETS)} credits")
                    else:
                        n = pull_odds(g, key, args.reserve)
                        if n:
                            r["odds"] = {"at": stamp(), "rows": n}
                        changed = True
                if changed and not args.dry_run:
                    save_record(rec)
        old = [k for k, v in rec.items() if "start" in v and parse(v["start"]) < t - dt.timedelta(days=14)]
        for k in old:
            rec.pop(k)
        if old and not args.dry_run:
            save_record(rec)
        if "nba" in args.sports and not (args.dry_run or args.now or args.team or args.no_box):
            try:
                refresh_box_scores(t)
            except Exception as e:                    # never let this stop the line pulls
                log(f"  NBA box-score refresh error: {e}")


# ---------------------------------------------------------------- daily box scores, so the NBA site grades itself

def refresh_box_scores(t, force=False):
    """Once a day (5 AM-4 PM CT): pull NBA box scores, schedule and injuries (fetch_nba.py), then rebuild the NBA
    site, which grades every real-line pick on finished games. Retries every 2 hours until last night's games
    (US Eastern date) are all in the box scores. State in data/lines/box_refresh.json."""
    import pandas as pd
    ct = t.astimezone(CT)
    if not force and not (BOX_HOURS_CT[0] <= ct.hour < BOX_HOURS_CT[1]):
        return
    yday = t.astimezone(ET).date() - dt.timedelta(days=1)
    st = json.load(open(BOX_STATE)) if os.path.exists(BOX_STATE) else {}
    if not force and (st.get("done") == yday.isoformat() or
                      (st.get("tried") and t - parse(st["tried"]) < BOX_RETRY)):
        return
    st["tried"] = stamp()
    with open(BOX_STATE, "w") as f:
        json.dump(st, f, indent=1)
    season = yday.year + 1 if yday.month >= 7 else yday.year
    py = sys.executable
    r = subprocess.run([py, "fetch_nba.py", "--seasons", str(season)], cwd=HERE, capture_output=True, text=True, timeout=900)
    if r.returncode:
        log(f"  NBA box scores: fetch_nba.py failed: {(r.stderr or r.stdout).strip().splitlines()[-1:]}")
        return
    nba_dir = os.path.join(HERE, "data", "nba")
    try:
        sc = pd.read_parquet(os.path.join(nba_dir, f"schedule_{season}.parquet"))
        box = pd.read_parquet(os.path.join(nba_dir, f"player_box_{season}.parquet"), columns=["game_id"])
    except Exception as e:
        log(f"  NBA box scores: couldn't read the parquet files ({e})")
        return
    sc = sc[pd.to_datetime(sc.date, utc=True).dt.tz_convert(ET).dt.date == yday]
    want = set(sc.game_id.astype(int))
    have = want & set(box.game_id.astype(int))
    if len(have) < len(want):
        log(f"  NBA box scores: {len(have)} of {len(want)} games from {yday} are in so far; trying again in 2 h")
        return
    r = subprocess.run([py, "nba_sim.py", "site"], cwd=HERE, capture_output=True, text=True, timeout=900)
    if r.returncode:
        log(f"  NBA site rebuild failed: {(r.stderr or r.stdout).strip().splitlines()[-1:]}")
        return
    st["done"] = yday.isoformat()
    with open(BOX_STATE, "w") as f:
        json.dump(st, f, indent=1)
    log(f"  NBA box scores in for {yday} ({len(want)} games); site rebuilt, picks graded")


def cmd_status(args):
    rec, t = load_record(), now_utc()
    for sport in args.sports:
        games = [g for g in espn_games(sport) if parse(g["commence_time"]) > t][: args.limit]
        print(f"{sport.upper()}: next {len(games)} games")
        for g in games:
            start = parse(g["commence_time"])
            r = rec.get(g["key"], {})
            parts = []
            for name, opens, closes in windows(start, args.checkpoints):
                v = r.get("dk", {}).get(name)
                if not v:
                    s = f"at {opens.astimezone(CT):%a %I:%M %p}" if opens > t else "due" if closes > t else "passed"
                elif v.get("missed"):
                    s = "missed"
                elif v.get("marked"):
                    s = "marked"
                elif v.get("not_posted"):
                    s = "none posted"
                else:
                    s = f"done ({v['props']})"
                parts.append(f"{name} {s}")
            if r.get("odds"):
                parts.append("PrizePicks pulled")
            print(f"  {start.astimezone(CT):%a %b %d %I:%M %p} CT  {game_label(g):46s} " + " | ".join(parts))


def cmd_moves(args):
    import pandas as pd
    t = pd.Timestamp.now(tz="UTC")
    for sport in args.sports:
        files = glob.glob(os.path.join(OUT, sport, "*", "dk_moves.csv"))
        if not files:
            print(f"{sport.upper()}: no line history yet")
            continue
        m = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
        if not args.all:
            m = m[pd.to_datetime(m.start_time, utc=True) > t]
        if not args.all_moves:
            m = m[m.big.astype(str) == "True"]
        if not len(m):
            print(f"{sport.upper()}: no big moves")
            continue
        m = m.loc[(m.d_line.abs() + m.d_p_over.abs().fillna(0)).sort_values(ascending=False).index]
        print(f"{sport.upper()}: {len(m)} move(s). 'toward OVER' = the market now leans over; an over at the earlier "
              f"line is easier, an under harder.")
        for r in m.itertuples():
            p = (f", over {r.ref_p_over:.0%} -> {r.p_over:.0%}"
                 if pd.notna(r.ref_p_over) and pd.notna(r.p_over) else "")
            fav = f"toward {r.move_favors.upper()}" if isinstance(r.move_favors, str) and r.move_favors else ""
            print(f"  {str(r.player or r.pid):24s} {r.stat:11s} {r.path}{p}  {fav}  ({r.game})")


def cmd_mark(args):
    """Record games' checkpoints as pulled without pulling."""
    with run_lock():
        rec = load_record()
        today = dt.datetime.now(ET).date()
        want = today if args.date == "today" else today + dt.timedelta(days=1) if args.date == "tomorrow" \
            else dt.date.fromisoformat(args.date)
        for sport in args.sports:
            for g in espn_games(sport):
                if parse(g["commence_time"]).astimezone(ET).date() != want:
                    continue
                if args.team and not team_match(g, args.team):
                    continue
                r = rec.setdefault(g["key"], {"sport": sport, "game": game_label(g)})
                r["start"] = g["commence_time"]
                for h in args.checkpoints:
                    r.setdefault("dk", {}).setdefault(cp_name(h), {"at": stamp(), "marked": args.note})
                if args.odds:
                    r.setdefault("odds", {"at": stamp(), "marked": args.note})
                print(f"  marked {sport.upper()} {game_label(g)}")
        save_record(rec)


def cmd_install(args):
    """macOS won't let a bare launchd job read ~/Documents, so launchd opens a tiny AppleScript app
    (~/Applications/PullLines.app) that runs the pull; the app is what holds the Documents permission."""
    import shlex, tempfile
    os.makedirs(OUT, exist_ok=True)
    argv = ["/usr/bin/python3", os.path.join(HERE, "pull_lines.py"), "run", "--sports", *args.sports,
            "--sources", *args.sources, "--checkpoints", *[f"{h:g}" for h in args.checkpoints],
            "--reserve", str(args.reserve)]
    log_path = os.path.join(OUT, "scheduler.log")
    shell = f"cd {shlex.quote(HERE)} && {' '.join(shlex.quote(a) for a in argv)} >> {shlex.quote(log_path)} 2>&1"
    app = os.path.expanduser("~/Applications/PullLines.app")
    os.makedirs(os.path.dirname(app), exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".applescript", delete=False) as f:
        f.write('do shell script "' + shell.replace("\\", "\\\\").replace('"', '\\"') + '"\n')
    subprocess.run(["rm", "-rf", app])
    subprocess.run(["osacompile", "-o", app, f.name], check=True)
    os.remove(f.name)
    info = os.path.join(app, "Contents", "Info.plist")
    subprocess.run(["/usr/libexec/PlistBuddy", "-c", "Add :LSUIElement bool true", info], check=True)
    subprocess.run(["/usr/libexec/PlistBuddy", "-c",
                    "Add :NSDocumentsFolderUsageDescription string 'Saves DraftKings prop lines into odds-prediction.'",
                    info], check=True)
    subprocess.run(["codesign", "--force", "-s", "-", app], capture_output=True)
    plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key><string>{LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/usr/bin/open</string>
    <string>-g</string>
    <string>{app}</string>
  </array>
  <key>StartInterval</key><integer>{args.every * 60}</integer>
  <key>RunAtLoad</key><true/>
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
    print(f"Installed: launchd opens {app} every {args.every} min (and when the Mac wakes); it runs")
    print(f"  {' '.join(argv[1:])}")
    print(f"Log: {log_path}. If macOS asks whether PullLines may access Documents, click Allow.")


def cmd_uninstall(args):
    subprocess.run(["launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}"], capture_output=True)
    if os.path.exists(PLIST):
        os.remove(PLIST)
    subprocess.run(["rm", "-rf", os.path.expanduser("~/Applications/PullLines.app")])
    print("Uninstalled the launchd job.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")

    def common(p):
        p.add_argument("--sports", nargs="+", choices=list(SPORTS), default=["nba", "nfl"])
        p.add_argument("--checkpoints", nargs="+", type=float, default=CHECKPOINTS,
                       help="hours before start for the DraftKings pulls (default 48 24 6)")
        return p

    def pulling(p):
        p.add_argument("--sources", nargs="+", choices=["dk", "odds"], default=["dk"],
                       help="dk = DraftKings via ESPN (free, default); odds = PrizePicks etc. via The Odds API (credits)")
        p.add_argument("--reserve", type=int, default=30, help="never let a PrizePicks pull take credits below this")
        return p

    p = pulling(common(sub.add_parser("run", help="pull whatever is due")))
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--now", action="store_true", help="pull now, outside the checkpoints (use with --team)")
    p.add_argument("--team", nargs="+")
    p.add_argument("--odds-hours", type=float, default=6.0, help="with --sources odds: pull PrizePicks this close to start")
    p.add_argument("--no-box", action="store_true", help="skip the daily NBA box-score refresh and site rebuild")
    p = sub.add_parser("grade", help="pull NBA box scores now and rebuild the NBA site (grades finished nights)")
    p = common(sub.add_parser("status", help="upcoming games and checkpoint state (free)"))
    p.add_argument("--limit", type=int, default=20)
    p = common(sub.add_parser("moves", help="big DraftKings line moves (reads saved files)"))
    p.add_argument("--all", action="store_true", help="include games that started")
    p.add_argument("--all-moves", action="store_true", help="every prop, not just big moves")
    p = common(sub.add_parser("mark", help="record games as pulled without pulling"))
    p.add_argument("--date", default="today", help="today, tomorrow or YYYY-MM-DD (US Eastern)")
    p.add_argument("--team", nargs="+")
    p.add_argument("--odds", action="store_true", help="also mark PrizePicks as pulled")
    p.add_argument("--note", default="marked by hand")
    p = pulling(common(sub.add_parser("install", help="turn on the launchd job")))
    p.add_argument("--every", type=int, default=15, help="minutes between checks (default 15)")
    common(sub.add_parser("uninstall", help="turn off the launchd job"))
    args = ap.parse_args()
    if not args.cmd:
        ap.print_help()
        return
    {"run": cmd_run, "grade": lambda a: refresh_box_scores(now_utc(), force=True), "status": cmd_status, "moves": cmd_moves, "mark": cmd_mark, "install": cmd_install,
     "uninstall": cmd_uninstall}[args.cmd](args)


if __name__ == "__main__":
    main()
