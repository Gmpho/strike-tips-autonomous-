import assert from "node:assert/strict";
import test from "node:test";

import {
  BETFAIR_FORM_KEY,
  cronFetchBetfairForm,
  marketRefs,
  selectBetfairBatch,
} from "./betfair-form.ts";

test("marketRefs flags RSA meetings and normalises startTime to ms", () => {
  const refs = marketRefs([
    {
      name: "RSA",
      events: [
        { name: "Fairview", markets: [{ id: "fv1", startTime: 1797586500000 }] },
        { name: "Greyville", markets: [{ id: "gv1", startTime: 1797600000000 }] },
      ],
    },
    {
      name: "UK",
      events: [
        { name: "Ascot", markets: [{ id: "uk1", startTime: 1797600000 }] },
      ],
    },
  ]);

  assert.equal(refs.find((r) => r.id === "fv1")?.sa, true);
  assert.equal(refs.find((r) => r.id === "gv1")?.sa, true);
  assert.equal(refs.find((r) => r.id === "uk1")?.sa, undefined);
  assert.equal(refs.find((r) => r.id === "uk1")?.start, 1797600000000);
});

test("selectBetfairBatch always puts SA races first and rotates the rest", () => {
  const live = [
    { id: "us1" },
    { id: "fv2", sa: true, start: 900 },
    { id: "fv1", sa: true, start: 500 },
    { id: "us2" },
    { id: "gv1", sa: true, start: 700 },
    { id: "us3" },
  ];

  const first = selectBetfairBatch(live, 0, 4);
  assert.deepEqual(first.batch.map((r) => r.id), ["fv1", "gv1", "fv2", "us1"]);
  assert.equal(first.nextCursor, 1);

  const second = selectBetfairBatch(live, first.nextCursor, 4);
  assert.deepEqual(second.batch.map((r) => r.id), ["fv1", "gv1", "fv2", "us2"]);
});

test("cronFetchBetfairForm retries refused SA markets and drops expired ones", async () => {
  const now = 1797600000000;
  const all = [
    {
      name: "RSA",
      events: [
        { name: "Fairview", markets: [{ id: "fv1", startTime: now + 60_000 }] },
        { name: "Greyville", markets: [{ id: "gv1", startTime: now + 120_000 }] },
      ],
    },
    {
      name: "USA",
      events: [
        { name: "Tampa Bay Downs", markets: [{ id: "us1", startTime: now + 90_000 }] },
        { name: "Oaklawn Park", markets: [{ id: "old1", startTime: now - 12 * 3600_000 }] },
      ],
    },
  ];
  const calls: string[] = [];
  let fvAttempts = 0;
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async (input: string | URL | Request) => {
    const url = String(input);
    calls.push(url);
    if (url.includes("/all?")) {
      return new Response(JSON.stringify(all), {
        status: 200,
        headers: { "content-type": "application/json" },
      });
    }
    if (url.includes("/market/fv1")) {
      fvAttempts += 1;
      if (fvAttempts === 1) {
        return new Response("<html>Just a moment...</html>", {
          status: 403,
          headers: { "content-type": "text/html" },
        });
      }
    }
    const id = url.split("/").pop();
    return new Response(JSON.stringify({ marketId: id, runners: [] }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  }) as typeof fetch;

  try {
    const store = new Map<string, string>();
    const env = {
      ODDS_KV: {
        get: async (key: string) => {
          const raw = store.get(key);
          return raw ? JSON.parse(raw) : null;
        },
        put: async (key: string, value: string) => {
          store.set(key, value);
        },
      },
    } as any;

    const result = await cronFetchBetfairForm(env, now);
    assert.equal(result.ok, true);
    assert.equal(result.fetched, 3);
    assert.equal(result.failed, 0);
    assert.equal(fvAttempts, 2, "SA 403 failure must be retried");

    const payload = JSON.parse(store.get(BETFAIR_FORM_KEY) || "{}");
    assert.deepEqual(Object.keys(payload.markets).sort(), ["fv1", "gv1", "us1"]);
    assert.equal(calls.some((url) => url.includes("/market/old1")), false);
    assert.equal(payload.failedIds, undefined);
  } finally {
    globalThis.fetch = originalFetch;
  }
});
