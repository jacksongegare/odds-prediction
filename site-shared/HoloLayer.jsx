import { useRef } from 'react';
import { gsap } from 'gsap';
import { useGSAP } from '@gsap/react';

// Holographic overlay for the map, in map (SVG) coordinates: a fine grid and scanlines clipped to the
// country, a rotating radar sweep and a scan bar. GSAP drives the motion; reduced motion = still grid only.
export function HoloDefs({ nation, vb }) {
  return (
    <>
      <clipPath id="holo-clip"><path d={nation} /></clipPath>
      <pattern id="holo-grid" width="24" height="24" patternUnits="userSpaceOnUse" x={vb.x} y={vb.y}>
        <path d="M24 0H0V24" className="holo-grid-line" />
      </pattern>
      <pattern id="holo-scan" width="4" height="4" patternUnits="userSpaceOnUse">
        <rect width="4" height="1.2" className="holo-scan-line" />
      </pattern>
      <linearGradient id="holo-sweep-grad" x1="0" y1="0" x2="1" y2="0">
        <stop offset="0%" stopColor="var(--holo)" stopOpacity="0" />
        <stop offset="100%" stopColor="var(--holo)" stopOpacity="0.32" />
      </linearGradient>
      <linearGradient id="holo-bar-grad" x1="0" y1="0" x2="0" y2="1">
        <stop offset="0%" stopColor="var(--holo)" stopOpacity="0" />
        <stop offset="85%" stopColor="var(--holo)" stopOpacity="0.16" />
        <stop offset="100%" stopColor="var(--holo)" stopOpacity="0.55" />
      </linearGradient>
      <filter id="neon" x="-30%" y="-30%" width="160%" height="160%">
        <feGaussianBlur stdDeviation="2.2" result="a" />
        <feGaussianBlur stdDeviation="9" result="b" in="SourceGraphic" />
        <feMerge><feMergeNode in="b" /><feMergeNode in="a" /><feMergeNode in="SourceGraphic" /></feMerge>
      </filter>
    </>
  );
}

export function HoloGrid({ nation }) {
  return (
    <g className="holo-static" pointerEvents="none">
      <path d={nation} fill="url(#holo-grid)" className="holo-grid" />
      <path d={nation} fill="url(#holo-scan)" className="holo-scan" />
    </g>
  );
}

export function HoloSweep({ vb }) {
  const ref = useRef(null);
  const cx = vb.x + vb.w * 0.52;
  const cy = vb.y + vb.h * 0.55;
  const r = Math.hypot(vb.w, vb.h) * 0.6;
  const a = (32 * Math.PI) / 180;
  const wedge = `M${cx},${cy} L${cx + r},${cy} A${r},${r} 0 0 1 ${cx + r * Math.cos(a)},${cy + r * Math.sin(a)} Z`;

  useGSAP(
    () => {
      const mm = gsap.matchMedia();
      mm.add('(prefers-reduced-motion: no-preference)', () => {
        gsap.to('.holo-sweep', { rotation: 360, svgOrigin: `${cx} ${cy}`, duration: 9, ease: 'none', repeat: -1 });
        gsap.fromTo('.holo-bar', { y: -vb.h * 0.25 }, { y: vb.h, duration: 5.5, ease: 'none', repeat: -1, repeatDelay: 1.2 });
        gsap.fromTo('.holo-ring', { attr: { r: 4 }, opacity: 0.7 }, { attr: { r: r * 0.9 }, opacity: 0, duration: 6, ease: 'power1.out', repeat: -1, stagger: 2 });
      });
      return () => mm.revert();
    },
    { scope: ref }
  );

  return (
    <g ref={ref} clipPath="url(#holo-clip)" pointerEvents="none" className="holo-motion" aria-hidden="true">
      {[0, 1, 2].map(i => <circle key={i} className="holo-ring" cx={cx} cy={cy} r="4" opacity="0" />)}
      <path className="holo-sweep" d={wedge} fill="url(#holo-sweep-grad)" />
      <rect className="holo-bar" x={vb.x} y={vb.y} width={vb.w} height={vb.h * 0.25} fill="url(#holo-bar-grad)" />
    </g>
  );
}

// Corner brackets and coordinate ticks around the map frame (HTML, sits over the SVG).
export function HudFrame({ label }) {
  return (
    <div className="hud" aria-hidden="true">
      <span className="hud-c tl" /><span className="hud-c tr" /><span className="hud-c bl" /><span className="hud-c br" />
      <span className="hud-txt hud-tl">{label}</span>
      <span className="hud-txt hud-tr">49°N · 125°W</span>
      <span className="hud-txt hud-bl">ALBERS · USA48</span>
      <span className="hud-txt hud-br">25°N · 67°W</span>
    </div>
  );
}
