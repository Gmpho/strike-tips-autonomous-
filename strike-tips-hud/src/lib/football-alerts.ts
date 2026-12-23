import {
  initAudio,
  playFootballGoalTone,
  playFootballOddsShiftTone,
} from '../engine/audio';
import {
  getBrowserNotificationPermission,
  requestBrowserNotificationPermission,
  sendAppNotification,
  type BrowserNotificationState,
} from './app-notifications';
import { STORAGE_KEYS, loadLocalJson, saveLocalJson } from './local-prefs';

export {
  getBrowserNotificationPermission,
  requestBrowserNotificationPermission,
  type BrowserNotificationState,
};

export interface FootballAlertPrefs {
  audioGoals: boolean;
  audioOddsShifts: boolean;
  browserNotifications: boolean;
}

export const DEFAULT_FOOTBALL_ALERT_PREFS: FootballAlertPrefs = {
  audioGoals: false,
  audioOddsShifts: false,
  browserNotifications: false,
};

export const FOOTBALL_ALERTS_EVENT = 'st:football-alerts-changed';

export function loadFootballAlertPrefs(): FootballAlertPrefs {
  const saved = loadLocalJson<Partial<FootballAlertPrefs>>(
    STORAGE_KEYS.FOOTBALL_ALERTS_PREFS,
    DEFAULT_FOOTBALL_ALERT_PREFS,
  );
  return {
    audioGoals: Boolean(saved?.audioGoals),
    audioOddsShifts: Boolean(saved?.audioOddsShifts),
    browserNotifications: Boolean(saved?.browserNotifications),
  };
}

export function saveFootballAlertPrefs(next: FootballAlertPrefs): void {
  saveLocalJson<FootballAlertPrefs>(STORAGE_KEYS.FOOTBALL_ALERTS_PREFS, next);
  try {
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent(FOOTBALL_ALERTS_EVENT, { detail: next }));
    }
  } catch {
    // ignore restricted event contexts
  }
}

export async function sendFootballBrowserNotification(
  title: string,
  body: string,
  tag: string,
  url = '/football',
): Promise<boolean> {
  return sendAppNotification(title, body, tag, url);
}

export interface FootballSnapshotEntry {
  id: string;
  league: string;
  homeName: string;
  awayName: string;
  isLive: boolean;
  minute: number;
  homeScore: number | null;
  awayScore: number | null;
  markets: {
    '1': number | null;
    'X': number | null;
    '2': number | null;
    'O2.5': number | null;
    'U2.5': number | null;
    'BTTS Y': number | null;
    'BTTS N': number | null;
  };
}

export interface DetectedFootballGoal {
  fixtureId: string;
  league: string;
  homeName: string;
  awayName: string;
  scoringTeam: string;
  minute: number;
  scoreText: string;
}

export interface DetectedOddsShift {
  fixtureId: string;
  homeName: string;
  awayName: string;
  marketLabel: string;
  prevOdds: number;
  nextOdds: number;
}

const MARKET_KEYS: Array<keyof FootballSnapshotEntry['markets']> = [
  '1',
  'X',
  '2',
  'O2.5',
  'U2.5',
  'BTTS Y',
  'BTTS N',
];

const MARKET_LABELS: Record<keyof FootballSnapshotEntry['markets'], string> = {
  '1': 'Home (1)',
  'X': 'Draw (X)',
  '2': 'Away (2)',
  'O2.5': 'Over 2.5',
  'U2.5': 'Under 2.5',
  'BTTS Y': 'BTTS Yes',
  'BTTS N': 'BTTS No',
};

const MIN_ODDS_DELTA = 0.05;

function numOrNull(v: unknown): number | null {
  const raw = typeof v === 'object' && v !== null && 'current' in (v as any) ? (v as any).current : v;
  if (raw === null || raw === undefined) return null;
  const n = Number(raw);
  return Number.isFinite(n) && n > 1 ? n : null;
}

export function normalizeSnapshotEntry(raw: any): FootballSnapshotEntry | null {
  if (!raw || typeof raw !== 'object') return null;
  const id = String(raw.id || raw.fixture_id || '').trim();
  if (!id) return null;
  const markets = raw.markets || {};
  const home = raw.home || {};
  const away = raw.away || {};
  const score = raw.score || {};
  const status = String(raw.status || '');
  const hs = score.home === null || score.home === undefined ? null : Number(score.home);
  const as_ = score.away === null || score.away === undefined ? null : Number(score.away);
  return {
    id,
    league: String(raw.league || ''),
    homeName: String(home.name || 'Home'),
    awayName: String(away.name || 'Away'),
    isLive: status === 'live' || raw.isLive === true,
    minute: Number(raw.minute || 0),
    homeScore: hs !== null && Number.isFinite(hs) ? hs : null,
    awayScore: as_ !== null && Number.isFinite(as_) ? as_ : null,
    markets: {
      '1': numOrNull(markets.home),
      'X': numOrNull(markets.draw),
      '2': numOrNull(markets.away),
      'O2.5': numOrNull(markets.over25),
      'U2.5': numOrNull(markets.under25),
      'BTTS Y': numOrNull(markets.bttsYes),
      'BTTS N': numOrNull(markets.bttsNo),
    },
  };
}

export function detectFootballAlertEvents(
  prevMap: Map<string, FootballSnapshotEntry>,
  nextEntries: FootballSnapshotEntry[],
): { goals: DetectedFootballGoal[]; oddsShifts: DetectedOddsShift[] } {
  const goals: DetectedFootballGoal[] = [];
  const oddsShifts: DetectedOddsShift[] = [];

  for (const next of nextEntries) {
    const prev = prevMap.get(next.id);
    if (!prev) continue;

    if (
      next.isLive &&
      prev.homeScore !== null &&
      prev.awayScore !== null &&
      next.homeScore !== null &&
      next.awayScore !== null
    ) {
      const homeScored = next.homeScore > prev.homeScore;
      const awayScored = next.awayScore > prev.awayScore;
      if (homeScored || awayScored) {
        goals.push({
          fixtureId: next.id,
          league: next.league,
          homeName: next.homeName,
          awayName: next.awayName,
          scoringTeam: homeScored ? next.homeName : next.awayName,
          minute: next.minute,
          scoreText: `${next.homeScore}–${next.awayScore}`,
        });
      }
    }

    for (const key of MARKET_KEYS) {
      const p = prev.markets[key];
      const n = next.markets[key];
      if (p !== null && n !== null && Math.abs(n - p) >= MIN_ODDS_DELTA) {
        oddsShifts.push({
          fixtureId: next.id,
          homeName: next.homeName,
          awayName: next.awayName,
          marketLabel: MARKET_LABELS[key],
          prevOdds: p,
          nextOdds: n,
        });
      }
    }
  }

  return { goals, oddsShifts };
}

export function dispatchFootballGoalAlert(goal: DetectedFootballGoal, prefs: FootballAlertPrefs): void {
  if (prefs.audioGoals) {
    playFootballGoalTone(true);
  }
  if (prefs.browserNotifications) {
    const min = goal.minute > 0 ? `${goal.minute}' ` : '';
    void sendFootballBrowserNotification(
      `⚽ GOAL · ${goal.scoringTeam}`,
      `${min}${goal.homeName} ${goal.scoreText} ${goal.awayName}`,
      `football-goal-${goal.fixtureId}-${goal.scoreText}`,
    );
  }
}

export function dispatchFootballOddsShiftAlert(shift: DetectedOddsShift, prefs: FootballAlertPrefs): void {
  if (prefs.audioOddsShifts) {
    playFootballOddsShiftTone(true);
  }
  if (prefs.browserNotifications) {
    const dir = shift.nextOdds > shift.prevOdds ? '↑' : '↓';
    void sendFootballBrowserNotification(
      `Football Odds Shift ${dir}`,
      `${shift.homeName} vs ${shift.awayName} · ${shift.marketLabel}: ${shift.prevOdds.toFixed(2)} → ${shift.nextOdds.toFixed(2)}`,
      `football-odds-${shift.fixtureId}-${shift.marketLabel}`,
    );
  }
}

export async function triggerTestFootballAlert(prefs: FootballAlertPrefs): Promise<boolean> {
  initAudio();
  if (prefs.audioOddsShifts && !prefs.audioGoals) {
    playFootballOddsShiftTone(true);
  } else {
    playFootballGoalTone(true);
  }
  if (prefs.browserNotifications) {
    return sendFootballBrowserNotification(
      '⚽ StrikeTips Football Alerts',
      'Live goal and odds-shift notifications are active.',
      'football-test-alert',
      '/football-stats',
    );
  }
  return false;
}
