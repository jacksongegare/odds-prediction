const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;

export const kickoff = iso => {
  const d = new Date(iso);
  return {
    date: d,
    day: d.toLocaleDateString(undefined, { weekday: 'long', timeZone: tz }),
    dayShort: d.toLocaleDateString(undefined, { weekday: 'short', timeZone: tz }),
    dateLabel: d.toLocaleDateString(undefined, { month: 'short', day: 'numeric', timeZone: tz }),
    time: d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit', timeZone: tz }),
    zone: d.toLocaleTimeString(undefined, { timeZoneName: 'short', timeZone: tz }).split(' ').pop()
  };
};

export const pct = (p, digits = 0) => (p == null ? '–' : `${(p * 100).toFixed(digits)}%`);

export const num = (v, digits = 1) => (v == null ? '–' : Number.isInteger(v) ? String(v) : v.toFixed(digits));

export const moneyline = v => (v == null ? null : v > 0 ? `+${Math.round(v)}` : String(Math.round(v)));

// nflverse spread_line: positive means the home team is favoured by that many points.
export const spreadLabel = g => {
  if (g.spread == null) return null;
  if (g.spread === 0) return 'Pick’em';
  const fav = g.spread > 0 ? g.home : g.away;
  return `${fav} −${Math.abs(g.spread)}`;
};

export const roofLabel = r =>
  ({ dome: 'Dome', closed: 'Roof closed', open: 'Roof open', outdoors: 'Outdoors', unknown: 'Retractable roof (TBD)' })[r] || r;

export const updatedLabel = iso => {
  if (!iso) return '';
  const d = new Date(iso);
  return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' });
};

export const dateRange = (a, b) => {
  const f = d => new Date(`${d}T12:00:00`).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
  return a === b ? f(a) : `${f(a)} – ${f(b)}`;
};
