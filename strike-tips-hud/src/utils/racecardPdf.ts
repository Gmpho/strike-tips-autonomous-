// PDF Picks racecard — ZakaEats-style layout, racing data.
//
// Structure (top to bottom):
//   1. dark full-width banner      — meeting, race day, going, edition
//   2. rounded KPI card            — NAP / Next Best / Best Exotic
//   3. colour-headed overview table— one row per race
//   4. repeated-head detail tables — runners per race, plus a Form Notes block
//      carrying the published commentary as a verbatim extract
//   5. evidence block              — every printed figure names its source
//   6. "Page X of Y" footer        — stamped after all pages exist
//
// Honesty rules baked in here: a null number prints "—" (never a guess), a
// form code that can't be decoded is printed exactly as published, insight text
// is labelled with the source it really came from, and no bookmaker name ever
// appears. Confidence is only ever the model's own edge/probability.

import { jsPDF } from 'jspdf';
import autoTable, { type RowInput } from 'jspdf-autotable';
import {
  editionLabel,
  insightLabel,
  type PdfEnrichmentCollateralFormline,
  type PdfEnrichmentStatEntry,
  type RacecardPdfData,
  type RacecardRunnerRow,
  type RacecardSummaryRow,
} from '../types/racecard.ts';
import { racecardFilename } from './racecardFilename.ts';

// ---------------------------------------------------------------- palette
type RGB = [number, number, number];

const INK: RGB = [20, 26, 34];        // banner / headings
const GOLD: RGB = [201, 162, 39];     // accent rules and labels
const GREEN: RGB = [16, 61, 46];      // table head
const SLATE: RGB = [98, 111, 128];    // secondary text
const LIGHT: RGB = [245, 247, 250];   // zebra rows / KPI card
const BORDER: RGB = [223, 228, 235];
const WHITE: RGB = [255, 255, 255];
const POS: RGB = [21, 128, 61];
const NEG: RGB = [176, 42, 55];
const HEAD_LIGHT: RGB = [237, 241, 235]; // runner-table head, keeps green text legible

const BETA_TAG = 'BETA';

// ---------------------------------------------------------------- geometry
const PAGE_W = 210;
const PAGE_H = 297;
const M = 14;                       // side margin
const CONTENT_W = PAGE_W - M * 2;   // 182mm
const BODY_BOTTOM = PAGE_H - 20;    // keep clear of the footer

const DASH = '\u2014'; // em dash for "no real value"
const DOT = '\u00B7';  // middot separator

/**
 * jsPDF's built-in Helvetica is WinAnsi-only: Unicode stars, non-breaking
 * hyphens and control characters render as `&`, boxes or nothing. Normalise
 * every string at the PDF boundary so no publisher glyph can corrupt a row.
 */
export function pdfSafe(value: unknown): string {
  return String(value ?? '')
    .replace(/[\u2010\u2011\u2012\u2013\u2015\u2212]/g, '-')
    .replace(/[\u2018\u2019\u201A\u201B\u2032]/g, "'")
    .replace(/[\u201C\u201D\u201E\u2033]/g, '"')
    .replace(/\u2026/g, '...')
    .replace(/\u2022/g, '-')
    .replace(/\u00A0/g, ' ')
    .replace(/[\u2605\u2606]/g, '*')
    .replace(/[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F]/g, ' ')
    .replace(/[^\x20-\x7E\xA0-\xFF\u2014\n]/g, ' ')
    .replace(/[ \t]+/g, ' ');
}

function safeCells(cells: unknown[]): string[] {
  return cells.map((cell) => pdfSafe(cell ?? DASH));
}

/** Truncate a single-line label so it fits its column without wrapping. */
function fitText(doc: jsPDF, text: string, maxWidth: number): string {
  if (doc.getTextWidth(text) <= maxWidth) return text;
  let cut = text;
  while (cut.length > 1 && doc.getTextWidth(`${cut}...`) > maxWidth) {
    cut = cut.slice(0, -1).trimEnd();
  }
  return `${cut}...`;
}

function safeLines(doc: jsPDF, text: string, width: number): string[] {
  return doc.splitTextToSize(pdfSafe(text), width) as string[];
}

/** jsPDF carries the last table's box but doesn't type it. */
interface AutoTableDoc extends jsPDF {
  lastAutoTable?: { finalY?: number };
}

function fmtOdds(odds: number | null): string {
  return odds === null || !Number.isFinite(odds) ? DASH : odds.toFixed(2);
}

function fmtPct(pct: number | null, signed = false): string {
  if (pct === null || !Number.isFinite(pct)) return DASH;
  const sign = signed && pct > 0 ? '+' : '';
  return `${sign}${pct.toFixed(1)}%`;
}

function fmtProb(p: number | null): string {
  if (p === null || !Number.isFinite(p)) return DASH;
  return `${Math.round(p * 100)}%`;
}

function fmtNum(n: number | null): string {
  return n === null || !Number.isFinite(n) ? DASH : String(n);
}

/** Days since the last run, or a dash — never "0d" for an unknown. */
function fmtDays(n: number | null): string {
  return n === null || !Number.isFinite(n) ? DASH : `${n}d`;
}

function sastDate(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  // SAST = UTC+2, fixed offset (no DST in South Africa).
  const shifted = new Date(d.getTime() + 2 * 60 * 60 * 1000);
  return shifted.toISOString().slice(0, 10);
}

/** SAST date + time for published-source timestamps, e.g. "2026-12-17 08:52 SAST". */
function sastDateTime(iso: string | null | undefined): string {
  if (!iso) return DASH;
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return String(iso);
  const shifted = new Date(d.getTime() + 2 * 60 * 60 * 1000);
  const stamp = shifted.toISOString();
  return `${stamp.slice(0, 10)} ${stamp.slice(11, 16)} SAST`;
}

let cachedLogoDataUrl: string | null | undefined;

/**
 * Load and cache `/logo-128.png` as a PNG data URL for the PDF banner.
 * Gracefully returns null in Node tests or when fetch/DOM is unavailable.
 */
export async function loadStrikeTipsLogoDataUrl(): Promise<string | null> {
  if (cachedLogoDataUrl !== undefined) return cachedLogoDataUrl;
  if (typeof window === 'undefined' || typeof fetch !== 'function') {
    cachedLogoDataUrl = null;
    return null;
  }
  try {
    const res = await fetch('/logo-128.png');
    if (!res.ok) {
      cachedLogoDataUrl = null;
      return null;
    }
    const buf = await res.arrayBuffer();
    const bytes = new Uint8Array(buf);
    let binary = '';
    for (let i = 0; i < bytes.length; i += 1) {
      binary += String.fromCharCode(bytes[i]);
    }
    cachedLogoDataUrl = `data:image/png;base64,${btoa(binary)}`;
    return cachedLogoDataUrl;
  } catch {
    cachedLogoDataUrl = null;
    return null;
  }
}

function fmtTopSpeedCf(row: RacecardSummaryRow): string {
  const parts: string[] = [];
  if (row.top_speed_horse) parts.push(`SP: ${row.top_speed_horse}`);
  if (row.top_cform && row.top_cform.length > 0) {
    parts.push(`CF: ${row.top_cform.slice(0, 3).join(', ')}`);
  }
  return parts.length > 0 ? parts.join('\n') : DASH;
}

function fmtRunnerSpCf(r: RacecardRunnerRow): string {
  const hasSp = r.speed_rating !== undefined && r.speed_rating !== null && Number.isFinite(r.speed_rating);
  const hasCf = r.cf_rating !== undefined && r.cf_rating !== null && Number.isFinite(r.cf_rating);
  if (hasSp || hasCf) {
    return `${fmtNum(r.speed_rating ?? null)} / ${fmtNum(r.cf_rating ?? null)}`;
  }
  return r.speed_fig !== null && Number.isFinite(r.speed_fig) ? String(r.speed_fig) : DASH;
}

function fmtRunnerJtWinPct(r: RacecardRunnerRow): string {
  const hasJ = r.jockey_win_pct !== undefined && r.jockey_win_pct !== null && Number.isFinite(r.jockey_win_pct);
  const hasT = r.trainer_win_pct !== undefined && r.trainer_win_pct !== null && Number.isFinite(r.trainer_win_pct);
  if (!hasJ && !hasT) return DASH;
  return `${fmtPct(r.jockey_win_pct ?? null)} / ${fmtPct(r.trainer_win_pct ?? null)}`;
}

// ---------------------------------------------------------------- drawing
function drawBanner(doc: jsPDF, data: RacecardPdfData, logoOverride?: string | null): number {
  const y = M;
  const h = 36;

  doc.setFillColor(...INK);
  doc.roundedRect(M, y, CONTENT_W, h, 3, 3, 'F');

  // gold rule down the left edge of the banner
  doc.setFillColor(...GOLD);
  doc.rect(M, y + 4, 1.6, h - 8, 'F');

  const logo = logoOverride ?? data.logoDataUrl ?? (typeof cachedLogoDataUrl === 'string' ? cachedLogoDataUrl : null);
  let logoRendered = false;
  if (logo) {
    try {
      doc.addImage(logo, 'PNG', M + 5.5, y + 7, 11, 11);
      logoRendered = true;
    } catch {
      logoRendered = false;
    }
  }

  const textX = logoRendered ? M + 19.5 : M + 7;

  doc.setFont('helvetica', 'bold');
  doc.setFontSize(7.5);
  doc.setTextColor(...GOLD);
  doc.text('STRIKE TIPS', textX, y + 10);

  doc.setFontSize(7.5);
  doc.setTextColor(150, 160, 172);
  doc.text(BETA_TAG, textX + doc.getTextWidth('STRIKE TIPS') + 4, y + 10);

  doc.setFontSize(21);
  doc.setTextColor(...WHITE);
  doc.text(pdfSafe(data.track || DASH), textX, y + 21);

  const meta: string[] = [data.race_day];
  if (data.going) meta.push(`Going ${data.going}`);
  meta.push(editionLabel(data.edition));
  doc.setFont('helvetica', 'normal');
  doc.setFontSize(8.5);
  doc.setTextColor(178, 188, 200);
  doc.text(pdfSafe(meta.join(`  ${DOT}  `)), textX, y + 28.5);

  doc.setFont('helvetica', 'bold');
  doc.setFontSize(8);
  doc.setTextColor(...GOLD);
  doc.text('PDF PICKS', PAGE_W - M - 7, y + 10, { align: 'right' });
  doc.setFont('helvetica', 'normal');
  doc.setFontSize(7.5);
  doc.setTextColor(150, 160, 172);
  doc.text(`Generated ${sastDate(data.generated_at)}`, PAGE_W - M - 7, y + 28.5, {
    align: 'right',
  });

  return y + h + 6;
}

function drawKpiCard(doc: jsPDF, data: RacecardPdfData, y: number): number {
  const h = 30;

  doc.setFillColor(...LIGHT);
  doc.setDrawColor(...BORDER);
  doc.setLineWidth(0.25);
  doc.roundedRect(M, y, CONTENT_W, h, 3, 3, 'FD');

  doc.setFillColor(...GOLD);
  doc.rect(M, y + 5, 1.4, h - 10, 'F');

  const row = data.summaryRows[0];
  const headline = data.headline ?? {};

  const nap = (headline.nap ?? '').trim();
  const nextBest = (headline.next_best ?? '').trim();
  const valueLongshot = (headline.value_longshot ?? '').trim();
  const napSub = (headline.nap_note ?? '').trim();
  const nextSub = (headline.next_best_note ?? '').trim();
  const longshotSub = (headline.value_longshot_note ?? '').trim();
  const thirdLabel = valueLongshot ? 'VALUE LONGSHOT' : 'BEST EXOTIC';
  const thirdValue = valueLongshot || headline.best_exotic || row?.exotic_play || DASH;
  const thirdSub = valueLongshot
    ? (longshotSub || 'Big-price value (not a banker)')
    : (headline.best_exotic || row?.exotic_play ? 'Pool construction' : 'No exotic published');
  const cells: Array<{ label: string; value: string; sub: string }> = [
    {
      label: 'NAP',
      value: nap || DASH,
      sub: nap ? napSub || headline.race_label || 'Board pick' : 'No pick published',
    },
    {
      label: 'NEXT BEST',
      value: nextBest || DASH,
      sub: nextBest ? nextSub || 'Board pick' : 'No second pick',
    },
    {
      label: thirdLabel,
      value: thirdValue,
      sub: thirdSub,
    },
  ];

  const inner = 6;
  const colW = (CONTENT_W - inner * 2) / cells.length;

  cells.forEach((cell, i) => {
    const x = M + inner + colW * i;

    if (i > 0) {
      doc.setDrawColor(...BORDER);
      doc.setLineWidth(0.2);
      doc.line(x - 3.5, y + 7, x - 3.5, y + h - 7);
    }

    doc.setFont('helvetica', 'bold');
    doc.setFontSize(6.8);
    doc.setTextColor(...GOLD);
    doc.text(pdfSafe(cell.label), x, y + 10.5);

    doc.setFontSize(12);
    doc.setTextColor(...INK);
    doc.text(
      safeLines(doc, cell.value, colW - 6)[0] ?? DASH,
      x,
      y + 18.5,
    );

    doc.setFont('helvetica', 'normal');
    doc.setFontSize(6.8);
    doc.setTextColor(...SLATE);
    doc.text(pdfSafe(cell.sub), x, y + 24.5);
  });

  let ny = y + h + 8;

  if (data.headline?.note) {
    doc.setFont('helvetica', 'italic');
    doc.setFontSize(7.5);
    doc.setTextColor(...SLATE);
    const note = safeLines(doc, data.headline.note, CONTENT_W);
    doc.text(note, M, ny);
    ny += note.length * 3.6 + 3;
  }

  return ny;
}

function drawSectionTitle(doc: jsPDF, y: number, title: string, kicker?: string): number {
  doc.setFillColor(...GOLD);
  doc.rect(M, y - 3.2, 1.4, 4.2, 'F');

  doc.setFont('helvetica', 'bold');
  doc.setFontSize(10);
  doc.setTextColor(...INK);
  doc.text(pdfSafe(title), M + 5, y);

  if (kicker) {
    doc.setFont('helvetica', 'normal');
    doc.setFontSize(7.5);
    doc.setTextColor(...SLATE);
    doc.text(pdfSafe(kicker), PAGE_W - M, y, { align: 'right' });
  }

  return y + 5;
}

function drawRunningHeader(doc: jsPDF, data: RacecardPdfData): void {
  if (doc.getCurrentPageInfo().pageNumber <= 1) return;
  doc.setFillColor(...INK);
  doc.rect(0, 0, PAGE_W, 12, 'F');
  doc.setFont('helvetica', 'bold');
  doc.setFontSize(7.5);
  doc.setTextColor(...WHITE);
  doc.text(`STRIKE TIPS ${DOT} PDF PICKS`, M, 7.8);
  doc.setFont('helvetica', 'normal');
  doc.setTextColor(178, 188, 200);
  doc.text(pdfSafe(`${data.track} ${DOT} ${data.race_day}`), PAGE_W - M, 7.8, { align: 'right' });
}

// ------------------------------------------------------------- form notes
/** Notes shown per race before the panel says "the rest is on the dashboard". */
const MAX_NOTES_PER_RACE = 12;

/** Wrap one runner's extract to the note column width. */
function noteBodyLines(doc: jsPDF, note: RacecardRunnerRow): string[] {
  doc.setFont('helvetica', 'normal');
  doc.setFontSize(7);
  return safeLines(doc, String(note.insight ?? '').trim(), CONTENT_W - 10);
}

/**
 * The published Form Insight, as a verbatim extract, under each race table.
 *
 * Full notes stay on the dashboard; the page carries whole sentences only, so an
 * extract can never say something the source didn't. Every line names the
 * source it came from (`Form Insight` vs `Swarm Insight` vs `Field note`), which
 * is the difference between quoting a racecard and dressing up a generated
 * blurb as form study.
 */
function drawFormNotes(
  doc: jsPDF,
  data: RacecardPdfData,
  rows: RacecardRunnerRow[],
  y: number,
): number {
  const noted = rows.filter((r) => String(r.insight ?? '').trim().length > 0);
  if (noted.length === 0) return y;

  const shown = noted.slice(0, MAX_NOTES_PER_RACE);
  const hidden = noted.length - shown.length;
  const bodies = shown.map((note) => noteBodyLines(doc, note));

  // Keep the heading with at least its first note: a lone "FORM NOTES" at the
  // foot of a page reads as a printing fault.
  const firstBlock = bodies[0] ? 3.6 + bodies[0].length * 3.1 + 2.2 : 6;
  if (y + 5 + firstBlock > BODY_BOTTOM) {
    doc.addPage();
    drawRunningHeader(doc, data);
    y = 22;
  }

  doc.setFont('helvetica', 'bold');
  doc.setFontSize(6.6);
  doc.setTextColor(...GOLD);
  doc.text('FORM NOTES', M, y);

  doc.setFont('helvetica', 'normal');
  doc.setTextColor(...SLATE);
  doc.text(
    pdfSafe('verbatim extract · full note on the dashboard'),
    PAGE_W - M,
    y,
    { align: 'right' },
  );

  y += 4.4;

  shown.forEach((note, index) => {
    const body = bodies[index];
    const blockH = 3.6 + body.length * 3.1;

    if (y + blockH > BODY_BOTTOM) {
      doc.addPage();
      drawRunningHeader(doc, data);
      y = 22;
    }

    // Green rule: a visual cue that this block belongs to the table above.
    doc.setDrawColor(...GREEN);
    doc.setLineWidth(0.5);
    doc.line(M + 0.6, y - 2.4, M + 0.6, y + blockH - 1.4);

    // Measure the gold label at its own font size, then fit the bold horse
    // name into the space that remains — never let the two collide.
    const draw = note.draw === null ? '' : `${note.draw}. `;
    const rawName = `${draw}${note.horse || DASH}${note.non_runner ? ' (NR)' : ''}`;
    const labelText = pdfSafe(` ${DOT} ${insightLabel(note.insight_kind)}`);

    doc.setFont('helvetica', 'bold');
    doc.setFontSize(6.2);
    const labelW = doc.getTextWidth(labelText);
    doc.setFontSize(7.4);
    const maxNameW = Math.max(20, CONTENT_W - 8 - labelW - 2);
    const name = fitText(doc, pdfSafe(rawName), maxNameW);
    const nameW = doc.getTextWidth(name);

    doc.setTextColor(...INK);
    doc.text(name, M + 4, y);

    doc.setFontSize(6.2);
    doc.setTextColor(...GOLD);
    doc.text(labelText, M + 4 + nameW + 1.2, y);

    doc.setFont('helvetica', 'italic');
    doc.setFontSize(7);
    doc.setTextColor(...SLATE);
    doc.text(body, M + 4, y + 3.4);

    y += blockH + 1.8;
  });

  if (hidden > 0) {
    doc.setFont('helvetica', 'italic');
    doc.setFontSize(6.6);
    doc.setTextColor(...SLATE);
    doc.text(
      pdfSafe(
        `${hidden} further runner note${hidden === 1 ? '' : 's'} for this race ${hidden === 1 ? 'is' : 'are'} on the dashboard.`,
      ),
      M + 4,
      y + 1,
    );
    y += 3.4;
  }

  return y;
}

const MAX_FORMLINES_PER_RACE = 8;

function formatFormlineRow(item: PdfEnrichmentCollateralFormline): [string, string, string, string] {
  if (typeof item.text === 'string' && item.text.trim() && !item.runner && !item.winner) {
    return safeCells([DASH, DASH, DASH, item.text.trim()]) as [string, string, string, string];
  }
  const raceDate = [item.race ? `R${item.race}` : '', item.date ?? ''].filter(Boolean).join(' · ') || DASH;
  const trackDist = [item.track ?? '', item.distance ?? '', item.going ?? ''].filter(Boolean).join(' · ') || DASH;
  const horses = [item.runner ?? '', item.winner ? `vs ${item.winner}` : ''].filter(Boolean).join(' ') || DASH;
  const note = [item.margin ?? '', item.weight ?? '', item.text ?? ''].filter(Boolean).join(' · ') || DASH;
  return safeCells([raceDate, trackDist, horses, note]) as [string, string, string, string];
}

function drawCollateralFormlines(
  doc: jsPDF,
  data: RacecardPdfData,
  raceNo: number,
  y: number,
): number {
  const raw = data.collateral_formlines_by_race?.[raceNo];
  if (!raw || raw.length === 0) return y;

  const shown = raw.slice(0, MAX_FORMLINES_PER_RACE);

  // Move the whole (≤8 row) block rather than stranding a header + one row.
  const estimatedH = 10 + shown.length * 4.6;
  if (y + estimatedH > BODY_BOTTOM) {
    doc.addPage();
    drawRunningHeader(doc, data);
    y = 22;
  }

  doc.setFont('helvetica', 'bold');
  doc.setFontSize(6.6);
  doc.setTextColor(...GOLD);
  doc.text('COLLATERAL FORMLINES', M, y);

  doc.setFont('helvetica', 'normal');
  doc.setTextColor(...SLATE);
  doc.text(
    `showing ${shown.length}${raw.length > MAX_FORMLINES_PER_RACE ? ` of ${raw.length}` : ''} · max ${MAX_FORMLINES_PER_RACE}`,
    PAGE_W - M,
    y,
    { align: 'right' },
  );

  y += 2.2;

  autoTable(doc, {
    startY: y,
    margin: { top: 20, left: M, right: M, bottom: 20 },
    tableWidth: CONTENT_W,
    head: [['RACE / DATE', 'TRACK / DIST', 'RUNNER / WINNER', 'FORMLINE']],
    body: shown.map(formatFormlineRow),
    theme: 'grid',
    styles: {
      font: 'helvetica',
      fontSize: 6.4,
      cellPadding: 1.5,
      textColor: INK,
      lineColor: BORDER,
      lineWidth: 0.1,
      valign: 'middle',
      overflow: 'linebreak',
    },
    headStyles: {
      fillColor: HEAD_LIGHT,
      textColor: GREEN,
      fontStyle: 'bold',
      fontSize: 6.2,
      lineColor: BORDER,
      lineWidth: 0.1,
    },
    alternateRowStyles: { fillColor: LIGHT },
    columnStyles: {
      0: { cellWidth: 28 },
      1: { cellWidth: 34 },
      2: { cellWidth: 46, fontStyle: 'bold' },
      3: { cellWidth: 74, textColor: SLATE },
    },
    rowPageBreak: 'avoid',
    didDrawPage: () => drawRunningHeader(doc, data),
  });

  return ((doc as AutoTableDoc).lastAutoTable?.finalY ?? y) + 4;
}

/**
 * Per-race horse profile: gear, official rating, claim, pedigree and owner.
 *
 * The main runner table has to stay scannable, so these identity fields get
 * their own compact block instead of five more columns. Every cell falls back
 * to a dash — a horse with no published gear prints "—", not "None".
 */
function drawRunnerProfile(
  doc: jsPDF,
  data: RacecardPdfData,
  rows: RacecardRunnerRow[],
  y: number,
): number {
  const hasAny = rows.some(
    (r) => r.gear || r.speed_fig !== null || r.claim || r.pedigree || r.owner,
  );
  if (!hasAny) return y;

  // A small profile table stays together; only a large field may split, and
  // even then never with fewer than three rows after the head.
  const estimatedH = 8 + rows.length * 4.6;
  const fitsFreshPage = estimatedH <= BODY_BOTTOM - 22;
  const needed = fitsFreshPage
    ? estimatedH
    : 8 + Math.min(rows.length, 3) * 4.6;
  if (y + needed > BODY_BOTTOM) {
    doc.addPage();
    drawRunningHeader(doc, data);
    y = 22;
  }

  doc.setFont('helvetica', 'bold');
  doc.setFontSize(6.6);
  doc.setTextColor(...GOLD);
  doc.text('RUNNER PROFILE', M, y);

  doc.setFont('helvetica', 'normal');
  doc.setTextColor(...SLATE);
  doc.text(pdfSafe('gear · rating · claim · pedigree · owner'), PAGE_W - M, y, {
    align: 'right',
  });

  y += 2.2;

  autoTable(doc, {
    startY: y,
    margin: { top: 20, left: M, right: M, bottom: 20 },
    tableWidth: CONTENT_W,
    head: [['#', 'RUNNER', 'GEAR', 'RATING', 'CLAIM', 'PEDIGREE', 'OWNER']],
    body: rows.map((r) =>
      safeCells([
        fmtNum(r.draw),
        `${r.horse || DASH}${r.non_runner ? ' (NR)' : ''}`,
        r.gear || DASH,
        r.speed_fig !== null && Number.isFinite(r.speed_fig) && r.speed_fig > 0
          ? String(r.speed_fig)
          : DASH,
        r.claim || DASH,
        r.pedigree || DASH,
        r.owner || DASH,
      ]),
    ),
    theme: 'grid',
    styles: {
      font: 'helvetica',
      fontSize: 6.2,
      cellPadding: 1.4,
      textColor: INK,
      lineColor: BORDER,
      lineWidth: 0.1,
      valign: 'middle',
      overflow: 'linebreak',
    },
    headStyles: {
      fillColor: HEAD_LIGHT,
      textColor: GREEN,
      fontStyle: 'bold',
      fontSize: 6.0,
      lineColor: BORDER,
      lineWidth: 0.1,
    },
    alternateRowStyles: { fillColor: [252, 252, 253] },
    columnStyles: {
      0: { cellWidth: 10, halign: 'center' },
      1: { cellWidth: 34, fontStyle: 'bold' },
      2: { cellWidth: 24, textColor: SLATE },
      3: { cellWidth: 14, halign: 'right' },
      4: { cellWidth: 14, halign: 'right', textColor: SLATE },
      5: { cellWidth: 46, fontSize: 5.9, textColor: SLATE },
      6: { cellWidth: 40, fontSize: 5.9, textColor: SLATE },
    },
    rowPageBreak: 'avoid',
    didDrawPage: () => drawRunningHeader(doc, data),
  });

  return ((doc as AutoTableDoc).lastAutoTable?.finalY ?? y) + 4;
}

function drawStatTable(
  doc: jsPDF,
  data: RacecardPdfData,
  y: number,
  subtitle: string,
  head: string[],
  rows: RowInput[],
): number {
  // Small stat tables (max 8 rows) should move whole rather than break.
  const estimatedH = 10 + rows.length * 4.8;
  if (y + estimatedH > BODY_BOTTOM) {
    doc.addPage();
    drawRunningHeader(doc, data);
    y = 22;
  }

  doc.setFont('helvetica', 'bold');
  doc.setFontSize(7.2);
  doc.setTextColor(...GREEN);
  doc.text(pdfSafe(subtitle), M, y);
  y += 2;

  const safeRows = rows.map((row) =>
    Array.isArray(row)
      ? row.map((cell) => (typeof cell === 'string' ? pdfSafe(cell) : cell))
      : row,
  ) as RowInput[];

  autoTable(doc, {
    startY: y,
    margin: { top: 20, left: M, right: M, bottom: 20 },
    tableWidth: CONTENT_W,
    head: [head],
    body: safeRows,
    theme: 'grid',
    styles: {
      font: 'helvetica',
      fontSize: 6.8,
      cellPadding: 1.7,
      textColor: INK,
      lineColor: BORDER,
      lineWidth: 0.1,
      valign: 'middle',
    },
    headStyles: {
      fillColor: HEAD_LIGHT,
      textColor: GREEN,
      fontStyle: 'bold',
      fontSize: 6.4,
      lineColor: BORDER,
      lineWidth: 0.1,
    },
    alternateRowStyles: { fillColor: LIGHT },
    columnStyles: {
      0: { cellWidth: 82, fontStyle: 'bold' },
      1: { cellWidth: 32, halign: 'right' },
      2: { cellWidth: 32, halign: 'right' },
      3: { cellWidth: 36, halign: 'right' },
    },
    rowPageBreak: 'avoid',
    didDrawPage: () => drawRunningHeader(doc, data),
  });

  return ((doc as AutoTableDoc).lastAutoTable?.finalY ?? y) + 5;
}

function drawMeetingStatistics(doc: jsPDF, data: RacecardPdfData, y: number): number {
  const stats = data.meeting_stats;
  if (!stats) return y;
  const jockeys = stats.top_jockeys ?? [];
  const hot = stats.whos_hot ?? [];
  const trainers = stats.top_trainers ?? [];
  if (jockeys.length === 0 && hot.length === 0 && trainers.length === 0) return y;

  if (y + 28 > BODY_BOTTOM) {
    doc.addPage();
    drawRunningHeader(doc, data);
    y = 22;
  }

  y = drawSectionTitle(doc, y, 'Meeting Statistics', 'Computaform SA/UK');

  if (jockeys.length > 0) {
    y = drawStatTable(
      doc,
      data,
      y,
      'TOP JOCKEYS',
      ['JOCKEY', 'WINS', 'RUNS', 'WIN%'],
      jockeys.slice(0, 8).map((e: PdfEnrichmentStatEntry) => [
        e.name || DASH,
        fmtNum(e.wins ?? null),
        fmtNum(e.runs ?? null),
        fmtPct(e.win_pct ?? null),
      ]),
    );
  }

  if (hot.length > 0) {
    y = drawStatTable(
      doc,
      data,
      y,
      "WHO'S HOT (28D 1ST3%)",
      ['JOCKEY', 'RUNS', 'PLACES', '1ST3%'],
      hot.slice(0, 8).map((e: PdfEnrichmentStatEntry) => [
        e.name || DASH,
        fmtNum(e.runs ?? null),
        fmtNum(e.places ?? null),
        fmtPct(e.first3_pct ?? e.win_pct ?? null),
      ]),
    );
  }

  if (trainers.length > 0) {
    y = drawStatTable(
      doc,
      data,
      y,
      'TOP TRAINERS',
      ['TRAINER', 'WINS', 'RUNS', 'STAKES / WIN%'],
      trainers.slice(0, 8).map((e: PdfEnrichmentStatEntry) => [
        e.name || DASH,
        fmtNum(e.wins ?? null),
        fmtNum(e.runs ?? null),
        e.stakes !== undefined && e.stakes !== null
          ? String(e.stakes)
          : fmtPct(e.win_pct ?? null),
      ]),
    );
  }

  return y + 2;
}

// ------------------------------------------------- Winning Form (published)
function sameHorse(a: string, b: string): boolean {
  return a.trim().toUpperCase() === b.trim().toUpperCase();
}

function drawWfTable(
  doc: jsPDF,
  data: RacecardPdfData,
  y: number,
  subtitle: string,
  head: string[],
  rows: Array<Array<string | number>>,
  widths: number[],
  aligns: Array<'left' | 'center' | 'right'> = [],
): number {
  if (rows.length === 0) return y;
  if (y + 14 > BODY_BOTTOM) {
    doc.addPage();
    drawRunningHeader(doc, data);
    y = 22;
  }
  doc.setFont('helvetica', 'bold');
  doc.setFontSize(7.0);
  doc.setTextColor(...GREEN);
  doc.text(pdfSafe(subtitle), M, y);
  y += 2.4;

  const columnStyles: Record<
    string,
    { cellWidth: number; halign: 'left' | 'center' | 'right'; fontSize: number }
  > = {};
  widths.forEach((width, index) => {
    columnStyles[String(index)] = {
      cellWidth: width,
      halign: aligns[index] ?? 'left',
      fontSize: 6.2,
    };
  });

  autoTable(doc, {
    startY: y,
    margin: { top: 20, left: M, right: M, bottom: 20 },
    tableWidth: CONTENT_W,
    head: [head],
    body: rows.map((row) => row.map((cell) => pdfSafe(cell ?? DASH))),
    theme: 'grid',
    styles: {
      font: 'helvetica',
      fontSize: 6.2,
      cellPadding: 1.35,
      textColor: INK,
      lineColor: BORDER,
      lineWidth: 0.1,
      valign: 'middle',
      overflow: 'linebreak',
    },
    headStyles: {
      fillColor: HEAD_LIGHT,
      textColor: GREEN,
      fontStyle: 'bold',
      fontSize: 5.9,
      lineColor: BORDER,
      lineWidth: 0.1,
    },
    alternateRowStyles: { fillColor: [252, 252, 253] },
    columnStyles,
    rowPageBreak: 'avoid',
    didDrawPage: () => drawRunningHeader(doc, data),
  });
  return ((doc as AutoTableDoc).lastAutoTable?.finalY ?? y) + 4;
}

/**
 * Published Winning Form legacies (tips, money horses, who's hot, trainer/
 * jockey strike rates). Kept strictly in its own attributed section: these are
 * publisher picks and figures, never blended into the model's EDGE / WIN% columns.
 */
function drawExotics(doc: jsPDF, data: RacecardPdfData, y: number): number {
  const exotics = (data.exotics ?? []).filter((p) => p && p.pool);
  if (exotics.length === 0) return y;

  if (y + 22 > BODY_BOTTOM) {
    doc.addPage();
    drawRunningHeader(doc, data);
    y = 22;
  }

  const hasTabRef = exotics.some(
    (p) => Boolean(p.official && Object.keys(p.official).length > 0),
  );
  y = drawSectionTitle(
    doc,
    y,
    'AI Exotics',
    hasTabRef ? 'PDF + AI · TAB reference' : 'Exotics board',
  );

  doc.setFont('helvetica', 'italic');
  doc.setFontSize(6.8);
  doc.setTextColor(...SLATE);
  doc.text(
    pdfSafe(
      'Pool tickets from the exotics board with official TAB leg numbers where published. Separate from the measured model edge.',
    ),
    M,
    y,
  );
  y += 5.5;

  const rows: Array<Array<string | number>> = exotics.map((p) => {
    const legs = (p.legs ?? []).join('-');
    const combos = p.estimated_combinations ? String(p.estimated_combinations) : DASH;
    const div = p.estimated_dividend ? `R${p.estimated_dividend}` : DASH;
    const official = p.official && Object.keys(p.official).length > 0
      ? Object.entries(p.official)
          .map(([race, nums]) => `R${race}:${((nums as unknown[]) ?? []).join(',')}`)
          .join(' | ')
      : '';
    const src = [p.source ? String(p.source).toUpperCase() : '', official]
      .filter(Boolean)
      .join(' · ');
    return [p.pool, legs || DASH, combos, div, src || DASH];
  });

  y = drawWfTable(
    doc,
    data,
    y,
    'POOL TICKETS',
    ['POOL', 'LEGS', 'COMBOS', 'EST DIV', 'SOURCE / TAB REF'],
    rows,
    [42, 28, 20, 22, 70],
    ['left', 'center', 'right', 'right', 'left'],
  );

  return y + 3;
}

function drawWinningForm(doc: jsPDF, data: RacecardPdfData, y: number): number {
  const wf = data.winning_form;
  if (!wf?.available) return y;

  const mt = wf.magic_tips;
  const mh = wf.money_horses;
  const wh = wf.whos_hot;
  const jt = wf.jt_combos;
  const starRaces = mt?.races ?? {};
  const jtRaces = jt?.races ?? {};
  const hasContent = Boolean(
    mt?.top_bet ||
      mt?.value_bet ||
      (mt?.best_bets?.length ?? 0) > 0 ||
      Object.keys(starRaces).length > 0 ||
      (mh?.runners?.length ?? 0) > 0 ||
      (mh?.specialists?.length ?? 0) > 0 ||
      (mh?.important?.length ?? 0) > 0 ||
      (wh?.jockeys?.length ?? 0) > 0 ||
      (wh?.trainers?.length ?? 0) > 0 ||
      Object.keys(jtRaces).length > 0,
  );
  if (!hasContent) return y;

  if (y + 22 > BODY_BOTTOM) {
    doc.addPage();
    drawRunningHeader(doc, data);
    y = 22;
  }

  const asOf = sastDateTime(wf.as_of);
  const kicker = `Winning Form ${DOT} as of ${asOf}${wf.stale ? ` ${DOT} stale cache` : ''}`;
  y = drawSectionTitle(doc, y, 'Winning Form (published)', kicker);

  doc.setFont('helvetica', 'italic');
  doc.setFontSize(6.8);
  doc.setTextColor(...SLATE);
  doc.text(
    pdfSafe(
      'Published tips and strike rates, separate from the measured model edge columns. No publisher tip is treated as a measured edge.',
    ),
    M,
    y,
  );
  y += 5.5;

  const isReserveJockey = (jockey: string | null | undefined): boolean =>
    /^\*?\s*reserve\b/i.test(String(jockey ?? '').trim());

  const findJockey = (race: number, horse: string, number: number): string => {
    const picks = starRaces[String(race)] ?? [];
    const match = picks.find(
      (p) => sameHorse(p.horse, horse) || p.number === number,
    );
    return match?.jockey && !isReserveJockey(match.jockey) ? match.jockey : DASH;
  };

  // 1) Top Bet / Value Bet / Best Bets
  const headlineRows: Array<Array<string | number>> = [];
  const addPick = (tag: string, pick: { race: number; horse: string; number: number; note?: string | null }) => {
    if (!pick?.horse) return;
    const jockey = findJockey(pick.race, pick.horse, pick.number);
    const detail = [pick.note, jockey !== DASH ? jockey : null].filter(Boolean).join(' / ');
    headlineRows.push([
      tag,
      pick.race,
      pick.horse,
      pick.number,
      detail || DASH,
    ]);
  };
  if (mt?.top_bet) addPick('TOP BET', mt.top_bet);
  if (mt?.value_bet) addPick('VALUE BET', mt.value_bet);
  for (const pick of mt?.best_bets ?? []) addPick('BEST BET', pick);

  y = drawWfTable(
    doc,
    data,
    y,
    'TOP BET / VALUE BET / BEST BETS',
    ['PICK', 'RACE', 'HORSE', 'NO', 'NOTE / JOCKEY'],
    headlineRows,
    [30, 16, 58, 12, 66],
    ['left', 'center', 'left', 'center', 'left'],
  );

  // 2) Magic Tips: per-race star picks with horse names, numbers and jockeys
  const starRows: Array<Array<string | number>> = [];
  for (const raceKey of Object.keys(starRaces).sort((a, b) => Number(a) - Number(b))) {
    for (const pick of starRaces[raceKey] ?? []) {
      if (isReserveJockey(pick.jockey)) continue;
      starRows.push([
        raceKey,
        pick.stars != null ? `${pick.stars}/5` : DASH,
        pick.horse,
        pick.number,
        pick.jockey || DASH,
      ]);
    }
  }
  y = drawWfTable(
    doc,
    data,
    y,
    'MAGIC TIPS - PER-RACE PICKS',
    ['RACE', 'STARS', 'HORSE', 'NO', 'JOCKEY'],
    starRows,
    [14, 20, 88, 14, 46],
    ['center', 'center', 'left', 'center', 'left'],
  );

  // 3) Money Horses: backed/beaten comments
  const moneyRows: Array<Array<string | number>> = (mh?.runners ?? [])
    .filter((runner) => !isReserveJockey(runner.jockey))
    .map((runner) => [
    runner.race,
    runner.horse,
    runner.number,
    runner.backing || DASH,
    runner.finish || DASH,
    runner.comment || DASH,
    runner.jockey || DASH,
  ]);
  y = drawWfTable(
    doc,
    data,
    y,
    'MONEY HORSES - PUBLISHED COMMENTS',
    ['RACE', 'HORSE', 'NO', 'BACKING', 'FIN', 'COMMENT', 'JOCKEY'],
    moneyRows,
    [10, 34, 8, 26, 8, 66, 30],
    ['center', 'left', 'center', 'left', 'center', 'left', 'left'],
  );

  // 4) Specialists / Important Changes
  const listRows: Array<Array<string | number>> = [];
  for (const entry of mh?.specialists ?? []) {
    listRows.push([entry.race, entry.horse, entry.number, 'Specialist', entry.note ?? entry.comment ?? DASH]);
  }
  for (const entry of mh?.important ?? []) {
    listRows.push([entry.race, entry.horse, entry.number, 'Important', entry.note ?? entry.comment ?? DASH]);
  }
  y = drawWfTable(
    doc,
    data,
    y,
    'SPECIALISTS / IMPORTANT CHANGES',
    ['RACE', 'HORSE', 'NO', 'LIST', 'NOTE'],
    listRows,
    [10, 40, 8, 28, 96],
    ['center', 'left', 'center', 'left', 'left'],
  );

  // 5) Who's Hot: jockey and trainer strike-rate tables
  const hotRow = (entry: {
    name: string;
    hot?: number | null;
    last30?: { runs?: number | null; wins?: number | null; win_pct?: number | null };
    season?: { win_pct?: number | null };
  }): Array<string | number> => [
    entry.name,
    fmtNum(entry.hot ?? null),
    fmtNum(entry.last30?.runs ?? null),
    fmtNum(entry.last30?.wins ?? null),
    fmtPct(entry.season?.win_pct ?? entry.last30?.win_pct ?? null),
  ];
  y = drawWfTable(
    doc,
    data,
    y,
    "WHO'S HOT - JOCKEYS (TOP 8)",
    ['JOCKEY', 'HOT', '30D RUNS', '30D WINS', 'SEASON WIN%'],
    (wh?.jockeys ?? []).slice(0, 8).map(hotRow),
    [64, 18, 30, 30, 40],
    ['left', 'right', 'right', 'right', 'right'],
  );
  y = drawWfTable(
    doc,
    data,
    y,
    "WHO'S HOT - TRAINERS (TOP 8)",
    ['TRAINER', 'HOT', '30D RUNS', '30D WINS', 'SEASON WIN%'],
    (wh?.trainers ?? []).slice(0, 8).map(hotRow),
    [64, 18, 30, 30, 40],
    ['left', 'right', 'right', 'right', 'right'],
  );

  // 6) Trainer/Jockey combinations (strike rates per race)
  const jtRows: Array<Array<string | number>> = [];
  for (const raceKey of Object.keys(jtRaces).sort((a, b) => Number(a) - Number(b))) {
    for (const combo of jtRaces[raceKey] ?? []) {
      const jockey = String(combo.jockey ?? '').trim();
      if (!jockey || isReserveJockey(jockey)) continue;
      jtRows.push([
        raceKey,
        combo.trainer,
        combo.jockey,
        fmtNum(combo.runs ?? null),
        fmtNum(combo.wins ?? null),
        fmtPct(combo.win_pct ?? null),
        fmtPct(combo.place_pct ?? null),
      ]);
    }
  }
  y = drawWfTable(
    doc,
    data,
    y,
    'TRAINER / JOCKEY COMBINATIONS',
    ['RACE', 'TRAINER', 'JOCKEY', 'RUNS', 'WINS', 'WIN%', 'PLC%'],
    jtRows,
    [10, 46, 38, 22, 22, 22, 22],
    ['center', 'left', 'left', 'right', 'right', 'right', 'right'],
  );

  return y + 3;
}

// ---------------------------------------------------------------- builders
/**
 * Build the PDF Picks card. Returns the jsPDF document so callers can either
 * save it directly or hand the blob to the share sheet.
 */
export function buildRacecardPdf(
  data: RacecardPdfData,
  options?: { logoDataUrl?: string | null },
): jsPDF {
  const doc = new jsPDF({ unit: 'mm', format: 'a4', orientation: 'portrait' }) as AutoTableDoc;

  doc.setProperties({
    title: `Strike Tips PDF Picks ${DOT} ${data.track} ${DOT} ${data.race_day}`,
    subject: `${editionLabel(data.edition)} racecard`,
    author: 'Strike Tips HUD',
    creator: 'Strike Tips HUD',
    keywords: 'horse racing, value, form, pdf picks, strike tips',
  });

  let y = drawBanner(doc, data, options?.logoDataUrl);
  y = drawKpiCard(doc, data, y);
  y = drawSectionTitle(
    doc,
    y + 2,
    'Meeting Overview',
    `${data.summaryRows.length} race${data.summaryRows.length === 1 ? '' : 's'} analysed`,
  );

  const overviewBody: RowInput[] =
    data.summaryRows.length > 0
      ? data.summaryRows.map((r) =>
          safeCells([
            String(r.race),
            r.top_pick || DASH,
            r.value_danger || DASH,
            r.exotic_play || DASH,
            fmtTopSpeedCf(r),
            r.angle || DASH,
            fmtPct(r.edge_pct, true),
            fmtProb(r.probability),
          ]),
        )
      : [
          [
            {
              content: 'No races published for this meeting yet.',
              colSpan: 8,
              styles: { halign: 'center' as const, textColor: SLATE, fontStyle: 'italic' as const },
            },
          ],
        ];

  autoTable(doc, {
    startY: y,
    margin: { top: 20, left: M, right: M, bottom: 20 },
    tableWidth: CONTENT_W,
    head: [['RACE', 'TOP SELECTION', 'VALUE DANGER', 'EXOTIC PLAY', 'TOP SPEED / CF', 'ANGLE', 'EDGE', 'TOP WIN%']],
    body: overviewBody,
    theme: 'grid',
    styles: {
      font: 'helvetica',
      fontSize: 7.0,
      cellPadding: 2.0,
      textColor: INK,
      lineColor: BORDER,
      lineWidth: 0.1,
      valign: 'middle',
      overflow: 'linebreak',
    },
    headStyles: {
      fillColor: GREEN,
      textColor: WHITE,
      fontStyle: 'bold',
      fontSize: 6.8,
      cellPadding: { top: 2.5, bottom: 2.5, left: 1.8, right: 1.8 },
    },
    alternateRowStyles: { fillColor: LIGHT },
    columnStyles: {
      0: { cellWidth: 11, halign: 'center', fontStyle: 'bold' },
      1: { cellWidth: 29 },
      2: { cellWidth: 25 },
      3: { cellWidth: 24 },
      4: { cellWidth: 28, fontSize: 6.4 },
      5: { cellWidth: 35 },
      6: { cellWidth: 14, halign: 'right' },
      7: { cellWidth: 16, halign: 'right' },
    },
    didParseCell: (hook) => {
      if (hook.section !== 'body' || hook.column.index !== 6) return;
      const raw = String(hook.cell.raw ?? '');
      if (raw === DASH) {
        hook.cell.styles.textColor = SLATE;
        return;
      }
      const value = Number.parseFloat(raw);
      hook.cell.styles.textColor = Number.isFinite(value) && value < 0 ? NEG : POS;
      hook.cell.styles.fontStyle = 'bold';
    },
    didDrawPage: () => drawRunningHeader(doc, data),
  });

  y = (doc.lastAutoTable?.finalY ?? y) + 10;

  // ---------------------------------------------------------- runner detail
  const races = [...new Set(data.runnerRows.map((r) => r.race_no))].sort((a, b) => a - b);

  if (races.length > 0) {
    if (y + 26 > BODY_BOTTOM) {
      doc.addPage();
      y = 22;
    }
    y = drawSectionTitle(doc, y, 'Runner Detail', 'one table per race');

    for (const raceNo of races) {
      const rows = data.runnerRows.filter((r) => r.race_no === raceNo);

      // Keep a short race on one page: a single orphaned runner on the next
      // page reads as a printing error. Big fields (9+) may split, but only
      // with at least three rows following the header on the fresh page.
      const estimatedTable = 10 + rows.length * 7;
      const fitsFreshPage = estimatedTable <= BODY_BOTTOM - 22;
      const needed = fitsFreshPage ? estimatedTable : 10 + 3 * 7;
      if (y + needed > BODY_BOTTOM) {
        doc.addPage();
        drawRunningHeader(doc, data);
        y = 22;
      }

      doc.setFillColor(...GREEN);
      doc.roundedRect(M, y, CONTENT_W, 7, 1.5, 1.5, 'F');
      doc.setFont('helvetica', 'bold');
      doc.setFontSize(8);
      doc.setTextColor(...WHITE);
      doc.text(`RACE ${raceNo}`, M + 4, y + 4.8);
      doc.setFont('helvetica', 'normal');
      doc.setFontSize(7);
      doc.setTextColor(196, 214, 205);
      // A non-runner is not a runner: counting it would misstate the field.
      const active = rows.filter((r) => !r.non_runner).length;
      const scratched = rows.length - active;
      doc.text(
        `${active} runner${active === 1 ? '' : 's'}${
          scratched > 0 ? ` · ${scratched} non-runner${scratched === 1 ? '' : 's'}` : ''
        }`,
        PAGE_W - M - 4,
        y + 4.8,
        { align: 'right' },
      );

      y += 7;

      autoTable(doc, {
        startY: y,
        margin: { top: 20, left: M, right: M, bottom: 20 },
        tableWidth: CONTENT_W,
        head: [['DRAW', 'RUNNER', 'JOCKEY / TRAINER', 'J/T WIN%', 'PRICE', 'SP / CF', 'DAYS', 'FORM', 'VERDICT']],
        body: rows.map((r) =>
          safeCells([
            fmtNum(r.draw),
            `${r.horse || DASH}${r.non_runner ? ' (NR)' : ''}`,
            r.jockey_trainer || DASH,
            fmtRunnerJtWinPct(r),
            fmtOdds(r.odds),
            fmtRunnerSpCf(r),
            fmtDays(r.days_since_run),
            // Plain English first, published code in brackets for audit. The raw
            // squashed code ("3121/30") stays on the dashboard.
            r.form_plain || 'Not published',
            r.verdict || DASH,
          ]),
        ),
        theme: 'grid',
        styles: {
          font: 'helvetica',
          fontSize: 6.9,
          cellPadding: 1.8,
          textColor: INK,
          lineColor: BORDER,
          lineWidth: 0.1,
          valign: 'middle',
          overflow: 'linebreak',
        },
        headStyles: {
          fillColor: HEAD_LIGHT,
          textColor: GREEN,
          fontStyle: 'bold',
          fontSize: 6.3,
          cellPadding: { top: 1.8, bottom: 1.8, left: 0.9, right: 0.9 },
          lineColor: BORDER,
          lineWidth: 0.1,
        },
        alternateRowStyles: { fillColor: [252, 252, 253] },
        columnStyles: {
          0: { cellWidth: 12, halign: 'center' },
          1: { cellWidth: 32, fontStyle: 'bold' },
          2: { cellWidth: 28 },
          3: { cellWidth: 18, halign: 'right', fontSize: 6.3 },
          4: { cellWidth: 12, halign: 'right' },
          5: { cellWidth: 16, halign: 'right' },
          6: { cellWidth: 10, halign: 'right', textColor: SLATE },
          7: { cellWidth: 29, fontSize: 6.0, textColor: SLATE },
          8: { cellWidth: 25 },
        },
        didParseCell: (hook) => {
          if (hook.section !== 'body' || hook.column.index !== 1) return;
          if (/ \(NR\)$/.test(String(hook.cell.raw ?? ''))) {
            hook.cell.styles.textColor = SLATE;
          }
        },
        rowPageBreak: 'avoid',
        didDrawPage: () => drawRunningHeader(doc, data),
      });

      y = (doc.lastAutoTable?.finalY ?? y) + 4;
      y = drawRunnerProfile(doc, data, rows, y);
      y = drawFormNotes(doc, data, rows, y);
      y = drawCollateralFormlines(doc, data, raceNo, y);
      y += 4;
    }
  }

  // ------------------------------------------- AI Exotics (separate board)
  y = drawExotics(doc, data, y);

  // ------------------------------------------- Winning Form (separate source)
  y = drawWinningForm(doc, data, y);

  // --------------------------------------------------- meeting statistics
  y = drawMeetingStatistics(doc, data, y);

  // ------------------------------------------------------------- evidence
  const evidenceLines = data.evidence.filter((e) => e.source);
  if (evidenceLines.length > 0 || (data.notes && data.notes.length > 0)) {
    if (y + 24 > BODY_BOTTOM) {
      doc.addPage();
      y = 22;
    }

    y = drawSectionTitle(doc, y, 'Evidence', 'every figure above is traceable');

    doc.setDrawColor(...BORDER);
    doc.setLineWidth(0.2);
    doc.line(M, y - 1.5, PAGE_W - M, y - 1.5);

    doc.setFont('helvetica', 'normal');
    doc.setFontSize(7);

    for (const ev of evidenceLines) {
      const id = ev.form_insight_id ? ` (${ev.form_insight_id})` : '';
      const line = pdfSafe(
        `${ev.source}${id} ${DOT} as of ${sastDate(ev.as_of)}`,
      );
      const wrapped = doc.splitTextToSize(line, CONTENT_W - 4);
      if (y + wrapped.length * 3.4 > BODY_BOTTOM) {
        doc.addPage();
        drawRunningHeader(doc, data);
        y = 22;
        doc.setFont('helvetica', 'normal');
        doc.setFontSize(7);
      }
      doc.setTextColor(...INK);
      doc.circle(M + 1.2, y + 1.1, 0.5, 'F');
      doc.text(wrapped, M + 4, y + 2);
      y += wrapped.length * 3.4 + 1.6;
    }

    if (data.notes && data.notes.length > 0) {
      y += 1;
      doc.setFont('helvetica', 'italic');
      doc.setTextColor(...SLATE);
      for (const note of data.notes) {
        const wrapped = doc.splitTextToSize(pdfSafe(note), CONTENT_W);
        if (y + wrapped.length * 3.4 > BODY_BOTTOM) {
          doc.addPage();
          drawRunningHeader(doc, data);
          y = 22;
          doc.setFont('helvetica', 'italic');
          doc.setFontSize(7);
          doc.setTextColor(...SLATE);
        }
        doc.text(wrapped, M, y + 2);
        y += wrapped.length * 3.4 + 1.6;
      }
    }
  }

  stampFooters(doc, data);
  return doc;
}

/** "Page X of Y" must be drawn once the page count is final. */
function stampFooters(doc: jsPDF, data: RacecardPdfData): void {
  const total = doc.getNumberOfPages();

  for (let page = 1; page <= total; page += 1) {
    doc.setPage(page);

    doc.setDrawColor(...BORDER);
    doc.setLineWidth(0.25);
    doc.line(M, PAGE_H - 16, PAGE_W - M, PAGE_H - 16);

    doc.setFont('helvetica', 'normal');
    doc.setFontSize(6.8);
    doc.setTextColor(...SLATE);
    doc.text(`Generated by Strike Tips HUD ${DOT} ${data.race_day}`, M, PAGE_H - 11);
    doc.text('Play responsibly 18+', PAGE_W / 2, PAGE_H - 11, { align: 'center' });

    doc.setFont('helvetica', 'bold');
    doc.setTextColor(...INK);
    doc.text(`Page ${page} of ${total}`, PAGE_W - M, PAGE_H - 11, { align: 'right' });
  }
}

// ------------------------------------------------------------- download
export type DownloadOutcome = 'shared' | 'downloaded' | 'cancelled';

/** Render the card to a Blob once — reused by the file-size hint and the save. */
export function racecardBlob(
  data: RacecardPdfData,
  options?: { logoDataUrl?: string | null },
): Blob {
  return buildRacecardPdf(data, options).output('blob');
}

/**
 * Save the card on any device.
 *
 * Default = a normal browser download (Blob URL + <a download>) so the PDF
 * lands in the browser's Downloads and can be opened by Drive, Notes, etc.
 *
 * Pass `preferShare: true` for the explicit Share action: that opens the native
 * share sheet with the PDF attached (WhatsApp / Save to Files / Mail). A user
 * who cancels the share sheet gets `cancelled` — we never follow a cancelled
 * share with a surprise download.
 *
 * Both paths use the same bytes.
 */
export async function downloadRacecardPdf(
  data: RacecardPdfData,
  options?: { filename?: string; preferShare?: boolean; blob?: Blob; logoDataUrl?: string | null },
): Promise<DownloadOutcome> {
  const filename = options?.filename || racecardFilename(data);
  const blob = options?.blob ?? racecardBlob(data, { logoDataUrl: options?.logoDataUrl });
  const preferShare = options?.preferShare === true;

  const nav = typeof navigator !== 'undefined' ? navigator : undefined;

  if (preferShare && nav?.share && typeof File !== 'undefined') {
    try {
      const file = new File([blob], filename, { type: 'application/pdf' });
      if (nav.canShare?.({ files: [file] })) {
        await nav.share({
          files: [file],
          title: `Strike Tips PDF Picks ${DOT} ${data.track}`,
          text: `${editionLabel(data.edition)} ${DOT} ${data.race_day}`,
        });
        return 'shared';
      }
    } catch (err) {
      // A user who closed the share sheet asked for nothing — don't then shove
      // a download at them.
      if (err instanceof DOMException && err.name === 'AbortError') return 'cancelled';
      // Anything else (no files support, OS refusal) falls through to a blob.
    }
  }

  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  anchor.rel = 'noopener';
  anchor.style.display = 'none';
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  // Revoking immediately breaks Safari's download handoff.
  setTimeout(() => URL.revokeObjectURL(url), 60_000);

  return 'downloaded';
}
