// Team names, an accent colour that reads on both themes, and home arena coordinates (for travel arcs).
export const TEAMS = {
  ATL: ['Atlanta', 'Hawks', '#E03A3E', 33.7573, -84.3963],
  BOS: ['Boston', 'Celtics', '#1E9E5A', 42.3662, -71.0621],
  BKN: ['Brooklyn', 'Nets', '#9AA0A6', 40.6826, -73.9754],
  CHA: ['Charlotte', 'Hornets', '#1FA3B5', 35.2251, -80.8392],
  CHI: ['Chicago', 'Bulls', '#D6203C', 41.8807, -87.6742],
  CLE: ['Cleveland', 'Cavaliers', '#B23A5B', 41.4965, -81.6882],
  DAL: ['Dallas', 'Mavericks', '#2E7DE0', 32.7905, -96.8103],
  DEN: ['Denver', 'Nuggets', '#E8B231', 39.7487, -105.0077],
  DET: ['Detroit', 'Pistons', '#D3263F', 42.3411, -83.0553],
  GS: ['Golden State', 'Warriors', '#F5B82E', 37.768, -122.3877],
  HOU: ['Houston', 'Rockets', '#E0203F', 29.7508, -95.3621],
  IND: ['Indiana', 'Pacers', '#F2B624', 39.764, -86.1555],
  LAC: ['LA', 'Clippers', '#D6264A', 33.9447, -118.3416],
  LAL: ['Los Angeles', 'Lakers', '#9A5CE0', 34.043, -118.2673],
  MEM: ['Memphis', 'Grizzlies', '#6C8EC8', 35.1382, -90.0506],
  MIA: ['Miami', 'Heat', '#D8264A', 25.7814, -80.187],
  MIL: ['Milwaukee', 'Bucks', '#3E9B4F', 43.0451, -87.9172],
  MIN: ['Minnesota', 'Timberwolves', '#4C8FD6', 44.9795, -93.2761],
  NO: ['New Orleans', 'Pelicans', '#C4A46B', 29.949, -90.0821],
  NY: ['New York', 'Knicks', '#F58426', 40.7505, -73.9934],
  OKC: ['Oklahoma City', 'Thunder', '#2E8FE0', 35.4634, -97.5151],
  ORL: ['Orlando', 'Magic', '#2D84E0', 28.5392, -81.3839],
  PHI: ['Philadelphia', '76ers', '#3B6FE0', 39.9012, -75.172],
  PHX: ['Phoenix', 'Suns', '#E9682A', 33.4457, -112.0712],
  POR: ['Portland', 'Trail Blazers', '#E03A3E', 45.5316, -122.6668],
  SAC: ['Sacramento', 'Kings', '#8A63D2', 38.5802, -121.4997],
  SA: ['San Antonio', 'Spurs', '#A7B0B5', 29.427, -98.4375],
  TOR: ['Toronto', 'Raptors', '#D91244', 43.6435, -79.3791],
  UTAH: ['Utah', 'Jazz', '#8A6FD6', 40.7683, -111.9011],
  WSH: ['Washington', 'Wizards', '#3C6FD6', 38.8981, -77.0209]
};

export const team = abbr => {
  const t = TEAMS[abbr] || [abbr, '', '#888', null, null];
  return { abbr, city: t[0], name: t[1], full: `${t[0]} ${t[1]}`.trim(), color: t[2], lat: t[3], lon: t[4] };
};

export const STAT_LABEL = {
  pts: 'Points',
  reb: 'Rebounds',
  ast: 'Assists',
  fg3m: '3-pointers made',
  pra: 'Pts + Reb + Ast',
  pr: 'Pts + Reb',
  pa: 'Pts + Ast',
  ra: 'Reb + Ast'
};

export const STAT_GROUP = {
  pts: 'Scoring', fg3m: 'Scoring',
  reb: 'Boards & dimes', ast: 'Boards & dimes',
  pra: 'Combos', pr: 'Combos', pa: 'Combos', ra: 'Combos'
};

export const tier = p =>
  p >= 0.6 ? { label: 'Strong', key: 'strong' } : p >= 0.55 ? { label: 'Lean', key: 'lean' } : { label: 'Toss-up', key: 'toss' };
