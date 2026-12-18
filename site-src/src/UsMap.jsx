import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { geoAlbersUsa, geoPath } from 'd3-geo';
import { feature, merge, mesh } from 'topojson-client';
import us from 'us-atlas/states-albers-10m.json';
import { gsap } from 'gsap';
import { HoloDefs } from '@shared/HoloLayer.jsx';
import { useGSAP } from '@gsap/react';
import { team } from './teams.js';
import { kickoff } from './format.js';
import WeatherLayer from './WeatherLayer.jsx';
import WxIcon from './WxIcon.jsx';
import { conditions } from './weather.js';

// Mainland only: drop Alaska, Hawaii and the territories.
const SKIP = new Set(['02', '15', '60', '66', '69', '72', '78']);
const geoms = us.objects.states.geometries.filter(g => !SKIP.has(g.id));
const statesObj = { ...us.objects.states, geometries: geoms };
const path = geoPath();
const STATES = feature(us, statesObj).features.map(f => ({ id: f.id, name: f.properties.name, d: path(f) }));
const NATION = path(merge(us, geoms));
const BORDERS = path(mesh(us, statesObj, (a, b) => a !== b));
const [[bx0, by0], [bx1, by1]] = path.bounds(merge(us, geoms));
const PAD = 18;
const VB = { x: bx0 - PAD, y: by0 - PAD, w: bx1 - bx0 + PAD * 2, h: by1 - by0 + PAD * 2 };
// us-atlas "albers" files are pre-projected with exactly this projection.
export const projection = geoAlbersUsa().scale(1300).translate([487.5, 305]);

export const project = (lat, lon) => (lat == null || lon == null ? null : projection([lon, lat]));

const LABEL_H = 30;
const wxWidth = c => (!c ? 0 : c.temp != null ? 56 : c.indoor ? 28 : 0);
const labelWidth = (g, c) => 26 + (g.away.length + g.home.length + 3) * 8.6 + (g.props.some(p => p.result) ? 42 : 0) + wxWidth(c);

// Place each label beside its dot where it overlaps the fewest other labels and dots.
function placeLabels(items, scale, W, H, showWx) {
  const placed = [];
  const dots = items.map(it => ({ x: it.px * scale, y: it.py * scale }));
  const overlap = (a, b) =>
    Math.max(0, Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x)) * Math.max(0, Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y));
  return items.map((it, i) => {
    const w = labelWidth(it.game, showWx ? it.c : null);
    const x = dots[i].x;
    const y = dots[i].y;
    const cands = [
      [9, -LABEL_H / 2], [-9 - w, -LABEL_H / 2], [-w / 2, -LABEL_H - 9], [-w / 2, 9],
      [9, -LABEL_H - 2], [9, 2], [-9 - w, -LABEL_H - 2], [-9 - w, 2], [16, -LABEL_H - 18], [-16 - w, 18]
    ];
    let best = null;
    for (const [dx, dy] of cands) {
      const box = { x: x + dx, y: y + dy, w, h: LABEL_H };
      let cost = placed.reduce((s, p) => s + overlap(box, p), 0);
      cost += (box.w * box.h - overlap(box, { x: 0, y: 0, w: W, h: H })) * 3;   // keep labels on the map
      cost += dots.reduce((s, d, j) => s + (j === i ? 0 : overlap(box, { x: d.x - 8, y: d.y - 8, w: 16, h: 16 }) * 2), 0);
      if (!best || cost < best.cost) best = { cost, dx, dy, box };
      if (cost === 0) break;
    }
    placed.push(best.box);
    return { dx: best.dx, dy: best.dy, w };
  });
}

export default function UsMap({ games, selectedId, onSelect, visibleIds, kind, showWx }) {
  const wrapRef = useRef(null);
  const svgRef = useRef(null);
  const stateRefs = useRef({});
  const [width, setWidth] = useState(0);
  const [hoverId, setHoverId] = useState(null);

  useLayoutEffect(() => {
    const el = wrapRef.current;
    const ro = new ResizeObserver(([e]) => setWidth(e.contentRect.width));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // Project every venue; fan out games that share a stadium (e.g. SoFi hosts both LA teams).
  const items = useMemo(() => {
    const out = [];
    const seen = {};
    for (const g of games) {
      const p = project(g.lat, g.lon);
      if (!p) continue;
      const key = `${Math.round(p[0] / 6)}:${Math.round(p[1] / 6)}`;
      const n = (seen[key] = (seen[key] || 0) + 1) - 1;
      const away = team(g.away);
      const from = project(away.lat, away.lon);
      out.push({ game: g, x: p[0], y: p[1], px: p[0] - VB.x + n * 9, py: p[1] - VB.y + n * 11, from, n, c: conditions(g) });
    }
    return out;
  }, [games]);

  const scale = width / VB.w || 1;
  const showLabels = width >= 620;
  const labels = useMemo(() => (showLabels ? placeLabels(items, scale, width, VB.h * scale, showWx) : []), [items, scale, showLabels, width, showWx]);

  const wxItems = useMemo(() => items.map(it => ({ id: it.game.id, x: it.px + VB.x, y: it.py + VB.y, c: it.c })), [items]);
  const activeId = hoverId || selectedId;
  const active = items.find(it => it.game.id === activeId);

  // Which state is the active venue in? (planar point-in-path on the projected map)
  const [venueState, setVenueState] = useState(null);
  useLayoutEffect(() => {
    if (!active || !svgRef.current) return setVenueState(null);
    const pt = new DOMPoint(active.x, active.y);
    const hit = STATES.find(s => stateRefs.current[s.id]?.isPointInFill?.(pt));
    setVenueState(hit ? hit.id : null);
  }, [active?.game.id]);

  const arc = it => {
    if (!it.from) return null;
    const [x0, y0] = it.from;
    const x1 = it.px + VB.x;
    const y1 = it.py + VB.y;
    const dist = Math.hypot(x1 - x0, y1 - y0);
    if (dist < 4) return null;
    const mx = (x0 + x1) / 2;
    const my = (y0 + y1) / 2 - dist * 0.28;
    return `M${x0},${y0} Q${mx},${my} ${x1},${y1}`;
  };

  useGSAP(
    () => {
      const mm = gsap.matchMedia();
      mm.add('(prefers-reduced-motion: no-preference)', () => {
        gsap.from('.map-state', { opacity: 0, duration: 1.1, stagger: { each: 0.012, from: 'random' }, ease: 'power2.out' });
        gsap.from('.map-outline', { opacity: 0, duration: 1.6, ease: 'power2.out' });
        gsap.from('.marker-inner', { scale: 0, opacity: 0, duration: 0.7, delay: 0.5, stagger: 0.06, ease: 'back.out(2.2)' });
      });
      return () => mm.revert();
    },
    { scope: wrapRef }
  );
  const firstRun = useRef(true);
  useGSAP(
    () => {
      if (firstRun.current) { firstRun.current = false; return; }
      if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
      gsap.from('.marker-inner', { scale: 0, opacity: 0, duration: 0.5, stagger: 0.03, ease: 'back.out(2)' });
    },
    { scope: wrapRef, dependencies: [games], revertOnUpdate: false }
  );

  // Draw the travel arc for the hovered / selected game.
  useGSAP(
    () => {
      const el = wrapRef.current?.querySelector('.arc-active');
      if (!el) return;
      const len = el.getTotalLength();
      const reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
      gsap.fromTo(
        el,
        { strokeDasharray: len, strokeDashoffset: reduce ? 0 : len },
        { strokeDashoffset: 0, duration: reduce ? 0 : 0.9, ease: 'power3.inOut' }
      );
      const traveller = wrapRef.current.querySelector('.arc-traveller');
      if (traveller && !reduce) {
        const obj = { t: 0 };
        gsap.to(obj, {
          t: 1, duration: 0.9, ease: 'power3.inOut',
          onUpdate: () => {
            const p = el.getPointAtLength(obj.t * len);
            traveller.setAttribute('cx', p.x);
            traveller.setAttribute('cy', p.y);
            traveller.setAttribute('opacity', obj.t < 0.98 ? 1 : 0);
          }
        });
      }
    },
    { scope: wrapRef, dependencies: [activeId] }
  );

  return (
    <div className="map-wrap" ref={wrapRef} style={{ aspectRatio: `${VB.w} / ${VB.h}` }}>
      <svg
        ref={svgRef}
        className="map-svg"
        viewBox={`${VB.x} ${VB.y} ${VB.w} ${VB.h}`}
        role="img"
        aria-label={`Map of the mainland United States with ${items.length} games placed at their stadiums`}
      >
        <defs>
          <HoloDefs nation={NATION} vb={VB} />
          <pattern id="dotgrid" width="7" height="7" patternUnits="userSpaceOnUse">
            <circle cx="1.2" cy="1.2" r="0.85" className="dot-fill" />
          </pattern>
          <filter id="glow" x="-20%" y="-20%" width="140%" height="140%">
            <feGaussianBlur stdDeviation="6" result="b" />
            <feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge>
          </filter>
          <radialGradient id="venueGlow">
            <stop offset="0%" stopColor="var(--accent)" stopOpacity="0.55" />
            <stop offset="100%" stopColor="var(--accent)" stopOpacity="0" />
          </radialGradient>
        </defs>
        <path d={NATION} className="map-outline" filter="url(#neon)" />
        <g>
          {STATES.map(s => (
            <path
              key={s.id}
              ref={el => (stateRefs.current[s.id] = el)}
              d={s.d}
              className={`map-state${venueState === s.id ? ' is-venue' : ''}`}
              style={venueState === s.id && active ? { '--venue': team(active.game.home).color } : undefined}
            />
          ))}
        </g>
        <path d={NATION} fill="url(#dotgrid)" className="map-dots" />
        <path d={BORDERS} className="map-borders" />
        <g className="arcs">
          {items.map(it => {
            const d = arc(it);
            return d ? <path key={it.game.id} d={d} className="arc" opacity={visibleIds.has(it.game.id) ? 1 : 0.25} /> : null;
          })}
          {active && arc(active) && (
            <>
              <path key={`a-${active.game.id}`} d={arc(active)} className="arc-active" style={{ stroke: team(active.game.away).color }} />
              <circle className="arc-traveller" r="4" cx={active.from[0]} cy={active.from[1]} style={{ fill: team(active.game.away).color }} />
              <circle cx={active.from[0]} cy={active.from[1]} r="3.5" className="arc-origin" style={{ stroke: team(active.game.away).color }} />
            </>
          )}
        </g>
        <WeatherLayer items={wxItems} on={showWx} />
        {active && <circle cx={active.px + VB.x} cy={active.py + VB.y} r="46" fill="url(#venueGlow)" pointerEvents="none" />}
      </svg>

      <ul className={`markers${showLabels ? ' with-labels' : ''}`} aria-label="Games on the map">
        {items.map((it, i) => {
          const g = it.game;
          const on = visibleIds.has(g.id);
          const k = kickoff(g.kickoff);
          const hasProps = g.props.length > 0;
          const lab = labels[i];
          const gr = g.props.filter(p => p.result === 'HIT' || p.result === 'miss');
          const hits = gr.filter(p => p.result === 'HIT').length;
          const graded = kind === 'backtest' && gr.length > 0;
          return (
            <li
              key={g.id}
              className="marker-li"
              style={{ left: `${(it.px / VB.w) * 100}%`, top: `${(it.py / VB.h) * 100}%`, zIndex: activeId === g.id ? 5 : 1 }}
            >
              <button
                type="button"
                className={`marker${selectedId === g.id ? ' is-selected' : ''}${hasProps ? ' has-props' : ''}${graded ? (hits / gr.length >= 0.5 ? ' is-good' : ' is-bad') : ''}${on ? '' : ' is-dim'}`}
                style={{ '--home': team(g.home).color, '--away': team(g.away).color }}
                aria-label={`${team(g.away).full} at ${team(g.home).full}, ${k.day} ${k.time}.${it.c.temp != null ? ` ${it.c.label}, ${Math.round(it.c.temp)} degrees, wind ${Math.round(it.c.wind)} mph.` : it.c.indoor ? ` ${it.c.label}.` : ''} ${graded ? `${hits} of ${gr.length} picks hit` : hasProps ? `${g.props.length} predictions` : 'No predictions yet'}`}
                aria-pressed={selectedId === g.id}
                tabIndex={on ? 0 : -1}
                aria-hidden={on ? undefined : true}
                onClick={() => onSelect(g.id)}
                onMouseEnter={() => setHoverId(g.id)}
                onMouseLeave={() => setHoverId(null)}
                onFocus={() => setHoverId(g.id)}
                onBlur={() => setHoverId(null)}
              >
                <span className="marker-inner">
                  <span className="marker-dot" aria-hidden="true">
                    {hasProps && kind === 'live' && <span className="marker-pulse" />}
                  </span>
                  {lab && (
                    <span className="marker-label" style={{ transform: `translate(${lab.dx}px, ${lab.dy}px)`, width: lab.w }}>
                      <span className="ml-team" style={{ '--c': team(g.away).color }}>{g.away}</span>
                      <span className="ml-at">@</span>
                      <span className="ml-team" style={{ '--c': team(g.home).color }}>{g.home}</span>
                      {showWx && it.c.temp != null && (
                        <span className={`ml-wx wxk-${it.c.kind}`}><WxIcon kind={it.c.kind} size={13} />{Math.round(it.c.temp)}°</span>
                      )}
                      {showWx && it.c.indoor && <span className="ml-wx wxk-dome"><WxIcon kind={it.c.kind === 'roof' ? 'roof' : 'dome'} size={13} /></span>}
                      {graded ? <span className="ml-count ml-graded">{hits}/{gr.length}</span> : hasProps && <span className="ml-count">{g.props.length}</span>}
                    </span>
                  )}
                </span>
              </button>
            </li>
          );
        })}
      </ul>

      {active && (
        <div className="map-tooltip" aria-hidden="true">
          <strong>{team(active.game.away).name} @ {team(active.game.home).name}</strong>
          <span>{kickoff(active.game.kickoff).day} · {kickoff(active.game.kickoff).time} · {active.game.stadium}</span>
          {active.c.temp != null && (
            <span className={`tip-wx wxk-${active.c.kind}`}>
              <WxIcon kind={active.c.kind} size={14} /> {active.c.label} · {Math.round(active.c.temp)}°F · wind {Math.round(active.c.wind)} mph{active.c.prob != null ? ` · ${active.c.prob}% precip` : ''}
            </span>
          )}
        </div>
      )}
    </div>
  );
}
