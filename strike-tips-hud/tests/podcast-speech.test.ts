// Device-voice casting for the podcast fallback.
// Run: node --test tests/podcast-speech.test.ts
//
// No DOM needed: assignVoices() takes the voice list as an argument, which is
// exactly the part that used to go wrong (every speaker collapsing onto one
// slow narrator).
import { describe, it } from "node:test";
import assert from "node:assert/strict";

import { assignVoices, SPEAKER_PROFILES } from "../src/lib/podcast-speech.ts";

function voice(name: string, lang: string, local = true): any {
  return { voiceURI: `${name}|${lang}`, name, lang, localService: local, default: false };
}

const CAST = [
  voice("Daniel", "en-GB"),
  voice("Samantha", "en-US"),
  voice("Alex", "en-US"),
  voice("Karen", "en-AU"),
  voice("Tessa", "en-ZA"),
];

describe("assignVoices", () => {
  it("gives each speaker a different voice when the device has enough", () => {
    const assignment = assignVoices(CAST);
    const chosen = ["Kore", "Charon", "Zephyr", "Puck"].map(
      (s) => assignment[s]?.voiceURI,
    );
    assert.equal(new Set(chosen).size, 4, "the cast must not collapse onto one narrator");
  });

  it("sends the British analyst to an en-GB voice", () => {
    assert.equal(assignVoices(CAST).Charon.lang, "en-GB");
  });

  it("keeps the American modeller on a female en-US voice", () => {
    const stats = assignVoices(CAST).Zephyr;
    assert.equal(stats.lang, "en-US");
    assert.match(stats.name, /samantha/i);
  });

  it("keeps the accent when a thin device cannot give everyone their own voice", () => {
    const thin = [
      voice("Daniel", "en-GB"),
      voice("Samantha", "en-US"),
      voice("Alex", "en-US"),
    ];
    const assignment = assignVoices(thin);
    // The accent-defining roles keep theirs; the host reuses a male voice
    // rather than being handed a wrong-accent one.
    assert.equal(assignment.Charon.lang, "en-GB");
    assert.equal(assignment.Zephyr.lang, "en-US");
    assert.equal(assignment.Puck.lang, "en-US");
    assert.equal(assignment.Kore.lang, "en-GB");
  });

  it("prefers the host's locale when the device ships one", () => {
    const host = assignVoices(CAST).Kore;
    assert.equal(host.lang, "en-ZA");
  });

  it("degrades to a single voice instead of failing", () => {
    const only = [voice("Daniel", "en-GB")];
    const assignment = assignVoices(only);
    assert.equal(assignment.Kore.voiceURI, assignment.Puck.voiceURI);
  });

  it("ignores non-English voices entirely", () => {
    const assignment = assignVoices([voice("Thomas", "fr-FR"), voice("Anna", "de-DE")]);
    assert.deepEqual(Object.keys(assignment), []);
  });

  it("is stable for the same voice list", () => {
    const first = assignVoices(CAST);
    const second = assignVoices([...CAST]);
    assert.equal(first.Charon.voiceURI, second.Charon.voiceURI);
    assert.equal(first.Zephyr.voiceURI, second.Zephyr.voiceURI);
  });

  it("keeps brisk conversational pacing and distinct pitch separation across the 4 specialists", () => {
    const cast = ["Kore", "Charon", "Zephyr", "Puck"].map((k) => SPEAKER_PROFILES[k]);
    for (const p of cast) {
      assert.ok(p.rate >= 1.14, `expected brisk rate >= 1.14, got ${p.rate}`);
    }
    const pitches = new Set(cast.map((p) => p.pitch));
    assert.equal(pitches.size, 4, "each specialist must have a distinct pitch");
    const spread = Math.max(...pitches) - Math.min(...pitches);
    assert.ok(spread >= 0.25, `expected noticeable pitch spread >= 0.25, got ${spread}`);
  });

  it("prefers local OS voices over remote Google voices that ignore pitch and rate", () => {
    const mixed = [
      voice("Google US English", "en-US", false),
      voice("Microsoft David - English (United States)", "en-US", true),
      voice("Microsoft Zira - English (United States)", "en-US", true),
      voice("Google UK English Male", "en-GB", false),
      voice("Microsoft George - English (United Kingdom)", "en-GB", true),
    ];
    const assigned = assignVoices(mixed);
    assert.equal(assigned.Charon.localService, true);
    assert.equal(assigned.Zephyr.localService, true);
    assert.equal(assigned.Puck.localService, true);
  });
});
