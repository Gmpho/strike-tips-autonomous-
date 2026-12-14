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
import { editionLabel, insightLabel, type RacecardPdfData, type RacecardRunnerRow } from '../types/racecard.ts';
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

// ---------------------------------------------------------------- drawing
function drawBanner(doc: jsPDF, data: RacecardPdfData): number {
  const y = M;
  const h = 36;

  doc.setFillColor(...INK);
  doc.roundedRect(M, y, CONTENT_W, h, 3, 3, 'F');

  // gold rule down the left edge of the banner
  doc.setFillColor(...GOLD);
  doc.rect(M, y + 4, 1.6, h - 8, 'F');

  doc.setFont('helvetica', 'bold');
  doc.setFontSize(7.5);
  doc.setTextColor(...GOLD);
  doc.text('STRIKE TIPS', M + 7, y + 10);

  doc.setFontSize(7.5);
  doc.setTextColor(150, 160, 172);
  doc.text(BETA_TAG, M + 7 + doc.getTextWidth('STRIKE TIPS') + 4, y + 10);

  doc.setFontSize(21);
  doc.setTextColor(...WHITE);
  doc.text(String(data.track || DASH), M + 7, y + 21);

  const meta: string[] = [data.race_day];
  if (data.going) meta.push(`Going ${data.going}`);
  meta.push(editionLabel(data.edition));
  doc.setFont('helvetica', 'normal');
  doc.setFontSize(8.5);
  doc.setTextColor(178, 188, 200);
  doc.text(meta.join(`  ${DOT}  `), M + 7, y + 28.5);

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
  const cells: Array<{ label: string; value: string; sub: string }> = [
    {
      label: 'NAP',
      value: headline.nap || row?.top_pick || DASH,
      sub: headline.race_label || (row ? `Race ${row.race}` : 'No race published'),
    },
    {
      label: 'NEXT BEST',
      value: headline.next_best || row?.value_danger || DASH,
      sub: row && row.edge_pct !== null ? `Edge ${fmtPct(row.edge_pct, true)}` : 'Edge not measured',
    },
    {
      label: 'BEST EXOTIC',
      value: headline.best_exotic || row?.exotic_play || DASH,
      sub: 'Pool construction',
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
    doc.text(cell.label, x, y + 10.5);

    doc.setFontSize(12);
    doc.setTextColor(...INK);
    doc.text(doc.splitTextToSize(cell.value, colW - 6)[0] ?? DASH, x, y + 18.5);

    doc.setFont('helvetica', 'normal');
    doc.setFontSize(6.8);
    doc.setTextColor(...SLATE);
    doc.text(cell.sub, x, y + 24.5);
  });

  let ny = y + h + 8;

  if (data.headline?.note) {
    doc.setFont('helvetica', 'italic');
    doc.setFontSize(7.5);
    doc.setTextColor(...SLATE);
    const note = doc.splitTextToSize(data.headline.note, CONTENT_W);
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
  doc.text(title, M + 5, y);

  if (kicker) {
    doc.setFont('helvetica', 'normal');
    doc.setFontSize(7.5);
    doc.setTextColor(...SLATE);
    doc.text(kicker, PAGE_W - M, y, { align: 'right' });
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
  doc.text(`${data.track} ${DOT} ${data.race_day}`, PAGE_W - M, 7.8, { align: 'right' });
}

// ------------------------------------------------------------- form notes
/** Notes shown per race before the panel says "the rest is on the dashboard". */
const MAX_NOTES_PER_RACE = 12;

/** Wrap one runner's extract to the note column width. */
function noteBodyLines(doc: jsPDF, note: RacecardRunnerRow): string[] {
  doc.setFont('helvetica', 'normal');
  doc.setFontSize(7);
  return doc.splitTextToSize(String(note.insight ?? '').trim(), CONTENT_W - 10) as string[];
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
    'verbatim extract · full note on the dashboard',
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

    doc.setFont('helvetica', 'bold');
    doc.setFontSize(7.4);
    doc.setTextColor(...INK);
    const draw = note.draw === null ? '' : `${note.draw}. `;
    const name = `${draw}${note.horse || DASH}`;
    doc.text(name, M + 4, y);

    doc.setFont('helvetica', 'bold');
    doc.setFontSize(6.2);
    doc.setTextColor(...GOLD);
    doc.text(
      ` ${DOT} ${insightLabel(note.insight_kind)}`,
      M + 5 + doc.getTextWidth(name) + 1.2,
      y,
    );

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
      `${hidden} further runner note${hidden === 1 ? '' : 's'} for this race are on the dashboard.`,
      M + 4,
      y + 1,
    );
    y += 3.4;
  }

  return y;
}

// ---------------------------------------------------------------- builders
/**
 * Build the PDF Picks card. Returns the jsPDF document so callers can either
 * save it directly or hand the blob to the share sheet.
 */
export function buildRacecardPdf(data: RacecardPdfData): jsPDF {
  const doc = new jsPDF({ unit: 'mm', format: 'a4', orientation: 'portrait' }) as AutoTableDoc;

  doc.setProperties({
    title: `Strike Tips PDF Picks ${DOT} ${data.track} ${DOT} ${data.race_day}`,
    subject: `${editionLabel(data.edition)} racecard`,
    author: 'Strike Tips HUD',
    creator: 'Strike Tips HUD',
    keywords: 'horse racing, value, form, pdf picks, strike tips',
  });

  let y = drawBanner(doc, data);
  y = drawKpiCard(doc, data, y);
  y = drawSectionTitle(
    doc,
    y + 2,
    'Meeting Overview',
    `${data.summaryRows.length} race${data.summaryRows.length === 1 ? '' : 's'} analysed`,
  );

  const overviewBody: RowInput[] =
    data.summaryRows.length > 0
      ? data.summaryRows.map((r) => [
          String(r.race),
          r.top_pick || DASH,
          r.value_danger || DASH,
          r.exotic_play || DASH,
          r.angle || DASH,
          fmtPct(r.edge_pct, true),
          fmtProb(r.probability),
        ])
      : [
          [
            {
              content: 'No races published for this meeting yet.',
              colSpan: 7,
              styles: { halign: 'center' as const, textColor: SLATE, fontStyle: 'italic' as const },
            },
          ],
        ];

  autoTable(doc, {
    startY: y,
    margin: { top: 20, left: M, right: M, bottom: 20 },
    tableWidth: CONTENT_W,
    head: [['RACE', 'TOP SELECTION', 'VALUE DANGER', 'EXOTIC PLAY', 'ANGLE', 'EDGE', 'WIN%']],
    body: overviewBody,
    theme: 'grid',
    styles: {
      font: 'helvetica',
      fontSize: 7.2,
      cellPadding: 2.2,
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
      fontSize: 7,
      cellPadding: { top: 2.6, bottom: 2.6, left: 2, right: 2 },
    },
    alternateRowStyles: { fillColor: LIGHT },
    columnStyles: {
      0: { cellWidth: 14, halign: 'center', fontStyle: 'bold' },
      1: { cellWidth: 38 },
      2: { cellWidth: 30 },
      3: { cellWidth: 30 },
      4: { cellWidth: 44 },
      5: { cellWidth: 13, halign: 'right' },
      6: { cellWidth: 13, halign: 'right' },
    },
    didParseCell: (hook) => {
      if (hook.section !== 'body' || hook.column.index !== 5) return;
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
      // page reads as a printing error. Big fields (9+) are allowed to split.
      const estimate = 8 + Math.min(rows.length, 8) * 7;
      if (y + estimate > BODY_BOTTOM) {
        doc.addPage();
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
      doc.text(
        `${rows.length} runner${rows.length === 1 ? '' : 's'}`,
        PAGE_W - M - 4,
        y + 4.8,
        { align: 'right' },
      );

      y += 7;

      autoTable(doc, {
        startY: y,
        margin: { top: 20, left: M, right: M, bottom: 20 },
        tableWidth: CONTENT_W,
        head: [['DRAW', 'RUNNER', 'JOCKEY / TRAINER', 'PRICE', 'RATING', 'DAYS', 'FORM', 'VERDICT']],
        body: rows.map((r) => [
          fmtNum(r.draw),
          r.horse || DASH,
          r.jockey_trainer || DASH,
          fmtOdds(r.odds),
          fmtNum(r.speed_fig),
          fmtDays(r.days_since_run),
          // Plain English first, published code in brackets for audit. The raw
          // squashed code ("3121/30") stays on the dashboard.
          r.form_plain || 'Not published',
          r.verdict || DASH,
        ]),
        theme: 'grid',
        styles: {
          font: 'helvetica',
          fontSize: 7.2,
          cellPadding: 2,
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
          fontSize: 6.6,
          lineColor: BORDER,
          lineWidth: 0.1,
        },
        alternateRowStyles: { fillColor: [252, 252, 253] },
        columnStyles: {
          0: { cellWidth: 13, halign: 'center' },
          1: { cellWidth: 36, fontStyle: 'bold' },
          2: { cellWidth: 32 },
          3: { cellWidth: 13, halign: 'right' },
          4: { cellWidth: 15, halign: 'right' },
          5: { cellWidth: 11, halign: 'right', textColor: SLATE },
          6: { cellWidth: 33, fontSize: 6.2, textColor: SLATE },
          7: { cellWidth: 29 },
        },
        rowPageBreak: 'avoid',
        didDrawPage: () => drawRunningHeader(doc, data),
      });

      y = (doc.lastAutoTable?.finalY ?? y) + 4;
      y = drawFormNotes(doc, data, rows, y);
      y += 4;
    }
  }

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
      const line = `${ev.source}${id} ${DOT} as of ${sastDate(ev.as_of)}`;
      const wrapped = doc.splitTextToSize(line, CONTENT_W - 4);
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
        const wrapped = doc.splitTextToSize(note, CONTENT_W);
        if (y + wrapped.length * 3.4 > BODY_BOTTOM) {
          doc.addPage();
          y = 22;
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
export function racecardBlob(data: RacecardPdfData): Blob {
  return buildRacecardPdf(data).output('blob');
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
  options?: { filename?: string; preferShare?: boolean; blob?: Blob },
): Promise<DownloadOutcome> {
  const filename = options?.filename || racecardFilename(data);
  const blob = options?.blob ?? racecardBlob(data);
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
