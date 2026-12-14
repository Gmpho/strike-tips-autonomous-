import assert from "node:assert/strict";
import test from "node:test";

import { sastDay, shouldWriteDaily } from "./betway-cron.ts";

test("sastDay uses the SAST calendar day, not UTC", () => {
  // 21:59Z is still 13 Dec in SAST; 22:00Z has already rolled to 14 Dec.
  assert.equal(sastDay(Date.parse("2026-12-13T21:59:00Z")), "2026-12-13");
  assert.equal(sastDay(Date.parse("2026-12-13T22:00:00Z")), "2026-12-14");
  // Mid-morning SAST is the same day in both zones.
  assert.equal(sastDay(Date.parse("2026-12-14T07:22:00Z")), "2026-12-14");
});

test("the first run of a new day writes the daily index even when runs % 3 != 0", () => {
  // 13 Dec 2026: run #2 of the day, index still stamped for the 12th. The old
  // `runs % 3` rule skipped the write and the board served Sunday's card.
  assert.equal(shouldWriteDaily(2, "2026-12-13", "2026-12-14"), true);
  assert.equal(shouldWriteDaily(1, undefined, "2026-12-14"), true);
});

test("same-day runs keep the every-third-run cadence", () => {
  assert.equal(shouldWriteDaily(1, "2026-12-14", "2026-12-14"), false);
  assert.equal(shouldWriteDaily(2, "2026-12-14", "2026-12-14"), false);
  assert.equal(shouldWriteDaily(3, "2026-12-14", "2026-12-14"), true);
  assert.equal(shouldWriteDaily(6, "2026-12-14", "2026-12-14"), true);
});
