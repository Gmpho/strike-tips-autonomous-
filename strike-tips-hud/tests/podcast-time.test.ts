// Podcast clock helpers: episode air stamps and per-turn timestamps.
// Run: node --test tests/podcast-time.test.ts
import { describe, it } from "node:test";
import assert from "node:assert/strict";

import {
  episodeDayStamp,
  episodeStamp,
  estimateSpeechSeconds,
  formatClock,
  totalRuntime,
  turnStamps,
} from "../src/lib/podcast-time.ts";

describe("formatClock", () => {
  it("formats minutes and seconds", () => {
    assert.equal(formatClock(0), "0:00");
    assert.equal(formatClock(83), "1:23");
    assert.equal(formatClock(59.6), "1:00");
  });

  it("adds hours only when needed", () => {
    assert.equal(formatClock(3725), "1:02:05");
    assert.equal(formatClock(3599), "59:59");
  });

  it("never shows a negative or NaN clock", () => {
    assert.equal(formatClock(-5), "0:00");
    assert.equal(formatClock(Number.NaN), "0:00");
  });
});

describe("turnStamps", () => {
  const texts = ["a".repeat(29), "b".repeat(58), "c".repeat(145)];

  it("accumulates estimated lengths in order", () => {
    const stamps = turnStamps(texts);
    assert.equal(stamps.length, 3);
    assert.equal(stamps[0].start, 0);
    // 29 chars at 14.5 chars/s = 2s exactly.
    assert.equal(stamps[1].start, 2);
    assert.equal(stamps[2].start, 6);
    assert.ok(stamps.every((s) => s.approximate), "estimates are flagged");
  });

  it("uses a measured duration when the turn has played", () => {
    const stamps = turnStamps(texts, { 0: 10 });
    assert.equal(stamps[0].approximate, false);
    assert.equal(stamps[0].duration, 10);
    assert.equal(stamps[1].start, 10);
    assert.equal(stamps[1].approximate, true);
  });

  it("ignores a zero or bogus measurement", () => {
    const stamps = turnStamps(texts, { 0: 0, 1: Number.NaN });
    assert.ok(stamps[0].approximate);
    assert.ok(stamps[1].approximate);
  });

  it("returns nothing for an empty script", () => {
    assert.deepEqual(turnStamps([]), []);
    assert.equal(totalRuntime([]), 0);
  });
});

describe("estimateSpeechSeconds", () => {
  it("is proportional to the line and never zero for real text", () => {
    assert.equal(estimateSpeechSeconds(""), 0);
    assert.ok(estimateSpeechSeconds("Hi") >= 1);
    assert.ok(estimateSpeechSeconds("x".repeat(290)) > estimateSpeechSeconds("x".repeat(145)));
  });
});

describe("episodeStamp", () => {
  it("renders a UTC createdAt in SAST with the calendar date", () => {
    assert.equal(
      episodeStamp("2026-12-07T08:14:51.202873+00:00"),
      "MON 7 DEC · 10:14 SAST",
    );
  });

  it("rolls the date over when SAST is already the next day", () => {
    assert.equal(
      episodeStamp("2026-12-06T23:30:00Z"),
      "MON 7 DEC · 01:30 SAST",
    );
  });

  it("falls back to the autonomous date when createdAt is missing", () => {
    assert.equal(episodeStamp(null, "2026-12-06"), "SUN 6 DEC");
    assert.equal(episodeStamp(undefined, "2026-12-07"), "MON 7 DEC");
  });

  it("never invents a date", () => {
    assert.equal(episodeStamp(null, null), "");
    assert.equal(episodeStamp("12:22 PM", null), "");
    assert.equal(episodeStamp("not-a-date", "nope"), "");
  });
});

describe("episodeDayStamp", () => {
  it("labels a real calendar day", () => {
    assert.equal(episodeDayStamp("2026-12-06"), "SUN 6 DEC");
    assert.equal(episodeDayStamp("2027-01-02"), "SAT 2 JAN");
  });

  it("rejects impossible or malformed days", () => {
    assert.equal(episodeDayStamp("2026-02-31"), "");
    assert.equal(episodeDayStamp("06/12/2026"), "");
    assert.equal(episodeDayStamp(""), "");
  });
});
