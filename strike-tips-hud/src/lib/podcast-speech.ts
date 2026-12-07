// Device-voice fallback for the swarm podcast.
//
// Server TTS is quota-bound. Verified 7 Dec 2026:
//   * Gemini 3.1 Flash TTS free tier = 10 requests **per day**; a 7-turn
//     episode nearly exhausts it, and the key was answering 429
//     RESOURCE_EXHAUSTED ("retry in 23h39m").
//   * Groq Orpheus answers 400 `model_terms_required` until the org admin
//     accepts the model terms.
//
// When synthesis failed the old player silently advanced its turn timer, so
// turns 2..7 "stopped speaking" — the audio was never produced, not muted.
//
// This module speaks a line with the browser's own SpeechSynthesis, so every
// turn is audible with zero quota and no keys.
//
// The cast must still sound like a cast. The first version rotated blindly
// through "whatever English voices exist", which on most machines is one or
// two voices at rate ~1.0 — so all four specialists became one slow narrator
// and the UK/US contrast disappeared (7 Dec 2026: "they talk slow… we had
// different accents"). Each speaker now targets a locale + gender, and the
// assignment prefers a voice no other speaker has taken.

interface SpeakerProfile {
  /** Preferred BCP-47 locale for this character. */
  locale: string;
  gender: 'male' | 'female';
  /** 1.0 is the device's normal pace; small offsets keep voices distinct. */
  rate: number;
  pitch: number;
}

export const SPEAKER_PROFILES: Record<string, SpeakerProfile> = {
  // Sipho — SA host: brisk, energetic broadcast anchor.
  Kore: { locale: 'en-ZA', gender: 'male', rate: 1.18, pitch: 1.02 },
  // Gareth — British form analyst: deeper, measured baritone contrast.
  Charon: { locale: 'en-GB', gender: 'male', rate: 1.14, pitch: 0.85 },
  // Dr. Elena — American Bayesian modeller: crisp, higher-register tone.
  Zephyr: { locale: 'en-US', gender: 'female', rate: 1.20, pitch: 1.16 },
  // Tebogo — Trackside scout: upbeat, punchy delivery.
  Puck: { locale: 'en-US', gender: 'male', rate: 1.22, pitch: 1.08 },
  Fenrir: { locale: 'en-GB', gender: 'male', rate: 1.15, pitch: 0.80 },
};

const VOICE_ORDER = ['Kore', 'Charon', 'Zephyr', 'Puck', 'Fenrir'];

// "female" contains "male", so the female test must run first.
const FEMALE_HINTS =
  /female|samantha|karen|moira|tessa|victoria|serena|allison|ava|susan|zira|aria|jenny|hazel|fiona|catherine|sonia|libby|natasha|emma|kathy|nicky|martha|shelley|flo|grandma|amelie|joanna|salli|kendra|kimberly|ivy|ruth|danielle/i;
const MALE_HINTS =
  /male|daniel|alex|fred|aaron|arthur|guy|david|mark|james|george|ryan|oliver|tom|rishi|gordon|eddy|reed|rocko|grandpa|matthew|brian|joey|justin|kevin|stephen|arthur/i;
const QUALITY_HINTS = /natural|neural|premium|enhanced|siri|microsoft/i;

export function speechAvailable(): boolean {
  return (
    typeof window !== 'undefined' &&
    'speechSynthesis' in window &&
    typeof window.SpeechSynthesisUtterance === 'function'
  );
}

function voiceScore(voice: SpeechSynthesisVoice, profile: SpeakerProfile): number {
  const lang = String(voice.lang || '').toLowerCase();
  const name = String(voice.name || '').toLowerCase();
  if (!lang.startsWith('en')) return -1; // the show is English-only
  let score = 0;
  // Accent is the character: an exact locale must outweigh a gender mismatch,
  // otherwise a male en-GB voice beats a female en-US one for the American
  // modeller and the cast loses its UK/US contrast.
  if (lang === profile.locale.toLowerCase()) score += 200;
  else if (lang.startsWith(profile.locale.slice(0, 2))) score += 20;
  else score += 5;
  if (FEMALE_HINTS.test(name)) score += profile.gender === 'female' ? 30 : -25;
  else if (MALE_HINTS.test(name)) score += profile.gender === 'male' ? 30 : -25;
  if (QUALITY_HINTS.test(name)) score += 10;
  // Remote Google voices in Chrome (localService === false) ignore
  // utterance.pitch and cap rate, making every speaker sound slow and flat.
  // Strongly prefer local OS voices so pitch & brisk rate actually take effect.
  if (voice.localService) score += 45;
  return score;
}

let cachedSignature = '';
let cachedAssignment: Record<string, SpeechSynthesisVoice> = {};

function signatureOf(voices: SpeechSynthesisVoice[]): string {
  return voices.map((v) => `${v.voiceURI}|${v.lang}`).join(',');
}

/**
 * Pick one device voice per speaker.
 *
 * Every (speaker, voice) pair is scored, then assigned greedily from the best
 * pair down. That protects the accent-defining roles: the British analyst keeps
 * the en-GB voice even if another speaker would also accept it. A speaker left
 * without a distinct voice falls back to its best match, so a thin device shares
 * an engine rather than losing the accent entirely.
 *
 * Exported and pure (voices are passed in) so it can be tested without a DOM.
 */
export function assignVoices(
  voices: SpeechSynthesisVoice[],
): Record<string, SpeechSynthesisVoice> {
  const signature = signatureOf(voices);
  if (signature === cachedSignature) return cachedAssignment;

  const candidates: Array<{
    speaker: string;
    voice: SpeechSynthesisVoice;
    score: number;
  }> = [];
  for (const speaker of VOICE_ORDER) {
    const profile = SPEAKER_PROFILES[speaker];
    for (const voice of voices) {
      const score = voiceScore(voice, profile);
      if (score > 0) candidates.push({ speaker, voice, score });
    }
  }
  candidates.sort((a, b) => b.score - a.score);

  const assignment: Record<string, SpeechSynthesisVoice> = {};
  const used = new Set<string>();
  for (const candidate of candidates) {
    if (assignment[candidate.speaker]) continue;
    if (used.has(candidate.voice.voiceURI)) continue;
    assignment[candidate.speaker] = candidate.voice;
    used.add(candidate.voice.voiceURI);
  }
  // Second pass: no distinct voice left — keep the best accent match anyway.
  for (const speaker of VOICE_ORDER) {
    if (assignment[speaker]) continue;
    const best = candidates.find((c) => c.speaker === speaker);
    if (best) assignment[speaker] = best.voice;
  }

  cachedSignature = signature;
  cachedAssignment = assignment;
  return assignment;
}

/**
 * Resolve the device voice list, waiting for `voiceschanged` on first use.
 *
 * Chrome returns an empty array until the list has loaded, which is why the
 * very first line used to fall back to the platform default (same voice for
 * everyone).
 */
export function ensureVoices(timeoutMs = 1500): Promise<SpeechSynthesisVoice[]> {
  if (!speechAvailable()) return Promise.resolve([]);
  const synth = window.speechSynthesis;
  let existing: SpeechSynthesisVoice[] = [];
  try {
    existing = synth.getVoices() || [];
  } catch {
    return Promise.resolve([]);
  }
  if (existing.length) return Promise.resolve(existing);

  return new Promise((resolve) => {
    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      try {
        synth.removeEventListener('voiceschanged', finish);
      } catch {
        // older engines expose onvoiceschanged only
      }
      resolve(synth.getVoices() || []);
    };
    try {
      synth.addEventListener('voiceschanged', finish);
    } catch {
      // fall through to the timeout
    }
    window.setTimeout(finish, timeoutMs);
  });
}

/** Human label for the voice a speaker actually got, e.g. "Daniel · en-GB". */
export function deviceVoiceLabel(speaker: string): string {
  if (!speechAvailable()) return 'Device voice';
  let voices: SpeechSynthesisVoice[] = [];
  try {
    voices = window.speechSynthesis.getVoices() || [];
  } catch {
    return 'Device voice';
  }
  if (!voices.length) return 'Device voice';
  const assigned = assignVoices(voices)[speaker];
  if (!assigned) return 'Device voice';
  const short = String(assigned.name || '')
    .replace(/^Microsoft\s+/i, '')
    .replace(/^Google\s+/i, '')
    .replace(/\s*-\s*.*$/, '')
    .trim();
  return `${short || 'Device'} · ${assigned.lang}`;
}

export function cancelSpeech(): void {
  if (!speechAvailable()) return;
  try {
    window.speechSynthesis.cancel();
  } catch {
    // Safari throws if the synth is already idle; nothing to do.
  }
}

export interface SpeakOptions {
  muted?: boolean;
}

/**
 * Speak one turn and resolve with the measured duration in seconds.
 *
 * Resolves `0` when the device cannot speak or the player is muted, so the
 * caller can keep pacing without producing audio. A hard timeout guards against
 * mobile browsers that never fire `onend` (backgrounded tab, interrupted
 * utterance), which would otherwise freeze the whole broadcast.
 */
export async function speakLine(
  text: string,
  voice: string,
  options: SpeakOptions = {},
): Promise<number> {
  const body = String(text ?? '').trim();
  if (!body || options.muted || !speechAvailable()) return 0;

  const voices = await ensureVoices();
  const profile = SPEAKER_PROFILES[voice] || SPEAKER_PROFILES.Kore;
  const assigned = voices.length ? assignVoices(voices)[voice] : undefined;

  return new Promise<number>((resolve) => {
    let settled = false;
    let startedAt = 0;
    let guard = 0;

    const finish = () => {
      if (settled) return;
      settled = true;
      if (guard) window.clearTimeout(guard);
      const seconds = startedAt ? (performance.now() - startedAt) / 1000 : 0;
      resolve(seconds > 0.2 ? seconds : 0);
    };

    try {
      const synth = window.speechSynthesis;
      // Cancelling an idle synth can swallow the next utterance on Chrome.
      if (synth.speaking || synth.pending) synth.cancel();

      const utterance = new SpeechSynthesisUtterance(body);
      utterance.pitch = profile.pitch;
      utterance.rate = profile.rate;
      utterance.volume = 1;
      if (assigned) {
        utterance.voice = assigned;
        utterance.lang = assigned.lang;
      } else {
        utterance.lang = profile.locale;
      }
      utterance.onend = finish;
      utterance.onerror = finish;

      startedAt = performance.now();
      // ~2.4x the estimate plus a beat: never truncates a line, but a dead
      // synth cannot stall the episode.
      guard = window.setTimeout(finish, Math.round((body.length / 12) * 1000 * 2.4) + 4000);
      synth.speak(utterance);
    } catch {
      finish();
    }
  });
}
