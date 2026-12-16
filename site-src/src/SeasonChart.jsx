import { useMemo, useRef, useState } from 'react';
import { gsap } from 'gsap';
import { useGSAP } from '@gsap/react';
import { grade, weekProps, TD_STATS } from './grading.js';
import { STAT_LABEL } from './teams.js';
import { pct } from './format.js';

const TICKS = [0, 0.25, 0.5, 0.75, 1];
const BREAKEVEN = 0.577; // PrizePicks 2-pick power play, per leg

export default function SeasonChart({ weeks, current, onPick, noTd, setNoTd }) {
  const ref = useRef(null);
  const [hover, setHover] = useState(null);
  const rows = useMemo(() => weeks.map(w => ({ w, g: grade(weekProps(w), { noTd }) })), [weeks, noTd]);
  const all = useMemo(() => weeks.filter(w => w.kind === 'backtest').flatMap(weekProps), [weeks]);
  const byStat = useMemo(() => {
    const m = {};
    all.forEach(p => (m[p.stat] = m[p.stat] || []).push(p));
    return Object.entries(m)
      .filter(([s]) => !(noTd && TD_STATS.has(s)))
      .map(([s, ps]) => ({ stat: s, ...grade(ps) }))
      .filter(r => r.n)
      .sort((a, b) => b.n - a.n);
  }, [all, noTd]);
  const tot = grade(all, { noTd });

  useGSAP(
    () => {
      if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
      gsap.from('.sc-bar-fill', {
        scaleY: 0, transformOrigin: 'bottom', duration: 0.9, stagger: 0.04, ease: 'expo.out',
        scrollTrigger: { trigger: ref.current, start: 'top 85%', once: true }
      });
    },
    { scope: ref, dependencies: [noTd] }
  );

  const hv = hover != null ? rows.find(r => r.w.week === hover) : null;

  return (
    <div className="sc" ref={ref}>
      <div className="sc-toolbar">
        <label className="switch">
          <input type="checkbox" checked={noTd} onChange={e => setNoTd(e.target.checked)} />
          <span>Leave out TD props</span>
        </label>
        <p className="sc-total">
          Season: <b>{pct(tot.rate, 1)}</b> of {tot.n.toLocaleString()} picks hit · picks at 60%+: <b>{pct(tot.strongRate, 1)}</b> of {tot.strongN.toLocaleString()}
        </p>
      </div>

      <div className="sc-plot">
        <div className="sc-axis" aria-hidden="true">
          {TICKS.map(t => <span key={t} style={{ bottom: `${t * 100}%` }}>{pct(t)}</span>)}
        </div>
        <div className="sc-area">
          {TICKS.map(t => <span key={t} className="sc-grid" style={{ bottom: `${t * 100}%` }} aria-hidden="true" />)}
          <span className="sc-ref" style={{ bottom: `${BREAKEVEN * 100}%` }} aria-hidden="true"><em>57.7% power-play break-even</em></span>
          <ul className="sc-bars">
            {rows.map(({ w, g }) => {
              const graded = w.kind === 'backtest' && g.rate != null;
              return (
                <li key={w.week}>
                  <button
                    type="button"
                    className={`sc-bar sc-${w.kind}${w.week === current ? ' is-current' : ''}`}
                    onClick={() => onPick(w.week)}
                    onMouseEnter={() => setHover(w.week)}
                    onMouseLeave={() => setHover(null)}
                    onFocus={() => setHover(w.week)}
                    onBlur={() => setHover(null)}
                    aria-label={`Week ${w.week}: ${graded ? `${g.hits} of ${g.n} picks hit, ${pct(g.rate, 1)}` : w.kind === 'live' ? 'this week, not graded yet' : 'upcoming'}`}
                  >
                    {graded ? <span className="sc-bar-fill" style={{ height: `${g.rate * 100}%` }} /> : <span className="sc-bar-ghost">{w.kind === 'live' ? 'Live' : ''}</span>}
                    <span className="sc-x">{w.week}</span>
                  </button>
                </li>
              );
            })}
          </ul>
          {hv && hv.w.kind === 'backtest' && hv.g.rate != null && (
            <div className="sc-tip" style={{ left: `${((rows.indexOf(hv) + 0.5) / rows.length) * 100}%`, bottom: `${hv.g.rate * 100}%` }} role="status">
              <strong>Week {hv.w.week}</strong>
              <span>{pct(hv.g.rate, 1)} hit · {hv.g.hits}/{hv.g.n}</span>
              <span className="muted">60%+ picks: {pct(hv.g.strongRate, 1)} of {hv.g.strongN}</span>
            </div>
          )}
        </div>
      </div>
      <p className="sc-xlabel" aria-hidden="true">Week</p>

      <div className="sc-table-wrap">
        <table className="sc-table">
          <caption>Season hit rate by prop type{noTd ? ' (TD props left out)' : ''}</caption>
          <thead>
            <tr><th scope="col">Prop</th><th scope="col">Picks</th><th scope="col">Hit rate</th><th scope="col">Picks at 60%+</th><th scope="col">Their hit rate</th></tr>
          </thead>
          <tbody>
            {byStat.map(r => (
              <tr key={r.stat}>
                <th scope="row">{STAT_LABEL[r.stat] || r.stat}</th>
                <td>{r.n.toLocaleString()}</td>
                <td><span className="sc-cell-bar" style={{ '--r': r.rate }} aria-hidden="true" />{pct(r.rate, 1)}</td>
                <td>{r.strongN.toLocaleString()}</td>
                <td>{pct(r.strongRate, 1)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
