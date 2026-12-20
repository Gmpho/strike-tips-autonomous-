// Honest sample dataset + live tick simulator for FootballView beta preview.
// Mirrors core_agent/skills/football/ dataclasses and markets until /api/football/* mounts.

export type LeagueCode = 'ALL' | 'PSL' | 'EPL' | 'UCL' | 'LA_LIGA';
export type CoreLeague = Exclude<LeagueCode, 'ALL'>;
export type OddsFormat = 'decimal' | 'fractional';
export type OddsDirection = 'up' | 'down' | 'flat';
export type FootballMarketKey = '1' | 'X' | '2' | 'O2.5' | 'U2.5' | 'BTTS Y' | 'BTTS N';

export interface OddsQuote {
  current: number;
  previous: number;
  direction: OddsDirection;
  changedAt: number;
}

export interface TeamIdentity {
  name: string;
  code: string;
  primaryColor: string;
  accentColor: string;
  logoUrl?: string;
}

export interface LeagueIdentity {
  code: CoreLeague;
  label: string;
  shortLabel: string;
  apiId: number;
  logoUrl: string;
  primaryColor: string;
  accentColor: string;
}

export type GoalType = 'open_play' | 'penalty' | 'own_goal';

export interface MatchEvent {
  id: string;
  minute: number;
  side: 'home' | 'away';
  type: 'goal' | 'yellow' | 'red' | 'chance' | 'sub';
  player: string;
  detail: string;
  goalType?: GoalType;
  assist?: string;
}

export interface SubstitutionEvent {
  minute: number;
  inPlayer: string;
  outPlayer: string;
  reason?: string;
}

export interface LineupPlayer {
  number: number;
  name: string;
  position: 'GK' | 'DEF' | 'MID' | 'FWD';
  x: number; // 12..88 left-to-right across pitch width
  y: number; // 0..100 depth from own goal line toward halfway line
  rating?: number;
  yellow?: boolean;
  red?: boolean;
  goals?: number;
  isCaptain?: boolean;
  subbedOffMinute?: number;
}

export interface TeamLineup {
  formation: string;
  coach: string;
  starters: LineupPlayer[];
  bench: Array<{ number: number; name: string; position: 'GK' | 'DEF' | 'MID' | 'FWD' }>;
  substitutions: SubstitutionEvent[];
}

export function getGoalTypeLabel(goalType?: GoalType): string {
  switch (goalType) {
    case 'penalty':
      return 'Penalty';
    case 'own_goal':
      return 'Own goal';
    case 'open_play':
    default:
      return 'Open play';
  }
}

export function getGoalTypeShort(goalType?: GoalType): string {
  switch (goalType) {
    case 'penalty':
      return 'Pen';
    case 'own_goal':
      return 'OG';
    default:
      return '';
  }
}

export interface LiveStats {
  possession: [number, number];
  shots: [number, number];
  onTarget: [number, number];
  corners: [number, number];
  dangerousAttacks: [number, number];
  yellowCards: [number, number];
  redCards: [number, number];
}

export interface H2HMatch {
  date: string;
  competition: string;
  home: string;
  away: string;
  score: string;
}

export interface H2HRecord {
  homeWins: number;
  draws: number;
  awayWins: number;
  avgGoals: number;
  bttsPct: number;
  recent: H2HMatch[];
}

export interface SampleFixture {
  id: string;
  league: CoreLeague;
  leagueLabel: string;
  home: TeamIdentity;
  away: TeamIdentity;
  kickoff: string;
  countdown: string;
  bookmaker: string;
  markets: {
    home: OddsQuote;
    draw: OddsQuote;
    away: OddsQuote;
    over25: OddsQuote;
    under25: OddsQuote;
    bttsYes: OddsQuote;
    bttsNo: OddsQuote;
  };
  fairOdds: { home: number; draw: number; away: number };
  bestMarket: FootballMarketKey;
  bestBookOdds: number;
  bestFairOdds: number;
  bestFairProb: number;
  bestEdgePct: number;
  kellyPct: number;
  isFreePick: boolean;
  isLive: boolean;
  minute: number;
  score: { home: number; away: number };
  stats: LiveStats;
  momentum: number[]; // -100 (away) to +100 (home)
  events: MatchEvent[];
  h2h: H2HRecord;
  lineups: { home: TeamLineup; away: TeamLineup };
}

export interface GoalAlert {
  id: string;
  fixtureId: string;
  league: CoreLeague;
  teamName: string;
  scorer: string;
  minute: number;
  scoreText: string;
  matchLabel: string;
  createdAt: number;
}

export interface SampleResult {
  id: string;
  league: CoreLeague;
  leagueLabel: string;
  dateLabel: string;
  home: TeamIdentity;
  away: TeamIdentity;
  score: string;
  htScore: string;
  possession: [number, number];
  shots: [number, number];
  onTarget: [number, number];
  yellowCards: [number, number];
  corners: [number, number];
}

export interface LeaguePulse {
  league: CoreLeague;
  label: string;
  season: string;
  matches: number;
  goalsPerGame: { total: number; home: number; away: number };
  shotsPerGame: { total: number; home: number; away: number };
  sotPerGame: { total: number; home: number; away: number };
  cornersPerGame: { total: number; home: number; away: number };
  resultSplit: { home: number; draw: number; away: number };
  over25Pct: number;
  bttsPct: number;
  splits: {
    home: Array<{ team: TeamIdentity; total: number; perGame: number }>;
    away: Array<{ team: TeamIdentity; total: number; perGame: number }>;
    defence: Array<{ team: TeamIdentity; total: number; perGame: number }>;
  };
}

export type TableZone = 'ucl' | 'europa' | 'conference' | 'relegation' | 'none';

export interface StandingRow {
  pos: number;
  team: TeamIdentity;
  played: number;
  sotFor: number;
  sotAgainst: number;
  cornersFor: number;
  under25Pct: number;
  gd: number;
  pts: number;
  zone: TableZone;
  form: Array<'W' | 'D' | 'L'>;
}

export interface HalfTimeSplitRow {
  pos: number;
  team: TeamIdentity;
  played: number;
  won: number;
  drawn: number;
  lost: number;
  gf: number;
  ga: number;
  pts: number;
}

export type SplitVenue = 'combined' | 'home' | 'away';

export interface DisciplineRefereeRow {
  id: string;
  name: string;
  league: CoreLeague;
  matches: number;
  avgFouls: number;
  avgYellow: number;
  avgRed: number;
  totalYellow: number;
  totalRed: number;
}

export interface PeriodGoalStat {
  period: "15'" | "30'" | "45'" | "60'" | "75'" | "90'";
  home: number;
  away: number;
}

export interface MatchPropsSnapshot {
  cornersLine: number;
  cornersOver: number;
  cornersUnder: number;
  sotTargets: Array<{ line: string; odds: number }>;
}

export interface AlertRuleConfig {
  id: string;
  name: string;
  description: string;
  league: LeagueCode;
  minEdgePct: number;
  requireTiedLate?: boolean;
  minSot?: number;
  enabled: boolean;
}

const apiLeagueLogo = (id: number) => `https://media.api-sports.io/football/leagues/${id}.png`;
const apiTeamLogo = (id: number) => `https://media.api-sports.io/football/teams/${id}.png`;

// Verified API-Football competition IDs (PSL 288, EPL 39, UCL 2, La Liga 140)
export const LEAGUES: Record<CoreLeague, LeagueIdentity> = {
  PSL: {
    code: 'PSL',
    label: 'Betway Premiership',
    shortLabel: 'PSL',
    apiId: 288,
    logoUrl: apiLeagueLogo(288),
    primaryColor: '#047857',
    accentColor: '#f59e0b',
  },
  EPL: {
    code: 'EPL',
    label: 'Premier League',
    shortLabel: 'EPL',
    apiId: 39,
    logoUrl: apiLeagueLogo(39),
    primaryColor: '#3b0764',
    accentColor: '#9333ea',
  },
  UCL: {
    code: 'UCL',
    label: 'Champions League',
    shortLabel: 'UCL',
    apiId: 2,
    logoUrl: apiLeagueLogo(2),
    primaryColor: '#0f172a',
    accentColor: '#2563eb',
  },
  LA_LIGA: {
    code: 'LA_LIGA',
    label: 'La Liga',
    shortLabel: 'La Liga',
    apiId: 140,
    logoUrl: apiLeagueLogo(140),
    primaryColor: '#be123c',
    accentColor: '#f97316',
  },
};

// Verified API-Football IDs used where confirmed; unverified clubs render clean SVG crests.
export const TEAMS = {
  sundowns: { name: 'Sundowns', code: 'SUN', primaryColor: '#ca8a04', accentColor: '#15803d' },
  pirates: { name: 'Pirates', code: 'PIR', primaryColor: '#111827', accentColor: '#dc2626' },
  chiefs: { name: 'Chiefs', code: 'KZC', primaryColor: '#eab308', accentColor: '#18181b' },
  amazulu: { name: 'AmaZulu', code: 'AMZ', primaryColor: '#15803d', accentColor: '#ffffff' },
  stellenbosch: { name: 'Stellenbosch', code: 'STE', primaryColor: '#7f1d1d', accentColor: '#f59e0b' },
  sekhukhune: { name: 'Sekhukhune', code: 'SEK', primaryColor: '#0f172a', accentColor: '#facc15' },
  gallants: { name: 'Gallants', code: 'GAL', primaryColor: '#166534', accentColor: '#ef4444' },
  ctcity: { name: 'CT City', code: 'CTC', primaryColor: '#0284c7', accentColor: '#facc15' },
  arsenal: { name: 'Arsenal', code: 'ARS', primaryColor: '#dc2626', accentColor: '#f8fafc', logoUrl: apiTeamLogo(42) },
  chelsea: { name: 'Chelsea', code: 'CHE', primaryColor: '#1d4ed8', accentColor: '#60a5fa', logoUrl: apiTeamLogo(49) },
  manCity: { name: 'Man City', code: 'MCI', primaryColor: '#0284c7', accentColor: '#e0f2fe', logoUrl: apiTeamLogo(50) },
  liverpool: { name: 'Liverpool', code: 'LIV', primaryColor: '#b91c1c', accentColor: '#fde047', logoUrl: apiTeamLogo(40) },
  spurs: { name: 'Spurs', code: 'TOT', primaryColor: '#1e293b', accentColor: '#e2e8f0', logoUrl: apiTeamLogo(47) },
  brighton: { name: 'Brighton', code: 'BHA', primaryColor: '#0369a1', accentColor: '#f8fafc', logoUrl: apiTeamLogo(51) },
  villa: { name: 'Aston Villa', code: 'AVL', primaryColor: '#6b1d3f', accentColor: '#60a5fa', logoUrl: apiTeamLogo(66) },
  brentford: { name: 'Brentford', code: 'BRE', primaryColor: '#b91c1c', accentColor: '#f8fafc', logoUrl: apiTeamLogo(55) },
  hull: { name: 'Hull City', code: 'HUL', primaryColor: '#d97706', accentColor: '#18181b' },
  bournemouth: { name: 'Bournemouth', code: 'BOU', primaryColor: '#991b1b', accentColor: '#111827' },
  realMadrid: { name: 'Real Madrid', code: 'RMA', primaryColor: '#334155', accentColor: '#eab308', logoUrl: apiTeamLogo(541) },
  barcelona: { name: 'Barcelona', code: 'BAR', primaryColor: '#1d4ed8', accentColor: '#b91c1c', logoUrl: apiTeamLogo(529) },
  inter: { name: 'Inter', code: 'INT', primaryColor: '#1e3a8a', accentColor: '#111827', logoUrl: apiTeamLogo(505) },
  bayern: { name: 'Bayern', code: 'FCB', primaryColor: '#dc2626', accentColor: '#1d4ed8', logoUrl: apiTeamLogo(157) },
  sociedad: { name: 'Sociedad', code: 'RSO', primaryColor: '#0284c7', accentColor: '#f8fafc' },
} satisfies Record<string, TeamIdentity>;

const quote = (price: number): OddsQuote => ({
  current: price,
  previous: price,
  direction: 'flat',
  changedAt: 0,
});

export function formatOdds(decimalOdds: number, format: OddsFormat): string {
  if (format === 'decimal') return decimalOdds.toFixed(2);
  const net = decimalOdds - 1;
  if (net <= 0) return 'EVS';
  const denomChoices = [1, 2, 3, 4, 5, 6, 8, 10, 12, 13, 20];
  let bestNum = Math.round(net);
  let bestDen = 1;
  let bestErr = Math.abs(bestNum - net);
  for (const d of denomChoices) {
    const n = Math.max(1, Math.round(net * d));
    const err = Math.abs(n / d - net);
    if (err < bestErr) {
      bestErr = err;
      bestNum = n;
      bestDen = d;
    }
  }
  return `${bestNum}/${bestDen}`;
}

type StarterSeed = {
  number: number;
  name: string;
  position: 'GK' | 'DEF' | 'MID' | 'FWD';
  rating?: number;
  yellow?: boolean;
  red?: boolean;
  goals?: number;
  isCaptain?: boolean;
  subbedOffMinute?: number;
};

type FormationTemplate = Record<string, Array<{ row: number; col: number }>>;

// Row depth from own goal (8 = GK, 82 = strikers), Col left-to-right (12..88)
const FORMATION_TEMPLATES: FormationTemplate = {
  '4-3-3': [
    { row: 9, col: 50 },
    { row: 28, col: 16 }, { row: 26, col: 38 }, { row: 26, col: 62 }, { row: 28, col: 84 },
    { row: 52, col: 26 }, { row: 46, col: 50 }, { row: 52, col: 74 },
    { row: 76, col: 19 }, { row: 80, col: 50 }, { row: 76, col: 81 },
  ],
  '4-2-3-1': [
    { row: 9, col: 50 },
    { row: 27, col: 16 }, { row: 25, col: 38 }, { row: 25, col: 62 }, { row: 27, col: 84 },
    { row: 45, col: 35 }, { row: 45, col: 65 },
    { row: 64, col: 20 }, { row: 66, col: 50 }, { row: 64, col: 80 },
    { row: 83, col: 50 },
  ],
  '3-5-2': [
    { row: 9, col: 50 },
    { row: 26, col: 26 }, { row: 24, col: 50 }, { row: 26, col: 74 },
    { row: 48, col: 14 }, { row: 48, col: 34 }, { row: 42, col: 50 }, { row: 48, col: 66 }, { row: 48, col: 86 },
    { row: 78, col: 36 }, { row: 78, col: 64 },
  ],
  '3-4-2-1': [
    { row: 9, col: 50 },
    { row: 26, col: 26 }, { row: 24, col: 50 }, { row: 26, col: 74 },
    { row: 47, col: 15 }, { row: 46, col: 39 }, { row: 46, col: 61 }, { row: 47, col: 85 },
    { row: 66, col: 34 }, { row: 66, col: 66 },
    { row: 83, col: 50 },
  ],
  '4-4-2': [
    { row: 9, col: 50 },
    { row: 27, col: 16 }, { row: 25, col: 38 }, { row: 25, col: 62 }, { row: 27, col: 84 },
    { row: 52, col: 17 }, { row: 50, col: 39 }, { row: 50, col: 61 }, { row: 52, col: 83 },
    { row: 78, col: 36 }, { row: 78, col: 64 },
  ],
};

function buildLineup(
  formation: keyof typeof FORMATION_TEMPLATES | string,
  coach: string,
  starters: StarterSeed[],
  bench: Array<{ number: number; name: string; position: 'GK' | 'DEF' | 'MID' | 'FWD' }>,
  substitutions: SubstitutionEvent[] = [],
): TeamLineup {
  const slots = FORMATION_TEMPLATES[formation] ?? FORMATION_TEMPLATES['4-3-3'];
  return {
    formation,
    coach,
    starters: starters.slice(0, 11).map((p, idx) => ({
      ...p,
      x: slots[idx]?.col ?? 50,
      y: slots[idx]?.row ?? 50,
    })),
    bench,
    substitutions,
  };
}

const DEFAULT_LINEUPS: Record<string, { home: TeamLineup; away: TeamLineup }> = {
  'epl-mci-bha': {
    home: buildLineup(
      '4-2-3-1',
      'P. Guardiola',
      [
        { number: 31, name: 'Ederson', position: 'GK', rating: 7.0 },
        { number: 2, name: 'Walker', position: 'DEF', rating: 6.9 },
        { number: 5, name: 'Stones', position: 'DEF', rating: 7.2 },
        { number: 3, name: 'Dias', position: 'DEF', rating: 7.4, isCaptain: true },
        { number: 24, name: 'Gvardiol', position: 'DEF', rating: 7.3 },
        { number: 16, name: 'Rodri', position: 'MID', rating: 7.8 },
        { number: 8, name: 'Kovacic', position: 'MID', rating: 7.1, yellow: true },
        { number: 20, name: 'Silva', position: 'MID', rating: 7.4, subbedOffMinute: 63 },
        { number: 17, name: 'De Bruyne', position: 'MID', rating: 8.1 },
        { number: 47, name: 'Foden', position: 'MID', rating: 8.0, goals: 1 },
        { number: 9, name: 'Haaland', position: 'FWD', rating: 7.3 },
      ],
      [
        { number: 18, name: 'Ortega', position: 'GK' },
        { number: 6, name: 'Ake', position: 'DEF' },
        { number: 11, name: 'Doku', position: 'FWD' },
        { number: 10, name: 'Grealish', position: 'MID' },
      ],
      [
        { minute: 63, inPlayer: 'Doku', outPlayer: 'Silva', reason: 'Pace on right wing' },
      ],
    ),
    away: buildLineup(
      '4-2-3-1',
      'F. Hurzeler',
      [
        { number: 1, name: 'Verbruggen', position: 'GK', rating: 7.5 },
        { number: 34, name: 'Veltman', position: 'DEF', rating: 6.8 },
        { number: 29, name: 'van Hecke', position: 'DEF', rating: 7.0 },
        { number: 5, name: 'Dunk', position: 'DEF', rating: 6.9, isCaptain: true, yellow: true },
        { number: 30, name: 'Estupinan', position: 'DEF', rating: 7.1 },
        { number: 20, name: 'Baleba', position: 'MID', rating: 7.4 },
        { number: 26, name: 'Ayari', position: 'MID', rating: 6.9 },
        { number: 17, name: 'Minteh', position: 'MID', rating: 7.2 },
        { number: 14, name: 'Rutter', position: 'MID', rating: 7.1 },
        { number: 22, name: 'Mitoma', position: 'MID', rating: 8.0, goals: 1 },
        { number: 18, name: 'Welbeck', position: 'FWD', rating: 7.0, subbedOffMinute: 66 },
      ],
      [
        { number: 23, name: 'Steele', position: 'GK' },
        { number: 4, name: 'Webster', position: 'DEF' },
        { number: 11, name: 'Adingra', position: 'FWD' },
        { number: 9, name: 'Joao Pedro', position: 'FWD' },
      ],
      [
        { minute: 66, inPlayer: 'Joao Pedro', outPlayer: 'Welbeck', reason: 'Tactical switch up top' },
      ],
    ),
  },
  'ucl-rma-int': {
    home: buildLineup(
      '4-3-3',
      'C. Ancelotti',
      [
        { number: 1, name: 'Courtois', position: 'GK', rating: 7.4 },
        { number: 2, name: 'Carvajal', position: 'DEF', rating: 7.2, isCaptain: true },
        { number: 22, name: 'Rudiger', position: 'DEF', rating: 7.3 },
        { number: 3, name: 'Militao', position: 'DEF', rating: 7.1 },
        { number: 23, name: 'Mendy', position: 'DEF', rating: 6.7, yellow: true },
        { number: 8, name: 'Valverde', position: 'MID', rating: 7.8 },
        { number: 14, name: 'Tchouameni', position: 'MID', rating: 7.2, subbedOffMinute: 55 },
        { number: 5, name: 'Bellingham', position: 'MID', rating: 8.0 },
        { number: 11, name: 'Rodrygo', position: 'FWD', rating: 7.5 },
        { number: 9, name: 'Mbappe', position: 'FWD', rating: 7.6 },
        { number: 7, name: 'Vinicius Jr', position: 'FWD', rating: 8.3, goals: 1 },
      ],
      [
        { number: 13, name: 'Lunin', position: 'GK' },
        { number: 10, name: 'Modric', position: 'MID' },
        { number: 6, name: 'Camavinga', position: 'MID' },
        { number: 21, name: 'Brahim', position: 'FWD' },
      ],
      [
        { minute: 55, inPlayer: 'Camavinga', outPlayer: 'Tchouameni', reason: 'Progressive midfield carry' },
      ],
    ),
    away: buildLineup(
      '3-5-2',
      'S. Inzaghi',
      [
        { number: 1, name: 'Sommer', position: 'GK', rating: 6.9 },
        { number: 28, name: 'Pavard', position: 'DEF', rating: 7.0 },
        { number: 15, name: 'Acerbi', position: 'DEF', rating: 5.8, red: true },
        { number: 95, name: 'Bastoni', position: 'DEF', rating: 6.4 },
        { number: 2, name: 'Dumfries', position: 'MID', rating: 7.1 },
        { number: 23, name: 'Barella', position: 'MID', rating: 7.4, yellow: true },
        { number: 20, name: 'Calhanoglu', position: 'MID', rating: 7.5 },
        { number: 22, name: 'Mkhitaryan', position: 'MID', rating: 7.0, subbedOffMinute: 56 },
        { number: 32, name: 'Dimarco', position: 'MID', rating: 7.3 },
        { number: 9, name: 'Thuram', position: 'FWD', rating: 7.2 },
        { number: 10, name: 'Lautaro', position: 'FWD', rating: 7.9, isCaptain: true, goals: 1 },
      ],
      [
        { number: 12, name: 'Di Gennaro', position: 'GK' },
        { number: 6, name: 'de Vrij', position: 'DEF' },
        { number: 16, name: 'Frattesi', position: 'MID' },
        { number: 99, name: 'Taremi', position: 'FWD' },
      ],
      [
        { minute: 56, inPlayer: 'Frattesi', outPlayer: 'Mkhitaryan', reason: 'Fresh legs after red card' },
      ],
    ),
  },
};

function makeFallbackLineup(teamName: string, formation: string, coach: string): TeamLineup {
  const abbr = teamName.slice(0, 3).toUpperCase();
  const seeds: StarterSeed[] = [
    { number: 1, name: `${abbr} GK`, position: 'GK' },
    { number: 2, name: 'RB', position: 'DEF' },
    { number: 4, name: 'LCB', position: 'DEF' },
    { number: 5, name: 'RCB', position: 'DEF', isCaptain: true },
    { number: 3, name: 'LB', position: 'DEF' },
    { number: 6, name: 'DM', position: 'MID' },
    { number: 8, name: 'CM', position: 'MID' },
    { number: 10, name: 'AM', position: 'MID' },
    { number: 7, name: 'RW', position: 'FWD' },
    { number: 9, name: 'ST', position: 'FWD' },
    { number: 11, name: 'LW', position: 'FWD' },
  ];
  return buildLineup(
    formation,
    coach,
    seeds,
    [
      { number: 16, name: 'Sub GK', position: 'GK' },
      { number: 14, name: 'Sub DEF', position: 'DEF' },
      { number: 15, name: 'Sub MID', position: 'MID' },
      { number: 19, name: 'Sub FWD', position: 'FWD' },
    ],
    [],
  );
}

export const INITIAL_FIXTURES: SampleFixture[] = [
  {
    id: 'epl-mci-bha',
    league: 'EPL',
    leagueLabel: 'Premier League',
    home: TEAMS.manCity,
    away: TEAMS.brighton,
    kickoff: 'Live',
    countdown: "72'",
    bookmaker: 'Betway',
    markets: {
      home: quote(2.18),
      draw: quote(2.90),
      away: quote(4.45),
      over25: quote(1.88),
      under25: quote(1.94),
      bttsYes: quote(1.22),
      bttsNo: quote(4.10),
    },
    fairOdds: { home: 1.98, draw: 3.05, away: 5.05 },
    bestMarket: 'O2.5',
    bestBookOdds: 1.88,
    bestFairOdds: 1.71,
    bestFairProb: 58.5,
    bestEdgePct: 5.3,
    kellyPct: 3.0,
    isFreePick: false,
    isLive: true,
    minute: 72,
    score: { home: 1, away: 1 },
    stats: {
      possession: [61, 39],
      shots: [16, 11],
      onTarget: [6, 5],
      corners: [8, 4],
      dangerousAttacks: [64, 41],
      yellowCards: [2, 3],
      redCards: [0, 0],
    },
    momentum: [18, 26, 42, 31, 10, -14, -28, -12, 22, 48, 35, 52, 24, 15, 38, 45],
    events: [
      { id: 'ev1', minute: 19, side: 'home', type: 'goal', goalType: 'open_play', player: 'Foden', assist: 'De Bruyne', detail: 'Left-foot finish from edge of box' },
      { id: 'ev2', minute: 38, side: 'away', type: 'yellow', player: 'Dunk', detail: 'Tactical foul on counter' },
      { id: 'ev3', minute: 54, side: 'away', type: 'goal', goalType: 'penalty', player: 'Mitoma', detail: 'Buried bottom-left after handball in box' },
      { id: 'ev4', minute: 67, side: 'home', type: 'chance', player: 'Haaland', detail: 'Header tipped over the bar' },
    ],
    h2h: {
      homeWins: 6,
      draws: 2,
      awayWins: 2,
      avgGoals: 3.2,
      bttsPct: 70,
      recent: [
        { date: 'Apr 2026', competition: 'EPL', home: 'Brighton', away: 'Man City', score: '1–2' },
        { date: 'Nov 2025', competition: 'EPL', home: 'Man City', away: 'Brighton', score: '3–1' },
        { date: 'Mar 2025', competition: 'EPL', home: 'Man City', away: 'Brighton', score: '2–2' },
      ],
    },
    lineups: DEFAULT_LINEUPS['epl-mci-bha'],
  },
  {
    id: 'ucl-rma-int',
    league: 'UCL',
    leagueLabel: 'Champions League',
    home: TEAMS.realMadrid,
    away: TEAMS.inter,
    kickoff: 'Live',
    countdown: "58'",
    bookmaker: 'SportyBet',
    markets: {
      home: quote(1.94),
      draw: quote(3.25),
      away: quote(4.20),
      over25: quote(1.96),
      under25: quote(1.86),
      bttsYes: quote(1.78),
      bttsNo: quote(2.04),
    },
    fairOdds: { home: 1.79, draw: 3.45, away: 4.75 },
    bestMarket: 'BTTS Y',
    bestBookOdds: 1.78,
    bestFairOdds: 1.62,
    bestFairProb: 61.7,
    bestEdgePct: 5.5,
    kellyPct: 3.5,
    isFreePick: false,
    isLive: true,
    minute: 58,
    score: { home: 2, away: 1 },
    stats: {
      possession: [55, 45],
      shots: [13, 9],
      onTarget: [5, 3],
      corners: [6, 5],
      dangerousAttacks: [51, 38],
      yellowCards: [1, 2],
      redCards: [0, 1],
    },
    momentum: [10, 28, 35, 16, 42, 58, 22, -18, -32, -10, 12, 26, -8, 19],
    events: [
      { id: 'ev-u1', minute: 14, side: 'home', type: 'goal', goalType: 'open_play', player: 'Vinicius Jr', assist: 'Bellingham', detail: 'Cut inside and curled far corner' },
      { id: 'ev-u4', minute: 37, side: 'away', type: 'goal', goalType: 'penalty', player: 'Lautaro', detail: 'Low right corner after foul inside the box' },
      { id: 'ev-u2', minute: 43, side: 'away', type: 'yellow', player: 'Barella', detail: 'Late challenge in midfield' },
      { id: 'ev-u5', minute: 51, side: 'home', type: 'goal', goalType: 'own_goal', player: 'Bastoni', detail: 'Deflected low cross past Sommer' },
      { id: 'ev-u6', minute: 52, side: 'away', type: 'red', player: 'Acerbi', detail: 'Sent off for denying clear goalscoring chance' },
      { id: 'ev-u3', minute: 53, side: 'away', type: 'chance', player: 'Lautaro', detail: 'Low drive struck outside post' },
    ],
    h2h: {
      homeWins: 5,
      draws: 1,
      awayWins: 2,
      avgGoals: 2.8,
      bttsPct: 50,
      recent: [
        { date: 'Dec 2025', competition: 'UCL', home: 'Inter', away: 'Real Madrid', score: '1–2' },
        { date: 'Oct 2024', competition: 'UCL', home: 'Real Madrid', away: 'Inter', score: '2–0' },
        { date: 'Sep 2021', competition: 'UCL', home: 'Inter', away: 'Real Madrid', score: '0–1' },
      ],
    },
    lineups: DEFAULT_LINEUPS['ucl-rma-int'],
  },
  {
    id: 'psl-sun-pir',
    league: 'PSL',
    leagueLabel: 'Betway Premiership',
    home: TEAMS.sundowns,
    away: TEAMS.pirates,
    kickoff: 'Sat 15:30',
    countdown: 'In 3h 15m',
    bookmaker: 'Betway',
    markets: {
      home: quote(2.15),
      draw: quote(3.15),
      away: quote(3.55),
      over25: quote(2.12),
      under25: quote(1.74),
      bttsYes: quote(2.02),
      bttsNo: quote(1.80),
    },
    fairOdds: { home: 1.88, draw: 3.25, away: 4.10 },
    bestMarket: '1',
    bestBookOdds: 2.15,
    bestFairOdds: 1.88,
    bestFairProb: 53.2,
    bestEdgePct: 6.7,
    kellyPct: 2.9,
    isFreePick: true,
    isLive: false,
    minute: 0,
    score: { home: 0, away: 0 },
    stats: {
      possession: [58, 42],
      shots: [0, 0],
      onTarget: [0, 0],
      corners: [0, 0],
      dangerousAttacks: [0, 0],
      yellowCards: [0, 0],
      redCards: [0, 0],
    },
    momentum: [],
    events: [
      { id: 'ev-p1', minute: 0, side: 'home', type: 'chance', player: 'Pre-match', detail: 'Sundowns unbeaten in last 8 home PSL ties' },
    ],
    h2h: {
      homeWins: 5,
      draws: 3,
      awayWins: 2,
      avgGoals: 2.1,
      bttsPct: 40,
      recent: [
        { date: 'Feb 2026', competition: 'PSL', home: 'Pirates', away: 'Sundowns', score: '1–1' },
        { date: 'Sep 2025', competition: 'PSL', home: 'Sundowns', away: 'Pirates', score: '2–0' },
        { date: 'Apr 2025', competition: 'Nedbank', home: 'Sundowns', away: 'Pirates', score: '1–0' },
      ],
    },
    lineups: {
      home: makeFallbackLineup('Sundowns', '4-2-3-1', 'Projected XI'),
      away: makeFallbackLineup('Pirates', '4-3-3', 'Projected XI'),
    },
  },
  {
    id: 'epl-ars-che',
    league: 'EPL',
    leagueLabel: 'Premier League',
    home: TEAMS.arsenal,
    away: TEAMS.chelsea,
    kickoff: 'Sat 18:30',
    countdown: 'In 6h 15m',
    bookmaker: 'Betway',
    markets: {
      home: quote(1.92),
      draw: quote(3.55),
      away: quote(4.20),
      over25: quote(1.80),
      under25: quote(2.04),
      bttsYes: quote(1.86),
      bttsNo: quote(1.94),
    },
    fairOdds: { home: 1.76, draw: 3.65, away: 4.85 },
    bestMarket: 'BTTS Y',
    bestBookOdds: 1.86,
    bestFairOdds: 1.66,
    bestFairProb: 60.2,
    bestEdgePct: 6.4,
    kellyPct: 3.4,
    isFreePick: false,
    isLive: false,
    minute: 0,
    score: { home: 0, away: 0 },
    stats: {
      possession: [54, 46],
      shots: [0, 0],
      onTarget: [0, 0],
      corners: [0, 0],
      dangerousAttacks: [0, 0],
      yellowCards: [0, 0],
      redCards: [0, 0],
    },
    momentum: [],
    events: [
      { id: 'ev-ac1', minute: 0, side: 'home', type: 'chance', player: 'Lineup Note', detail: 'Both clubs averaging 1.8+ xG in last 5 games' },
    ],
    h2h: {
      homeWins: 5,
      draws: 3,
      awayWins: 2,
      avgGoals: 3.1,
      bttsPct: 60,
      recent: [
        { date: 'Mar 2026', competition: 'EPL', home: 'Chelsea', away: 'Arsenal', score: '1–1' },
        { date: 'Nov 2025', competition: 'EPL', home: 'Arsenal', away: 'Chelsea', score: '3–1' },
        { date: 'Apr 2025', competition: 'EPL', home: 'Arsenal', away: 'Chelsea', score: '2–1' },
      ],
    },
    lineups: {
      home: makeFallbackLineup('Arsenal', '4-3-3', 'Projected XI'),
      away: makeFallbackLineup('Chelsea', '4-2-3-1', 'Projected XI'),
    },
  },
  {
    id: 'epl-liv-tot',
    league: 'EPL',
    leagueLabel: 'Premier League',
    home: TEAMS.liverpool,
    away: TEAMS.spurs,
    kickoff: 'Sun 16:00',
    countdown: 'Tomorrow',
    bookmaker: 'Betway',
    markets: {
      home: quote(1.62),
      draw: quote(4.25),
      away: quote(5.10),
      over25: quote(1.58),
      under25: quote(2.38),
      bttsYes: quote(1.66),
      bttsNo: quote(2.22),
    },
    fairOdds: { home: 1.54, draw: 4.30, away: 5.50 },
    bestMarket: 'O2.5',
    bestBookOdds: 1.58,
    bestFairOdds: 1.46,
    bestFairProb: 68.5,
    bestEdgePct: 5.2,
    kellyPct: 4.4,
    isFreePick: false,
    isLive: false,
    minute: 0,
    score: { home: 0, away: 0 },
    stats: {
      possession: [56, 44],
      shots: [0, 0],
      onTarget: [0, 0],
      corners: [0, 0],
      dangerousAttacks: [0, 0],
      yellowCards: [0, 0],
      redCards: [0, 0],
    },
    momentum: [],
    events: [
      { id: 'ev-lt1', minute: 0, side: 'home', type: 'chance', player: 'Goals Trend', detail: 'Last 5 meetings produced 21 total goals' },
    ],
    h2h: {
      homeWins: 6,
      draws: 2,
      awayWins: 2,
      avgGoals: 4.2,
      bttsPct: 90,
      recent: [
        { date: 'Feb 2026', competition: 'EPL', home: 'Spurs', away: 'Liverpool', score: '2–3' },
        { date: 'Oct 2025', competition: 'EPL', home: 'Liverpool', away: 'Spurs', score: '4–2' },
        { date: 'May 2025', competition: 'EPL', home: 'Liverpool', away: 'Spurs', score: '2–1' },
      ],
    },
    lineups: {
      home: makeFallbackLineup('Liverpool', '4-3-3', 'Projected XI'),
      away: makeFallbackLineup('Spurs', '4-2-3-1', 'Projected XI'),
    },
  },
  {
    id: 'ucl-bay-ars',
    league: 'UCL',
    leagueLabel: 'Champions League',
    home: TEAMS.bayern,
    away: TEAMS.arsenal,
    kickoff: 'Wed 21:00',
    countdown: 'In 4 days',
    bookmaker: 'Betway',
    markets: {
      home: quote(2.05),
      draw: quote(3.45),
      away: quote(3.60),
      over25: quote(1.74),
      under25: quote(2.12),
      bttsYes: quote(1.70),
      bttsNo: quote(2.16),
    },
    fairOdds: { home: 1.92, draw: 3.50, away: 3.90 },
    bestMarket: '1',
    bestBookOdds: 2.05,
    bestFairOdds: 1.92,
    bestFairProb: 52.1,
    bestEdgePct: 3.3,
    kellyPct: 0,
    isFreePick: false,
    isLive: false,
    minute: 0,
    score: { home: 0, away: 0 },
    stats: {
      possession: [52, 48],
      shots: [0, 0],
      onTarget: [0, 0],
      corners: [0, 0],
      dangerousAttacks: [0, 0],
      yellowCards: [0, 0],
      redCards: [0, 0],
    },
    momentum: [],
    events: [
      { id: 'ev-ba1', minute: 0, side: 'home', type: 'chance', player: 'UEFA Note', detail: 'Bayern won 14 of last 17 UCL home ties' },
    ],
    h2h: {
      homeWins: 4,
      draws: 2,
      awayWins: 2,
      avgGoals: 3.0,
      bttsPct: 63,
      recent: [
        { date: 'Apr 2025', competition: 'UCL', home: 'Bayern', away: 'Arsenal', score: '1–0' },
        { date: 'Apr 2025', competition: 'UCL', home: 'Arsenal', away: 'Bayern', score: '2–2' },
        { date: 'Nov 2023', competition: 'UCL', home: 'Arsenal', away: 'Bayern', score: '2–0' },
      ],
    },
    lineups: {
      home: makeFallbackLineup('Bayern', '4-2-3-1', 'Projected XI'),
      away: makeFallbackLineup('Arsenal', '4-3-3', 'Projected XI'),
    },
  },
  {
    id: 'ucl-bar-bha',
    league: 'UCL',
    leagueLabel: 'Champions League',
    home: TEAMS.barcelona,
    away: TEAMS.chelsea,
    kickoff: 'Wed 21:00',
    countdown: 'In 4 days',
    bookmaker: 'SportyBet',
    markets: {
      home: quote(1.78),
      draw: quote(3.85),
      away: quote(4.35),
      over25: quote(1.66),
      under25: quote(2.24),
      bttsYes: quote(1.72),
      bttsNo: quote(2.12),
    },
    fairOdds: { home: 1.68, draw: 3.90, away: 4.70 },
    bestMarket: 'O2.5',
    bestBookOdds: 1.66,
    bestFairOdds: 1.54,
    bestFairProb: 64.9,
    bestEdgePct: 4.7,
    kellyPct: 0,
    isFreePick: false,
    isLive: false,
    minute: 0,
    score: { home: 0, away: 0 },
    stats: {
      possession: [60, 40],
      shots: [0, 0],
      onTarget: [0, 0],
      corners: [0, 0],
      dangerousAttacks: [0, 0],
      yellowCards: [0, 0],
      redCards: [0, 0],
    },
    momentum: [],
    events: [
      { id: 'ev-bc1', minute: 0, side: 'home', type: 'chance', player: 'Form Note', detail: 'Barcelona scored 11 goals across last 3 home matches' },
    ],
    h2h: {
      homeWins: 3,
      draws: 4,
      awayWins: 2,
      avgGoals: 2.6,
      bttsPct: 56,
      recent: [
        { date: 'Mar 2025', competition: 'UCL', home: 'Barcelona', away: 'Chelsea', score: '2–1' },
        { date: 'Feb 2025', competition: 'UCL', home: 'Chelsea', away: 'Barcelona', score: '1–1' },
        { date: 'Mar 2018', competition: 'UCL', home: 'Barcelona', away: 'Chelsea', score: '3–0' },
      ],
    },
    lineups: {
      home: makeFallbackLineup('Barcelona', '4-3-3', 'Projected XI'),
      away: makeFallbackLineup('Chelsea', '3-4-2-1', 'Projected XI'),
    },
  },
  {
    id: 'psl-chi-ama',
    league: 'PSL',
    leagueLabel: 'Betway Premiership',
    home: TEAMS.chiefs,
    away: TEAMS.amazulu,
    kickoff: 'Sun 15:00',
    countdown: 'Tomorrow',
    bookmaker: 'Betway',
    markets: {
      home: quote(1.98),
      draw: quote(3.10),
      away: quote(4.10),
      over25: quote(2.08),
      under25: quote(1.82),
      bttsYes: quote(1.96),
      bttsNo: quote(1.86),
    },
    fairOdds: { home: 2.08, draw: 2.98, away: 3.85 },
    bestMarket: 'U2.5',
    bestBookOdds: 1.82,
    bestFairOdds: 1.63,
    bestFairProb: 61.3,
    bestEdgePct: 6.3,
    kellyPct: 3.8,
    isFreePick: false,
    isLive: false,
    minute: 0,
    score: { home: 0, away: 0 },
    stats: {
      possession: [51, 49],
      shots: [0, 0],
      onTarget: [0, 0],
      corners: [0, 0],
      dangerousAttacks: [0, 0],
      yellowCards: [0, 0],
      redCards: [0, 0],
    },
    momentum: [],
    events: [
      { id: 'ev-ca1', minute: 0, side: 'away', type: 'chance', player: 'Defence Trend', detail: 'AmaZulu kept 3 clean sheets in last 5 away trips' },
    ],
    h2h: {
      homeWins: 4,
      draws: 4,
      awayWins: 2,
      avgGoals: 1.8,
      bttsPct: 30,
      recent: [
        { date: 'Jan 2026', competition: 'PSL', home: 'AmaZulu', away: 'Chiefs', score: '0–0' },
        { date: 'Aug 2025', competition: 'PSL', home: 'Chiefs', away: 'AmaZulu', score: '1–0' },
        { date: 'Feb 2025', competition: 'PSL', home: 'Chiefs', away: 'AmaZulu', score: '1–1' },
      ],
    },
    lineups: {
      home: makeFallbackLineup('Chiefs', '4-4-2', 'Projected XI'),
      away: makeFallbackLineup('AmaZulu', '4-2-3-1', 'Projected XI'),
    },
  },
  {
    id: 'lal-bar-soc',
    league: 'LA_LIGA',
    leagueLabel: 'La Liga',
    home: TEAMS.barcelona,
    away: TEAMS.sociedad,
    kickoff: 'Sun 19:00',
    countdown: 'Tomorrow',
    bookmaker: 'SportyBet',
    markets: {
      home: quote(1.56),
      draw: quote(4.20),
      away: quote(5.90),
      over25: quote(1.72),
      under25: quote(2.14),
      bttsYes: quote(2.05),
      bttsNo: quote(1.78),
    },
    fairOdds: { home: 1.52, draw: 4.15, away: 6.20 },
    bestMarket: 'BTTS Y',
    bestBookOdds: 2.05,
    bestFairOdds: 1.84,
    bestFairProb: 54.3,
    bestEdgePct: 5.5,
    kellyPct: 2.6,
    isFreePick: false,
    isLive: false,
    minute: 0,
    score: { home: 0, away: 0 },
    stats: {
      possession: [62, 38],
      shots: [0, 0],
      onTarget: [0, 0],
      corners: [0, 0],
      dangerousAttacks: [0, 0],
      yellowCards: [0, 0],
      redCards: [0, 0],
    },
    momentum: [],
    events: [
      { id: 'ev-bs1', minute: 0, side: 'home', type: 'chance', player: 'Market Note', detail: 'High BTTS drift creates +5.5% fair-value edge' },
    ],
    h2h: {
      homeWins: 7,
      draws: 1,
      awayWins: 2,
      avgGoals: 2.9,
      bttsPct: 50,
      recent: [
        { date: 'Mar 2026', competition: 'La Liga', home: 'Sociedad', away: 'Barcelona', score: '1–2' },
        { date: 'Oct 2025', competition: 'La Liga', home: 'Barcelona', away: 'Sociedad', score: '3–1' },
        { date: 'May 2025', competition: 'La Liga', home: 'Barcelona', away: 'Sociedad', score: '2–0' },
      ],
    },
    lineups: {
      home: makeFallbackLineup('Barcelona', '4-3-3', 'Projected XI'),
      away: makeFallbackLineup('Sociedad', '4-4-2', 'Projected XI'),
    },
  },
];

export const SAMPLE_RESULTS: SampleResult[] = [
  {
    id: 'res-hull-tot',
    league: 'EPL',
    leagueLabel: 'Premier League',
    dateLabel: 'Mon 14 Dec',
    home: TEAMS.hull,
    away: TEAMS.spurs,
    score: '2 – 0',
    htScore: 'HT 2–0',
    possession: [32, 68],
    shots: [11, 21],
    onTarget: [5, 6],
    yellowCards: [4, 3],
    corners: [4, 9],
  },
  {
    id: 'res-pir-ste',
    league: 'PSL',
    leagueLabel: 'Betway Premiership',
    dateLabel: 'Sun 13 Dec',
    home: TEAMS.pirates,
    away: TEAMS.stellenbosch,
    score: '3 – 1',
    htScore: 'HT 1–1',
    possession: [58, 42],
    shots: [15, 9],
    onTarget: [7, 3],
    yellowCards: [2, 3],
    corners: [6, 3],
  },
  {
    id: 'res-ars-bou',
    league: 'EPL',
    leagueLabel: 'Premier League',
    dateLabel: 'Sun 13 Dec',
    home: TEAMS.arsenal,
    away: TEAMS.bournemouth,
    score: '4 – 1',
    htScore: 'HT 2–0',
    possession: [64, 36],
    shots: [19, 8],
    onTarget: [9, 3],
    yellowCards: [1, 2],
    corners: [8, 2],
  },
];

export const LEAGUE_PULSES: Record<CoreLeague, LeaguePulse> = {
  PSL: {
    league: 'PSL',
    label: 'Betway Premiership',
    season: '2026/27',
    matches: 96,
    goalsPerGame: { total: 2.34, home: 1.38, away: 0.96 },
    shotsPerGame: { total: 22.8, home: 12.6, away: 10.2 },
    sotPerGame: { total: 7.4, home: 4.1, away: 3.3 },
    cornersPerGame: { total: 8.9, home: 5.0, away: 3.9 },
    resultSplit: { home: 44.8, draw: 31.2, away: 24.0 },
    over25Pct: 41.7,
    bttsPct: 43.8,
    splits: {
      home: [
        { team: TEAMS.sundowns, total: 18, perGame: 2.25 },
        { team: TEAMS.pirates, total: 14, perGame: 2.0 },
        { team: TEAMS.stellenbosch, total: 12, perGame: 1.71 },
        { team: TEAMS.chiefs, total: 11, perGame: 1.57 },
      ],
      away: [
        { team: TEAMS.sundowns, total: 12, perGame: 1.71 },
        { team: TEAMS.pirates, total: 10, perGame: 1.43 },
        { team: TEAMS.sekhukhune, total: 9, perGame: 1.29 },
        { team: TEAMS.ctcity, total: 8, perGame: 1.14 },
      ],
      defence: [
        { team: TEAMS.sundowns, total: 6, perGame: 0.40 },
        { team: TEAMS.pirates, total: 9, perGame: 0.64 },
        { team: TEAMS.stellenbosch, total: 10, perGame: 0.71 },
        { team: TEAMS.amazulu, total: 11, perGame: 0.79 },
      ],
    },
  },
  EPL: {
    league: 'EPL',
    label: 'Premier League',
    season: '2026/27',
    matches: 150,
    goalsPerGame: { total: 2.79, home: 1.55, away: 1.24 },
    shotsPerGame: { total: 27.6, home: 15.2, away: 12.4 },
    sotPerGame: { total: 8.8, home: 4.9, away: 3.9 },
    cornersPerGame: { total: 9.8, home: 5.4, away: 4.4 },
    resultSplit: { home: 42.0, draw: 30.0, away: 28.0 },
    over25Pct: 50.0,
    bttsPct: 54.7,
    splits: {
      home: [
        { team: TEAMS.arsenal, total: 19, perGame: 2.38 },
        { team: TEAMS.manCity, total: 18, perGame: 2.25 },
        { team: TEAMS.brentford, total: 16, perGame: 2.0 },
        { team: TEAMS.liverpool, total: 15, perGame: 1.88 },
      ],
      away: [
        { team: TEAMS.villa, total: 16, perGame: 2.29 },
        { team: TEAMS.manCity, total: 13, perGame: 1.86 },
        { team: TEAMS.bournemouth, total: 12, perGame: 1.71 },
        { team: TEAMS.chelsea, total: 11, perGame: 1.57 },
      ],
      defence: [
        { team: TEAMS.brighton, total: 11, perGame: 0.73 },
        { team: TEAMS.arsenal, total: 12, perGame: 0.80 },
        { team: TEAMS.brentford, total: 13, perGame: 0.87 },
        { team: TEAMS.hull, total: 14, perGame: 0.93 },
      ],
    },
  },
  UCL: {
    league: 'UCL',
    label: 'Champions League',
    season: '2026/27',
    matches: 108,
    goalsPerGame: { total: 3.04, home: 1.72, away: 1.32 },
    shotsPerGame: { total: 28.4, home: 15.8, away: 12.6 },
    sotPerGame: { total: 9.6, home: 5.3, away: 4.3 },
    cornersPerGame: { total: 10.1, home: 5.7, away: 4.4 },
    resultSplit: { home: 46.3, draw: 23.1, away: 30.6 },
    over25Pct: 58.3,
    bttsPct: 55.6,
    splits: {
      home: [
        { team: TEAMS.bayern, total: 14, perGame: 2.80 },
        { team: TEAMS.realMadrid, total: 12, perGame: 2.40 },
        { team: TEAMS.barcelona, total: 11, perGame: 2.20 },
        { team: TEAMS.arsenal, total: 9, perGame: 1.80 },
      ],
      away: [
        { team: TEAMS.barcelona, total: 10, perGame: 2.00 },
        { team: TEAMS.inter, total: 8, perGame: 1.60 },
        { team: TEAMS.realMadrid, total: 7, perGame: 1.40 },
        { team: TEAMS.chelsea, total: 6, perGame: 1.20 },
      ],
      defence: [
        { team: TEAMS.inter, total: 5, perGame: 0.56 },
        { team: TEAMS.arsenal, total: 6, perGame: 0.67 },
        { team: TEAMS.bayern, total: 7, perGame: 0.78 },
        { team: TEAMS.realMadrid, total: 8, perGame: 0.89 },
      ],
    },
  },
  LA_LIGA: {
    league: 'LA_LIGA',
    label: 'La Liga',
    season: '2026/27',
    matches: 160,
    goalsPerGame: { total: 2.58, home: 1.49, away: 1.09 },
    shotsPerGame: { total: 24.9, home: 14.1, away: 10.8 },
    sotPerGame: { total: 8.1, home: 4.6, away: 3.5 },
    cornersPerGame: { total: 9.2, home: 5.2, away: 4.0 },
    resultSplit: { home: 45.6, draw: 27.5, away: 26.9 },
    over25Pct: 46.9,
    bttsPct: 49.4,
    splits: {
      home: [
        { team: TEAMS.barcelona, total: 21, perGame: 2.63 },
        { team: TEAMS.realMadrid, total: 18, perGame: 2.25 },
        { team: TEAMS.sociedad, total: 13, perGame: 1.63 },
        { team: TEAMS.inter, total: 12, perGame: 1.50 },
      ],
      away: [
        { team: TEAMS.realMadrid, total: 15, perGame: 1.88 },
        { team: TEAMS.barcelona, total: 14, perGame: 1.75 },
        { team: TEAMS.sociedad, total: 10, perGame: 1.25 },
        { team: TEAMS.bayern, total: 9, perGame: 1.13 },
      ],
      defence: [
        { team: TEAMS.sociedad, total: 11, perGame: 0.69 },
        { team: TEAMS.realMadrid, total: 12, perGame: 0.75 },
        { team: TEAMS.barcelona, total: 14, perGame: 0.88 },
        { team: TEAMS.inter, total: 15, perGame: 0.94 },
      ],
    },
  },
};

export const SAMPLE_STANDINGS: Record<CoreLeague, StandingRow[]> = {
  PSL: [
    { pos: 1, team: TEAMS.sundowns, played: 14, sotFor: 78, sotAgainst: 31, cornersFor: 84, under25Pct: 50, gd: 19, pts: 34, zone: 'ucl', form: ['W', 'W', 'D', 'W', 'W'] },
    { pos: 2, team: TEAMS.pirates, played: 14, sotFor: 69, sotAgainst: 38, cornersFor: 76, under25Pct: 43, gd: 14, pts: 30, zone: 'ucl', form: ['W', 'L', 'W', 'W', 'D'] },
    { pos: 3, team: TEAMS.stellenbosch, played: 14, sotFor: 58, sotAgainst: 41, cornersFor: 68, under25Pct: 57, gd: 8, pts: 25, zone: 'europa', form: ['D', 'W', 'L', 'W', 'W'] },
    { pos: 4, team: TEAMS.chiefs, played: 14, sotFor: 54, sotAgainst: 44, cornersFor: 65, under25Pct: 64, gd: 4, pts: 22, zone: 'conference', form: ['D', 'W', 'D', 'L', 'W'] },
    { pos: 5, team: TEAMS.sekhukhune, played: 14, sotFor: 49, sotAgainst: 46, cornersFor: 59, under25Pct: 57, gd: 3, pts: 21, zone: 'none', form: ['L', 'D', 'W', 'W', 'D'] },
    { pos: 6, team: TEAMS.amazulu, played: 14, sotFor: 45, sotAgainst: 52, cornersFor: 54, under25Pct: 71, gd: -2, pts: 16, zone: 'none', form: ['D', 'L', 'L', 'W', 'D'] },
    { pos: 15, team: TEAMS.gallants, played: 14, sotFor: 36, sotAgainst: 68, cornersFor: 44, under25Pct: 50, gd: -9, pts: 10, zone: 'relegation', form: ['L', 'D', 'L', 'L', 'D'] },
  ],
  EPL: [
    { pos: 1, team: TEAMS.arsenal, played: 15, sotFor: 84, sotAgainst: 39, cornersFor: 96, under25Pct: 47, gd: 13, pts: 34, zone: 'ucl', form: ['D', 'D', 'D', 'D', 'W'] },
    { pos: 2, team: TEAMS.manCity, played: 15, sotFor: 91, sotAgainst: 44, cornersFor: 104, under25Pct: 33, gd: 10, pts: 28, zone: 'ucl', form: ['D', 'D', 'W', 'D', 'D'] },
    { pos: 3, team: TEAMS.brighton, played: 15, sotFor: 76, sotAgainst: 41, cornersFor: 82, under25Pct: 40, gd: 17, pts: 27, zone: 'ucl', form: ['L', 'L', 'D', 'D', 'W'] },
    { pos: 4, team: TEAMS.liverpool, played: 15, sotFor: 82, sotAgainst: 49, cornersFor: 91, under25Pct: 27, gd: 6, pts: 26, zone: 'ucl', form: ['W', 'D', 'W', 'L', 'D'] },
    { pos: 5, team: TEAMS.brentford, played: 15, sotFor: 71, sotAgainst: 46, cornersFor: 74, under25Pct: 47, gd: 15, pts: 25, zone: 'europa', form: ['W', 'W', 'D', 'D', 'W'] },
    { pos: 6, team: TEAMS.hull, played: 15, sotFor: 63, sotAgainst: 52, cornersFor: 66, under25Pct: 53, gd: 7, pts: 24, zone: 'conference', form: ['W', 'W', 'D', 'W', 'W'] },
    { pos: 7, team: TEAMS.chelsea, played: 15, sotFor: 68, sotAgainst: 55, cornersFor: 79, under25Pct: 47, gd: 3, pts: 23, zone: 'none', form: ['L', 'L', 'W', 'W', 'D'] },
  ],
  UCL: [
    { pos: 1, team: TEAMS.bayern, played: 6, sotFor: 44, sotAgainst: 17, cornersFor: 46, under25Pct: 33, gd: 11, pts: 15, zone: 'ucl', form: ['W', 'W', 'D', 'W', 'W'] },
    { pos: 2, team: TEAMS.realMadrid, played: 6, sotFor: 41, sotAgainst: 19, cornersFor: 42, under25Pct: 33, gd: 9, pts: 13, zone: 'ucl', form: ['W', 'L', 'W', 'W', 'D'] },
    { pos: 3, team: TEAMS.inter, played: 6, sotFor: 36, sotAgainst: 14, cornersFor: 38, under25Pct: 50, gd: 8, pts: 13, zone: 'ucl', form: ['W', 'W', 'W', 'D', 'L'] },
    { pos: 4, team: TEAMS.barcelona, played: 6, sotFor: 39, sotAgainst: 21, cornersFor: 44, under25Pct: 17, gd: 7, pts: 12, zone: 'ucl', form: ['W', 'D', 'W', 'L', 'W'] },
    { pos: 5, team: TEAMS.arsenal, played: 6, sotFor: 34, sotAgainst: 16, cornersFor: 37, under25Pct: 50, gd: 6, pts: 11, zone: 'europa', form: ['D', 'W', 'W', 'D', 'L'] },
    { pos: 6, team: TEAMS.chelsea, played: 6, sotFor: 29, sotAgainst: 24, cornersFor: 31, under25Pct: 50, gd: 1, pts: 8, zone: 'conference', form: ['L', 'W', 'D', 'L', 'W'] },
  ],
  LA_LIGA: [
    { pos: 1, team: TEAMS.barcelona, played: 16, sotFor: 94, sotAgainst: 43, cornersFor: 98, under25Pct: 31, gd: 21, pts: 38, zone: 'ucl', form: ['W', 'W', 'D', 'W', 'W'] },
    { pos: 2, team: TEAMS.realMadrid, played: 16, sotFor: 89, sotAgainst: 41, cornersFor: 92, under25Pct: 38, gd: 18, pts: 36, zone: 'ucl', form: ['W', 'W', 'W', 'D', 'L'] },
    { pos: 3, team: TEAMS.sociedad, played: 16, sotFor: 66, sotAgainst: 39, cornersFor: 75, under25Pct: 56, gd: 10, pts: 29, zone: 'ucl', form: ['D', 'W', 'D', 'W', 'W'] },
    { pos: 4, team: TEAMS.bayern, played: 16, sotFor: 62, sotAgainst: 47, cornersFor: 70, under25Pct: 50, gd: 6, pts: 25, zone: 'europa', form: ['L', 'W', 'D', 'W', 'L'] },
  ],
};

function buildHalfTimeSplits(
  rows: StandingRow[],
  halfFactor: number,
  venueFactor: number,
  seedOffset: number,
): HalfTimeSplitRow[] {
  return rows.map((r, idx) => {
    const played = venueFactor === 1 ? r.played : Math.max(1, Math.round(r.played * 0.5));
    const winRatio = Math.min(0.75, Math.max(0.18, r.pts / (Math.max(1, r.played) * 3)));
    const won = Math.min(played, Math.max(0, Math.round(played * winRatio * halfFactor + ((idx + seedOffset) % 2 === 0 ? 0 : 0))));
    const lost = Math.min(played - won, Math.max(0, Math.round(played * (1 - winRatio) * 0.55)));
    const drawn = Math.max(0, played - won - lost);
    const gf = Math.max(1, Math.round((r.sotFor / 4.2) * halfFactor * venueFactor));
    const ga = Math.max(1, Math.round((r.sotAgainst / 4.4) * (1.2 - halfFactor * 0.35) * venueFactor));
    return {
      pos: idx + 1,
      team: r.team,
      played,
      won,
      drawn,
      lost,
      gf,
      ga,
      pts: won * 3 + drawn,
    };
  }).sort((a, b) => b.pts - a.pts || (b.gf - b.ga) - (a.gf - a.ga))
    .map((row, idx) => ({ ...row, pos: idx + 1 }));
}

export const HALF_TIME_SPLITS: Record<
  CoreLeague,
  {
    firstHalf: Record<SplitVenue, HalfTimeSplitRow[]>;
    secondHalf: Record<SplitVenue, HalfTimeSplitRow[]>;
  }
> = {
  PSL: {
    firstHalf: {
      combined: buildHalfTimeSplits(SAMPLE_STANDINGS.PSL, 0.72, 1, 1),
      home: buildHalfTimeSplits(SAMPLE_STANDINGS.PSL, 0.78, 0.52, 2),
      away: buildHalfTimeSplits(SAMPLE_STANDINGS.PSL, 0.64, 0.48, 3),
    },
    secondHalf: {
      combined: buildHalfTimeSplits(SAMPLE_STANDINGS.PSL, 0.88, 1, 4),
      home: buildHalfTimeSplits(SAMPLE_STANDINGS.PSL, 0.92, 0.52, 5),
      away: buildHalfTimeSplits(SAMPLE_STANDINGS.PSL, 0.82, 0.48, 6),
    },
  },
  EPL: {
    firstHalf: {
      combined: buildHalfTimeSplits(SAMPLE_STANDINGS.EPL, 0.74, 1, 1),
      home: buildHalfTimeSplits(SAMPLE_STANDINGS.EPL, 0.81, 0.52, 2),
      away: buildHalfTimeSplits(SAMPLE_STANDINGS.EPL, 0.66, 0.48, 3),
    },
    secondHalf: {
      combined: buildHalfTimeSplits(SAMPLE_STANDINGS.EPL, 0.91, 1, 4),
      home: buildHalfTimeSplits(SAMPLE_STANDINGS.EPL, 0.95, 0.52, 5),
      away: buildHalfTimeSplits(SAMPLE_STANDINGS.EPL, 0.85, 0.48, 6),
    },
  },
  UCL: {
    firstHalf: {
      combined: buildHalfTimeSplits(SAMPLE_STANDINGS.UCL, 0.76, 1, 1),
      home: buildHalfTimeSplits(SAMPLE_STANDINGS.UCL, 0.82, 0.52, 2),
      away: buildHalfTimeSplits(SAMPLE_STANDINGS.UCL, 0.69, 0.48, 3),
    },
    secondHalf: {
      combined: buildHalfTimeSplits(SAMPLE_STANDINGS.UCL, 0.93, 1, 4),
      home: buildHalfTimeSplits(SAMPLE_STANDINGS.UCL, 0.97, 0.52, 5),
      away: buildHalfTimeSplits(SAMPLE_STANDINGS.UCL, 0.86, 0.48, 6),
    },
  },
  LA_LIGA: {
    firstHalf: {
      combined: buildHalfTimeSplits(SAMPLE_STANDINGS.LA_LIGA, 0.73, 1, 1),
      home: buildHalfTimeSplits(SAMPLE_STANDINGS.LA_LIGA, 0.80, 0.52, 2),
      away: buildHalfTimeSplits(SAMPLE_STANDINGS.LA_LIGA, 0.65, 0.48, 3),
    },
    secondHalf: {
      combined: buildHalfTimeSplits(SAMPLE_STANDINGS.LA_LIGA, 0.90, 1, 4),
      home: buildHalfTimeSplits(SAMPLE_STANDINGS.LA_LIGA, 0.94, 0.52, 5),
      away: buildHalfTimeSplits(SAMPLE_STANDINGS.LA_LIGA, 0.83, 0.48, 6),
    },
  },
};

export const REFEREE_DISCIPLINE: DisciplineRefereeRow[] = [
  { id: 'ref-psl-1', name: 'A. Tom', league: 'PSL', matches: 14, avgFouls: 23.4, avgYellow: 3.86, avgRed: 0.14, totalYellow: 54, totalRed: 2 },
  { id: 'ref-psl-2', name: 'L. Mgqoyi', league: 'PSL', matches: 12, avgFouls: 25.1, avgYellow: 4.25, avgRed: 0.25, totalYellow: 51, totalRed: 3 },
  { id: 'ref-psl-3', name: 'T. Ndzandzeka', league: 'PSL', matches: 11, avgFouls: 21.8, avgYellow: 3.45, avgRed: 0.09, totalYellow: 38, totalRed: 1 },
  { id: 'ref-psl-4', name: 'S. Mokoena', league: 'PSL', matches: 10, avgFouls: 24.3, avgYellow: 4.10, avgRed: 0.20, totalYellow: 41, totalRed: 2 },
  { id: 'ref-epl-1', name: 'M. Oliver', league: 'EPL', matches: 15, avgFouls: 21.6, avgYellow: 4.07, avgRed: 0.13, totalYellow: 61, totalRed: 2 },
  { id: 'ref-epl-2', name: 'A. Taylor', league: 'EPL', matches: 14, avgFouls: 22.9, avgYellow: 4.50, avgRed: 0.21, totalYellow: 63, totalRed: 3 },
  { id: 'ref-epl-3', name: 'C. Kavanagh', league: 'EPL', matches: 13, avgFouls: 20.8, avgYellow: 3.92, avgRed: 0.08, totalYellow: 51, totalRed: 1 },
  { id: 'ref-epl-4', name: 'S. Hooper', league: 'EPL', matches: 12, avgFouls: 23.2, avgYellow: 4.33, avgRed: 0.17, totalYellow: 52, totalRed: 2 },
  { id: 'ref-ucl-1', name: 'S. Marciniak', league: 'UCL', matches: 6, avgFouls: 22.5, avgYellow: 4.17, avgRed: 0.17, totalYellow: 25, totalRed: 1 },
  { id: 'ref-ucl-2', name: 'F. Letexier', league: 'UCL', matches: 6, avgFouls: 24.0, avgYellow: 4.50, avgRed: 0.33, totalYellow: 27, totalRed: 2 },
  { id: 'ref-ucl-3', name: 'C. Turpin', league: 'UCL', matches: 5, avgFouls: 21.4, avgYellow: 3.80, avgRed: 0.00, totalYellow: 19, totalRed: 0 },
  { id: 'ref-lal-1', name: 'J. Gil Manzano', league: 'LA_LIGA', matches: 15, avgFouls: 25.8, avgYellow: 5.07, avgRed: 0.27, totalYellow: 76, totalRed: 4 },
  { id: 'ref-lal-2', name: 'A. Hernandez', league: 'LA_LIGA', matches: 14, avgFouls: 24.9, avgYellow: 4.79, avgRed: 0.21, totalYellow: 67, totalRed: 3 },
  { id: 'ref-lal-3', name: 'R. De Burgos', league: 'LA_LIGA', matches: 13, avgFouls: 23.1, avgYellow: 4.23, avgRed: 0.15, totalYellow: 55, totalRed: 2 },
];

export function getPeriodGoals(fixture: SampleFixture): PeriodGoalStat[] {
  const seed = fixture.id.split('').reduce((acc, ch) => acc + ch.charCodeAt(0), 0);
  const homeBias = Math.max(0.85, Math.min(1.45, fixture.fairOdds.away / Math.max(1.2, fixture.fairOdds.home)));
  const awayBias = Math.max(0.7, Math.min(1.3, fixture.fairOdds.home / Math.max(1.2, fixture.fairOdds.away)));
  const periods: Array<{ label: PeriodGoalStat['period']; h: number; a: number }> = [
    { label: "15'", h: 0.19, a: 0.14 },
    { label: "30'", h: 0.25, a: 0.21 },
    { label: "45'", h: 0.31, a: 0.24 },
    { label: "60'", h: 0.28, a: 0.22 },
    { label: "75'", h: 0.34, a: 0.27 },
    { label: "90'", h: 0.39, a: 0.31 },
  ];
  return periods.map((p, i) => {
    const jitterH = ((seed + i * 7) % 5) * 0.02;
    const jitterA = ((seed + i * 11) % 5) * 0.02;
    return {
      period: p.label,
      home: Number((p.h * homeBias + jitterH).toFixed(2)),
      away: Number((p.a * awayBias + jitterA).toFixed(2)),
    };
  });
}

export function getMatchPropsSnapshot(fixture: SampleFixture): MatchPropsSnapshot {
  const overFactor = Math.max(0.8, Math.min(1.25, 2.0 / Math.max(1.25, fixture.markets.over25.current)));
  const cornersLine = overFactor >= 1.05 ? 10.5 : 9.5;
  return {
    cornersLine,
    cornersOver: Number((1.84 / Math.sqrt(overFactor)).toFixed(2)),
    cornersUnder: Number((1.92 * Math.sqrt(overFactor)).toFixed(2)),
    sotTargets: [
      { line: '7+ SOT', odds: Number((1.42 / Math.sqrt(overFactor)).toFixed(2)) },
      { line: '8+ SOT', odds: Number((1.78 / Math.sqrt(overFactor)).toFixed(2)) },
      { line: '9+ SOT', odds: Number((2.26 / Math.sqrt(overFactor)).toFixed(2)) },
    ],
  };
}

export const DEFAULT_ALERT_RULES: AlertRuleConfig[] = [
  {
    id: 'rule-psl-value',
    name: 'PSL Pre-Match Value',
    description: 'Triggers when Dixon-Coles edge exceeds 5% on Betway Premiership markets.',
    league: 'PSL',
    minEdgePct: 5,
    enabled: true,
  },
  {
    id: 'rule-late-pressure',
    name: 'Late Tied Pressure',
    description: "In-play trigger: tied after 70' with 8+ combined shots on target.",
    league: 'ALL',
    minEdgePct: 0,
    requireTiedLate: true,
    minSot: 8,
    enabled: true,
  },
  {
    id: 'rule-epl-edge',
    name: 'EPL Strong Edge',
    description: 'Pre-match or live Premier League picks with >= 6% edge.',
    league: 'EPL',
    minEdgePct: 6,
    enabled: false,
  },
];

function shiftQuote(q: OddsQuote, delta: number, now: number): OddsQuote {
  const next = Math.max(1.12, Number((q.current + delta).toFixed(2)));
  if (next === q.current) return q;
  return {
    current: next,
    previous: q.current,
    direction: next > q.current ? 'up' : 'down',
    changedAt: now,
  };
}

/**
 * Advance live fixture simulation by one deterministic tick.
 * Produces green/red odds movement arrows, minute progression, momentum swings,
 * possession drift, and occasional scripted goal/chance alerts.
 */
export function advanceLiveFixtures(
  fixtures: SampleFixture[],
  tick: number,
  now: number,
): { nextFixtures: SampleFixture[]; goalAlert: GoalAlert | null } {
  let goalAlert: GoalAlert | null = null;

  const nextFixtures = fixtures.map((f, idx) => {
    if (!f.isLive) {
      // Gentle pre-match steam on every 3rd tick for upcoming EPL/UCL cards
      if (tick % 3 === 0 && idx % 2 === tick % 2) {
        const delta = tick % 4 === 0 ? -0.02 : 0.02;
        return {
          ...f,
          markets: {
            ...f.markets,
            home: shiftQuote(f.markets.home, delta, now),
            over25: shiftQuote(f.markets.over25, -delta, now),
          },
        };
      }
      return f;
    }

    // Wrap smoothly past 90' so the beta preview stays lively
    const rawMin = f.minute + 1;
    const wrapped = rawMin > 90;
    const minute = wrapped ? 58 + (idx * 7) : rawMin;
    const side: 'home' | 'away' = (tick + idx) % 3 === 0 ? 'away' : 'home';
    const swing = side === 'home' ? 28 + ((tick * 13) % 42) : -(24 + ((tick * 11) % 38));
    const possShift = side === 'home' ? 1 : -1;
    const nextHomePoss = Math.min(72, Math.max(28, f.stats.possession[0] + possShift));
    const nextStats: LiveStats = wrapped
      ? f.stats
      : {
          ...f.stats,
          possession: [nextHomePoss, 100 - nextHomePoss],
          shots: [
            f.stats.shots[0] + (side === 'home' && tick % 2 === 0 ? 1 : 0),
            f.stats.shots[1] + (side === 'away' && tick % 2 === 1 ? 1 : 0),
          ],
          onTarget: [
            f.stats.onTarget[0] + (side === 'home' && tick % 4 === 0 ? 1 : 0),
            f.stats.onTarget[1] + (side === 'away' && tick % 5 === 0 ? 1 : 0),
          ],
          dangerousAttacks: [
            f.stats.dangerousAttacks[0] + (side === 'home' ? 2 : 1),
            f.stats.dangerousAttacks[1] + (side === 'away' ? 2 : 1),
          ],
        };

    const deltaHome = side === 'home' ? -0.04 : 0.04;
    const deltaOver = (tick + idx) % 2 === 0 ? -0.03 : 0.03;
    const nextMarkets = {
      ...f.markets,
      home: shiftQuote(f.markets.home, deltaHome, now),
      draw: shiftQuote(f.markets.draw, -deltaHome * 0.5, now),
      away: shiftQuote(f.markets.away, -deltaHome, now),
      over25: shiftQuote(f.markets.over25, deltaOver, now),
      under25: shiftQuote(f.markets.under25, -deltaOver, now),
      bttsYes: shiftQuote(f.markets.bttsYes, deltaOver * 0.5, now),
      bttsNo: shiftQuote(f.markets.bttsNo, -deltaOver * 0.5, now),
    };

    const nextScore = wrapped
      ? f.id === 'epl-mci-bha'
        ? { home: 1, away: 1 }
        : { home: 2, away: 1 }
      : { ...f.score };
    let nextEvents = wrapped ? f.events.slice(-4) : f.events;

    // Trigger an exciting simulated goal alert periodically
    if (!wrapped && (tick === 2 && f.id === 'epl-mci-bha')) {
      nextScore.home += 1;
      const scorer = 'De Bruyne';
      nextEvents = [
        {
          id: `goal-${tick}-${f.id}`,
          minute,
          side: 'home',
          type: 'goal',
          goalType: 'open_play',
          player: scorer,
          assist: 'Foden',
          detail: 'Low driven finish inside near post',
        },
        ...nextEvents,
      ];
      goalAlert = {
        id: `alert-${tick}-${f.id}`,
        fixtureId: f.id,
        league: f.league,
        teamName: f.home.name,
        scorer,
        minute,
        scoreText: `${nextScore.home}–${nextScore.away}`,
        matchLabel: `${f.home.name} vs ${f.away.name}`,
        createdAt: now,
      };
    } else if (!wrapped && tick % 7 === 0 && f.id === 'ucl-rma-int') {
      nextScore.away += 1;
      const scorer = 'Lautaro';
      nextEvents = [
        {
          id: `goal-${tick}-${f.id}`,
          minute,
          side: 'away',
          type: 'goal',
          goalType: 'open_play',
          player: scorer,
          assist: 'Dimarco',
          detail: 'Equalizer header from corner kick',
        },
        ...nextEvents,
      ];
      goalAlert = {
        id: `alert-${tick}-${f.id}`,
        fixtureId: f.id,
        league: f.league,
        teamName: f.away.name,
        scorer,
        minute,
        scoreText: `${nextScore.home}–${nextScore.away}`,
        matchLabel: `${f.home.name} vs ${f.away.name}`,
        createdAt: now,
      };
    } else if (!wrapped && tick % 4 === 0) {
      nextEvents = [
        {
          id: `ch-${tick}-${f.id}`,
          minute,
          side,
          type: tick % 8 === 0 ? 'yellow' : 'chance',
          player: side === 'home' ? f.home.name : f.away.name,
          detail: tick % 8 === 0 ? 'Booked for stopping quick break' : 'Shot saved from inside the box',
        },
        ...nextEvents.slice(0, 7),
      ];
    }

    const momentum = [...f.momentum.slice(-17), swing];

    return {
      ...f,
      minute,
      countdown: `${minute}'`,
      score: nextScore,
      stats: nextStats,
      markets: nextMarkets,
      momentum,
      events: nextEvents,
    };
  });

  return { nextFixtures, goalAlert };
}
