import { STAT_LABEL } from './teams.js';
import { pct } from './format.js';

// How a graded week (or the whole season) went, broken down several ways. Graded against stand-in lines.
const GROUPS = [
  ['Yards and receptions', ['pass_yds', 'rush_yds', 'rec_yds', 'receptions']],
  ['Longest play', ['rec_long', 'rush_long']],
  ['Touchdowns', ['pass_tds', 'rush_tds', 'rec_tds', 'rush_rec_tds']],
];
const BINS = [[0.5, 0.55], [0.55, 0.6], [0.6, 0.65], [0.65, 0.7], [0.7, 1.01]];

function tally(props) {
  const g = props.filter(p => p.result === 'HIT' || p.result === 'miss');
  const hits = g.filter(p => p.result === 'HIT').length;
  return { n: g.length, hits, rate: g.length ? hits / g.length : null, exp: g.length ? g.reduce((s, p) => s + p.edge, 0) / g.length : null };
}

function Row({ label, t }) {
  return (
    <tr>
      <th scope="row">{label}</th>
      <td>{t.n}</td>
      <td className={t.rate == null || t.n < 5 ? '' : t.rate >= 0.577 ? 'bd-good' : t.rate < 0.5 ? 'bd-bad' : ''}>{pct(t.rate, 1)}</td>
      <td className="muted">{pct(t.exp, 1)}</td>
    </tr>
  );
}

function Table({ title, rows }) {
  return (
    <div className="bd-card">
      <h3>{title}</h3>
      <table className="bd-table">
        <thead><tr><th scope="col"><span className="sr-only">Group</span></th><th scope="col">Picks</th><th scope="col">Hit</th><th scope="col">Sim said</th></tr></thead>
        <tbody>{rows}</tbody>
      </table>
    </div>
  );
}

export default function Breakdown({ props, scope }) {
  const graded = props.filter(p => p.result === 'HIT' || p.result === 'miss');
  if (!graded.length) return null;
  const all = tally(graded);
  const strong = tally(graded.filter(p => p.edge >= 0.6));
  const present = GROUPS.map(([label, stats]) => [label, stats.filter(s => graded.some(p => p.stat === s))]).filter(([, s]) => s.length);
  return (
    <div className="bd">
      <div className="bd-head">
        <div className="bd-stat"><span className="bd-big">{pct(all.rate, 1)}</span><span className="muted">of {all.n} picks hit ({scope})</span></div>
        <div className="bd-stat"><span className="bd-big">{pct(strong.rate, 1)}</span><span className="muted">of {strong.n} picks at 60%+ hit</span></div>
        <div className="bd-stat"><span className="bd-big">{pct(all.exp, 1)}</span><span className="muted">is what the sim expected, on average</span></div>
      </div>
      <div className="bd-grid">
        <Table title="By prop type" rows={present.flatMap(([label, stats]) => [
          <Row key={label} label={label} t={tally(graded.filter(p => stats.includes(p.stat)))} />,
          ...stats.map(s => <Row key={s} label={<span className="bd-indent">{STAT_LABEL[s] || s}</span>} t={tally(graded.filter(p => p.stat === s))} />),
        ])} />
        <Table title="Calibration" rows={BINS.map(([lo, hi]) => (
          <Row key={lo} label={hi > 1 ? 'Sim said 70%+' : `Sim said ${Math.round(lo * 100)}–${Math.round(hi * 100)}%`} t={tally(graded.filter(p => p.edge >= lo && p.edge < hi))} />
        ))} />
        <Table title="Over vs. under" rows={[
          <Row key="o" label="Over picks" t={tally(graded.filter(p => p.pick === 'OVER'))} />,
          <Row key="u" label="Under picks" t={tally(graded.filter(p => p.pick === 'UNDER'))} />,
          <Row key="o6" label="Over, 60%+" t={tally(graded.filter(p => p.pick === 'OVER' && p.edge >= 0.6))} />,
          <Row key="u6" label="Under, 60%+" t={tally(graded.filter(p => p.pick === 'UNDER' && p.edge >= 0.6))} />,
        ]} />
      </div>
      <p className="bd-note muted">“Sim said” is the average probability the sim gave those picks. When “Hit” is close to it, the sim is calibrated. Green clears 57.7%, the break-even for a 2-pick power play. Everything here is graded against stand-in lines (each player’s median of his previous 8 games; TDs at 0.5, pass TDs at 1.5), not real PrizePicks lines.</p>
    </div>
  );
}
