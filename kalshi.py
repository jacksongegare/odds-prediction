"""Kalshi, read-only: log your sports trades as picks, grade them when the market settles, and compare each
contract's price (its implied %) with the sim's probability. Also scans open NBA/NFL player-prop markets for spots
where the sim disagrees with the price.

This script only ever sends GET requests. It cannot place, change or cancel orders.

Setup (once):
  1. kalshi.com -> Profile Settings (kalshi.com/account/profile) -> API Keys -> Create New API Key.
     Kalshi shows a Key ID and downloads the private key once. It can't be shown again.
  2. Save the private key as kalshi_key.pem next to this script (or set KALSHI_KEY_FILE to its path).
     Then:  chmod 600 kalshi_key.pem
  3. Add the Key ID to .env next to this script:  KALSHI_KEY_ID=your-key-id
  4. python3 kalshi.py check
  Both .env and *.pem are in .gitignore. Signing uses the `cryptography` package if installed, otherwise the
  openssl command (Homebrew's openssl 3+ handles both Kalshi key types).

Usage:
  python3 kalshi.py check                  # is the key working? (shows your balance)
  python3 kalshi.py log                    # pull new fills -> data/kalshi/kalshi_picks.csv, grade settled ones, summary
  python3 kalshi.py log --sport nba        # summary for one sport
  python3 kalshi.py positions              # open positions with today's price and the sim's number
  python3 kalshi.py scan                   # no key needed: open NBA/NFL props where sim and price disagree
  python3 kalshi.py scan --sport nba --min-edge 0.05 --days 1

How a pick is logged
  Every fill becomes one row: the side you ended up holding (YES/NO), contracts, price per contract, and that price
  as an implied %. Selling YES at p is logged as buying NO at 1-p (same payoff at settlement). Player props on
  Kalshi read "Player: 20+ points", which is OVER 19.5, so the sim's P(over 19.5) is the YES probability.
  sim_p is the sim's probability for the side you hold; sim_edge = sim_p - price - Kalshi's fee per contract.
  sim_method: exact = the sim priced that very line; interp = between two lines the sim priced;
  est = one nearby line plus the sim's mean (normal approximation). Blank = the sim had no prediction for it
  (game winners, spreads and totals are logged and graded but the sim doesn't price them).
"""
import argparse, base64, datetime as dt, json, math, os, re, shutil, subprocess, sys, tempfile, time, urllib.error
import urllib.parse, urllib.request
from statistics import NormalDist

import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from picks import load_predictions, norm   # read-only helpers; nothing in picks.py runs on import

BASE = "https://external-api.kalshi.com/trade-api/v2"
OUT_DIR = os.path.join(HERE, "data", "kalshi")
LOG = os.path.join(OUT_DIR, "kalshi_picks.csv")
FEE_RATE = 0.07   # Kalshi taker fee ~ 0.07 * P * (1-P) per contract, rounded up per order (kalshi.com/fee-schedule)

# Kalshi series -> (sport, sim stat). "Protected"/"Precise"/range series are different products and are skipped.
SERIES = {
    "KXNBAPTS": ("nba", "pts"), "KXNBAREB": ("nba", "reb"), "KXNBAAST": ("nba", "ast"), "KXNBA3PT": ("nba", "fg3m"),
    "KXNBAPRA": ("nba", "pra"),
    "KXNFLPASSYDS": ("nfl", "pass_yds"), "KXNFLRSHYDS": ("nfl", "rush_yds"), "KXNFLRECYDS": ("nfl", "rec_yds"),
    "KXNFLREC": ("nfl", "receptions"), "KXNFLPASSTDS": ("nfl", "pass_tds"), "KXNFLTD": ("nfl", "anytime_td"),
}
GAME_SERIES = {"KXNBAGAME", "KXNBASPREAD", "KXNBATOTAL", "KXNFLGAME", "KXNFLSPREAD", "KXNFLTOTAL"}
LOG_COLS = ["fill_id", "created_time", "ticker", "sport", "market", "player", "stat", "line", "action", "side",
            "contracts", "price", "implied_pct", "fee", "is_taker", "sim_p", "sim_edge", "sim_method", "sim_line",
            "game_date", "status", "result", "won", "pnl", "graded_at"]


# ---------------------------------------------------------------- config + signing

def env(name):
    if os.environ.get(name):
        return os.environ[name].strip()
    f = os.path.join(HERE, ".env")
    if os.path.exists(f):
        for line in open(f):
            k, _, v = line.strip().partition("=")
            if k.strip() == name and v.strip():
                return v.strip().strip('"').strip("'")
    return None


def key_setup():
    kid = env("KALSHI_KEY_ID")
    path = os.path.expanduser(env("KALSHI_KEY_FILE") or os.path.join(HERE, "kalshi_key.pem"))
    if not kid or not os.path.exists(path):
        sys.exit("No Kalshi key yet. See the setup steps at the top of kalshi.py:\n"
                 "  1. kalshi.com/account/profile -> API Keys -> Create New API Key\n"
                 f"  2. save the private key as {path} (chmod 600)\n"
                 "  3. add KALSHI_KEY_ID=<key id> to .env\n"
                 "  (scan works without a key)")
    return kid, path


def _signer(path):
    """Returns sign(bytes) -> base64 str. Ed25519 signs the message; RSA uses PSS/SHA-256, salt = digest length."""
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ed25519, padding
        key = serialization.load_pem_private_key(open(path, "rb").read(), password=None)
        if isinstance(key, ed25519.Ed25519PrivateKey):
            return lambda m: base64.b64encode(key.sign(m)).decode()
        pss = padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH)
        return lambda m: base64.b64encode(key.sign(m, pss, hashes.SHA256())).decode()
    except ImportError:
        pass
    exe = next((p for p in ("/opt/homebrew/bin/openssl", "/usr/local/opt/openssl/bin/openssl", shutil.which("openssl"))
                if p and os.path.exists(p)), None)
    if not exe:
        sys.exit("Can't sign requests: install the cryptography package (python3 -m pip install --user cryptography) "
                 "or OpenSSL 3 (brew install openssl).")
    info = subprocess.run([exe, "pkey", "-in", path, "-noout", "-text"], capture_output=True, text=True)
    if info.returncode:
        sys.exit(f"openssl can't read {path}: {info.stderr.strip()}")
    is_ed = "ED25519" in info.stdout.upper()

    def sign(m):
        with tempfile.NamedTemporaryFile(delete=False) as t:
            t.write(m)
        try:
            cmd = ([exe, "pkeyutl", "-sign", "-inkey", path, "-rawin", "-in", t.name] if is_ed else
                   [exe, "dgst", "-sha256", "-sign", path, "-sigopt", "rsa_padding_mode:pss",
                    "-sigopt", "rsa_pss_saltlen:digest", t.name])
            r = subprocess.run(cmd, capture_output=True)
            if r.returncode:
                sys.exit(f"openssl signing failed: {r.stderr.decode().strip()}")
            return base64.b64encode(r.stdout).decode()
        finally:
            os.unlink(t.name)
    return sign


_SIGN = None


def get(path, params=None, auth=False):
    """GET only. path like /portfolio/fills. Retries 429/5xx a few times."""
    global _SIGN
    url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    for attempt in range(4):
        headers = {"User-Agent": "odds-prediction/kalshi-readonly", "Accept": "application/json"}
        if auth:
            kid, kpath = key_setup()
            _SIGN = _SIGN or _signer(kpath)
            ts = str(int(time.time() * 1000))
            msg = ts + "GET" + urllib.parse.urlparse(BASE).path + path   # path only, no query string
            headers.update({"KALSHI-ACCESS-KEY": kid, "KALSHI-ACCESS-TIMESTAMP": ts,
                            "KALSHI-ACCESS-SIGNATURE": _SIGN(msg.encode())})
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")[:300]
            if e.code in (429, 500, 502, 503, 504) and attempt < 3:
                time.sleep(1.5 * 2 ** attempt); continue
            if e.code == 401:
                sys.exit(f"Kalshi said 401 (key rejected): {body}\nCheck KALSHI_KEY_ID matches the key file, "
                         "that it's a production key (not demo), and that your clock is right.")
            sys.exit(f"Kalshi {e.code} on {path}: {body}")
        except urllib.error.URLError as e:
            if attempt < 3:
                time.sleep(1.5 * 2 ** attempt); continue
            sys.exit(f"Can't reach Kalshi: {e.reason}")


def paged(path, key, params=None, auth=False, limit=1000):
    params, cursor = dict(params or {}), None
    while True:
        q = dict(params, limit=limit, **({"cursor": cursor} if cursor else {}))
        r = get(path, q, auth)
        yield from r.get(key, [])
        cursor = r.get("cursor")
        if not cursor:
            return


# ---------------------------------------------------------------- markets + sim

def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def fee(p):
    return FEE_RATE * p * (1 - p) if p is not None else 0.0


_MON = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}


def game_date(ticker):
    """KXNBAPTS-26DEC16SASTOR-... -> 2026-12-16"""
    m = re.match(r"[A-Z0-9]+-(\d{2})([A-Z]{3})(\d{2})", ticker)
    if not m or m.group(2) not in _MON:
        return None
    return dt.date(2000 + int(m.group(1)), _MON[m.group(2)], int(m.group(3)))


def describe(mk):
    """market dict -> sport, stat, player, line (line = floor_strike, YES = over it)."""
    series = mk["ticker"].split("-")[0]
    sport, stat = SERIES.get(series, (None, None))
    if sport is None and series.startswith(("KXNBA", "KXNFL")):
        sport = series[2:5].lower()
    player = None
    if stat:
        sub = mk.get("yes_sub_title") or mk.get("title") or ""
        player = sub.split(":")[0].strip() or None
    line = f(mk.get("floor_strike")) if mk.get("strike_type") == "greater" else None
    return {"series": series, "sport": sport, "stat": stat, "player": player, "line": line,
            "market": mk.get("title") or mk.get("yes_sub_title") or mk["ticker"], "game_date": game_date(mk["ticker"])}


_PRED = {}


def preds(sport):
    if sport not in _PRED:
        p = load_predictions(sport, include_started=True)
        if len(p):
            p = p.copy()
            p["pkey"] = p.player.map(norm)
            # local game date: US games start before ~04:00 UTC next day
            p["gdate"] = (p.start - pd.Timedelta(hours=8)).dt.date
        _PRED[sport] = p
    return _PRED[sport]


def sim_yes(d):
    """The sim's P(YES) for a Kalshi player prop: (p, method, sim_line) or (None, '', None)."""
    if not (d["stat"] and d["player"] and d["line"] is not None):
        return None, "", None
    P = preds(d["sport"])
    if not len(P):
        return None, "", None
    r = P[(P.pkey == norm(d["player"])) & (P.stat == d["stat"])]
    if d["game_date"] is not None and len(r):
        r = r[r.gdate.map(lambda g: abs((g - d["game_date"]).days) <= 1)]
    if not len(r):
        return None, "", None
    r = r.sort_values("line")
    L = d["line"]
    hit = r[(r.line - L).abs() < 1e-9]
    if len(hit):
        return float(hit.p_over.iloc[-1]), "exact", L
    lo, hi = r[r.line < L], r[r.line > L]
    if len(lo) and len(hi):
        a, b = lo.iloc[-1], hi.iloc[0]
        w = (L - a.line) / (b.line - a.line)
        return float(a.p_over + w * (b.p_over - a.p_over)), "interp", None
    # one side only: normal through the sim's mean and the nearest priced line
    row = (lo.iloc[-1] if len(lo) else hi.iloc[0])
    mu, l0, p0 = f(row.sim_mean), float(row.line), float(row.p_over)
    if mu is None or not (0.02 < p0 < 0.98) or abs(L - l0) > max(1.5, 0.35 * max(mu, 1)):
        return None, "", None
    z0 = NormalDist().inv_cdf(1 - p0)
    if abs(z0) < 0.25 or (l0 - mu) / z0 <= 0:
        return None, "", None
    sd = (l0 - mu) / z0
    return float(1 - NormalDist(mu, sd).cdf(L)), "est", l0


_MKT = {}


def market(ticker):
    if ticker not in _MKT:
        _MKT[ticker] = get(f"/markets/{urllib.parse.quote(ticker)}")["market"]
    return _MKT[ticker]


# ---------------------------------------------------------------- commands

def cmd_check(args):
    b = get("/portfolio/balance", auth=True)
    cash = f(b.get("balance_dollars")) or (b.get("balance") or 0) / 100
    pv = f(b.get("portfolio_value_dollars")) or (b.get("portfolio_value") or 0) / 100
    print(f"Key works. Cash ${cash:,.2f}   open positions worth ${pv:,.2f}")


def normalize_fill(fl):
    """-> (action, side_held, price for that side). Selling YES at p = holding NO at 1-p at settlement."""
    yes_p, no_p = f(fl.get("yes_price_dollars")), f(fl.get("no_price_dollars"))
    side, action = fl.get("side"), fl.get("action")
    if side not in ("yes", "no") or action not in ("buy", "sell"):
        side = fl.get("outcome_side")
        # book_side bid = buying YES on the book; for a NO order, hitting the ask (selling YES) = buying NO
        action = "buy" if (side == "yes") == (fl.get("book_side") == "bid") else "sell"
    if action == "buy":
        return "buy", side, (yes_p if side == "yes" else no_p)
    other = "no" if side == "yes" else "yes"
    return "sell", other, (no_p if side == "yes" else yes_p)


def load_log():
    if os.path.exists(LOG):
        return pd.read_csv(LOG, dtype={"fill_id": str, "ticker": str})
    return pd.DataFrame(columns=LOG_COLS)


def cmd_log(args):
    os.makedirs(OUT_DIR, exist_ok=True)
    log = load_log()
    seen = set(log.fill_id.astype(str))
    params = {}
    if len(log) and not args.full:
        last = pd.to_datetime(log.created_time, utc=True, errors="coerce").max()
        if pd.notna(last):
            params["min_ts"] = int(last.timestamp()) - 86400   # overlap a day; duplicates are skipped by fill_id
    new = []
    for fl in paged("/portfolio/fills", "fills", params, auth=True):
        fid = str(fl.get("fill_id") or fl.get("trade_id"))
        if fid in seen:
            continue
        seen.add(fid)
        tk = fl.get("ticker") or fl.get("market_ticker") or ""
        if not tk:
            continue
        if not tk.startswith(("KXNBA", "KXNFL")) and not args.all_markets:
            continue
        d = describe(market(tk))
        action, side, price = normalize_fill(fl)
        n = f(fl.get("count_fp")) or f(fl.get("count")) or 0
        p_yes, method, sim_line = sim_yes(d)
        sp = None if p_yes is None else (p_yes if side == "yes" else 1 - p_yes)
        new.append({"fill_id": fid, "created_time": fl.get("created_time"), "ticker": tk, "sport": d["sport"],
                    "market": d["market"], "player": d["player"], "stat": d["stat"], "line": d["line"],
                    "action": action, "side": side.upper(), "contracts": n, "price": price,
                    "implied_pct": None if price is None else round(100 * price, 1),
                    "fee": f(fl.get("fee_cost")), "is_taker": fl.get("is_taker"),
                    "sim_p": None if sp is None else round(sp, 3),
                    "sim_edge": None if sp is None or price is None else round(sp - price - fee(price), 3),
                    "sim_method": method, "sim_line": sim_line, "game_date": d["game_date"], "status": "open"})
    if new:
        log = pd.concat([log, pd.DataFrame(new)], ignore_index=True) if len(log) else pd.DataFrame(new)
    log = grade(log)
    log = log.sort_values("created_time")
    log[LOG_COLS].to_csv(LOG, index=False)
    print(f"{len(new)} new fill(s) logged -> {os.path.relpath(LOG, HERE)}  ({len(log)} total)")
    summary(log, args.sport)


def grade(log):
    """Fill in result/won/pnl for markets that have settled (public market data, no key needed)."""
    if not len(log):
        return log
    log = log.copy()
    for c in ("result", "won", "pnl", "graded_at"):
        log[c] = log[c].astype(object) if c in log else None
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    for tk in log.loc[log.status != "settled", "ticker"].unique():
        mk = market(tk)
        res = mk.get("result")
        m = log.ticker == tk
        if res not in ("yes", "no"):
            log.loc[m, "status"] = mk.get("status", "open")
            continue
        for i in log.index[m]:
            side, n, p, fe = str(log.at[i, "side"]).lower(), float(log.at[i, "contracts"]), float(log.at[i, "price"]), \
                f(log.at[i, "fee"]) or 0.0
            won = side == res
            log.at[i, "result"], log.at[i, "won"] = res.upper(), won
            log.at[i, "pnl"] = round(n * ((1 - p) if won else -p) - fe, 2)
            log.at[i, "status"], log.at[i, "graded_at"] = "settled", now
    return log


def summary(log, sport=None):
    if sport:
        log = log[log.sport == sport]
    s = log[log.status == "settled"].copy()
    print(f"\nOpen fills: {(log.status != 'settled').sum()}   settled: {len(s)}")
    if not len(s):
        return
    s["won"] = s.won.astype(str).str.lower() == "true"
    s["contracts"], s["price"], s["pnl"] = s.contracts.astype(float), s.price.astype(float), s.pnl.astype(float)
    w = s.contracts
    staked = (w * s.price).sum()
    print(f"Record (fills): {s.won.sum()}-{(~s.won).sum()}   hit rate {s.won.mean():.1%}   "
          f"avg price paid {s.price.mean():.1%}  (you beat the price if hit rate > avg price)")
    print(f"Contract-weighted: won {(w * s.won).sum() / w.sum():.1%} of contracts at avg price {(w * s.price).sum() / w.sum():.1%}")
    print(f"P&L after fees: ${s.pnl.sum():,.2f} on ${staked:,.2f} risked  (ROI {s.pnl.sum() / staked:+.1%})" if staked else "")
    sim = s[s.sim_p.notna()]
    if len(sim):
        sp = sim.sim_p.astype(float)
        print(f"\nWith a sim number ({len(sim)} fills): sim said {sp.mean():.1%}, price said {sim.price.mean():.1%}, "
              f"actual {sim.won.mean():.1%}")
        for lab, m in (("sim agreed (edge > 0)", sim.sim_edge.astype(float) > 0),
                       ("sim disagreed (edge <= 0)", sim.sim_edge.astype(float) <= 0)):
            if m.sum():
                print(f"  {lab:<26} {m.sum():>4} fills  hit {sim.won[m].mean():6.1%}  P&L ${sim.pnl[m].sum():,.2f}")
        ll = lambda p: -(sim.won * pd.Series(p).clip(.01, .99).map(math.log)
                         + (~sim.won) * (1 - pd.Series(p).clip(.01, .99)).map(math.log)).mean()
        print(f"  log loss (lower is better): sim {ll(sp.values):.4f}   Kalshi price {ll(sim.price.values):.4f}")
    by = s.groupby(s.stat.fillna("game")).agg(fills=("won", "size"), hit=("won", "mean"), price=("price", "mean"),
                                               pnl=("pnl", "sum"))
    if len(by) > 1:
        print("\nBy market:")
        for k, r in by.iterrows():
            print(f"  {k:<12} {int(r.fills):>4} fills  hit {r.hit:6.1%}  avg price {r.price:6.1%}  P&L ${r.pnl:,.2f}")


def cmd_positions(args):
    rows = []
    for p in paged("/portfolio/positions", "market_positions", {"count_filter": "position"}, auth=True, limit=200):
        pos = f(p.get("position_fp")) or f(p.get("position")) or 0
        if not pos:
            continue
        mk = market(p["ticker"])
        d = describe(mk)
        side = "yes" if pos > 0 else "no"
        bid = f(mk.get("yes_bid_dollars") if side == "yes" else mk.get("no_bid_dollars"))
        cost = f(p.get("market_exposure_dollars"))
        p_yes, method, _ = sim_yes(d)
        sp = None if p_yes is None else (p_yes if side == "yes" else 1 - p_yes)
        rows.append([d["market"][:48], side.upper(), abs(pos), cost / abs(pos) if cost else None, bid, sp, method])
    if not rows:
        print("No open positions."); return
    print(f"{'market':<48} {'side':<4} {'qty':>6} {'avg $':>6} {'bid':>5} {'sim':>6}")
    for r in rows:
        fmt = lambda x, s: "" if x is None else format(x, s)
        print(f"{r[0]:<48} {r[1]:<4} {r[2]:>6.0f} {fmt(r[3], '6.2f'):>6} {fmt(r[4], '5.2f'):>5} {fmt(r[5], '6.1%'):>6} {r[6]}")


def cmd_scan(args):
    today = dt.date.today()
    out = []
    for series, (sport, stat) in SERIES.items():
        if args.sport and sport != args.sport:
            continue
        if not len(preds(sport)):
            continue
        for mk in paged("/markets", "markets", {"series_ticker": series, "status": "open"}):
            d = describe(mk)
            if d["game_date"] is None or not (0 <= (d["game_date"] - today).days <= args.days):
                continue
            p_yes, method, sim_line = sim_yes(d)
            if p_yes is None or (method == "est" and not args.estimates):
                continue
            ya, na = f(mk.get("yes_ask_dollars")), f(mk.get("no_ask_dollars"))
            for side, p, ask in (("YES", p_yes, ya), ("NO", 1 - p_yes, na)):
                if not ask or ask >= 0.99 or ask <= 0.01:
                    continue
                out.append({"sport": sport.upper(), "game_date": d["game_date"], "player": d["player"], "stat": stat,
                            "kalshi": f"{'OVER' if side == 'YES' else 'UNDER'} {d['line']:g}", "side": side,
                            "ask": ask, "sim_p": round(p, 3), "edge": round(p - ask - fee(ask), 3),
                            "method": method, "volume": f(mk.get("volume_fp")), "ticker": mk["ticker"]})
    if not out:
        print("No Kalshi props matched the sim's predictions. Run the sim's predict first so it has today's players.")
        return
    res = pd.DataFrame(out).sort_values("edge", ascending=False)
    os.makedirs(OUT_DIR, exist_ok=True)
    fpath = os.path.join(OUT_DIR, f"scan_{dt.datetime.now():%Y-%m-%d_%H%M}.csv")
    res.to_csv(fpath, index=False)
    show = res[res.edge >= args.min_edge].head(args.top)
    print(f"{len(res)} Kalshi prices compared with the sim; {len(res[res.edge >= args.min_edge])} with edge >= "
          f"{args.min_edge:.0%} after fees. All saved to {os.path.relpath(fpath, HERE)}\n")
    print(f"{'player':<22} {'stat':<10} {'pick':<12} {'ask':>5} {'sim':>6} {'edge':>6}  method")
    for r in show.itertuples():
        print(f"{r.player[:22]:<22} {r.stat:<10} {r.kalshi:<12} {r.ask:>5.2f} {r.sim_p:>6.1%} {r.edge:>+6.1%}  {r.method}")
    print("\nedge = sim probability - ask price - Kalshi taker fee. The sim's raw probabilities run hot on big"
          "\nedges, so treat these as leads to check, not bets. Read-only: nothing was traded.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    lg = sub.add_parser("log")
    lg.add_argument("--sport", choices=["nba", "nfl"])
    lg.add_argument("--full", action="store_true", help="re-read your whole fill history, not just recent fills")
    lg.add_argument("--all-markets", action="store_true", help="also log non-NBA/NFL markets")
    sub.add_parser("positions")
    sc = sub.add_parser("scan")
    sc.add_argument("--sport", choices=["nba", "nfl"])
    sc.add_argument("--days", type=int, default=2, help="games from today through this many days ahead")
    sc.add_argument("--min-edge", type=float, default=0.03)
    sc.add_argument("--top", type=int, default=25)
    sc.add_argument("--estimates", action="store_true", help="include lines the sim didn't price directly (est)")
    args = ap.parse_args()
    {"check": cmd_check, "log": cmd_log, "positions": cmd_positions, "scan": cmd_scan}[args.cmd](args)


if __name__ == "__main__":
    main()
