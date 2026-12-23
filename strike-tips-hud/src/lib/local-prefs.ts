// Safe versioned localStorage helpers for Strike Tips client-side tools.
// Never throws in restricted iframes, private browsing, or quota errors.

export const STORAGE_KEYS = {
  BET_SLIP: 'st_bet_slip_v1',
  FOOTBALL_PRESETS: 'st_football_presets_v1',
  FOOTBALL_FIXTURES_CACHE: 'st_football_fixtures_cache_v1',
  FOOTBALL_RESULTS_CACHE: 'st_football_results_cache_v1',
  FOOTBALL_STANDINGS_CACHE: 'st_football_standings_cache_v1',
  FOOTBALL_ODDS_HISTORY: 'st_football_odds_history_v1',
  FOOTBALL_TEAM_FORM_CACHE: 'st_football_team_form_cache_v1',
  FOOTBALL_ALERTS_PREFS: 'st_football_alerts_prefs_v1',
  RACING_BROWSER_NOTIFICATIONS: 'st_racing_browser_notifications_v1',
  PREDICTOR_WEIGHTS: 'st_predictor_weights_v1',
  CALC_PREFS: 'st_calc_prefs_v1',
} as const;

export interface CachedEntry<T> {
  savedAt: string;
  data: T;
}

export function loadLocalJson<T>(key: string, fallback: T): T {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return fallback;
    const raw = window.localStorage.getItem(key);
    if (!raw) return fallback;
    const parsed: unknown = JSON.parse(raw);
    return parsed === null || parsed === undefined ? fallback : (parsed as T);
  } catch {
    return fallback;
  }
}

export function saveLocalJson<T>(key: string, value: T): void {
  try {
    if (typeof window === 'undefined' || !window.localStorage) return;
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Storage quota full or blocked — fail silently in client UI
  }
}

/** Last-good snapshot helper for offline reads (football fixtures/stats). */
export function loadCachedEntry<T>(key: string): CachedEntry<T> | null {
  const parsed = loadLocalJson<CachedEntry<T> | null>(key, null);
  if (!parsed || typeof parsed !== 'object' || typeof parsed.savedAt !== 'string' || !('data' in parsed)) {
    return null;
  }
  return parsed;
}

export function saveCachedEntry<T>(key: string, data: T, savedAt = new Date().toISOString()): void {
  saveLocalJson<CachedEntry<T>>(key, { savedAt, data });
}
