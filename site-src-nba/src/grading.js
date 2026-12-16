export const TD_STATS = new Set();   // NFL leftover: no NBA stat is left out by default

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

// Result tag text and colour class. Void: the player sat, so the sites refund the pick.
export const resultLabel = r => ({ HIT: 'Hit', miss: 'Miss', push: 'Push', void: 'Void' })[r] || r;
export const resultClass = r => `tag tag-${r === 'HIT' ? 'hit' : r === 'miss' ? 'miss' : 'push'}`;
export const resultText = p => `${resultLabel(p.result)} · ${p.result === 'void' ? 'did not play' : `actual ${p.actual == null ? '–' : Number.isInteger(p.actual) ? p.actual : p.actual.toFixed(1)}`}`;

// Real-line picks, night by night (ET date of tip-off): games you ran predict on, once they're final.
export function nightlyRecords(weeks) {
  const nights = new Map();
  for (const w of weeks) for (const g of w.games) {
    if (!g.final || !g.real_lines || !g.props.length) continue;
    const date = new Date(g.kickoff).toLocaleDateString('en-CA', { timeZone: 'America/New_York' });
    if (!nights.has(date)) nights.set(date, { date, week: w.week, games: [], props: [] });
    const n = nights.get(date);
    n.games.push(g);
    n.props.push(...g.props);
  }
  return [...nights.values()].sort((a, b) => b.date.localeCompare(a.date)).map(n => ({
    ...n, ...grade(n.props),
    push: n.props.filter(p => p.result === 'push').length,
    void: n.props.filter(p => p.result === 'void').length,
    perGame: n.games.map(g => ({ g, ...grade(g.props) }))
  }));
}
