import { useRef } from 'react';
import { gsap } from 'gsap';
import { useGSAP } from '@gsap/react';
import { windAngle } from './weather.js';

// Animated weather at each stadium, drawn in map (SVG) coordinates. GSAP drives every loop; reduced motion = still glyphs.
const R = 26;
const rand = (a, b) => a + Math.random() * (b - a);

function Rain({ c, heavy }) {
  const n = heavy ? 12 : 9;
  const slant = Math.max(-0.7, Math.min(0.7, (c.wind || 0) / 30)) * Math.cos((windAngle(c.dir) * Math.PI) / 180);
  return (
    <g className="wx-rain">
      {Array.from({ length: n }, (_, i) => {
        const x = -R + ((i + 0.5) * 2 * R) / n;
        return <line key={i} className="wx-drop" x1={x} y1={-R} x2={x + slant * 7} y2={-R + 7} data-slant={slant} />;
      })}
    </g>
  );
}

function Snow() {
  return (
    <g className="wx-snow">
      {Array.from({ length: 11 }, (_, i) => (
        <circle key={i} className="wx-flake" cx={-R + ((i + 0.5) * 2 * R) / 11} cy={-R} r={i % 3 === 0 ? 1.9 : 1.3} />
      ))}
    </g>
  );
}

function Wind({ c }) {
  return (
    <g className="wx-wind" transform={`rotate(${windAngle(c.dir)})`} data-speed={c.wind}>
      {[-9, 0, 9].map((y, i) => (
        <path key={i} className="wx-gust" d={`M${-R},${y} q${R * 0.5},${-5} ${R},0 t${R},0`} pathLength="100" />
      ))}
    </g>
  );
}

function Cold() {
  return (
    <g className="wx-cold">
      <circle className="wx-frost" r="15" />
      <g className="wx-crystals">
        {Array.from({ length: 6 }, (_, i) => (
          <g key={i} transform={`rotate(${i * 60}) translate(0 -18)`}>
            <path d="M0,-3 V3 M-2.6,-1.5 L2.6,1.5 M-2.6,1.5 L2.6,-1.5" />
          </g>
        ))}
      </g>
    </g>
  );
}

function Sun() {
  return (
    <g className="wx-sun">
      {Array.from({ length: 8 }, (_, i) => (
        <line key={i} x1="0" y1="-13" x2="0" y2="-17" transform={`rotate(${i * 45})`} />
      ))}
    </g>
  );
}

function Dome() {
  return <path className="wx-dome" d="M-15,5 A15,15 0 0 1 15,5" />;
}

export default function WeatherLayer({ items, on }) {
  const ref = useRef(null);

  useGSAP(
    () => {
      if (!on) return undefined;
      const mm = gsap.matchMedia();
      mm.add('(prefers-reduced-motion: no-preference)', () => {
        const has = sel => ref.current.querySelector(sel);
        if (has('.wx-site')) gsap.from('.wx-site', { opacity: 0, scale: 0.4, duration: 0.8, stagger: 0.04, ease: 'power3.out', transformOrigin: '50% 50%' });
        ref.current.querySelectorAll('.wx-drop').forEach(el => {
          const slant = +el.dataset.slant || 0;
          gsap.fromTo(el, { y: rand(-10, 0), x: 0, opacity: 0 }, {
            keyframes: [{ opacity: 1, duration: 0.1 }, { y: 2 * R, x: slant * 2 * R, duration: rand(0.5, 0.75), ease: 'none' }],
            repeat: -1, delay: rand(0, 0.8), repeatDelay: rand(0, 0.3)
          });
        });
        ref.current.querySelectorAll('.wx-flake').forEach(el => {
          const t = rand(3, 5);
          gsap.fromTo(el, { y: rand(-6, 0), opacity: 0 }, { y: 2 * R, opacity: 1, duration: t, ease: 'none', repeat: -1, delay: rand(0, 4) });
          gsap.to(el, { x: rand(3, 6) * (Math.random() < 0.5 ? -1 : 1), duration: rand(1, 1.8), yoyo: true, repeat: -1, ease: 'sine.inOut' });
        });
        ref.current.querySelectorAll('.wx-wind').forEach(g => {
          const mph = +g.dataset.speed || 12;
          g.querySelectorAll('.wx-gust').forEach((p, i) => {
            gsap.fromTo(p, { strokeDashoffset: 100 }, { strokeDashoffset: -100, duration: Math.max(0.7, 26 / mph), ease: 'power1.inOut', repeat: -1, delay: i * 0.35, repeatDelay: rand(0.1, 0.6) });
          });
        });
        if (has('.wx-crystals')) gsap.to('.wx-crystals', { rotation: 360, duration: 24, ease: 'none', repeat: -1, transformOrigin: '50% 50%', svgOrigin: '0 0' });
        if (has('.wx-frost')) gsap.to('.wx-frost', { opacity: 0.85, scale: 1.15, duration: 2.2, yoyo: true, repeat: -1, ease: 'sine.inOut', svgOrigin: '0 0' });
        if (has('.wx-sun')) gsap.to('.wx-sun', { rotation: 360, duration: 40, ease: 'none', repeat: -1, svgOrigin: '0 0' });
      });
      return () => mm.revert();
    },
    { scope: ref, dependencies: [items, on], revertOnUpdate: true }
  );

  if (!on) return null;
  return (
    <g className="wx-layer" ref={ref} aria-hidden="true">
      <defs>
        <clipPath id="wx-clip"><circle r={R} /></clipPath>
        <radialGradient id="wx-fade">
          <stop offset="60%" stopColor="#fff" stopOpacity="1" />
          <stop offset="100%" stopColor="#fff" stopOpacity="0" />
        </radialGradient>
        <mask id="wx-mask"><circle r={R} fill="url(#wx-fade)" /></mask>
      </defs>
      {items.map(({ x, y, c, id }) => {
        if (!c || c.kind === 'none') return null;
        return (
          <g key={id} transform={`translate(${x},${y})`}>
            <g className={`wx-site wx-${c.kind}`}>
              {c.indoor ? <Dome /> : (
                <g mask="url(#wx-mask)">
                  {c.flags.cold && !c.flags.snow && <Cold />}
                  {c.flags.wind && <Wind c={c} />}
                  {c.flags.rain && <Rain c={c} heavy={c.prob >= 80} />}
                  {c.flags.snow && <Snow />}
                </g>
              )}
              {c.kind === 'clear' && <Sun />}
            </g>
          </g>
        );
      })}
    </g>
  );
}
