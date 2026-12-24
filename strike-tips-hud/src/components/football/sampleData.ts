// Football HUD types + helpers (REAL DATA ONLY).
// Live fixtures/results/standings come from /api/football/*.
// No mock/sample match data.

export type LeagueCode = 'ALL' | 'PSL' | 'EPL' | 'UCL' | 'LA_LIGA' | 'SERIE_A' | 'BUNDESLIGA';
export type CoreLeague = Exclude<LeagueCode, 'ALL'>;
export type OddsFormat = 'decimal' | 'fractional';
export type OddsDirection = 'up' | 'down' | 'flat';
export type FootballMarketKey = '1' | 'X' | '2' | 'O2.5' | 'U2.5' | 'BTTS Y' | 'BTTS N';
export type SlipMarketKey = FootballMarketKey | (string & {});
export type ValueEdgeCategory = '1x2' | 'double_chance' | 'goals' | 'btts' | 'dnb_teams' | 'combos';

export interface ValueEdgeEntry {
  marketKey: string;
  category: ValueEdgeCategory;
  bookOdds: number;
  bookMarginPct?: number | null;
  fairOdds: number;
  fairProb: number;
  edgePct: number;
  kellyPct: number;
  outlierFlag: boolean;
}

export interface OddsQuote {
  current: number | null;
  previous: number | null;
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
  side: 'home' | 'away';
  playerOut?: string;
  playerIn?: string;
  outPlayer?: string;
  inPlayer?: string;
  reason?: string;
}

export interface LineupPlayer {
  number: number;
  name: string;
  position: 'GK' | 'DEF' | 'MID' | 'FWD';
  gridRow?: number; // 1 (GK) -> 5 (FWD)
  gridCol?: number; // 1 (left) -> 5 (right)
  x?: number;
  y?: number;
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
  avgGoals: number | null;
  bttsPct: number | null;
  recent: H2HMatch[];
}

export interface ModelFairQuote {
  prob: number;
  fairOdds: number | null;
  bookOdds?: number | null;
  bookMarginPct?: number | null;
  edgePct?: number | null;
}

export interface ModelMeta {
  lambdaHome: number;
  lambdaAway: number;
  leagueAvgGoals: number;
  homeAdvantage: number;
  strengthQuality: 'matched_both' | 'partial' | 'unmatched';
  homePlayed: number;
  awayPlayed: number;
  outlierFlag: boolean;
  qualityNote?: string | null;
}

export type MarketCategoryId =
  | 'winner'
  | 'goals'
  | 'teams'
  | 'halves'
  | 'handicaps'
  | 'combos'
  | 'scores'
  | 'bookings'
  | 'corners'
  | 'player_specials';

export const MARKET_CATEGORIES: Array<{ id: MarketCategoryId; label: string }> = [
  { id: 'winner', label: 'Winner' },
  { id: 'goals', label: 'Goals' },
  { id: 'teams', label: 'Teams' },
  { id: 'halves', label: 'Halves' },
  { id: 'handicaps', label: 'Handicaps' },
  { id: 'combos', label: 'Combos' },
  { id: 'scores', label: 'Scores' },
  { id: 'bookings', label: 'Bookings' },
  { id: 'corners', label: 'Corners' },
  { id: 'player_specials', label: 'Player Specials' },
];

export interface EventMarketOutcome {
  label: string;
  odds: number;
  impliedProb: number;
  canonicalKey?: string | null;
}

/**
 * Display title for a live event market, avoiding duplicated line text when
 * the feed's displayName already includes the line (e.g. "Total Bookings (2.5)").
 */
export function formatEventMarketTitle(
  market: Pick<EventMarketItem, 'title' | 'lineLabel'>,
): string {
  const title = market.title.trim();
  const lineLabel = (market.lineLabel ?? '').trim();
  if (!lineLabel) return title;
  const numbers = lineLabel.match(/-?\d+(?:\.\d+)?/g) ?? [];
  if (numbers.length > 0 && numbers.every((n) => title.includes(n.replace(/^-/, '')))) {
    return title;
  }
  return `${title} · ${lineLabel}`;
}

export interface EventMarketItem {
  id: string;
  marketId?: string;
  title: string;
  lineLabel?: string | null;
  category: MarketCategoryId;
  tags: MarketCategoryId[];
  handicap: number | null;
  modelSupport: 'dixon_coles' | 'market_only';
  marginPct?: number | null;
  outcomes: EventMarketOutcome[];
}

export interface EventMarketsPayload {
  ok: boolean;
  fixtureId: string;
  league: CoreLeague;
  home?: string;
  away?: string;
  bookmaker?: string;
  source?: string;
  categories?: Array<{ id: MarketCategoryId; label: string }>;
  markets: EventMarketItem[];
  counts?: Partial<Record<MarketCategoryId, number>>;
  note?: string | null;
  error?: string;
}

export interface ModelMarkets {
  doubleChance: { '1X': ModelFairQuote; '12': ModelFairQuote; 'X2': ModelFairQuote };
  drawNoBet: { home: ModelFairQuote; away: ModelFairQuote };
  goalLines: {
    over15: ModelFairQuote;
    under15: ModelFairQuote;
    over35: ModelFairQuote;
    under35: ModelFairQuote;
  };
  goalRanges: {
    '0-1': ModelFairQuote;
    '2-3': ModelFairQuote;
    '4-5': ModelFairQuote;
    '6+': ModelFairQuote;
  };
  exactGoals?: Record<'0' | '1' | '2' | '3' | '4' | '5' | '6+', ModelFairQuote>;
  whichTeamToScore?: {
    none: ModelFairQuote;
    homeOnly: ModelFairQuote;
    awayOnly: ModelFairQuote;
    both: ModelFairQuote;
  };
  handicaps: {
    homeMinus15: ModelFairQuote;
    homeMinus05: ModelFairQuote;
    homePlus05: ModelFairQuote;
    homePlus15: ModelFairQuote;
    awayMinus15: ModelFairQuote;
    awayMinus05: ModelFairQuote;
    awayPlus05: ModelFairQuote;
    awayPlus15: ModelFairQuote;
  };
  euroHandicaps?: {
    home0_1: { home: ModelFairQuote; draw: ModelFairQuote; away: ModelFairQuote };
    home1_0: { home: ModelFairQuote; draw: ModelFairQuote; away: ModelFairQuote };
  };
  firstGoal: { home: ModelFairQuote; away: ModelFairQuote; noGoal: ModelFairQuote };
  lastGoal?: { home: ModelFairQuote; away: ModelFairQuote; noGoal: ModelFairQuote };
  cleanSheet: {
    home: ModelFairQuote;
    away: ModelFairQuote;
    homeWinToNil: ModelFairQuote;
    awayWinToNil: ModelFairQuote;
  };
  bttsAndResult?: {
    homeYes: ModelFairQuote;
    homeNo: ModelFairQuote;
    drawYes: ModelFairQuote;
    drawNo: ModelFairQuote;
    awayYes: ModelFairQuote;
    awayNo: ModelFairQuote;
  };
  resultAndTotal25?: {
    homeOver: ModelFairQuote;
    homeUnder: ModelFairQuote;
    drawOver: ModelFairQuote;
    drawUnder: ModelFairQuote;
    awayOver: ModelFairQuote;
    awayUnder: ModelFairQuote;
  };
  correctScores: Array<{
    score: string;
    prob: number;
    fairOdds: number | null;
    bookOdds?: number | null;
    bookMarginPct?: number | null;
    edgePct?: number | null;
  }>;
}

export interface SampleFixture {
  id: string;
  league: CoreLeague;
  leagueLabel: string;
  home: TeamIdentity;
  away: TeamIdentity;
  kickoff: string;
  kickoffAt?: string;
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
  bestMarket: string;
  bestBookOdds: number;
  bestFairOdds: number;
  bestFairProb: number;
  bestEdgePct: number;
  kellyPct: number;
  edges?: ValueEdgeEntry[];
  isFreePick: boolean;
  isLive: boolean;
  minute: number;
  score: { home: number | null; away: number | null };
  stats: LiveStats;
  momentum: number[];
  events: MatchEvent[];
  h2h: H2HRecord;
  lineups: { home: TeamLineup; away: TeamLineup };
  modelMeta?: ModelMeta | null;
  modelMarkets?: ModelMarkets | null;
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
  possession: [number, number] | null;
  shots: [number, number] | null;
  onTarget: [number, number] | null;
  yellowCards: [number, number] | null;
  corners: [number, number] | null;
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
  won?: number;
  drawn?: number;
  lost?: number;
  gf?: number;
  ga?: number;
  sotFor: number;
  sotAgainst: number;
  cornersFor: number;
  under25Pct: number;
  gd: number;
  pts: number;
  zone: TableZone;
  form: Array<'W' | 'D' | 'L'>;
  note?: string | null;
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

export const LEAGUES: Record<CoreLeague, LeagueIdentity> = {
  PSL: {
    code: 'PSL',
    label: 'Premiership',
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
    label: 'UEFA Champions League',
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
  SERIE_A: {
    code: 'SERIE_A',
    label: 'Serie A',
    shortLabel: 'Serie A',
    apiId: 135,
    logoUrl: apiLeagueLogo(135),
    primaryColor: '#0ea5e9',
    accentColor: '#1e3a8a',
  },
  BUNDESLIGA: {
    code: 'BUNDESLIGA',
    label: 'Bundesliga',
    shortLabel: 'Bundesliga',
    apiId: 78,
    logoUrl: apiLeagueLogo(78),
    primaryColor: '#dc2626',
    accentColor: '#111827',
  },
};

export function formatOdds(decimalOdds: number | null | undefined, format: OddsFormat): string {
  if (decimalOdds == null || !Number.isFinite(decimalOdds) || decimalOdds <= 1) return '—';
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

export function getPeriodGoals(events: MatchEvent[]): PeriodGoalStat[] {
  const periods: PeriodGoalStat['period'][] = ["15'", "30'", "45'", "60'", "75'", "90'"];
  return periods.map((period) => {
    const limit = Number(period.replace("'", ''));
    let home = 0;
    let away = 0;
    for (const ev of events) {
      if (ev.type !== 'goal') continue;
      const minute = Math.max(1, ev.minute);
      const inBucket = limit === 90
        ? minute > 75
        : minute <= limit && minute > limit - 15;
      if (inBucket) {
        if (ev.side === 'home') home += 1;
        else away += 1;
      }
    }
    return { period, home, away };
  });
}

export const DEFAULT_ALERT_RULES: AlertRuleConfig[] = [
  {
    id: 'ar-1',
    name: 'Strong Value (any market)',
    description: 'Edge ≥ 10% on 1X2, O/U 2.5, or BTTS',
    league: 'ALL',
    minEdgePct: 10,
    enabled: true,
  },
  {
    id: 'ar-2',
    name: 'EPL value ≥ 5%',
    description: 'Any EPL fixture where model edge is at least 5%',
    league: 'EPL',
    minEdgePct: 5,
    enabled: true,
  },
  {
    id: 'ar-3',
    name: 'Live: tied late + SOT pressure',
    description: 'Live match tied after 70\' with combined 8+ shots on target',
    league: 'ALL',
    minEdgePct: 0,
    requireTiedLate: true,
    minSot: 8,
    enabled: true,
  },
];

export const LEAGUE_ORDER: CoreLeague[] = ['PSL', 'EPL', 'UCL', 'LA_LIGA', 'SERIE_A', 'BUNDESLIGA'];
