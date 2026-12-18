import { useMemo } from 'react';
import PixelSnow from '@shared/reactbits/PixelSnow.jsx';
import Threads from '@shared/reactbits/Threads.jsx';
import WxIcon from './WxIcon.jsx';
import { compass, windAngle } from './weather.js';
import { roofLabel } from './format.js';

const sign = (v, d = 1) => `${v > 0 ? '+' : v < 0 ? '−' : ''}${Math.abs(v).toFixed(d)}`;
const hexToRgb = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16) / 255);

// Animated backdrop from React Bits: pixel rain or snow, flowing threads for wind.
function Backdrop({ c, theme }) {
  const light = theme === 'light';
  if (c.flags?.snow) return <PixelSnow color={light ? '#5b7bb8' : '#ffffff'} variant="snowflake" density={0.45} speed={0.7} wind={(c.wind || 0) / 40} flakeSize={1} pixelSize={2} mouseInteraction={false} lightMode={light} opacity={0.9} />;
  if (c.flags?.rain) return <PixelSnow color={light ? '#2f6fd6' : '#8cc4ff'} variant="square" density={0.6} speed={2.8} wind={(c.wind || 0) / 25} sway={0} flakeSize={0.6} pixelSize={2} glow={0.3} twinkle={0} mouseInteraction={false} lightMode={light} opacity={0.75} />;
  if (c.flags?.wind) return <Threads color={hexToRgb(light ? '#3b6fd0' : '#9fc3ff')} amplitude={0.6 + c.wind / 25} speed={0.3 + c.wind / 25} angle={windAngle(c.dir)} lineCount={40} thickness={0.5} brightness={light ? 1 : 1.2} opacity={0.6} />;
  if (c.flags?.cold) return <PixelSnow color={light ? '#6c8fd0' : '#cfe3ff'} variant="round" density={0.18} speed={0.25} wind={0.1} flakeSize={0.7} pixelSize={2} mouseInteraction={false} lightMode={light} opacity={0.6} />;
  return null;
}

export default function ConditionsCard({ g, c, kind, theme }) {
  const rows = useMemo(() => {
    if (!c.active) return [];
    const f = c.fx;
    return [
      ['Targets per team', sign(f.targets)],
      ['Carries per team', sign(f.carries)],
      ['Catch rate', `${sign(f.catchPts)} pts`],
      ['Yards per catch', sign(f.ypc, 2)]
    ];
  }, [c]);

  if (c.indoor || c.kind === 'none') {
    return (
      <div className={`cond cond-${c.kind}`}>
        <div className="cond-main">
          <span className="cond-icon"><WxIcon kind={c.kind === 'dome' ? 'dome' : c.kind === 'roof' ? 'roof' : 'clear'} size={28} /></span>
          <div>
            <p className="cond-title">{c.label || roofLabel(g.roof)}</p>
            <p className="cond-sub">{c.kind === 'none'
              ? kind === 'live' ? 'Forecast not loaded yet. Run python3 sim.py site on your Mac to fetch it.' : kind === 'future' ? 'The forecast loads once this is the upcoming week.' : 'No weather was recorded for this game.'
              : 'Weather doesn’t reach the field, so the sim makes no weather adjustment.'}</p>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className={`cond cond-${c.kind}`}>
      <div className="cond-bg" aria-hidden="true"><Backdrop c={c} theme={theme} /></div>
      <div className="cond-main">
        <span className={`cond-icon wxk-${c.kind}`}><WxIcon kind={c.kind} size={28} /></span>
        <div>
          <p className="cond-title">{c.label} · {Math.round(c.temp)}°F</p>
          <p className="cond-sub">
            {c.source === 'forecast' ? 'Kickoff forecast' : 'Recorded at kickoff'} · {roofLabel(g.roof)}
          </p>
        </div>
      </div>
      <dl className="cond-stats">
        <div>
          <dt>Wind</dt>
          <dd>
            {c.dir != null && (
              <svg className="cond-arrow" viewBox="0 0 24 24" width="16" height="16" style={{ transform: `rotate(${windAngle(c.dir)}deg)` }} aria-hidden="true">
                <path d="M4 12h14M13 7l5 5-5 5" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            )}
            {Math.round(c.wind)} mph{c.dir != null ? ` from the ${compass(c.dir)}` : ''}
          </dd>
        </div>
        <div><dt>Temperature</dt><dd>{Math.round(c.temp)}°F</dd></div>
        {c.prob != null && <div><dt>Chance of rain or snow</dt><dd>{c.prob}%</dd></div>}
      </dl>
      <div className="cond-fx">
        <p className="cond-fx-title">How the sim adjusts</p>
        {rows.length ? (
          <>
            <dl className="cond-fx-grid">
              {rows.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}
            </dl>
            <p className="cond-sub">
              {[c.flags.wind && `wind over 10 mph`, c.flags.cold && `temperature under 40°F`, (c.flags.rain || c.flags.snow) && (c.flags.snow ? 'snow' : 'rain')].filter(Boolean).join(', ').replace(/^./, m => m.toUpperCase())} moves volume from passing to rushing. Effects were fit on 2016–2023 outdoor games.
            </p>
          </>
        ) : (
          <p className="cond-sub">Calm and above 40°F with no rain or snow, so no adjustment.</p>
        )}
      </div>
    </div>
  );
}
