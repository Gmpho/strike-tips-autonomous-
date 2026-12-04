import { describe, it } from "node:test";
import assert from "node:assert/strict";

import { resolveSnapshotHash } from "../src/lib/snapshot-hash.ts";

describe("resolveSnapshotHash", () => {
  it("uses the Worker hash when the Worker has a published card", () => {
    assert.deepEqual(resolveSnapshotHash("abc123", "def456"), {
      hash: "abc123",
      fromModal: false,
    });
  });

  it("never treats the Worker's 'none' as a version", () => {
    // Regression (Dec-2026): "none" !== lastSnapshotHash every tick, so the
    // HUD re-downloaded the ~900 KB Modal card every 10s.
    assert.deepEqual(resolveSnapshotHash("none", "def456"), {
      hash: "modal:def456",
      fromModal: true,
    });
  });

  it("returns null when neither backend has a card", () => {
    assert.deepEqual(resolveSnapshotHash("none", "none"), {
      hash: null,
      fromModal: false,
    });
    assert.deepEqual(resolveSnapshotHash(undefined), {
      hash: null,
      fromModal: false,
    });
  });

  it("ignores empty and non-string hashes", () => {
    assert.deepEqual(resolveSnapshotHash("", 42), {
      hash: null,
      fromModal: false,
    });
  });

  it("is stable across polls while the card does not change", () => {
    const first = resolveSnapshotHash("none", "def456");
    const second = resolveSnapshotHash("none", "def456");
    assert.equal(first.hash, second.hash);
  });
});
