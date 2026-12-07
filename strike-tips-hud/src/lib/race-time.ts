// Snapshot off-times are UTC wall-clocks, not local ones.
//
// The market snapshot stores HH:MM in UTC ("14:15" for Bahrain R1) while every
// reader treats it as a clock face. South Africa is UTC+2 with no daylight
// saving, so the correction is a fixed +2h — no tz database, no DST rules.
//
// Proof it is UTC and not local, 13 Nov 2026:
//   Fairview R1   snapshot 10:10  · Betfair epoch->SAST 12:10
//   Greyville R1  snapshot 14:37  · Betfair epoch->SAST 16:37
//   Bahrain R1    snapshot 14:15  · published SA start  16:15
//
// This converts for DISPLAY ONLY. Liveness and expiry compare the stored UTC
// value against a UTC clock and are already correct — do not feed them through
// here.
// Run: node --test tests/race-time.test.ts

/** South Africa is UTC+2 year-round (no DST). */
export const SAST_OFFSET_MINUTES = 120;

const HHMM = /^(\d{1,2}):(\d{2})$/;

/**
 * Convert a snapshot UTC wall-clock to the SA clock face.
 *
 * Anything unrecognised is returned untouched: a card showing "TBA" is honest,
 * a card inventing a time is not.
 */
export function offTimeLocal(t: string | null | undefined): string {
  if (!t) return '';
  const m = HHMM.exec(String(t).trim());
  if (!m) return String(t);

  const h = Number(m[1]);
  const min = Number(m[2]);
  if (!Number.isFinite(h) || !Number.isFinite(min) || h > 23 || min > 59) {
    return String(t);
  }

  const total = (h * 60 + min + SAST_OFFSET_MINUTES) % (24 * 60);
  const hh = String(Math.floor(total / 60)).padStart(2, '0');
  const mm = String(total % 60).padStart(2, '0');
  return `${hh}:${mm}`;
}

const DAY_NAMES = ['SUN', 'MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT'];
const MONTH_NAMES = [
  'JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN',
  'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC',
];

/** Today's SAST calendar day as YYYY-MM-DD (SA is UTC+2 year-round). */
export function todaySast(): string {
  return new Date(Date.now() + SAST_OFFSET_MINUTES * 60_000).toISOString().slice(0, 10);
}

/**
 * Label an absolute SAST race day for the card face.
 *
 * ``race_day`` is the only date the board can trust: the off-time is a bare
 * clock face, so a carried-forward race reads as "later today" forever. Today
 * is labelled TODAY, anything else its weekday and date ("SUN 6 DEC"), so a
 * stale meeting is visible at a glance instead of looking upcoming.
 *
 * Unknown or malformed input returns '' — the card then shows the off-time
 * alone, which is honest.
 */
export function raceDayLabel(raceDay?: string | null): string {
  if (!raceDay) return '';
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(raceDay).trim());
  if (!m) return '';
  const y = Number(m[1]);
  const mo = Number(m[2]) - 1;
  const d = Number(m[3]);
  if (!Number.isFinite(y) || mo < 0 || mo > 11 || d < 1 || d > 31) return '';
  const stamp = Date.UTC(y, mo, d);
  const date = new Date(stamp);
  if (Number.isNaN(date.getTime()) || date.getUTCDate() !== d) return '';
  if (String(raceDay).trim() === todaySast()) return 'TODAY';
  return `${DAY_NAMES[date.getUTCDay()]} ${d} ${MONTH_NAMES[mo]}`;
}
