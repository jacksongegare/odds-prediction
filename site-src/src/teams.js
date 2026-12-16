// Team names, an accent colour that reads on both themes, and home stadium coordinates (for travel arcs).
export const TEAMS = {
  ARI: ['Arizona', 'Cardinals', '#D7264F', 33.5276, -112.2626],
  ATL: ['Atlanta', 'Falcons', '#E1323F', 33.7554, -84.4008],
  BAL: ['Baltimore', 'Ravens', '#7B5CE0', 39.278, -76.6227],
  BUF: ['Buffalo', 'Bills', '#2D6BE0', 42.7738, -78.787],
  CAR: ['Carolina', 'Panthers', '#0A8FD6', 35.2258, -80.8528],
  CHI: ['Chicago', 'Bears', '#E8571E', 41.8623, -87.6167],
  CIN: ['Cincinnati', 'Bengals', '#FB4F14', 39.0955, -84.5161],
  CLE: ['Cleveland', 'Browns', '#FF5A1F', 41.5061, -81.6995],
  DAL: ['Dallas', 'Cowboys', '#4B83E6', 32.7473, -97.0945],
  DEN: ['Denver', 'Broncos', '#FB6A2C', 39.7439, -105.0201],
  DET: ['Detroit', 'Lions', '#0A8BD6', 42.34, -83.0456],
  GB: ['Green Bay', 'Packers', '#E5A50A', 44.5013, -88.0622],
  HOU: ['Houston', 'Texans', '#D0314A', 29.6847, -95.4107],
  IND: ['Indianapolis', 'Colts', '#3C78D8', 39.7601, -86.1639],
  JAX: ['Jacksonville', 'Jaguars', '#14A3B8', 30.3239, -81.6373],
  KC: ['Kansas City', 'Chiefs', '#E31837', 39.0489, -94.4839],
  LV: ['Las Vegas', 'Raiders', '#9BA3A8', 36.0909, -115.1833],
  LAC: ['Los Angeles', 'Chargers', '#1E9BE6', 33.9535, -118.3392],
  LA: ['Los Angeles', 'Rams', '#E9A100', 33.9535, -118.3392],
  MIA: ['Miami', 'Dolphins', '#00A6AF', 25.958, -80.2389],
  MIN: ['Minnesota', 'Vikings', '#8A5CD6', 44.9737, -93.2577],
  NE: ['New England', 'Patriots', '#D0263F', 42.0909, -71.2643],
  NO: ['New Orleans', 'Saints', '#C2A878', 29.9511, -90.0812],
  NYG: ['New York', 'Giants', '#3B5EDB', 40.8135, -74.0745],
  NYJ: ['New York', 'Jets', '#1E8F5C', 40.8135, -74.0745],
  PHI: ['Philadelphia', 'Eagles', '#138C96', 39.9008, -75.1675],
  PIT: ['Pittsburgh', 'Steelers', '#E5A50A', 40.4468, -80.0158],
  SF: ['San Francisco', '49ers', '#D11B1B', 37.403, -121.97],
  SEA: ['Seattle', 'Seahawks', '#5DAA24', 47.5952, -122.3316],
  TB: ['Tampa Bay', 'Buccaneers', '#E03A3A', 27.9759, -82.5033],
  TEN: ['Tennessee', 'Titans', '#4B92DB', 36.1665, -86.7713],
  WAS: ['Washington', 'Commanders', '#C2463C', 38.9078, -76.8645]
};

export const team = abbr => {
  const t = TEAMS[abbr] || [abbr, '', '#888', null, null];
  return { abbr, city: t[0], name: t[1], full: `${t[0]} ${t[1]}`.trim(), color: t[2], lat: t[3], lon: t[4] };
};

export const STAT_LABEL = {
  pass_yds: 'Pass yards',
  rush_yds: 'Rush yards',
  rec_yds: 'Receiving yards',
  receptions: 'Receptions',
  pass_tds: 'Pass TDs',
  rush_tds: 'Rush TDs',
  rec_tds: 'Receiving TDs',
  rush_rec_tds: 'Rush + rec TDs',
  anytime_td: 'Anytime TD',
  rec_long: 'Longest reception',
  rush_long: 'Longest rush'
};

export const STAT_GROUP = {
  pass_yds: 'Passing', pass_tds: 'Passing',
  rush_yds: 'Rushing', rush_tds: 'Rushing', rush_long: 'Rushing',
  rec_yds: 'Receiving', receptions: 'Receiving', rec_tds: 'Receiving', rec_long: 'Receiving',
  rush_rec_tds: 'Touchdowns', anytime_td: 'Touchdowns'
};

export const tier = p =>
  p >= 0.6 ? { label: 'Strong', key: 'strong' } : p >= 0.55 ? { label: 'Lean', key: 'lean' } : { label: 'Toss-up', key: 'toss' };
