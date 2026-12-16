// Small line icons for weather; currentColor.
const P = {
  rain: <><path d="M7 14a4 4 0 0 1 .5-8A5.5 5.5 0 0 1 18 8a3.5 3.5 0 0 1-.5 6.9" /><path d="M9 17l-1 3M13 17l-1 3M17 17l-1 3" /></>,
  snow: <><path d="M12 3v18M4.2 7.5l15.6 9M4.2 16.5l15.6-9" /><path d="M10 4.5l2 1.5 2-1.5M10 19.5l2-1.5 2 1.5" /></>,
  wind: <><path d="M3 9h11a3 3 0 1 0-3-3" /><path d="M3 15h15a3 3 0 1 1-3 3" /><path d="M3 12h7" /></>,
  cold: <><path d="M12 14.5V4a2 2 0 0 0-4 0v10.5a4 4 0 1 0 4 0z" transform="translate(2 0)" /><path d="M18 6h3M18 9h2" /></>,
  clear: <><circle cx="12" cy="12" r="4" /><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4" /></>,
  dome: <><path d="M3 18h18" /><path d="M5 18a7 7 0 0 1 14 0" /><path d="M12 11v7M8.2 12.5l1.8 5.5M15.8 12.5L14 18" /></>,
  roof: <><path d="M3 18h18" /><path d="M5 18V11l7-4 7 4v7" /></>
};

export default function WxIcon({ kind, size = 16, className = '' }) {
  if (!P[kind]) return null;
  return (
    <svg className={`wx-icon ${className}`} viewBox="0 0 24 24" width={size} height={size} fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {P[kind]}
    </svg>
  );
}
