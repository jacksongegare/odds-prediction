// Turns a game's weather into the conditions the sim reacts to (same thresholds as sim.py's weather_features).
const parseString = s => {
  const m = /(-?\d+)F, wind (\d+) mph(?:, precip (\d+)%)?/.exec(s || '');
  if (!m) return null;
  const prob = m[3] != null ? +m[3] : null;
  return { temp: +m[1], wind: +m[2], wind_dir: null, precip_prob: prob, precip: prob != null && prob >= 60, snow: prob != null && prob >= 60 && +m[1] <= 33 };
};

export function conditions(g) {
  const roof = g.roof;
  if (roof === 'dome' || roof === 'closed' || g.weather === 'closed' || g.weather === 'dome') return { kind: 'dome', indoor: true, label: roof === 'closed' || g.weather === 'closed' ? 'Roof closed' : 'Dome' };
  const wx = g.wx || parseString(g.weather);
  if (!wx || wx.temp == null) return { kind: roof === 'unknown' ? 'roof' : 'none', indoor: roof === 'unknown', label: roof === 'unknown' ? 'Retractable roof' : null };
  const wind = wx.wind ?? 0;
  const temp = wx.temp;
  const flags = {
    snow: !!wx.snow,
    rain: !!wx.precip && !wx.snow,
    wind: wind > 10,
    cold: temp < 40
  };
  const kind = flags.snow ? 'snow' : flags.rain ? 'rain' : flags.wind ? 'wind' : flags.cold ? 'cold' : 'clear';
  // Sim effect per team-game (WX_COEF in sim.py).
  const w10 = Math.max(0, wind - 10), cold = Math.max(0, 40 - temp), p = wx.precip ? 1 : 0;
  const fx = {
    targets: -0.10 * w10 - 0.017 * cold - 1.5 * p,
    carries: 0.03 * w10 + 0.02 * cold + 1.4 * p,
    catchPts: (-0.0014 * w10 - 0.0012 * cold - 0.032 * p) * 100,
    ypc: -0.029 * w10 - 0.005 * cold - 0.17 * p
  };
  const active = w10 > 0 || cold > 0 || p > 0;
  return {
    kind, flags, temp, wind, dir: wx.wind_dir ?? null, prob: wx.precip_prob ?? null, cond: wx.cond || null,
    source: wx.source || (wx.precip_prob != null ? 'forecast' : 'recorded'), fx, active,
    label: { snow: 'Snow', rain: 'Rain', wind: 'Windy', cold: 'Cold', clear: wx.cond || 'Fair' }[kind]
  };
}

// Compass "from" bearing -> screen angle (deg) the wind blows toward; 0 = east, clockwise. Default: west-to-east.
export const windAngle = dir => (dir == null ? 0 : (dir + 180 - 90 + 360) % 360);

export const compass = d => (d == null ? '' : ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW'][Math.round(d / 45) % 8]);
