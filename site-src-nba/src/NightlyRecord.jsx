import { useMemo } from 'react';
import { nightlyRecords } from './grading.js';
import { pct } from './format.js';

const nightLabel = d => new Date(`${d}T12:00:00`).toLocaleDateString(undefined, { weekday: 'long', month: 'short', day: 'numeric' });
const rec = r => `${r.hits}–${r.n - r.hits}`;

// Real-line picks graded night by night, newest first. Click a game to open it on the map.
export default function NightlyRecord({ weeks, onPick }) {
  const nights = useMemo(() => nightlyRecords(weeks), [weeks]);
  if (!nights.length) return null;
  const tot = nights.reduce((a, n) => ({ n: a.n + n.n, hits: a.hits + n.hits, sn: a.sn + n.strongN, sh: a.sh + n.strongHits }), { n: 0, hits: 0, sn: 0, sh: 0 });
  return (
    <section className="nightly" aria-labelledby="nightly-title">
      <div className="nightly-head">
        <h2 id="nightly-title">Real-line record, night by night</h2>
        <p>Picks you ran <code>predict</code> on, graded against the final box score.{nights.length > 1 && <> All nights: <b>{tot.hits}–{tot.n - tot.hits}</b> ({pct(tot.hits / tot.n, 1)}), 60%+ picks <b>{tot.sh}–{tot.sn - tot.sh}</b>.</>}</p>
      </div>
      <ul className="nightly-list">
        {nights.map(n => (
          <li key={n.date} className="night">
            <div className="night-top">
              <h3>{nightLabel(n.date)}</h3>
              <span className={`night-rec ${n.rate >= 0.5 ? 'good' : 'bad'}`}>{rec(n)} <small>{pct(n.rate, 1)}</small></span>
            </div>
            <dl className="night-stats">
              <div><dt>60%+ picks</dt><dd>{n.strongN ? <>{n.strongHits}–{n.strongN - n.strongHits} <small>{pct(n.strongRate, 1)}</small></> : '–'}</dd></div>
              <div><dt>Pushes</dt><dd>{n.push}</dd></div>
              <div><dt>Void (sat)</dt><dd>{n.void}</dd></div>
            </dl>
            <ul className="night-games">
              {n.perGame.map(({ g, hits, n: gn, rate }) => (
                <li key={g.id}>
                  <button type="button" className="night-game" onClick={() => onPick(n.week, g)} aria-label={`${g.away} at ${g.home}, final ${g.away_score} to ${g.home_score}: ${hits} of ${gn} picks hit. Open game`}>
                    <span>{g.away} {g.away_score} @ {g.home} {g.home_score}</span>
                    <span className={`night-grec ${rate >= 0.5 ? 'good' : 'bad'}`}>{hits}–{gn - hits}</span>
                  </button>
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
    </section>
  );
}
