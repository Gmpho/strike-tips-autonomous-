// Shared types & client cache helpers for real ESPN team-schedule form, streaks, and H2H.
// Data comes exclusively from GET /api/football/team-form (no mock/synthetic entries).

import { apiFetch } from './api-fetch';
import { STORAGE_KEYS, loadCachedEntry, saveCachedEntry } from './local-prefs';

export interface FormMatchEntry {
  date: string;
  opponent: string;
  homeAway: 'H' | 'A';
  score: string;
  result: 'W' | 'D' | 'L';
  competition: string;
}

export interface TeamStreakInfo {
  type: 'W' | 'D' | 'L' | null;
  count: number;
  unbeatenCount: number;
  label: string | null;
}

export interface TeamFormSummary {
  espnTeamId: string | null;
  team: string;
  played: number;
  last5: FormMatchEntry[];
  streak: TeamStreakInfo;
}

export interface ScheduleH2HMeeting {
  date: string;
  competition: string;
  home: string;
  away: string;
  score: string;
}

export interface ScheduleH2HSummary {
  homeWins: number;
  draws: number;
  awayWins: number;
  avgGoals: number | null;
  bttsPct: number | null;
  recent: ScheduleH2HMeeting[];
}

export interface FixtureFormPair {
  league: string;
  homeName: string;
  awayName: string;
  home: TeamFormSummary;
  away: TeamFormSummary;
  h2h: ScheduleH2HSummary;
}

const FORM_CACHE_TTL_MS = 15 * 60 * 1000;

export function teamFormPairKey(league: string, homeName: string, awayName: string): string {
  const norm = (s: string) => s.toLowerCase().replace(/[^a-z0-9]/g, '');
  return `${league.toUpperCase()}|${norm(homeName)}|${norm(awayName)}`;
}

export function loadCachedTeamFormMap(): Record<string, FixtureFormPair> {
  const cached = loadCachedEntry<Record<string, FixtureFormPair>>(STORAGE_KEYS.FOOTBALL_TEAM_FORM_CACHE);
  if (!cached || !cached.data || typeof cached.data !== 'object') return {};
  const age = Date.now() - Date.parse(cached.savedAt);
  if (Number.isFinite(age) && age > FORM_CACHE_TTL_MS * 4) return {};
  return cached.data;
}

export function saveCachedTeamFormMap(map: Record<string, FixtureFormPair>): void {
  // Keep at most 120 recent fixture pairs cached locally.
  const entries = Object.entries(map);
  const trimmed = entries.length > 120 ? Object.fromEntries(entries.slice(-120)) : map;
  saveCachedEntry(STORAGE_KEYS.FOOTBALL_TEAM_FORM_CACHE, trimmed);
}

export function isCachedTeamFormFresh(): boolean {
  const cached = loadCachedEntry<Record<string, FixtureFormPair>>(STORAGE_KEYS.FOOTBALL_TEAM_FORM_CACHE);
  if (!cached) return false;
  const age = Date.now() - Date.parse(cached.savedAt);
  return Number.isFinite(age) && age <= FORM_CACHE_TTL_MS;
}

export async function fetchTeamFormBatchClient(
  targets: Array<{ league: string; homeName: string; awayName: string }>,
): Promise<FixtureFormPair[]> {
  if (targets.length === 0) return [];
  const limited = targets.slice(0, 16);
  const encoded = limited
    .map((t) => `${t.league.toUpperCase()}|${t.homeName.replace(/[;|]/g, ' ').trim()}|${t.awayName.replace(/[;|]/g, ' ').trim()}`)
    .join(';');
  const res = await apiFetch(`/api/football/team-form?pairs=${encodeURIComponent(encoded)}`);
  if (!res.ok) throw new Error(`Team form request failed (${res.status})`);
  const data = await res.json();
  return Array.isArray(data?.pairs) ? (data.pairs as FixtureFormPair[]) : [];
}
