export const TD_STATS = new Set(['pass_tds', 'rush_tds', 'rec_tds', 'rush_rec_tds', 'anytime_td']);

// Hit rate over graded props (pushes and ungraded left out).
export function grade(props, { noTd = false } = {}) {
  let n = 0, hits = 0, sn = 0, shits = 0;
  for (const p of props) {
    if (p.result !== 'HIT' && p.result !== 'miss') continue;
    if (noTd && TD_STATS.has(p.stat)) continue;
    n++;
    if (p.result === 'HIT') hits++;
    if (p.edge >= 0.6) { sn++; if (p.result === 'HIT') shits++; }
  }
  return { n, hits, rate: n ? hits / n : null, strongN: sn, strongHits: shits, strongRate: sn ? shits / sn : null };
}

export const weekProps = w => w.games.flatMap(g => g.props.map(p => ({ ...p, game: g })));
