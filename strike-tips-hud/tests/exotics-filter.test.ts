// Exotics track menu: one filter for every pool on the card.
//
// Run: node --test tests/exotics-filter.test.ts
import { describe, it } from "node:test";
import assert from "node:assert/strict";

import {
  buildTrackOptions,
  exoticTrackLabel,
  filterByTrack,
  normalizeTrackKey,
} from "../src/lib/exotics-filter.ts";

describe("exotics track filter", () => {
  it("normalises track keys regardless of case or spacing", () => {
    assert.equal(normalizeTrackKey("  Fairview  "), "fairview");
    assert.equal(normalizeTrackKey("VAAL"), "vaal");
    assert.equal(normalizeTrackKey(null), "");
    assert.equal(exoticTrackLabel("scottsville"), "Scottsville");
    assert.equal(exoticTrackLabel(""), "Unknown track");
  });

  it("builds a sorted track menu with per-track counts", () => {
    const plays = [
      { _track: "fairview", pool: "BIPOT" },
      { _track: "Fairview ", pool: "PICK 6" },
      { _track: "ascot", pool: "PICK 3" },
      { _track: "dundalk", pool: "PLACEPOT" },
      { _track: "", pool: "UNKNOWN" },
    ];
    assert.deepEqual(buildTrackOptions(plays), [
      { key: "ascot", label: "Ascot", count: 1 },
      { key: "dundalk", label: "Dundalk", count: 1 },
      { key: "fairview", label: "Fairview", count: 2 },
    ]);
  });

  it("filters plays to one track and keeps all pools when selecting All", () => {
    const plays = [
      { _track: "fairview", pool: "A" },
      { _track: "ascot", pool: "B" },
      { _track: "Fairview", pool: "C" },
    ];
    assert.deepEqual(
      filterByTrack(plays, "fairview").map((p) => p.pool),
      ["A", "C"],
    );
    assert.equal(filterByTrack(plays, "ALL").length, 3);
    assert.equal(filterByTrack(plays, "").length, 3);
    assert.equal(filterByTrack(plays, "vaal").length, 0);
  });

  it("filters settle-ledger rows by their track field too", () => {
    const bets = [
      { id: "1", track: "Fairview" },
      { id: "2", track: "ascot" },
      { id: "3", track: "FAIRVIEW" },
    ];
    assert.deepEqual(
      filterByTrack(bets, "fairview").map((b) => b.id),
      ["1", "3"],
    );
    assert.deepEqual(buildTrackOptions(bets), [
      { key: "ascot", label: "Ascot", count: 1 },
      { key: "fairview", label: "Fairview", count: 2 },
    ]);
  });
});
