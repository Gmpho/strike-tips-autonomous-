// Closer Box PDF data contract.
//
// Every number printed in the PDF must be traceable to an `evidence` entry,
// otherwise it stays null and the renderer prints "—" / "Form N/A". That rule
// is the whole point of the product: no invented confidence, no guessed
// venues, no fake prices. The Python mirror lives in
// `core_agent/schemas/racecard_pdf.py` and both are pinned to the same fixture.

export type CloserBoxEdition = 'single' | 'daily' | 'monthly';

/** Where a printed figure came from. `as_of` is an ISO timestamp (SAST day). */
export interface EvidenceRef {
  source: string;
  as_of: string;
  /** Row id in the form-insights store when the figure is a Form Insight. */
  form_insight_id?: string;
}

/** One row of the meeting overview table (one race). */
export interface CloserBoxSummaryRow {
  race: number;
  top_pick: string;
  value_danger: string;
  exotic_play: string;
  angle: string;
  /** Edge in percent (e.g. 8.4 = +8.4%). null when the model has no edge. */
  edge_pct: number | null;
  /** Model win probability 0..1. null when unknown. */
  probability: number | null;
}

/** One row of a per-race runner table. */
export interface CloserBoxRunnerRow {
  race_no: number;
  draw: number | null;
  horse: string;
  jockey_trainer: string;
  /** Decimal price. null = no real price was captured; never print "SP". */
  odds: number | null;
  /** Official rating / speed figure when a real one exists. */
  speed_fig: number | null;
  verdict: string;
  /** "N/A" until a real Form Insight exists for this runner. */
  form: string;
}

/** Header KPI strip. Any field may be absent; the renderer prints "—". */
export interface CloserBoxHeadline {
  nap?: string;
  next_best?: string;
  best_exotic?: string;
  /** Race label for the headline plays, e.g. "R4 · 1600m". */
  race_label?: string;
  /** Short line under the KPI card, computed — never a percentage claim. */
  note?: string;
}

export interface RacecardPdfData {
  id: string;
  /** Meeting name as published. Never invented. */
  track: string;
  /** SAST race day, YYYY-MM-DD. */
  race_day: string;
  going: string | null;
  edition: CloserBoxEdition;
  /** ISO timestamp the card was generated. */
  generated_at: string;
  headline?: CloserBoxHeadline | null;
  evidence: EvidenceRef[];
  summaryRows: CloserBoxSummaryRow[];
  runnerRows: CloserBoxRunnerRow[];
  /** Optional operator notes printed as footnotes. */
  notes?: string[];
}

/** Human label used in the banner and the filename. */
export function editionLabel(edition: CloserBoxEdition): string {
  switch (edition) {
    case 'single':
      return 'Single Card';
    case 'daily':
      return 'Daily Unlimited';
    case 'monthly':
      return 'Monthly Review';
    default:
      return 'Closer Box';
  }
}
