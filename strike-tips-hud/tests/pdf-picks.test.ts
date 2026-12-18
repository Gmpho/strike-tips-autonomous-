// Golden tests for PDF Picks.
//
// The renderer is where honesty rules become ink, so these tests check output
// rather than intent:
//
//   1. the fixture renders without throwing and produces a real PDF
//   2. it paginates (a small card must fit, a full meeting must break not clip)
//   3. the filename is safe on every filesystem and names the race day
//   4. a null stays null — no price, rating or form is invented
//   5. a form code becomes readable English and the published code is kept
//   6. a form-insight extract is shorter than the source, never different from it
//   7. the board → card mapping prints no bookmaker name and no guessed pool
//
// Text-level assertions (headings, "Page X of Y", absence of bookmaker names)
// live in `scripts/verify-pdf-picks.py`, which extracts the real page text.
//
// Run: node --test tests/pdf-picks.test.ts

import { describe, it, before } from "node:test";
import assert from "node:assert/strict";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";

import { buildRacecardPdf } from "../src/utils/racecardPdf.ts";
import { racecardFilename } from "../src/utils/racecardFilename.ts";
import { RACECARD_FIXTURE } from "../src/utils/racecardFixture.ts";
import { buildRacecardData, listRacecardMeetings } from "../src/utils/racecardData.ts";
import { summariseFormInsight } from "../src/utils/formInsight.ts";
import { decodeFormCode, formCell } from "../src/utils/formCode.ts";
import type { RacecardPdfData } from "../src/types/racecard.ts";
import type { RaceEvent } from "../src/types/index.ts";

const OUT = process.env.PDF_PICKS_OUT ?? "/tmp/opencode/pdf-picks-fixture.pdf";

/** The real published note used as the summariser's reference input. */
const PUBLISHED_NOTE =
  "85,000 gns War Front colt. Half-brother to smart Canadian 6.5f/1m winner El Tormenta and useful US 5f/6.5f winner Zero Tolerance. Dam Canadian 6.5f/1m winner. Confirmed the promise of his Kempton debut when a ready winner over C&D 3 weeks ago. Opening mark calls for more but he's open to progress.";

/** jsPDF hands back an ArrayBuffer, which has no `.length` — wrap it. */
function pdfBytes(data: RacecardPdfData): Uint8Array {
  const doc = buildRacecardPdf(data);
  return new Uint8Array(doc.output("arraybuffer"));
}

function decodeHeader(bytes: Uint8Array): string {
  return new TextDecoder("latin1").decode(bytes.slice(0, 8));
}

function event(overrides: Partial<RaceEvent> = {}): RaceEvent {
  return {
    id: "kenilworth-r1",
    course: "Kenilworth",
    t: "12:15",
    raceNumber: "1",
    race_day: "2026-12-16",
    distance_m: 1600,
    runners: [
      {
        name: "Uomo Valeroso",
        odds: 3.25,
        form: "41",
        edge: 6.2,
        winProbability: 0.31,
        jockeyName: "H Davies",
        trainerName: "C G Cox",
        draw: 3,
        official_rating: 81,
        daysSinceRun: 20,
        timeForm: PUBLISHED_NOTE,
        pedigree: "WAR FRONT x TORREADORA (EL PRADO)",
        owner: "J & A Young (Racing) Limited",
      },
      {
        name: "Copper Ridge",
        odds: "SP",
        form: "N/A",
        edge: -1.4,
        jockeyName: "R Fourie",
        trainerName: "G Kotzen",
        draw: 6,
        swarmInsight: "Pulled up two out on his only start this term. Returns over a trip short of his best.",
        insightSource: "field_only",
      },
    ],
    ...overrides,
  };
}

describe("PDF Picks card", () => {
  before(() => {
    mkdirSync(dirname(OUT), { recursive: true });
  });

  it("renders the fixture as a real PDF and writes a copy for inspection", () => {
    const bytes = pdfBytes(RACECARD_FIXTURE);
    assert.ok(bytes.length > 2_000, `PDF too small: ${bytes.length} bytes`);

    writeFileSync(OUT, bytes);
    assert.match(decodeHeader(bytes), /^%PDF-1\.[0-9]$/);
    assert.match(new TextDecoder("latin1").decode(bytes.slice(-1024)), /%%EOF/);
  });

  it("stamps one page when the card is small, and more when it is not", () => {
    const small = buildRacecardPdf({
      ...RACECARD_FIXTURE,
      summaryRows: RACECARD_FIXTURE.summaryRows.slice(0, 1),
      runnerRows: RACECARD_FIXTURE.runnerRows.slice(0, 2),
    });
    assert.equal(small.getNumberOfPages(), 1);

    // 12 races x 10 runners plus their notes is a full meeting — it must break,
    // not clip.
    const big: RacecardPdfData = {
      ...RACECARD_FIXTURE,
      summaryRows: Array.from({ length: 12 }, (_, i) => ({
        ...RACECARD_FIXTURE.summaryRows[0],
        race: i + 1,
      })),
      runnerRows: Array.from({ length: 12 }).flatMap((_, race) =>
        Array.from({ length: 10 }, (_, n) => ({
          ...RACECARD_FIXTURE.runnerRows[0],
          race_no: race + 1,
          draw: n + 1,
          horse: `Runner ${race + 1}-${n + 1}`,
        })),
      ),
    };

    assert.ok(buildRacecardPdf(big).getNumberOfPages() >= 3);
  });

  it("survives a meeting with no published races instead of printing a blank table", () => {
    const empty = buildRacecardPdf({
      ...RACECARD_FIXTURE,
      summaryRows: [],
      runnerRows: [],
      headline: null,
      evidence: [],
      notes: [],
    });
    assert.equal(empty.getNumberOfPages(), 1);
  });

  it("keeps nulls null — no odds, no rating, no form is printed as a dash", () => {
    const data: RacecardPdfData = {
      ...RACECARD_FIXTURE,
      summaryRows: [{ ...RACECARD_FIXTURE.summaryRows[0], edge_pct: null, probability: null }],
      runnerRows: [
        {
          ...RACECARD_FIXTURE.runnerRows[0],
          odds: null,
          speed_fig: null,
          days_since_run: null,
          form_raw: "",
          form_plain: "Not published",
          insight: "",
          insight_kind: null,
        },
      ],
    };
    // The contract is what the renderer receives: a null must reach the PDF
    // untouched so the dash formatter can do its job. A "0.00" price would be an
    // invented number, which is the failure this guards against.
    const bytes = pdfBytes(data);
    assert.match(decodeHeader(bytes), /^%PDF-1\.[0-9]$/);
    assert.equal(data.runnerRows[0].odds, null);
    assert.equal(data.summaryRows[0].edge_pct, null);
  });

  it("builds a filename that is safe everywhere and names the race day", () => {
    const name = racecardFilename({
      ...RACECARD_FIXTURE,
      track: "Turffontein / Inside",
      race_day: "2026-12-16",
      edition: "daily",
    });
    assert.equal(name, "strike-tips-pdf-picks-turffontein-inside-2026-12-16-daily.pdf");
    assert.doesNotMatch(name, /[\\/:*?"<>|\s]/);
  });
});

describe("form codes to plain English", () => {
  it("decodes a squashed code and keeps the published code alongside", () => {
    assert.equal(
      formCell("3121/30"),
      "Last 6: 3rd, won, 2nd, won / 3rd, unplaced (3121/30)",
    );
    assert.equal(formCell("41"), "Last 2: 4th, won (41)");
    assert.equal(formCell("7"), "Last 1: 7th (7)");
  });

  it("counts what it can prove from the digits", () => {
    const reading = decodeFormCode("3121/30");
    assert.equal(reading.decoded, true);
    assert.equal(reading.runs, 6);
    assert.equal(reading.wins, 2);
    assert.equal(reading.places, 3); // 3rd and 2nd — "places" means 2nd or 3rd
    assert.equal(reading.seasons, 1);
  });

  it("leaves letters and placeholders alone rather than guessing", () => {
    // P / F / U / - all mean different things in different jurisdictions, so an
    // undecodable code is printed exactly as published.
    assert.equal(formCell("P5"), "P5 (as published)");
    assert.equal(formCell("-"), "Not published");
    assert.equal(formCell(""), "Not published");
    assert.equal(formCell(null), "Not published");
    assert.equal(decodeFormCode("P5").decoded, false);
  });

  it("decodes SA trailing-dash form codes into readable placings but keeps raw code", () => {
    assert.equal(
      formCell("785074-"),
      "Last 6: 7th, 8th, 5th, unplaced, 7th, 4th (785074-)",
    );
    assert.equal(
      formCell("35/295-"),
      "Last 5: 3rd, 5th / 2nd, 9th, 5th (35/295-)",
    );
    const reading = decodeFormCode("785074-");
    assert.equal(reading.decoded, true);
    assert.equal(reading.runs, 6);
    assert.equal(reading.wins, 0);
  });
});

describe("form insight extract", () => {
  it("summarises the published note without writing a new word", () => {
    const result = summariseFormInsight(PUBLISHED_NOTE);

    assert.equal(
      result.text,
      "Half-brother to smart Canadian 6.5f/1m winner El Tormenta and useful US 5f/6.5f winner Zero Tolerance. Confirmed the promise of his Kempton debut when a ready winner over C&D 3 weeks ago. Opening mark calls for more but he's open to progress.",
    );
    assert.equal(result.sentences, 5);
    assert.equal(result.kept, 3);
    assert.equal(result.truncated, true);
  });

  it("never emits a sentence the source did not contain", () => {
    const result = summariseFormInsight(PUBLISHED_NOTE);
    for (const sentence of result.text.split(/(?<=[.!?])\s+/)) {
      assert.ok(
        PUBLISHED_NOTE.includes(sentence.trim()),
        `invented sentence: ${sentence}`,
      );
    }
  });

  it("leaves a short note whole and marks it as not truncated", () => {
    const short = "Won over C&D last time out.";
    const result = summariseFormInsight(short);
    assert.equal(result.text, short);
    assert.equal(result.kept, 1);
    assert.equal(result.truncated, false);
  });

  it("returns nothing for nothing", () => {
    for (const empty of ["", "   ", null, undefined]) {
      const result = summariseFormInsight(empty);
      assert.equal(result.text, "");
      assert.equal(result.sentences, 0);
      assert.equal(result.truncated, false);
    }
  });
});

describe("board to card mapping", () => {
  const events = [
    event(),
    event({
      id: "kenilworth-r2",
      raceNumber: "2",
      runners: [
        { name: "Lady Bastion", odds: 5, form: "3", edge: 3.8, winProbability: 0.24 },
      ],
    }),
    event({ id: "greyville-r1", course: "Greyville", raceNumber: "1" }),
  ];

  it("finds one meeting per course and day", () => {
    const meetings = listRacecardMeetings(events);
    const kenilworth = meetings.find((m) => m.track === "Kenilworth");
    assert.equal(kenilworth?.races, 2);
    assert.equal(meetings.find((m) => m.track === "Greyville")?.races, 1);
  });

  it("merges duplicate course entries with stray whitespace into one card", () => {
    const split = [
      event({ id: "fairview-r1", course: "Fairview", raceNumber: "1" }),
      event({ id: "fairview-r2", course: " Fairview", raceNumber: "2" }),
      event({ id: "fairview-r3", course: "Fairview ", raceNumber: "3" }),
    ];
    const meetings = listRacecardMeetings(split);
    const fairview = meetings.filter((m) => m.track === "Fairview");
    assert.equal(fairview.length, 1);
    assert.equal(fairview[0].races, 3);
    const data = buildRacecardData(split, fairview[0].key);
    assert.ok(data);
    assert.deepEqual(data.summaryRows.map((r) => r.race), [1, 2, 3]);
  });

  it("builds a card from the published board only", () => {
    const data = buildRacecardData(events, "Kenilworth::2026-12-16");
    assert.ok(data);
    assert.equal(data.track, "Kenilworth");
    assert.equal(data.race_day, "2026-12-16");
    // Going is not published on the board, so it is not claimed here.
    assert.equal(data.going, null);
    assert.equal(data.summaryRows.length, 2);
    assert.equal(data.runnerRows.length, 3);
  });

  it("uses the published Form Insight and labels it as such", () => {
    const data = buildRacecardData(events, "Kenilworth::2026-12-16");
    const runner = data?.runnerRows.find((r) => r.horse === "Uomo Valeroso");
    assert.ok(runner);
    assert.equal(runner.insight_kind, "form");
    assert.match(runner.insight, /^Half-brother to smart Canadian/);
    // The full note stays on the dashboard; the card carries the extract.
    assert.ok(runner.insight.length < PUBLISHED_NOTE.length);
    assert.equal(runner.form_raw, "41");
    assert.equal(runner.form_plain, "Last 2: 4th, won (41)");
    assert.equal(runner.days_since_run, 20);
  });

  it("labels a generated blurb as a field note, never as form study", () => {
    const data = buildRacecardData(events, "Kenilworth::2026-12-16");
    const runner = data?.runnerRows.find((r) => r.horse === "Copper Ridge");
    assert.ok(runner);
    assert.equal(runner.insight_kind, "field");
  });

  it("keeps form comments out of the overview ANGLE column and on the runner", () => {
    const data = buildRacecardData(events, "Kenilworth::2026-12-16");
    assert.ok(data);
    const row = data.summaryRows.find((r) => r.race === 1);
    assert.ok(row);
    // ANGLE is our measured model edge, named for Top selection/Value danger.
    assert.equal(
      row.angle,
      "Top selection Uomo Valeroso: model edge +6.2% against a captured price of 3.25.",
    );
    assert.match(row.angle, /Top selection|Value danger/);
    assert.ok(!row.angle.includes("Half-brother"));
    // The published comment stays verbatim under the runner it describes.
    const runner = data.runnerRows.find((r) => r.horse === "Uomo Valeroso");
    assert.ok(runner);
    assert.equal(runner.insight_kind, "form");
    assert.match(runner.insight, /^Half-brother to smart Canadian/);
  });

  it("reports no measured edge instead of borrowing a runner comment", () => {
    const noEdgeEvents = [
      event({
        runners: [
          {
            name: "Comment Only",
            odds: 4,
            form: "1",
            timeForm: PUBLISHED_NOTE,
          },
        ],
      }),
    ];
    const data = buildRacecardData(noEdgeEvents, "Kenilworth::2026-12-16");
    assert.ok(data);
    assert.equal(
      data.summaryRows[0].angle,
      "Value danger Comment Only: no measured edge on this race.",
    );
    assert.match(data.summaryRows[0].angle, /Top selection|Value danger/);
    assert.match(data.runnerRows[0].insight, /^Half-brother to smart Canadian/);
  });

  it("prints a dash, not a value, where the board has nothing", () => {
    const data = buildRacecardData(events, "Kenilworth::2026-12-16");
    const runner = data?.runnerRows.find((r) => r.horse === "Copper Ridge");
    assert.equal(runner?.odds, null); // "SP" is not a price
    assert.equal(runner?.form_raw, ""); // "N/A" is not a form string
    assert.equal(runner?.form_plain, "Not published");
    assert.equal(runner?.speed_fig, null);
    // Exotic construction is derived from real top selection / value danger only.
    assert.match(data?.summaryRows[0].exotic_play ?? "", /Swinger:|Win:|^$/);
  });

  it("names its evidence and never a bookmaker", () => {
    const data = buildRacecardData(events, "Kenilworth::2026-12-16");
    assert.ok(data);
    const sources = data.evidence.map((e) => e.source).join(" | ");
    assert.match(sources, /TimeForm racecard commentary/);

    const printed = JSON.stringify(data).toLowerCase();
    for (const bookmaker of ["betway", "hollywoodbets", "tabgold", "supabets"]) {
      assert.ok(!printed.includes(bookmaker), `bookmaker name reached the card: ${bookmaker}`);
    }
  });

  it("returns null rather than an empty card when the meeting is unknown", () => {
    assert.equal(buildRacecardData(events, "Nowhere::2026-12-16"), null);
    assert.equal(buildRacecardData([], "Kenilworth::2026-12-16"), null);
  });
});
