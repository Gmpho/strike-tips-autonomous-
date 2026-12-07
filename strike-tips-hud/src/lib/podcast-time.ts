// Podcast clock helpers: episode stamps and per-turn playback timestamps.
//
// The saved-episode strip used to show whatever the server happened to write —
// "03:22 UTC" for autonomous runs and "12:22 PM" for manual ones — so two
// episodes could not be compared, and the transcript had no timestamps at all.
//
// Everything here is pure (no DOM, no clock reads) so it unit-tests under
// `node --test`. Nothing is invented: a missing stamp returns "".

const SAST_OFFSET_MINUTES = 120; // SA is UTC+2 year-round, no DST.
const DAY_NAMES = ['SUN', 'MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT'];
const MONTH_NAMES = [
  'JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN',
  'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC',
];

/** Average speaking rate of the swarm voices, in characters per second. */
const CHARS_PER_SECOND = 14.5;

/** `83` -> `1:23`, `3725` -> `1:02:05`. */
export function formatClock(totalSeconds: number): string {
  if (!Number.isFinite(totalSeconds) || totalSeconds < 0) return '0:00';
  const whole = Math.round(totalSeconds);
  const h = Math.floor(whole / 3600);
  const m = Math.floor((whole % 3600) / 60);
  const s = whole % 60;
  const ss = String(s).padStart(2, '0');
  if (h > 0) return `${h}:${String(m).padStart(2, '0')}:${ss}`;
  return `${m}:${ss}`;
}

/**
 * Rough spoken length of a line, used only until the real audio duration is
 * measured. Marked approximate wherever it is displayed.
 */
export function estimateSpeechSeconds(text: string): number {
  const clean = String(text ?? '').trim();
  if (!clean) return 0;
  return Math.max(1, clean.length / CHARS_PER_SECOND);
}

export interface TurnStamp {
  /** Seconds from the start of the episode to this turn. */
  start: number;
  /** Duration used for the next turn's start. */
  duration: number;
  /** True when the duration is an estimate, not a measured audio length. */
  approximate: boolean;
}

/**
 * Cumulative start time of every turn.
 *
 * `measured` maps turn index -> real audio duration (seconds) recorded by the
 * player. Turns that have not played yet fall back to an estimate, and the
 * whole stamp for that turn is flagged approximate so the UI can show "≈".
 */
export function turnStamps(
  texts: string[],
  measured?: Record<number, number>,
): TurnStamp[] {
  const out: TurnStamp[] = [];
  let cursor = 0;
  (texts || []).forEach((text, index) => {
    const raw = measured?.[index];
    const known =
      typeof raw === 'number' && Number.isFinite(raw) && raw > 0 ? raw : null;
    const duration = known ?? estimateSpeechSeconds(text);
    out.push({ start: cursor, duration, approximate: known === null });
    cursor += duration;
  });
  return out;
}

/** Total runtime of a stamp list (estimated where audio is not yet measured). */
export function totalRuntime(stamps: TurnStamp[]): number {
  if (!stamps.length) return 0;
  const last = stamps[stamps.length - 1];
  return last.start + last.duration;
}

/**
 * Absolute air date of an episode, in SAST.
 *
 * `createdAt` is a UTC ISO stamp and wins. `autonomousDate` (YYYY-MM-DD) is the
 * fallback for older autonomous records that predate `createdAt`. Anything else
 * returns "" — the card then shows no date rather than a guessed one.
 */
export function episodeStamp(
  createdAt?: string | null,
  autonomousDate?: string | null,
): string {
  const iso = typeof createdAt === 'string' ? createdAt.trim() : '';
  if (iso) {
    const ms = Date.parse(iso);
    if (Number.isFinite(ms)) {
      const d = new Date(ms + SAST_OFFSET_MINUTES * 60_000);
      const hh = String(d.getUTCHours()).padStart(2, '0');
      const mm = String(d.getUTCMinutes()).padStart(2, '0');
      return `${DAY_NAMES[d.getUTCDay()]} ${d.getUTCDate()} ${MONTH_NAMES[d.getUTCMonth()]} · ${hh}:${mm} SAST`;
    }
  }
  return episodeDayStamp(autonomousDate);
}

/** Date only — `MON 7 DEC` — for narrow chips. */
export function episodeDayStamp(dayIso?: string | null): string {
  const raw = typeof dayIso === 'string' ? dayIso.trim() : '';
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(raw);
  if (!m) return '';
  const y = Number(m[1]);
  const mo = Number(m[2]) - 1;
  const d = Number(m[3]);
  if (!Number.isFinite(y) || mo < 0 || mo > 11 || d < 1 || d > 31) return '';
  const date = new Date(Date.UTC(y, mo, d));
  if (Number.isNaN(date.getTime()) || date.getUTCDate() !== d) return '';
  return `${DAY_NAMES[date.getUTCDay()]} ${d} ${MONTH_NAMES[mo]}`;
}
