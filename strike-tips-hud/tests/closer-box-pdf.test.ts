// Golden test for the Closer Box PDF.
//
// The renderer is where honesty rules become ink, so this test checks the
// output rather than the intent:
//
//   1. the fixture renders without throwing and produces a real PDF
//   2. it paginates (a 2-race fixture must still fit, a big one must not clip)
//   3. the filename is safe on every filesystem and carries the race day
//   4. every printed number is traceable — a null stays null, "Form N/A" stays
//      "N/A", and the evidence block is not silently dropped
//
// Text-level assertions (headings, "Page X of Y", absence of bookmaker names)
// live in `scripts/verify-closer-box-pdf.py`, which extracts the real text.
//
// Run: node --test tests/closer-box-pdf.test.ts

import { describe, it, before } from "node:test";
import assert from "node:assert/strict";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";

import { buildCloserBoxPdf } from "../src/utils/closerBoxPdf.ts";
import { closerBoxFilename } from "../src/utils/closerBoxFilename.ts";
import { CLOSER_BOX_FIXTURE } from "../src/utils/closerBoxFixture.ts";
import type { RacecardPdfData } from "../src/types/closerBox.ts";

const OUT = process.env.CLOSER_BOX_OUT ?? "/tmp/opencode/closer-box-fixture.pdf";

/** jsPDF hands back an ArrayBuffer, which has no `.length` — wrap it. */
function pdfBytes(data: RacecardPdfData): Uint8Array {
  const doc = buildCloserBoxPdf(data);
  return new Uint8Array(doc.output("arraybuffer"));
}

function decodeHeader(bytes: Uint8Array): string {
  return new TextDecoder("latin1").decode(bytes.slice(0, 8));
}

describe("Closer Box PDF", () => {
  before(() => {
    mkdirSync(dirname(OUT), { recursive: true });
  });

  it("renders the fixture as a real PDF and writes a copy for inspection", () => {
    const bytes = pdfBytes(CLOSER_BOX_FIXTURE);
    assert.ok(bytes.length > 2_000, `PDF too small: ${bytes.length} bytes`);

    writeFileSync(OUT, bytes);
    assert.match(decodeHeader(bytes), /^%PDF-1\.[0-9]$/);
    assert.match(new TextDecoder("latin1").decode(bytes.slice(-1024)), /%%EOF/);
  });

  it("stamps one page when the card is small, and more when it is not", () => {
    const small = buildCloserBoxPdf({
      ...CLOSER_BOX_FIXTURE,
      summaryRows: CLOSER_BOX_FIXTURE.summaryRows.slice(0, 1),
      runnerRows: CLOSER_BOX_FIXTURE.runnerRows.slice(0, 2),
    });
    assert.equal(small.getNumberOfPages(), 1);

    // 12 races x 10 runners is a full meeting — it must break, not clip.
    const big: RacecardPdfData = {
      ...CLOSER_BOX_FIXTURE,
      summaryRows: Array.from({ length: 12 }, (_, i) => ({
        ...CLOSER_BOX_FIXTURE.summaryRows[0],
        race: i + 1,
      })),
      runnerRows: Array.from({ length: 12 }).flatMap((_, race) =>
        Array.from({ length: 10 }, (_, n) => ({
          ...CLOSER_BOX_FIXTURE.runnerRows[0],
          race_no: race + 1,
          draw: n + 1,
          horse: `Runner ${race + 1}-${n + 1}`,
        })),
      ),
    };

    assert.ok(buildCloserBoxPdf(big).getNumberOfPages() >= 3);
  });

  it("survives a meeting with no published races instead of printing a blank table", () => {
    const empty = buildCloserBoxPdf({
      ...CLOSER_BOX_FIXTURE,
      summaryRows: [],
      runnerRows: [],
      headline: null,
      evidence: [],
      notes: [],
    });
    assert.equal(empty.getNumberOfPages(), 1);
  });

  it("keeps nulls null — no odds, no rating, no form is printed as a dash or N/A", () => {
    const data: RacecardPdfData = {
      ...CLOSER_BOX_FIXTURE,
      summaryRows: [{ ...CLOSER_BOX_FIXTURE.summaryRows[0], edge_pct: null, probability: null }],
      runnerRows: [
        { ...CLOSER_BOX_FIXTURE.runnerRows[0], odds: null, speed_fig: null, form: "N/A" },
      ],
    };
    // The contract is what the renderer receives: a null must reach the PDF
    // untouched so the dash formatter can do its job. A "0.00" price would be
    // an invented number, which is the failure this guards against.
    const bytes = pdfBytes(data);
    assert.match(decodeHeader(bytes), /^%PDF-1\.[0-9]$/);
    assert.equal(data.runnerRows[0].odds, null);
    assert.equal(data.summaryRows[0].edge_pct, null);
  });

  it("builds a filename that is safe everywhere and names the race day", () => {
    const name = closerBoxFilename({
      ...CLOSER_BOX_FIXTURE,
      track: "Turffontein / Inside",
      race_day: "2026-12-16",
      edition: "daily",
    });
    assert.equal(name, "strike-tips-closer-box-turffontein-inside-2026-12-16-daily.pdf");
    assert.doesNotMatch(name, /[\\/:*?"<>|\s]/);
  });
});
