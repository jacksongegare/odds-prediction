"""Lines from several pick'em sites (PrizePicks, Underdog, DraftKings Pick6, ParlayPlay) for the same prop.

The fetchers save one row per site, side and line. The sims simulate each distinct line once and keep a
`books` column (JSON) that says which sites post that line, with their payout multipliers when the API sends them.
The map then groups a player's lines into one prop and ranks the sites by the sim's chance of hitting at each.
"""
import json
import math

import numpy as np
import pandas as pd

BOOK_LABEL = {"prizepicks": "PrizePicks", "underdog": "Underdog", "pick6": "DK Pick6", "parlayplay": "ParlayPlay",
              "dabble_us_dfs": "Dabble", "betr_us_dfs": "Betr", "fliff": "Fliff",
              "draftkings": "DraftKings"}
# Sites that pay by multiplier; any other bookmaker (Fliff) is a sportsbook whose American price matters.
DFS_BOOKS = {"prizepicks", "underdog", "pick6", "parlayplay", "dabble_us_dfs", "betr_us_dfs"}


def _f(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(v) else v


def attach_books(pp, keys=("player_name", "stat", "line_score")):
    """One row per (player, stat, line) with a `books` column: [{"book", "mult_over", "mult_under"}, ...]."""
    if not len(pp):
        pp = pp.copy(); pp["books"] = []
        return pp
    pp = pp.copy()
    if "bookmaker" not in pp:
        pp["bookmaker"] = "prizepicks"
    pp["bookmaker"] = pp.bookmaker.fillna("prizepicks").astype(str)
    side = pp.side.astype(str).str.lower() if "side" in pp else pd.Series("", index=pp.index)
    mult = pp["multiplier"] if "multiplier" in pp else pd.Series(None, index=pp.index)
    price = pp["price"] if "price" in pp else pd.Series(None, index=pp.index)
    books = {}
    for k, b, s, m, px in zip(zip(*[pp[c] for c in keys]), pp.bookmaker, side, mult, price):
        d = books.setdefault(k, {}).setdefault(b, {"book": b})
        u = s in ("under", "no")
        m = _f(m)
        if m is not None:
            d["mult_under" if u else "mult_over"] = m
        px = _f(px)
        if px is not None and b not in DFS_BOOKS:
            d["price_under" if u else "price_over"] = px
    out = pp.drop_duplicates(list(keys)).copy()
    out["books"] = [json.dumps(list(books[k].values())) for k in zip(*[out[c] for c in keys])]
    return out


def drop_started(pp, include_started=False):
    """Leave out props for games that have already started. Their lines are in-game lines, and a new predictions
    file for them would replace the pregame pick that the map shows and grades (newest file wins)."""
    if include_started or not len(pp) or "start_time" not in pp:
        return pp
    st = pd.to_datetime(pp.start_time, utc=True, errors="coerce")
    started = st.notna() & (st <= pd.Timestamp.now(tz="UTC"))
    if started.any():
        print(f"Skipping {int(started.sum())} props for games that already started (--include-started keeps them).")
    return pp[~started]


def _books(v):
    if isinstance(v, str) and v.startswith("["):
        try:
            return json.loads(v)
        except ValueError:
            pass
    return [{"book": "prizepicks"}]   # predictions made before multi-site pulls were PrizePicks only


def newest_per_prop(pr, keys):
    """Keep, for each prop, every line from the newest predictions file that has it."""
    if not len(pr):
        return pr
    newest = pr.groupby(list(keys)).src_mtime.transform("max")
    pr = pr[pr.src_mtime == newest]
    multi = pr["books"].astype(str).str.startswith("[") if "books" in pr else pd.Series(False, index=pr.index)
    # files from before multi-site pulls: one row per prop and line (PrizePicks can post a second, alternate line)
    old = pr[~multi].drop_duplicates(list(keys) + ["line"], keep="last")
    return pd.concat([old, pr[multi].drop_duplicates(list(keys) + ["line"], keep="last")]).sort_index()


def merge_lines(p, rows, num):
    """Fill the prop dict `p` (built from the headline row) with every site's line, best first.

    rows: the prediction rows for this player and stat (one per distinct line). Each site gets the sim's
    pick at its own line and the chance that pick hits (pushes left out, as on the sites)."""
    sites = []
    for r in rows:
        po, pu = _f(r.p_over), _f(r.p_under)
        if po is None or pu is None:
            continue
        pick = "OVER" if po > pu else "UNDER"
        for b in _books(getattr(r, "books", None)):
            s = {"book": b["book"], "label": BOOK_LABEL.get(b["book"], b["book"]), "line": num(r.line),
                 "pick": pick, "p": num(max(po, pu), 3), "p_over": num(po, 3), "p_under": num(pu, 3)}
            push = _f(getattr(r, "p_push", None))
            if push is not None and push > 0.005:
                s["push"] = num(push, 3)   # whole-number line: chance it lands exactly on it (refunded/void)
            m = b.get("mult_over" if pick == "OVER" else "mult_under")
            if m is not None and abs(m - 1) > 1e-6:
                s["mult"] = round(m, 2)
            px = b.get("price_over" if pick == "OVER" else "price_under")
            if px is not None:
                s["price"] = int(px)   # sportsbook (Fliff): American odds on the sim's pick
            res = getattr(r, "result", None)
            if isinstance(res, str) and res in ("HIT", "miss", "push", "void"):
                # the result column grades the row's own pick, which is this site's pick
                s["result"] = res
            sites.append(s)
    if len(sites) < 2 and not any(s["book"] != "prizepicks" for s in sites):
        return p   # PrizePicks only: nothing to compare
    sites.sort(key=lambda s: (-(s["p"] or 0), s["label"]))
    for i, s in enumerate(sites):
        s["rank"] = i + 1
    p["books"] = sites
    p["best_book"] = sites[0]["book"]
    return p


def pick_headline(rows):
    """The row whose line the card leads with: PrizePicks if it posts the prop, else the most common line."""
    for r in rows:
        if any(b["book"] == "prizepicks" for b in _books(getattr(r, "books", None))):
            return r
    return max(rows, key=lambda r: len(_books(getattr(r, "books", None))))


def anchor_to_market(x, line_mkt, q_mkt, line_target, rng=None):
    """Chance of going over `line_target` after stretching the sim's distribution `x` so that its chance of going
    over the sportsbook's line matches the book's no-vig price. The book sets where the distribution sits; the sim
    only supplies its shape (how fast the chance changes between lines). Pushes are excluded."""
    x = np.asarray(x, dtype=float)
    if not len(x) or not np.isfinite(q_mkt):
        return np.nan
    rng = rng or np.random.default_rng(0)
    xc = np.maximum(x + rng.uniform(-0.5, 0.5, len(x)), 0.01)      # spread counts over their whole unit
    xs = np.sort(xc)
    want = np.clip(q_mkt, 0.02, 0.98)
    lo, hi = 0.2, 5.0
    for _ in range(40):                                            # scale k so that P(k * x > line_mkt) = q_mkt
        k = (lo * hi) ** 0.5
        p = 1 - np.searchsorted(xs, line_mkt / k, side="right") / len(xs)
        lo, hi = (k, hi) if p < want else (lo, k)
    k = (lo * hi) ** 0.5
    y = np.round(k * xc - 1e-9)                                    # back to whole numbers
    po, pu = (y > line_target).mean(), (y < line_target).mean()
    return po / max(po + pu, 1e-9)


def load_line_moves(sport, norm, root="data/lines"):
    """DraftKings line history saved by pull_lines.py: {(ESPN game id, norm(player), stat): move row}."""
    import glob, os
    files = glob.glob(os.path.join(root, sport, "*", "dk_moves.csv"))
    if not files:
        return {}
    m = pd.concat([pd.read_csv(f) for f in files], ignore_index=True).sort_values("at")
    return {(str(r.game_id), norm(r.player), r.stat): r for r in m.itertuples() if isinstance(r.player, str)}


def line_move(moves, game_id, player, stat, pick, line, norm):
    """How DraftKings' line for this prop moved (open -> latest pull), and whether that helps the sim's pick.

    The move 'helps' when DraftKings' line went the pick's way: up for an Over, down for an Under (or, at an unchanged
    line, the price moved toward the pick). Then the pick's line is easier to beat than the market first thought.
    vs_dk: DraftKings' latest line minus the pick's line; positive means DK now sits above the line you'd play."""
    r = moves.get((str(game_id), norm(player), stat))
    if r is None:
        return None
    fav = r.move_favors if isinstance(r.move_favors, str) else ""
    first = _f(r.open_line) if _f(r.open_line) is not None else _f(r.first_line)
    out = {"path": r.path, "from": first, "to": _f(r.line), "d": _f(r.d_line),
           "dp": _f(r.d_p_over), "favors": fav, "big": str(r.big) == "True", "at": r.at}
    if fav and pick in ("OVER", "UNDER"):
        out["helps"] = fav == pick.lower()
    if _f(line) is not None and out["to"] is not None:
        out["vs_dk"] = round(out["to"] - _f(line), 1)
    return out


def players_out(path="players_out.txt"):
    """Names in players_out.txt (one per line, '#' starts a comment): players known to be out whom the injury
    report doesn't list (retired, personal, late scratch). The cloud job reads it on every run."""
    try:
        with open(path) as f:
            return [ln.split("#", 1)[0].strip() for ln in f if ln.split("#", 1)[0].strip()]
    except FileNotFoundError:
        return []
