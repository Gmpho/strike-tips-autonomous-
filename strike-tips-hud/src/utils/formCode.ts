// Translate a published form code into a sentence a punter can read.
//
// Racecards publish recent finishing positions as one SQUASHED string, e.g.
// "3121/30": 3rd, won, 2nd, won, season break, 3rd, unplaced. Regulars decode
// it from memory; newcomers see noise. The PDF prints the plain-English line
// and keeps the raw code in brackets so the reader can audit it.
//
// Anything that isn't a plain run of digits and `/` is left alone. Guessing at
// letters would be worse than printing the code unchanged — `P`, `F`, `U`, `-`
// and friends all mean different things in different jurisdictions.

const ORDINAL: Record<string, string> = {
  '1': 'won',
  '2': '2nd',
  '3': '3rd',
  '4': '4th',
  '5': '5th',
  '6': '6th',
  '7': '7th',
  '8': '8th',
  '9': '9th',
  '0': 'unplaced',
};

export interface FormCodeReading {
  /** The code exactly as published. */
  raw: string;
  /** Human-readable running line, or '' when the code can't be decoded. */
  plain: string;
  /** True only when every character was a digit or a season break. */
  decoded: boolean;
  /** Completed runs the code describes (0 when undecodable). */
  runs: number;
  wins: number;
  /** Second or third placings. */
  places: number;
  /** Number of `/` separators (season breaks). */
  seasons: number;
}

/** Legend printed once under the detail tables. */
export const FORM_LEGEND =
  'Form: 1 = won, 2 = second, 3 = third, 0 = unplaced; / marks a season break.';

const DECODABLE = /^[0-9/]+$/;
// SA/UK cards sometimes append a trailing '-' (no further recorded run). Decode
// the digit part so the PDF reads "7th, 8th..." not "785074- (as published)".
const DECODABLE_TRAILING_DASH = /^[0-9/]+-+$/;

/**
 * Decode a form string.
 *
 * @param raw e.g. "3121/30", "41", "7" — anything else is returned undecoded.
 */
export function decodeFormCode(raw: string | null | undefined): FormCodeReading {
  const code = String(raw ?? '').trim();

  const empty: FormCodeReading = {
    raw: code,
    plain: '',
    decoded: false,
    runs: 0,
    wins: 0,
    places: 0,
    seasons: 0,
  };

  if (!code) return empty;
  // A bare dash means "no form published" (handled by formCell too).
  if (/^-+$/.test(code)) return empty;

  const decodable = DECODABLE.test(code) || DECODABLE_TRAILING_DASH.test(code);
  if (!decodable) return empty;

  // Strip trailing dashes only for decoding; keep the raw code for audit.
  const decodeCode = code.replace(/-+$/, '');
  const groups = decodeCode.split('/').filter((group) => group.length > 0);
  if (groups.length === 0) return empty;

  let runs = 0;
  let wins = 0;
  let places = 0;

  const rendered = groups.map((group) =>
    group
      .split('')
      .map((digit) => {
        runs += 1;
        if (digit === '1') wins += 1;
        if (digit === '2' || digit === '3') places += 1;
        return ORDINAL[digit] ?? digit;
      })
      .join(', '),
  );

  return {
    raw: code,
    plain: `Last ${runs}: ${rendered.join(' / ')}`,
    decoded: true,
    runs,
    wins,
    places,
    seasons: groups.length - 1,
  };
}

/**
 * The single line that goes in the PDF's FORM column: plain English with the
 * published code alongside, e.g.
 * `Last 2: 4th, won (41)`.
 *
 * Undecodable codes print untouched with an honest marker.
 */
export function formCell(raw: string | null | undefined): string {
  const reading = decodeFormCode(raw);
  // A bare dash in a form column means "nothing to show" — never "no ability".
  if (!reading.raw || /^[-–—]+$/.test(reading.raw)) return 'Not published';
  if (!reading.decoded) return `${reading.raw} (as published)`;
  return `${reading.plain} (${reading.raw})`;
}
