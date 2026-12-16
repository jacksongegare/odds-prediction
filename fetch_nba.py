"""Download free NBA data: player box scores, team box scores and the schedule (hoopR / sportsdataverse),
plus ESPN's current injury report.

Usage:  python3 fetch_nba.py --seasons 2025 2026 2027 [--out data/nba]
Seasons are named by the year they end: 2027 = the 2026-27 season.
Needs: pandas, pyarrow.

- Box scores and schedule: parquet files from github.com/sportsdataverse/sportsdataverse-data releases
  (ESPN data, rebuilt every day by hoopR; the NBA's version of nflverse). Free, no key.
- Injuries: ESPN's public injury feed (site.api.espn.com). Unofficial; it can change without notice.
  Saved as data/nba/injuries_current.csv with the time it was pulled.
"""
import argparse, csv, datetime as dt, json, os, urllib.error, urllib.request

BASE = "https://github.com/sportsdataverse/sportsdataverse-data/releases/download"
PER_SEASON = {
    "player_box": "espn_nba_player_boxscores/player_box_{s}.parquet",
    "team_box": "espn_nba_team_boxscores/team_box_{s}.parquet",
    "schedule": "espn_nba_schedules/nba_schedule_{s}.parquet",
}
INJURY_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"}


def get(path, dest):
    url = path if path.startswith("http") else f"{BASE}/{path}"
    print("GET", url)
    try:
        urllib.request.urlretrieve(url, dest)
    except urllib.error.HTTPError as e:
        print(f"  skipped ({e.code}); not published yet")


def fetch_injuries(out):
    """ESPN injuries -> csv (team, player, position, status, injury, detail, return date)."""
    print("GET", INJURY_URL)
    try:
        with urllib.request.urlopen(urllib.request.Request(INJURY_URL, headers=UA), timeout=30) as r:
            payload = json.load(r)
    except Exception as e:  # never lose the box scores over the injury feed
        print(f"  injury feed unavailable ({e}); use --out on nba_sim.py predict for known injuries")
        return
    rows, now = [], dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    for t in payload.get("injuries", []):
        team_name = t.get("displayName") or ""
        for i in t.get("injuries", []):
            a = i.get("athlete") or {}
            team = (a.get("team") or {}).get("abbreviation") or ""
            det = i.get("details") or {}
            rows.append({
                "team": team, "team_name": team_name,
                "athlete_id": str(a.get("id") or ((a.get("links") or [{}])[0].get("href", "").split("/id/")[-1].split("/")[0])),
                "player": a.get("displayName") or a.get("fullName"),
                "pos": (a.get("position") or {}).get("abbreviation", ""),
                "status": i.get("status") or (i.get("type") or {}).get("description", ""),
                "injury": " ".join(x for x in [det.get("side") if det.get("side") not in (None, "Not Specified") else None,
                                               det.get("type")] if x) or "",
                "detail": i.get("shortComment") or "",
                "return_date": det.get("returnDate", ""),
                "updated": i.get("date", ""), "pulled_at": now,
            })
    if not rows:
        print("  injury feed returned no players (format may have changed)")
        return
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)
    by = {}
    for r in rows:
        by[r["status"]] = by.get(r["status"], 0) + 1
    print(f"  {len(rows)} players on the injury report ({', '.join(f'{k} {v}' for k, v in sorted(by.items()))}) -> {out}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seasons", nargs="+", type=int, default=[2027],
                    help="season end years: 2027 = 2026-27. The sim wants the current season plus 1-2 before it.")
    ap.add_argument("--out", default="data/nba")
    ap.add_argument("--no-injuries", action="store_true")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    for s in args.seasons:
        for name, tmpl in PER_SEASON.items():
            get(tmpl.format(s=s), os.path.join(args.out, f"{name}_{s}.parquet"))
    if not args.no_injuries:
        fetch_injuries(os.path.join(args.out, "injuries_current.csv"))
    print("done ->", args.out)


if __name__ == "__main__":
    main()
