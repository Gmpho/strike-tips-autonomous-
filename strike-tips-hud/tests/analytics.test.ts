import { describe, it } from "node:test";
import assert from "node:assert/strict";

import { cappedTrackRoi, settledBets } from "../src/lib/analytics.ts";

describe("cappedTrackRoi", () => {
  it("caps each ticket return at cap * stake and normalizes track names", () => {
    const bets = settledBets([
      { track: "Turffontein", stake: 100, payout: 0, settled: true, won: false },
      { track: "Turffontein", stake: 100, payout: 5000, settled: true, won: true }, // capped at 1000
      { track: "Greyville", stake: 50, payout: 125, settled: true, won: true },
    ]);
    const res = cappedTrackRoi(bets, 10);
    // Turffontein: staked 200, capped return 1000 -> (1000 - 200) / 200 * 100 = 400.0%
    assert.equal(res["turffontein"], 400);
    // Greyville: staked 50, capped return 125 -> (125 - 50) / 50 * 100 = 150.0%
    assert.equal(res["greyville"], 150);
  });

  it("ignores zero-stake bets and short track names", () => {
    const bets = settledBets([
      { track: "X", stake: 100, payout: 200, settled: true, won: true },
      { track: "Vaal", stake: 0, payout: 0, settled: true, won: false },
    ]);
    assert.deepEqual(cappedTrackRoi(bets), {});
  });
});
