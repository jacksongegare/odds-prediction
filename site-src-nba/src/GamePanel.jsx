import { useEffect, useMemo, useRef, useState } from 'react';
import { gsap } from 'gsap';
import { useGSAP } from '@gsap/react';
import { STAT_GROUP, STAT_LABEL, team, tier } from './teams.js';
import { kickoff, num, pct, spreadLabel, updatedLabel } from './format.js';
import { resultClass, resultLabel, resultText } from './grading.js';

function TeamBadge({ abbr, size = 'md' }) {
  const t = team(abbr);
  return (
    <span className={`team-badge ${size}`} style={{ '--c': t.color }}>
      <span className="tb-abbr">{abbr}</span>
    </span>
  );
}

export function ProbBar({ p }) {
  const push = Math.max(0, 1 - (p.p_over ?? 0) - (p.p_under ?? 0));
  return (
    <div className="prob" role="img" aria-label={`Over ${pct(p.p_over)}, under ${pct(p.p_under)}${push > 0.005 ? `, push ${pct(push)}` : ''}`}>
      <div className="prob-track">
        <span className={`prob-over${p.pick === 'OVER' ? ' is-pick' : ''}`} style={{ '--w': p.p_over }} />
        {push > 0.005 && <span className="prob-push" style={{ '--w': push }} />}
        <span className={`prob-under${p.pick === 'UNDER' ? ' is-pick' : ''}`} style={{ '--w': p.p_under }} />
        <span className="prob-mid" aria-hidden="true" />
      </div>
      <div className="prob-legend" aria-hidden="true">
        <span className={p.pick === 'OVER' ? 'is-pick' : ''}>Over {pct(p.p_over)}</span>
        {push > 0.005 && <span className="muted">Push {pct(push)}</span>}
        <span className={p.pick === 'UNDER' ? 'is-pick' : ''}>Under {pct(p.p_under)}</span>
      </div>
    </div>
  );
}

// Every site's line for this prop, ranked by the sim's chance of hitting there (shown when 2+ sites post it).
// eslint-disable-next-line no-unused-vars -- kept for multi-site pulls; the map shows DraftKings only
function BookLines({ p }) {
  if (!p.books || p.books.length < 2) return null;
  const best = p.books[0];
  const lines = new Set(p.books.map(b => b.line));
  return (
    <div className="books">
      <p className="books-head">
        {lines.size > 1
          ? <>Best line: <b>{best.label}</b> {best.pick === 'OVER' ? 'over' : 'under'} {num(best.line)} hits {pct(best.p)} in the sim</>
          : <>Same line ({num(best.line)}) on every site that posts it</>}
      </p>
      <table className="books-table">
        <caption className="sr-only">{p.player} {STAT_LABEL[p.stat] || p.stat}: line on each site, ranked by the sim’s hit chance</caption>
        <thead>
          <tr><th scope="col">#</th><th scope="col">Site</th><th scope="col">Line</th><th scope="col">Sim pick</th><th scope="col">Hit chance</th></tr>
        </thead>
        <tbody>
          {p.books.map(b => (
            <tr key={`${b.book}-${b.line}`} className={b.rank === 1 && lines.size > 1 ? 'is-best' : ''}>
              <td className="tabnum">{b.rank}</td>
              <th scope="row">
                {b.label}
                {b.mult != null && <span className="books-mult" title="Payout multiplier on this pick (1x is standard)"> {b.mult}x</span>}
                {b.price != null && <span className="books-mult" title="Sportsbook odds on this pick (American)"> {b.price > 0 ? `+${b.price}` : b.price}</span>}
              </th>
              <td className="tabnum">{num(b.line)}</td>
              <td className={b.pick === 'OVER' ? 'side-over' : 'side-under'}>{b.pick === 'OVER' ? 'Over' : 'Under'}</td>
              <td className="tabnum">
                {pct(b.p)}
                {b.push != null && <span className="muted" title="Chance he lands exactly on this whole-number line (the pick is refunded)"> · push {pct(b.push)}</span>}
                {b.result && <span className={resultClass(b.result)}>{resultLabel(b.result)}</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

const moveSize = m => (m ? Math.abs(m.d || 0) + Math.abs(m.dp || 0) * 10 : 0);
const showMove = m => m && (m.big || Math.abs(m.vs_dk || 0) >= 1);

// DraftKings' line history for this prop (pull_lines.py: opening line, then pulls 2 days, 1 day and 6 hours out).
function LineMove({ p }) {
  const m = p.move;
  if (!showMove(m)) return null;
  const side = p.pick === 'OVER' ? 'Over' : 'Under';
  const tone = m.helps == null ? 'neutral' : m.helps ? 'helps' : 'hurts';
  const what = m.d
    ? <>DraftKings moved <b>{num(m.from)} → {num(m.to)}</b></>
    : <>DraftKings held <b>{num(m.to)}</b>, price moved {Math.round(Math.abs(m.dp || 0) * 100)} pts</>;
  const verdict = m.helps == null ? '' : m.helps ? `toward your ${side}: easier to hit` : `against your ${side}: harder to hit`;
  const gap = m.vs_dk ? ` DK now sits ${num(Math.abs(m.vs_dk))} ${m.vs_dk > 0 ? 'above' : 'below'} this line.` : '';
  return (
    <p className={`line-move line-move-${tone}`} title={`DraftKings line history: ${m.path}.${gap}`}>
      <span className="line-move-icon" aria-hidden="true">{m.favors === 'over' ? '▲' : m.favors === 'under' ? '▼' : '•'}</span>
      <span>{what}{verdict ? <>, {verdict}</> : null}.{gap}</span>
    </p>
  );
}

// DraftKings' price on the sim's pick, and the hit rate that price needs to break even.
const dkBook = p => p.books?.find(b => b.book === 'draftkings' && b.price != null);
const breakEven = price => (price < 0 ? -price / (-price + 100) : 100 / (price + 100));

function PropRow({ p }) {
  const t = tier(p.edge);
  return (
    <li className={`prop${p.result === 'HIT' ? ' is-hit' : p.result === 'miss' ? ' is-miss' : ''}`}>
      <div className="prop-head">
        <span className="team-dot" style={{ '--c': team(p.team).color }} aria-hidden="true" />
        <div className="prop-who">
          <span className="prop-player">
            {p.player}
            {p.q && <abbr className="tag tag-q" title="Questionable or day-to-day. The odds count only the games he plays; props are void if he sits.">Q</abbr>}
          </span>
          <span className="prop-stat">
            {STAT_LABEL[p.stat] || p.stat} <span className="prop-line">{num(p.line)}</span>
          </span>
        </div>
        <div className={`pick pick-${t.key}`}>
          <span className="pick-side">{p.pick === 'OVER' ? 'Over' : 'Under'}</span>
          <span className="pick-pct">{pct(p.edge, 1)}</span>
          <span className="pick-tier">{t.label}</span>
        </div>
      </div>
      <ProbBar p={p} />
      <LineMove p={p} />
      <div className="prop-meta">
        {dkBook(p) && (() => { const b = dkBook(p); return <span title="DraftKings' American odds on the sim's pick, and the hit rate those odds need to break even">DraftKings <b>{b.price > 0 ? `+${b.price}` : b.price}</b> · needs {pct(breakEven(b.price))}</span>; })()}
        <span>Sim average <b>{num(p.mean)}</b></span>
        {p.median != null && <span>Median <b>{num(p.median)}</b></span>}
        {p.result && (
          <span className={resultClass(p.result)}>{resultText(p)}</span>
        )}
      </div>
    </li>
  );
}

const tagClass = s => {
  const l = String(s).toLowerCase();
  return l.includes('out') || l.includes('suspen') ? 'out' : l.includes('doubt') ? 'doubtful' : 'questionable';
};

function Injuries({ g }) {
  if (!g.injury_report) {
    return <p className="muted small">The injury report shows up here on game week. On your Mac, <code>python3 fetch_nba.py</code> pulls ESPN’s current report, then <code>python3 nba_sim.py site</code> adds it to the map.</p>;
  }
  return (
    <>
      {g.final && <p className="muted small">Rotation players who weren’t on the active roster that night (the sim knew this before tip-off), plus anyone held out with an injury.</p>}
      <div className="inj-cols">
        {[g.away, g.home].map(abbr => {
          const list = g.injuries[abbr] || [];
          return (
            <div key={abbr} className="inj-col">
              <h4><TeamBadge abbr={abbr} size="sm" /> {team(abbr).name}</h4>
              {list.length === 0 ? (
                <p className="muted small">Nobody listed.</p>
              ) : (
                <ul className="inj-list">
                  {list.map(r => (
                    <li key={r.name}>
                      <span className={`tag tag-${tagClass(r.status)}`}>{r.status}</span>
                      <span>{r.name} <span className="muted">{r.pos}{r.injury ? ` · ${r.injury}` : ''}</span></span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          );
        })}
      </div>
    </>
  );
}

export default function GamePanel({ game: g, week, kind: weekKind, theme, onClose }) {
  const kind = g.final ? 'backtest' : weekKind === 'backtest' ? 'backtest' : weekKind;
  const proxy = g.final && !g.real_lines;
  const ref = useRef(null);
  const closeRef = useRef(null);
  const [group, setGroup] = useState('All');
  const [sort, setSort] = useState('edge');
  const [res, setRes] = useState('All');
  const gr = g.props.filter(p => p.result === 'HIT' || p.result === 'miss');
  const hits = gr.filter(p => p.result === 'HIT').length;
  const nPush = g.props.filter(p => p.result === 'push').length;
  const nVoid = g.props.filter(p => p.result === 'void').length;
  const extra = [nPush && `${nPush} push${nPush > 1 ? 'es' : ''}`, nVoid && `${nVoid} void`].filter(Boolean).join(', ');
  const final = g.away_score != null && g.home_score != null;
  const k = kickoff(g.kickoff);
  const away = team(g.away);
  const home = team(g.home);

  const groups = useMemo(() => ['All', ...new Set(g.props.map(p => STAT_GROUP[p.stat] || 'Other'))], [g]);
  const props = useMemo(() => {
    const list = g.props.filter(p => (group === 'All' || (STAT_GROUP[p.stat] || 'Other') === group) &&
      (res === 'All' || (res === 'Hits' ? p.result === 'HIT' : p.result === 'miss')));
    return [...list].sort((a, b) =>
      sort === 'move' ? moveSize(showMove(b.move) && b.move) - moveSize(showMove(a.move) && a.move) || b.edge - a.edge : sort === 'edge' ? b.edge - a.edge : sort === 'best' ? (b.books?.[0]?.p ?? b.edge) - (a.books?.[0]?.p ?? a.edge) : sort === 'player' ? a.player.localeCompare(b.player) : a.team.localeCompare(b.team) || b.edge - a.edge
    );
  }, [g, group, sort, res]);

  useEffect(() => setGroup('All'), [g.id]);

  // Keyboard: Escape closes, Tab stays inside the panel.
  useEffect(() => {
    closeRef.current?.focus({ preventScroll: true });
    const onKey = e => {
      if (e.key === 'Escape') onClose();
      if (e.key !== 'Tab' || !ref.current) return;
      const f = ref.current.querySelectorAll('button, [href], select, [tabindex]:not([tabindex="-1"])');
      if (!f.length) return;
      const first = f[0];
      const last = f[f.length - 1];
      if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
      else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [g.id, onClose]);

  useGSAP(
    () => {
      const mm = gsap.matchMedia();
      mm.add('(prefers-reduced-motion: no-preference)', () => {
        const tl = gsap.timeline();
        tl.from('.panel-hero > *', { y: 18, opacity: 0, duration: 0.5, stagger: 0.06, ease: 'power3.out' })
          .from('.panel-section', { y: 24, opacity: 0, duration: 0.5, stagger: 0.07, ease: 'power3.out' }, '-=0.3');
      });
      return () => mm.revert();
    },
    { scope: ref, dependencies: [g.id], revertOnUpdate: true }
  );

  useGSAP(
    () => {
      const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      gsap.fromTo('.prop', { y: reduce ? 0 : 14, opacity: reduce ? 1 : 0 }, { y: 0, opacity: 1, duration: 0.45, stagger: 0.035, ease: 'power2.out' });
      gsap.fromTo('.prob-track > span:not(.prob-mid)', { scaleX: reduce ? 1 : 0 }, { scaleX: 1, duration: 0.8, stagger: 0.02, ease: 'expo.out', delay: 0.1 });
    },
    { scope: ref, dependencies: [g.id, group, sort, res] }
  );

  const titleId = `panel-title-${g.id}`;
  return (
    <aside className="panel" ref={ref} role="dialog" aria-modal="true" aria-labelledby={titleId} data-lenis-prevent>
      <div className="panel-glow" style={{ '--a': away.color, '--h': home.color }} aria-hidden="true" />
      <button ref={closeRef} type="button" className="icon-btn panel-close" onClick={onClose} aria-label="Close game details">
        <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></svg>
      </button>

      <header className="panel-hero">
        <p className="eyebrow">Week {week} · {k.day}, {k.dateLabel} · {k.time} {k.zone}</p>
        <h2 id={titleId} className="matchup">
          <span className="mu-team"><TeamBadge abbr={g.away} size="lg" /><span><small>{away.city}</small>{away.name}</span></span>
          <span className="mu-at" aria-label="at">@</span>
          <span className="mu-team"><TeamBadge abbr={g.home} size="lg" /><span><small>{home.city}</small>{home.name}</span></span>
        </h2>
        <p className="venue">{g.stadium}{g.city ? ` · ${g.city}` : ''}{g.neutral ? ' · Neutral site' : ''}</p>
        {final && (
          <p className="final" aria-label={`Final score: ${away.name} ${g.away_score}, ${home.name} ${g.home_score}`}>
            <span className="final-tag">Final</span>
            <span className={g.away_score > g.home_score ? 'win' : ''}>{g.away} {g.away_score}</span>
            <span className="muted">–</span>
            <span className={g.home_score > g.away_score ? 'win' : ''}>{g.home} {g.home_score}</span>
            {gr.length > 0 && <span className={`final-hits ${hits / gr.length >= 0.5 ? 'good' : 'bad'}`}>{hits}–{gr.length - hits} ({pct(hits / gr.length)}){extra ? ` · ${extra}` : ''}</span>}
          </p>
        )}
        <dl className="chips">
          {spreadLabel(g) && <div className="chip"><dt>Spread</dt><dd>{spreadLabel(g)}</dd></div>}
          {g.total != null && <div className="chip"><dt>Total</dt><dd>{g.total}</dd></div>}
          <div className="chip"><dt>Tip-off</dt><dd>{k.time} {k.zone}</dd></div>
        </dl>
      </header>

      <section className="panel-section" aria-labelledby={`${titleId}-props`}>
        <div className="section-head">
          <h3 id={`${titleId}-props`}>{g.final ? 'Sim picks, graded' : 'Sim predictions'} <span className="count">{g.props.length}</span></h3>
          {g.props.length > 0 && (
            <label className="sort">
              <span className="sr-only">Sort by</span>
              <select value={sort} onChange={e => setSort(e.target.value)}>
                <option value="edge">Strongest first</option>
                {g.props.some(p => p.books) && <option value="best">Best line on any site</option>}
                {g.props.some(p => showMove(p.move)) && <option value="move">Biggest DraftKings line moves</option>}
                <option value="team">By team</option>
                <option value="player">By player</option>
              </select>
            </label>
          )}
        </div>
        {proxy && g.props.length > 0 && (
          <p className="proxy-note small">Graded against stand-in lines (each player’s median of his previous 10 games), not real DraftKings lines. The sim only used box scores from before tip-off and that night’s active roster.</p>
        )}
        {g.final && g.real_lines && g.props.length > 0 && (
          <p className="proxy-note small">Your real lines from before tip-off, graded against the box score. Pushes and voids (player sat) don’t count toward the record.</p>
        )}
        {g.props.length === 0 && kind !== 'live' ? (
          <div className="empty">
            <p><strong>{kind === 'future' ? 'Lines aren’t out for this game yet.' : 'No graded picks for this game.'}</strong></p>
            <p className="muted small">{kind === 'future'
              ? 'Predictions appear here on game day, once lines are up and you run nba_sim.py predict.'
              : 'No player had enough recent games to qualify, or the backtest hasn’t been run for this game yet. Run python3 nba_sim.py backtest --seasons 2027.'}</p>
          </div>
        ) : g.props.length === 0 ? (
          <div className="empty">
            <p><strong>No predictions for this game yet.</strong> DraftKings props usually post the day before. The Mac pulls them on its own 2 days, 1 day and 6 hours before tip-off; then run:</p>
            <pre><code>python3 nba_sim.py predict --team {g.home}</code></pre>
            <p className="muted small">The map updates itself after each predict run. Refresh this page to see it.</p>
          </div>
        ) : (
          <>
            {gr.length > 0 && (
              <div className="seg" role="group" aria-label="Filter by result">
                {['All', 'Hits', 'Misses'].map(x => (
                  <button key={x} type="button" className={res === x ? 'is-on' : ''} aria-pressed={res === x} onClick={() => setRes(x)}>
                    {x === 'All' ? 'All picks' : x}
                  </button>
                ))}
              </div>
            )}
            {groups.length > 2 && (
              <div className="seg" role="group" aria-label="Filter by stat">
                {groups.map(x => (
                  <button key={x} type="button" className={group === x ? 'is-on' : ''} aria-pressed={group === x} onClick={() => setGroup(x)}>
                    {x}
                  </button>
                ))}
              </div>
            )}
            <ul className="props">{props.map(p => <PropRow key={`${p.player}-${p.stat}`} p={p} />)}</ul>
            <p className="muted small">
              Probabilities are the share of 10,000 simulated games that land over or under the line. Backtests on 2024-25 through now found them calibrated as they are, so no correction is applied. On whole-number lines a push is possible.{g.props[0]?.updated ? ` Last simulated ${updatedLabel(g.props[0].updated)}.` : ''}
            </p>
          </>
        )}
      </section>

      <section className="panel-section" aria-labelledby={`${titleId}-inj`}>
        <h3 id={`${titleId}-inj`}>Injury report</h3>
        <Injuries g={g} />
      </section>
    </aside>
  );
}
