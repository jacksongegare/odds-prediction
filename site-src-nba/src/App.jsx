import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import Lenis from 'lenis';
import { gsap } from 'gsap';
import { useGSAP } from '@gsap/react';
import UsMap, { project } from './UsMap.jsx';
import GamePanel, { ProbBar } from './GamePanel.jsx';
import SplitText from './reactbits/SplitText.jsx';
import SpotlightCard from './reactbits/SpotlightCard.jsx';
import Aurora from './reactbits/Aurora.jsx';
import { STAT_LABEL, team, tier } from './teams.js';
import { dateRange, kickoff, num, pct, spreadLabel, updatedLabel } from './format.js';
import { grade, weekProps, TD_STATS, resultClass, resultText } from './grading.js';
import NightlyRecord from './NightlyRecord.jsx';
import SeasonChart from './SeasonChart.jsx';

const RAW = window.ODDS_DATA;
// Older data.js files held one week under "games"; wrap them so the page still opens.
const DATA = RAW && !RAW.weeks && RAW.games
  ? { ...RAW, live_week: RAW.week, weeks: [{ week: RAW.week, kind: 'live', games: RAW.games }] }
  : RAW;
const reduceMotion = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

function useTheme() {
  const [theme, setTheme] = useState(document.documentElement.dataset.theme || 'dark');
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem('propmap-theme', theme); } catch { /* private mode */ }
  }, [theme]);
  return [theme, () => setTheme(t => (t === 'dark' ? 'light' : 'dark'))];
}

function CountUp({ value, decimals = 0, suffix = '' }) {
  const ref = useRef(null);
  const prev = useRef(0);
  useGSAP(() => {
    const el = ref.current;
    if (!el.textContent) el.textContent = (0).toFixed(decimals) + suffix;
    if (value == null) { el.textContent = '–'; return; }
    if (reduceMotion()) { el.textContent = value.toFixed(decimals) + suffix; return; }
    const o = { v: prev.current };
    prev.current = value;
    gsap.to(o, { v: value, duration: 1.2, delay: 0.15, ease: 'power3.out', onUpdate: () => (el.textContent = o.v.toFixed(decimals) + suffix) });
  }, [value, decimals, suffix]);
  // No React children: GSAP writes the text, so React never touches text nodes it no longer owns.
  return <span ref={ref} />;
}

function ThemeToggle({ theme, onToggle }) {
  return (
    <button type="button" className="icon-btn" onClick={onToggle} aria-label={`Switch to ${theme === 'dark' ? 'light' : 'dark'} mode`}>
      {theme === 'dark' ? (
        <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><circle cx="12" cy="12" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.8" /><path d="M12 2v2.5M12 19.5V22M2 12h2.5M19.5 12H22M4.9 4.9l1.8 1.8M17.3 17.3l1.8 1.8M4.9 19.1l1.8-1.8M17.3 6.7l1.8-1.8" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" /></svg>
      ) : (
        <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><path d="M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinejoin="round" /></svg>
      )}
    </button>
  );
}

function CopyBlock({ text }) {
  const [done, setDone] = useState(false);
  return (
    <div className="copy-block">
      <pre><code>{text}</code></pre>
      <button
        type="button"
        className="copy-btn"
        onClick={() => navigator.clipboard?.writeText(text).then(() => { setDone(true); setTimeout(() => setDone(false), 1600); })}
      >
        {done ? 'Copied' : 'Copy'}
      </button>
      <span className="sr-only" aria-live="polite">{done ? 'Copied to clipboard' : ''}</span>
    </div>
  );
}

function NoData() {
  return (
    <main className="nodata">
      <h1>No game data yet</h1>
      <p>This page reads <code>site-nba/data.js</code>, which nba_sim.py writes. In Terminal:</p>
      <CopyBlock text={'cd ~/Documents/odds-prediction\npython3 fetch_nba.py --seasons 2026 2027\npython3 nba_sim.py backtest --seasons 2027\npython3 nba_sim.py site --open'} />
    </main>
  );
}

export default function App() {
  const [theme, toggleTheme] = useTheme();
  if (!DATA || !DATA.weeks) return <NoData />;
  return <Site theme={theme} toggleTheme={toggleTheme} />;
}

function parseHash() {
  const m = /^#w(\d+)(?:\/(.+))?$/.exec(location.hash);
  if (m) return { week: +m[1], game: m[2] ? decodeURIComponent(m[2]) : null };
  if (location.hash.length > 1) return { week: null, game: decodeURIComponent(location.hash.slice(1)) };
  return { week: null, game: null };
}

function WeekTabs({ weeks, current, onPick, noTd }) {
  const listRef = useRef(null);
  useEffect(() => {
    const el = listRef.current?.querySelector('[aria-selected="true"]');
    el?.scrollIntoView({ block: 'nearest', inline: 'center', behavior: reduceMotion() ? 'auto' : 'smooth' });
  }, [current]);
  const onKey = e => {
    const i = weeks.findIndex(w => w.week === current);
    const j = e.key === 'ArrowRight' ? i + 1 : e.key === 'ArrowLeft' ? i - 1 : e.key === 'Home' ? 0 : e.key === 'End' ? weeks.length - 1 : null;
    if (j == null || j < 0 || j >= weeks.length) return;
    e.preventDefault();
    onPick(weeks[j].week);
    requestAnimationFrame(() => listRef.current?.querySelector('[aria-selected="true"]')?.focus());
  };
  return (
    <div className="weektabs" role="tablist" aria-label={`${DATA.season} weeks`} ref={listRef} onKeyDown={onKey} data-lenis-prevent>
      {weeks.map(w => {
        const g = grade(weekProps(w), { noTd });
        const on = w.week === current;
        return (
          <button
            key={w.week}
            type="button"
            role="tab"
            aria-selected={on}
            aria-controls="week-panel"
            tabIndex={on ? 0 : -1}
            className={`wt wt-${w.kind}${on ? ' is-on' : ''}`}
            onClick={() => onPick(w.week)}
            title={dateRange(w.start, w.end)}
            aria-label={`Week ${w.week}, ${dateRange(w.start, w.end)}: ${w.kind === 'live' ? 'this week' : w.kind === 'future' ? 'upcoming' : g.rate != null ? `${Math.round(g.rate * 100)}% of picks hit` : 'no graded picks'}`}
          >
            <span className="wt-n">Wk {w.week}</span>
            <span className="wt-sub">
              {w.kind === 'live' ? <><span className="live-dot" aria-hidden="true" />Live</> : w.kind === 'future' ? 'Soon' : g.rate != null ? pct(g.rate) : '–'}
            </span>
            {w.kind === 'backtest' && g.rate != null && <span className="wt-bar" style={{ '--r': g.rate }} aria-hidden="true" />}
          </button>
        );
      })}
    </div>
  );
}

function Site({ theme, toggleTheme }) {
  const weeks = DATA.weeks;
  const initial = parseHash();
  const defaultWeek = DATA.live_week ?? weeks[weeks.length - 1].week;
  const [weekNum, setWeekNum] = useState(() => (weeks.some(w => w.week === initial.week) ? initial.week : defaultWeek));
  const [selectedId, setSelectedId] = useState(initial.game);
  const todayName = new Date().toLocaleDateString(undefined, { weekday: 'long' });
  const dayFor = n => {
    const w = weeks.find(x => x.week === n);
    return w?.kind === 'live' && w.games.some(g => kickoff(g.kickoff).day === todayName) ? todayName : 'All';
  };
  const [day, setDay] = useState(() => dayFor(weeks.some(w => w.week === initial.week) ? initial.week : defaultWeek));
  const noTd = false;
  const setNoTd = () => {};
  const lastFocus = useRef(null);
  const lenisRef = useRef(null);

  const week = weeks.find(w => w.week === weekNum) || weeks[0];
  const kind = week.kind;
  const games = useMemo(
    () => (kind === 'backtest' && noTd ? week.games.map(g => ({ ...g, props: g.props.filter(p => !TD_STATS.has(p.stat)) })) : week.games),
    [week, kind, noTd]
  );
  const selected = games.find(g => g.id === selectedId) || null;

  useEffect(() => {
    if (reduceMotion()) return undefined;
    const lenis = new Lenis({ autoRaf: true, lerp: 0.1, anchors: true });
    lenisRef.current = lenis;
    return () => lenis.destroy();
  }, []);

  useEffect(() => {
    const l = lenisRef.current;
    if (selected) { l?.stop(); document.body.classList.add('panel-open'); }
    else { l?.start(); document.body.classList.remove('panel-open'); }
  }, [selected]);

  useEffect(() => {
    const h = `#w${weekNum}${selected ? `/${encodeURIComponent(selected.id)}` : ''}`;
    history.replaceState(null, '', weekNum === defaultWeek && !selected ? location.pathname + location.search : h);
  }, [weekNum, selected, defaultWeek]);

  const pickWeek = useCallback(n => { setWeekNum(n); setDay(dayFor(n)); setSelectedId(null); }, []);
  const open = useCallback(id => { lastFocus.current = document.activeElement; setSelectedId(id); }, []);
  const close = useCallback(() => {
    setSelectedId(null);
    requestAnimationFrame(() => lastFocus.current?.focus?.({ preventScroll: true }));
  }, []);

  const days = useMemo(() => {
    const seen = new Map();
    games.forEach(g => { const k = kickoff(g.kickoff); if (!seen.has(k.day)) seen.set(k.day, k); });
    return [...seen.values()];
  }, [games]);

  const visibleIds = useMemo(() => new Set(games.filter(g => day === 'All' || kickoff(g.kickoff).day === day).map(g => g.id)), [games, day]);
  const intl = games.filter(g => !project(g.lat, g.lon));
  const allProps = useMemo(() => weekProps({ games }).sort((a, b) => b.edge - a.edge), [games]);
  const openProps = useMemo(() => allProps.filter(p => !p.game.final), [allProps]);
  const topProps = kind === 'live' && openProps.length ? openProps : allProps;
  const doneGames = games.filter(g => g.final).length;
  const wg = grade(allProps, { noTd });
  const season = useMemo(() => grade(weeks.filter(w => w.kind !== 'future').flatMap(weekProps), { noTd }), [weeks, noTd]);
  const simmed = games.filter(g => !g.final && g.props.length).length;
  const nextGame = games.find(g => !g.final && new Date(g.kickoff) > new Date(Date.now() - 3 * 3600e3)) || games[games.length - 1];
  const nk = nextGame ? kickoff(nextGame.kickoff) : null;
  const firstK = games[0] ? kickoff(games[0].kickoff) : null;
  const hasBacktest = weeks.some(w => w.games.some(g => g.final && g.props.length));

  const title = kind === 'live' ? `Week ${week.week}, mapped.` : kind === 'backtest' ? `Week ${week.week}, graded.` : `Week ${week.week}, ahead.`;
  const sub = kind === 'live'
    ? 'Every game sits at its arena. Pick one to see what 10,000 simulated games say about each player prop. Games already played this week are graded.'
    : kind === 'backtest'
      ? 'How the sim would have done. Each pick used only box scores from before tip-off and that night’s active roster, then got checked against the box score.'
      : 'The schedule for later in the season. Predictions show up here on game day, once lines are up.';

  return (
    <>
      <a href="#map" className="skip">Skip to the map</a>
      <div className="aurora-bg" aria-hidden="true">
        <Aurora colorStops={theme === 'dark' ? ['#1b3bff', '#18d6c0', '#7a2cff'] : ['#7fa2ff', '#7ee8da', '#c3a2ff']} amplitude={0.9} blend={0.6} speed={0.6} lightMode={theme === 'light'} opacity={theme === 'dark' ? 0.55 : 0.5} mouseInteraction={false} />
      </div>

      <header className="topbar">
        <div className="brand">
          <svg viewBox="0 0 32 32" width="28" height="28" aria-hidden="true"><rect x="2" y="2" width="28" height="28" rx="8" fill="var(--accent)" /><path d="M9 21l5-6 4 3 5-8" fill="none" stroke="var(--on-accent)" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" /></svg>
          <span>Prop Map</span>
        </div>
        <nav className="sport-switch" aria-label="Switch sport">
          <a href="../site/index.html">NFL</a>
          <a href="../site-nba/index.html" aria-current="page">NBA</a>
        </nav>
        <p className="status">
          <span className="live-dot" aria-hidden="true" />
          {DATA.season_label} season · data from {updatedLabel(DATA.generated)}
        </p>
        <ThemeToggle theme={theme} onToggle={toggleTheme} />
      </header>

      <main>
        <WeekTabs weeks={weeks} current={week.week} onPick={pickWeek} noTd={noTd} />

        <div id="week-panel" role="tabpanel" aria-label={`Week ${week.week}`}>
          <section className="hero">
            <div className="hero-copy">
              <p className="eyebrow">
                NBA · {DATA.season_label} · Week {week.week} · {dateRange(week.start, week.end)} · {kind === 'live' ? 'This week' : kind === 'backtest' ? 'Backtest' : 'Upcoming'}
              </p>
              <SplitText key={title} tag="h1" text={title} className="hero-title" splitType="chars" delay={30} duration={0.8} effect="rise" trigger="load" textAlign="left" />
              <p className="hero-sub">{sub}</p>
            </div>
            {kind === 'backtest' ? (
              <dl className="stats">
                <div><dt>Picks graded</dt><dd><CountUp value={wg.n} /></dd></div>
                <div><dt>Hit rate</dt><dd><CountUp value={wg.rate != null ? wg.rate * 100 : null} decimals={1} suffix="%" /></dd></div>
                <div><dt>Picks at 60%+</dt><dd><CountUp value={wg.strongRate != null ? wg.strongRate * 100 : null} decimals={1} suffix="%" /><small className="of">of {wg.strongN} picks</small></dd></div>
                <div><dt>Season so far</dt><dd><CountUp value={season.rate != null ? season.rate * 100 : null} decimals={1} suffix="%" /><small className="of">of {season.n.toLocaleString()} picks</small></dd></div>
              </dl>
            ) : kind === 'live' ? (
              <dl className="stats">
                <div><dt>Games left</dt><dd><CountUp value={games.length - doneGames} /><small>/{games.length}</small></dd></div>
                <div><dt>Simulated props</dt><dd><CountUp value={openProps.length} /></dd></div>
                <div><dt>Graded so far</dt><dd><CountUp value={wg.rate != null ? wg.rate * 100 : null} decimals={1} suffix="%" /><small className="of">of {wg.n} picks</small></dd></div>
                <div><dt>Next tip-off</dt><dd className="next">{nextGame && <><span>{nextGame.away} @ {nextGame.home}</span><small>{nk.dayShort} {nk.time}</small></>}</dd></div>
              </dl>
            ) : (
              <dl className="stats stats-2">
                <div><dt>Games</dt><dd><CountUp value={games.length} /></dd></div>
                <div><dt>First tip-off</dt><dd className="next">{firstK && <><span>{games[0].away} @ {games[0].home}</span><small>{firstK.dayShort}, {firstK.dateLabel} {firstK.time}</small></>}</dd></div>
              </dl>
            )}
          </section>

          {kind === 'backtest' && (
            <aside className="note" aria-label="How past weeks are graded">
              <svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true"><circle cx="12" cy="12" r="9.5" fill="none" stroke="currentColor" strokeWidth="1.8" /><path d="M12 11v6M12 7.5v.5" stroke="currentColor" strokeWidth="2" strokeLinecap="round" /></svg>
              <p>
                <strong>These are stand-in lines, not real PrizePicks lines.</strong> Past PrizePicks lines aren’t saved anywhere free, so each prop is set at the player’s median from his previous 10 games. Medians sit low for points and threes, so unders hit more often than they would against real lines; expect lower hit rates against PrizePicks. The sim saw only box scores from before each game and that night’s active roster. Games you ran <code>nba_sim.py predict</code> on are graded against your real lines instead.
              </p>
            </aside>
          )}

          <NightlyRecord weeks={weeks} onPick={(n, g) => { pickWeek(n); setDay(kickoff(g.kickoff).day); setSelectedId(g.id); }} />

          <section className="board" id="map" aria-label="Game map">
            <div className="map-card">
              <div className="map-toolbar">
                <div className="seg" role="group" aria-label="Show games by day">
                  {['All', ...days.map(d => d.day)].map(d => (
                    <button key={d} type="button" className={day === d ? 'is-on' : ''} aria-pressed={day === d} onClick={() => setDay(d)}>
                      {d === 'All' ? 'All games' : d}
                    </button>
                  ))}
                </div>
                <ul className="legend" aria-label="Legend">
                  {kind !== 'future' && doneGames > 0 && (
                    <>
                      <li><span className="lg-dot good" aria-hidden="true" /> Half or more hit</li>
                      <li><span className="lg-dot bad" aria-hidden="true" /> Under half hit</li>
                    </>
                  )}
                  {kind !== 'backtest' && (
                    <>
                      <li><span className="lg-dot has" aria-hidden="true" /> Predictions ready</li>
                      <li><span className="lg-dot" aria-hidden="true" /> Waiting on lines</li>
                    </>
                  )}
                  <li><span className="lg-arc" aria-hidden="true" /> Road trip</li>
                </ul>
              </div>
              <UsMap games={games} selectedId={selectedId} onSelect={open} visibleIds={visibleIds} kind={kind} />
              {intl.length > 0 && (
                <p className="intl">Abroad this week: {intl.map(g => <button key={g.id} type="button" className="link" onClick={() => open(g.id)}>{g.away} @ {g.home} ({g.stadium}, {g.city})</button>)}</p>
              )}
            </div>

            <nav className="schedule" aria-label={`Week ${week.week} schedule`} data-lenis-prevent>
              {days.filter(d => day === 'All' || d.day === day).map(d => (
                <div key={d.day} className="sched-day">
                  <h2>{d.day} <span>{d.dateLabel}</span></h2>
                  <ul>
                    {games.filter(g => kickoff(g.kickoff).day === d.day).map(g => {
                      const k = kickoff(g.kickoff);
                      const gg = grade(g.props);
                      const final = g.final;
                      return (
                        <li key={g.id}>
                          <button type="button" className={`game-row${selectedId === g.id ? ' is-selected' : ''}`} onClick={() => open(g.id)} aria-label={`${team(g.away).full} at ${team(g.home).full}, ${final ? `final ${g.away_score} to ${g.home_score}` : k.time}. ${gg.n ? `${gg.hits} of ${gg.n} picks hit` : g.props.length ? `${g.props.length} predictions` : 'No predictions yet'}`}>
                            <span className="gr-teams">
                              <span className="gr-t" style={{ '--c': team(g.away).color }}>{g.away}</span>
                              <span className="gr-at">@</span>
                              <span className="gr-t" style={{ '--c': team(g.home).color }}>{g.home}</span>
                            </span>
                            <span className="gr-time">{final ? `${g.away_score}–${g.home_score}` : k.time}</span>
                            <span className="gr-line">{spreadLabel(g) || ''}{g.total != null ? ` · O/U ${g.total}` : ''}</span>
                            {gg.n ? (
                              <span className={`gr-badge ${gg.rate >= 0.5 ? 'good' : 'bad'}`}>{gg.hits}/{gg.n} hit</span>
                            ) : g.props.length ? (
                              <span className="gr-badge has">{g.props.length} props</span>
                            ) : (
                              <span className="gr-badge">{final ? 'No picks' : 'No lines yet'}</span>
                            )}
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              ))}
            </nav>
          </section>

          {topProps.length > 0 && (
            <section className="top-calls" aria-labelledby="top-title">
              <div className="section-intro">
                <h2 id="top-title">{kind === 'backtest' || (kind === 'live' && !openProps.length) ? 'Strongest calls, and how they did' : 'Strongest calls still to play'}</h2>
                <p>{kind === 'backtest' || (kind === 'live' && !openProps.length) ? 'The six props the sim leaned on hardest that week, graded against the box score.' : 'The props where the sim leans hardest, across every upcoming game with lines.'}</p>
              </div>
              <ul className="call-grid">
                {topProps.slice(0, 6).map(p => (
                  <li key={`${p.game.id}-${p.player}-${p.stat}`}>
                    <SpotlightCard className="call-card" theme={theme} spotlightColor={team(p.team).color} intensity={0.22}>
                      <button type="button" className="call-btn" onClick={() => open(p.game.id)}>
                        <span className="call-top">
                          <span className="call-team" style={{ '--c': team(p.team).color }}>{p.team}</span>
                          <span className="muted">{p.game.away} @ {p.game.home}</span>
                        </span>
                        <span className="call-player">{p.player}</span>
                        <span className="call-stat">{p.pick === 'OVER' ? 'Over' : 'Under'} {num(p.line)} {STAT_LABEL[p.stat]?.toLowerCase()}</span>
                        <span className="call-pct">{pct(p.edge, 1)} <small>{tier(p.edge).label}</small></span>
                        <ProbBar p={p} />
                        <span className="call-mean">
                          <span className="muted">Sim average {num(p.mean)}</span>
                          {p.result && <span className={resultClass(p.result)}>{resultText(p)}</span>}
                        </span>
                      </button>
                    </SpotlightCard>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </div>

        {hasBacktest && (
          <section className="season" aria-labelledby="season-title">
            <div className="section-intro">
              <h2 id="season-title">{DATA.season_label} season, week by week</h2>
              <p>Share of the sim’s picks that hit each week, against stand-in lines. Click a bar to open that week.</p>
            </div>
            <SeasonChart weeks={weeks} current={week.week} onPick={pickWeek} noTd={noTd} setNoTd={setNoTd} />
          </section>
        )}

        <section className="howto" aria-labelledby="howto-title">
          <div className="section-intro">
            <h2 id="howto-title">Refresh the map</h2>
            <p>Lines come from The Odds API on your Mac, so the map updates there. Every <code>nba_sim.py predict</code>, <code>grade</code> and <code>backtest</code> run rewrites the map’s data; reload the page to see it.</p>
          </div>
          <ol className="steps">
            <li><h3>Every morning: box scores, injuries, schedule</h3><CopyBlock text={`python3 fetch_nba.py --seasons ${DATA.season - 1} ${DATA.season}`} /></li>
            <li><h3>Game day: get lines and simulate</h3><CopyBlock text={'python3 fetch_odds_api_nba.py --list\npython3 fetch_odds_api_nba.py\npython3 nba_sim.py predict'} /></li>
            <li><h3>Next day: pull box scores; picks grade themselves</h3><CopyBlock text={`python3 fetch_nba.py --seasons ${DATA.season}\npython3 nba_sim.py site --open`} /></li>
          </ol>
        </section>
      </main>

      <footer className="footer">
        <p>Schedule, scores and box scores from ESPN via hoopR (sportsdataverse); injuries from ESPN. Live lines from The Odds API (PrizePicks); past games use stand-in lines unless you predicted them. Probabilities come from nba_sim.py and are estimates, not guarantees.</p>
        <p className="muted">Built with React, GSAP, Lenis and components from React Bits (© David Haz, MIT + Commons Clause). Map: US Census Bureau via us-atlas.</p>
      </footer>

      {selected && (
        <div className="panel-layer">
          <button type="button" className="backdrop" aria-label="Close game details" tabIndex={-1} onClick={close} />
          <GamePanel key={selected.id} game={selected} week={week.week} kind={kind} theme={theme} onClose={close} />
        </div>
      )}
    </>
  );
}
