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
// turn is audible with zero quota and no keys. Distinct pitch/rate per speaker
// keeps the roundtable sounding like a cast instead of one narrator.

const VOICE_PROFILES: Record<string, { pitch: number; rate: number }> = {
  Kore: { pitch: 1.0, rate: 1.0 },
  Charon: { pitch: 0.82, rate: 0.98 },
  Zephyr: { pitch: 1.18, rate: 1.02 },
  Puck: { pitch: 1.06, rate: 1.06 },
  Fenrir: { pitch: 0.72, rate: 0.95 },
};

const VOICE_ORDER = ['Kore', 'Charon', 'Zephyr', 'Puck', 'Fenrir'];

export function speechAvailable(): boolean {
  return (
    typeof window !== 'undefined' &&
    'speechSynthesis' in window &&
    typeof window.SpeechSynthesisUtterance === 'function'
  );
}

function pickVoice(voice: string): SpeechSynthesisVoice | null {
  if (!speechAvailable()) return null;
  let voices: SpeechSynthesisVoice[] = [];
  try {
    voices = window.speechSynthesis.getVoices() || [];
  } catch {
    return null;
  }
  const english = voices.filter((v) => (v.lang || '').toLowerCase().startsWith('en'));
  if (!english.length) return null;
  // Prefer the higher-quality device voices, then rotate per speaker so the
  // cast does not collapse onto one narrator.
  const premium = english.filter((v) => /google|natural|neural|premium|enhanced/i.test(v.name));
  const pool = premium.length ? premium : english;
  const index = Math.max(0, VOICE_ORDER.indexOf(voice));
  return pool[index % pool.length];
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
export function speakLine(
  text: string,
  voice: string,
  options: SpeakOptions = {},
): Promise<number> {
  const body = String(text ?? '').trim();
  if (!body || options.muted || !speechAvailable()) return Promise.resolve(0);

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
      synth.cancel();
      const utterance = new SpeechSynthesisUtterance(body);
      const profile = VOICE_PROFILES[voice] || VOICE_PROFILES.Kore;
      utterance.pitch = profile.pitch;
      utterance.rate = profile.rate;
      utterance.volume = 1;
      const deviceVoice = pickVoice(voice);
      if (deviceVoice) {
        utterance.voice = deviceVoice;
        utterance.lang = deviceVoice.lang;
      } else {
        utterance.lang = 'en-GB';
      }
      utterance.onend = finish;
      utterance.onerror = finish;

      startedAt = performance.now();
      // ~2.4x the estimate plus a beat; long enough never to truncate a line,
      // short enough that a dead synth cannot stall the episode.
      guard = window.setTimeout(finish, Math.round((body.length / 12) * 1000 * 2.4) + 4000);
      synth.speak(utterance);
    } catch {
      finish();
    }
  });
}
