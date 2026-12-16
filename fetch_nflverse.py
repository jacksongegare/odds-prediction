"""Download nflverse (nflfastR) data: play-by-play, weekly player stats, player IDs, injury reports, schedule.

Usage:  python fetch_nflverse.py --seasons 2024 2025 2026 [--out data/nflverse]
Needs: pandas, pyarrow.  Files come from github.com/nflverse/nflverse-data releases
(the same data nflfastR / nflreadr load).
"""
import argparse, os, urllib.error, urllib.request

BASE = "https://github.com/nflverse/nflverse-data/releases/download"
PER_SEASON = {
    "pbp": "pbp/play_by_play_{s}.parquet",
    "player_week": "stats_player/stats_player_week_{s}.parquet",
    "injuries": "injuries/injuries_{s}.parquet",
    "snap_counts": "snap_counts/snap_counts_{s}.parquet",
}
# schedule with roof/stadium, kickoff times and Vegas lines, including upcoming games
SCHEDULE_URL = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"
STATIC = {"players": "players/players.parquet"}

def get(path, dest):
    url = path if path.startswith("http") else f"{BASE}/{path}"
    print("GET", url)
    try:
        urllib.request.urlretrieve(url, dest)
    except urllib.error.HTTPError as e:
        print(f"  skipped ({e.code}); not published yet")

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seasons", nargs="+", type=int, default=[2026])
    ap.add_argument("--out", default="data/nflverse")
    ap.add_argument("--skip-pbp", action="store_true", help="pbp is ~16 MB per season")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    for s in args.seasons:
        for name, tmpl in PER_SEASON.items():
            if name == "pbp" and args.skip_pbp:
                continue
            get(tmpl.format(s=s), os.path.join(args.out, f"{name}_{s}.parquet"))
    for name, path in STATIC.items():
        get(path, os.path.join(args.out, f"{name}.parquet"))
    get(SCHEDULE_URL, os.path.join(args.out, "games.csv"))
    print("done ->", args.out)

if __name__ == "__main__":
    main()
