// Client-side ring buffer recording real live football odds snapshots as polls arrive.
// Zero mock/synthetic prices — entries are appended strictly from live /api/football/fixtures polls.

import { STORAGE_KEYS, loadLocalJson, saveLocalJson } from './local-prefs.ts';

export type OddsHistoryMarket = 'home' | 'draw' | 'away' | 'over25';

export interface OddsHistoryTick {
  ts: number;
  minute: number;
  isLive: boolean;
  home: number | null;
  draw: number | null;
  away: number | null;
  over25: number | null;
  homeScore: number | null;
  awayScore: number | null;
}

export interface FixtureOddsHistory {
  fixtureId: string;
  league: string;
  homeName: string;
  awayName: string;
  updatedAt: number;
  ticks: OddsHistoryTick[];
}

export type OddsHistoryStore = Record<string, FixtureOddsHistory>;

export interface OddsSnapshotInput {
  id: string;
  league: string;
  homeName: string;
  awayName: string;
  isLive: boolean;
  minute: number;
  homeScore: number | null;
  awayScore: number | null;
  home: number | null;
  draw: number | null;
  away: number | null;
  over25: number | null;
}

export const ODDS_HISTORY_EVENT = 'st:football-odds-history-changed';

const MAX_TICKS_PER_FIXTURE = 60;
const MAX_FIXTURES_STORED = 80;
const MAX_AGE_MS = 24 * 60 * 60 * 1000;
const MIN_LIVE_SAMPLE_GAP_MS = 60_000;
const MIN_PRICE_DELTA = 0.01;

function validPrice(val: number | null | undefined): number | null {
  return typeof val === 'number' && Number.isFinite(val) && val > 1 ? Number(val.toFixed(3)) : null;
}

function hasAnyPrice(tick: Pick<OddsHistoryTick, 'home' | 'draw' | 'away' | 'over25'>): boolean {
  return tick.home !== null || tick.draw !== null || tick.away !== null || tick.over25 !== null;
}

function pricesDiffer(prev: OddsHistoryTick, next: OddsHistoryTick): boolean {
  const keys: OddsHistoryMarket[] = ['home', 'draw', 'away', 'over25'];
  for (const k of keys) {
    const a = prev[k];
    const b = next[k];
    if (a === null && b === null) continue;
    if (a === null || b === null) return true;
    if (Math.abs(b - a) >= MIN_PRICE_DELTA) return true;
  }
  return false;
}

export function loadOddsHistoryStore(): OddsHistoryStore {
  const raw = loadLocalJson<OddsHistoryStore>(STORAGE_KEYS.FOOTBALL_ODDS_HISTORY, {});
  if (!raw || typeof raw !== 'object') return {};
  return raw;
}

export function getFixtureOddsHistory(fixtureId: string): FixtureOddsHistory | null {
  if (!fixtureId) return null;
  const store = loadOddsHistoryStore();
  return store[fixtureId] ?? null;
}

export function pruneOddsHistoryStore(
  store: OddsHistoryStore,
  now = Date.now(),
): OddsHistoryStore {
  const entries = Object.values(store).filter(
    (entry) =>
      entry &&
      typeof entry.fixtureId === 'string' &&
      Array.isArray(entry.ticks) &&
      entry.ticks.length > 0 &&
      now - (entry.updatedAt || 0) <= MAX_AGE_MS,
  );
  entries.sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0));
  const out: OddsHistoryStore = {};
  for (const entry of entries.slice(0, MAX_FIXTURES_STORED)) {
    out[entry.fixtureId] = {
      ...entry,
      ticks: entry.ticks.slice(-MAX_TICKS_PER_FIXTURE),
    };
  }
  return out;
}

/**
 * Pure reducer useful for both browser storage updates and unit tests.
 * Appends a tick only when odds move >= 0.01, the score changes, or 60s elapse in live play.
 */
export function appendOddsSnapshots(
  store: OddsHistoryStore,
  snapshots: OddsSnapshotInput[],
  now = Date.now(),
): { store: OddsHistoryStore; changed: boolean } {
  const next: OddsHistoryStore = { ...store };
  let changed = false;

  for (const snap of snapshots) {
    if (!snap.id) continue;
    const candidate: OddsHistoryTick = {
      ts: now,
      minute: Number.isFinite(snap.minute) ? Math.max(0, Math.round(snap.minute)) : 0,
      isLive: Boolean(snap.isLive),
      home: validPrice(snap.home),
      draw: validPrice(snap.draw),
      away: validPrice(snap.away),
      over25: validPrice(snap.over25),
      homeScore: snap.homeScore,
      awayScore: snap.awayScore,
    };

    if (!hasAnyPrice(candidate)) continue;

    const existing = next[snap.id];
    if (!existing || existing.ticks.length === 0) {
      next[snap.id] = {
        fixtureId: snap.id,
        league: snap.league,
        homeName: snap.homeName,
        awayName: snap.awayName,
        updatedAt: now,
        ticks: [candidate],
      };
      changed = true;
      continue;
    }

    const prev = existing.ticks[existing.ticks.length - 1];
    const scoreChanged =
      prev.homeScore !== candidate.homeScore || prev.awayScore !== candidate.awayScore;
    const priceChanged = pricesDiffer(prev, candidate);
    const liveIntervalElapsed =
      candidate.isLive && now - prev.ts >= MIN_LIVE_SAMPLE_GAP_MS;

    if (!scoreChanged && !priceChanged && !liveIntervalElapsed) {
      continue;
    }

    const updatedTicks = [...existing.ticks, candidate].slice(-MAX_TICKS_PER_FIXTURE);
    next[snap.id] = {
      fixtureId: snap.id,
      league: snap.league || existing.league,
      homeName: snap.homeName || existing.homeName,
      awayName: snap.awayName || existing.awayName,
      updatedAt: now,
      ticks: updatedTicks,
    };
    changed = true;
  }

  if (!changed) {
    return { store, changed: false };
  }
  return { store: pruneOddsHistoryStore(next, now), changed: true };
}

export function recordOddsSnapshots(snapshots: OddsSnapshotInput[], now = Date.now()): boolean {
  if (snapshots.length === 0) return false;
  const current = loadOddsHistoryStore();
  const { store: updated, changed } = appendOddsSnapshots(current, snapshots, now);
  if (!changed) return false;
  saveLocalJson(STORAGE_KEYS.FOOTBALL_ODDS_HISTORY, updated);
  try {
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent(ODDS_HISTORY_EVENT));
    }
  } catch {
    // ignore restricted event environments
  }
  return true;
}

export function normalizeOddsHistoryFromRawFixture(raw: any): OddsSnapshotInput | null {
  if (!raw || typeof raw !== 'object') return null;
  const id = String(raw.id || raw.fixture_id || '').trim();
  if (!id) return null;
  const markets = raw.markets || {};
  const q = (v: any): number | null => {
    const n = typeof v === 'object' && v !== null && 'current' in v ? v.current : v;
    const parsed = Number(n);
    return Number.isFinite(parsed) && parsed > 1 ? parsed : null;
  };
  const score = raw.score || {};
  const hs = score.home === null || score.home === undefined ? null : Number(score.home);
  const as_ = score.away === null || score.away === undefined ? null : Number(score.away);
  return {
    id,
    league: String(raw.league || ''),
    homeName: String(raw.home?.name || 'Home'),
    awayName: String(raw.away?.name || 'Away'),
    isLive: String(raw.status || '') === 'live' || raw.isLive === true,
    minute: Number(raw.minute || 0),
    homeScore: hs !== null && Number.isFinite(hs) ? hs : null,
    awayScore: as_ !== null && Number.isFinite(as_) ? as_ : null,
    home: q(markets.home),
    draw: q(markets.draw),
    away: q(markets.away),
    over25: q(markets.over25),
  };
}

/** Merge two real H2H meeting arrays (e.g., ESPN seasonseries + team schedules) without duplicates. */
export function mergeH2HMeetings<
  T extends { date: string; competition: string; home: string; away: string; score: string },
>(primary: T[], secondary: T[]): T[] {
  const seen = new Set<string>();
  const merged: T[] = [];
  const norm = (s: string) => s.toLowerCase().replace(/[^a-z0-9]/g, '');
  for (const item of [...primary, ...secondary]) {
    if (!item || !item.home || !item.away) continue;
    const key = `${(item.date || '').slice(0, 10)}|${norm(item.home)}|${norm(item.away)}`;
    if (seen.has(key)) continue;
    seen.add(key);
    merged.push(item);
  }
  merged.sort((a, b) => (b.date || '').localeCompare(a.date || ''));
  return merged.slice(0, 10);
}
