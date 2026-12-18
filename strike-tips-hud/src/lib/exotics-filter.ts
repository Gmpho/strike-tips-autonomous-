// Track filtering for the Exotics hub.
//
// Exotics boards carry every pool from every meeting (270+ plays across 11
// track-days on a typical card), so the page needs a track menu instead of one
// endless list. Pure helpers live here so the filtering rules are testable
// without a browser.
//
// Run: node --test tests/exotics-filter.test.ts

/** Normalise a track label from the API ("Fairview", " fairview ") to one key. */
export function normalizeTrackKey(track?: string | null): string {
  return String(track ?? '').replace(/\s+/g, ' ').trim().toLowerCase();
}

/** Display label for a track key ("fairview" -> "Fairview"). */
export function exoticTrackLabel(track?: string | null): string {
  const key = normalizeTrackKey(track);
  if (!key) return 'Unknown track';
  return key.replace(/\b\w/g, (c) => c.toUpperCase());
}

export interface TrackOption {
  key: string;
  label: string;
  count: number;
}

/** Sorted track menu options with counts, built from the given plays/bets. */
export function buildTrackOptions(
  items: Array<{ _track?: string | null; track?: string | null }>,
): TrackOption[] {
  const counts = new Map<string, number>();
  for (const item of items) {
    const key = normalizeTrackKey(item._track ?? item.track);
    if (!key) continue;
    counts.set(key, (counts.get(key) ?? 0) + 1);
  }
  return [...counts.entries()]
    .map(([key, count]) => ({ key, label: exoticTrackLabel(key), count }))
    .sort((a, b) => a.label.localeCompare(b.label));
}

/** Filter plays by a selected track key; `ALL` / empty means no filter. */
export function filterByTrack<T extends { _track?: string | null; track?: string | null }>(
  items: T[],
  trackKey: string,
): T[] {
  const key = normalizeTrackKey(trackKey);
  if (!key || key === 'all') return items;
  return items.filter((item) => normalizeTrackKey(item._track ?? item.track) === key);
}
