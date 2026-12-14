// Filename helpers for the Closer Box download.
//
// Deliberately free of any jsPDF import: the view needs the filename for its
// size hint before the PDF engine has been downloaded, and pulling a 450 kB
// renderer in just to name a file is the wrong trade on a phone.

import type { RacecardPdfData } from '../types/closerBox.ts';

/** Lowercase, dash-separated, filesystem-safe on every OS. */
export function slug(value: string): string {
  return (
    value
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '') || 'meeting'
  );
}

/**
 * `strike-tips-closer-box-kenilworth-2026-12-16-single.pdf`
 *
 * No spaces, slashes, colons or quotes — those are the characters that turn a
 * download into `file (1).pdf` on Windows or fail outright on Android.
 */
export function closerBoxFilename(data: RacecardPdfData): string {
  return `strike-tips-closer-box-${slug(data.track)}-${data.race_day}-${data.edition}.pdf`;
}
