// Safe versioned localStorage helpers for Strike Tips client-side tools.
// Never throws in restricted iframes, private browsing, or quota errors.

export const STORAGE_KEYS = {
  BET_SLIP: 'st_bet_slip_v1',
  FOOTBALL_PRESETS: 'st_football_presets_v1',
  PREDICTOR_WEIGHTS: 'st_predictor_weights_v1',
  CALC_PREFS: 'st_calc_prefs_v1',
} as const;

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
