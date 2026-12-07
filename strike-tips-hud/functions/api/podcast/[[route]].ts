// Pages Function: /api/podcast/* — Autonomous Swarm Racing Podcast.
// Production edge handler for script generation (Gemini 3.8 Flash / Gemma 4 / Groq),
// TTS synthesis (Gemini 3.1 Flash TTS + Groq Orpheus fallback), and Modal persistence.

import { friendlyUpstreamError } from '../../lib/upstream-errors.ts';

interface Env {
  GEMINI_API_KEY?: string;
  GROQ_API_KEY?: string;
  BACKEND_API_KEY?: string;
}

interface SwarmAgentDialogue {
  speaker: 'host' | 'analyst' | 'stats' | 'scout';
  speakerName: string;
  roleTitle: string;
  voice: 'Kore' | 'Puck' | 'Charon' | 'Fenrir' | 'Zephyr';
  avatar: string;
  text: string;
}

const MODAL_ORIGIN = 'https://gmpho--strike-tips-racing-serve-api.modal.run';
const GEMINI_SCRIPT_MODEL = 'gemini-3.8-flash';
// gemini-3.8-flash returns 503 UNAVAILABLE under load — 2.5 Flash is the
// always-available safety net before we drop to Groq.
const GEMINI_SAFE_MODEL = 'gemini-2.5-flash';
const GEMMA4_SCRIPT_MODEL = 'gemma-4-31b-it';
const GEMINI_TTS_MODEL = 'gemini-3.1-flash-tts-preview';
// llama-3.3-70b-versatile is retired on this key (404 model_not_found).
const GROQ_SCRIPT_MODEL = 'openai/gpt-oss-120b';

const RATE_WINDOW_MS = 60_000;
const GENERATE_RATE_MAX = 8;
const SYNTH_RATE_MAX = 40;
const MAX_SYNTH_CHARS = 1000;
const rateStore = new Map<string, { count: number; resetAt: number }>();

// Gemini 3.1 Flash TTS free tier is 10 requests **per day** (verified 7 Dec
// 2026: a 7-turn episode answered 429 RESOURCE_EXHAUSTED, "retry in 23h39m").
// One episode can nearly exhaust the whole day, so remember the wall per
// isolate: later turns then skip Gemini and fall through to the next engine
// instead of burning a doomed round-trip each.
let geminiTtsBlockedUntil = 0;

/** `"retry in 23h39m33.1s"` -> milliseconds, capped at 24h. */
function parseRetryAfterMs(body: string, fallbackMs = 6 * 3_600_000): number {
  const match = /retry in ([0-9hms.]+)/i.exec(String(body || ''));
  if (!match) return fallbackMs;
  const spec = match[1];
  let ms = 0;
  const hours = /(\d+)h/.exec(spec);
  const minutes = /(\d+)m/.exec(spec);
  const seconds = /(\d+(?:\.\d+)?)s/.exec(spec);
  if (hours) ms += Number(hours[1]) * 3_600_000;
  if (minutes) ms += Number(minutes[1]) * 60_000;
  if (seconds) ms += Number(seconds[1]) * 1000;
  return ms > 0 ? Math.min(ms, 24 * 3_600_000) : fallbackMs;
}

function hitRate(ip: string, max: number): boolean {
  const now = Date.now();
  const entry = rateStore.get(ip + ':' + max);
  if (!entry || now > entry.resetAt) {
    rateStore.set(ip + ':' + max, { count: 1, resetAt: now + RATE_WINDOW_MS });
    return false;
  }
  entry.count++;
  return entry.count > max;
}

function corsHeaders(origin: string): Record<string, string> {
  return {
    'Access-Control-Allow-Origin': origin,
    'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
    'Access-Control-Allow-Headers': 'Content-Type, X-API-KEY, Authorization',
    'Access-Control-Max-Age': '86400',
  };
}

const SWARM_ROSTER: Record<string, { name: string; title: string; voice: string; avatar: string }> = {
  host: { name: 'Sipho Ndlovu', title: 'Lead Paddock Presenter', voice: 'Kore', avatar: '🎙️' },
  analyst: { name: 'Gareth Vance', title: 'Senior Form & Speed Analyst', voice: 'Charon', avatar: '🏇' },
  stats: { name: 'Dr. Elena Becker', title: 'Bayesian Edge & Kelly Modeler', voice: 'Zephyr', avatar: '📊' },
  scout: { name: 'Tebogo Molefe', title: 'Trackside Scout & Going Reporter', voice: 'Puck', avatar: '🔍' },
};

const GROQ_VOICE_MAP: Record<string, string> = {
  Kore: 'autumn',
  Puck: 'austin',
  Charon: 'daniel',
  Fenrir: 'troy',
  Zephyr: 'hannah',
};

/** 16-bit PCM bytes -> WAV bytes (Workers-safe, no Node Buffer). */
function pcmToWav(pcm: Uint8Array, sampleRate = 24000, numChannels = 1): Uint8Array {
  const header = new Uint8Array(44);
  const view = new DataView(header.buffer);
  const writeStr = (off: number, s: string) => { for (let i = 0; i < s.length; i++) view.setUint8(off + i, s.charCodeAt(i)); };
  writeStr(0, 'RIFF');
  view.setUint32(4, 36 + pcm.length, true);
  writeStr(8, 'WAVE');
  writeStr(12, 'fmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, numChannels, true);
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * numChannels * 2, true);
  view.setUint16(32, numChannels * 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, 'data');
  view.setUint32(40, pcm.length, true);
  const out = new Uint8Array(44 + pcm.length);
  out.set(header, 0);
  out.set(pcm, 44);
  return out;
}

function b64ToBytes(b64: string): Uint8Array {
  const bin = atob(b64);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return bytes;
}

async function synthesizeWithGroq(groqKey: string, text: string, voice: string): Promise<Uint8Array> {
  const groqVoice = GROQ_VOICE_MAP[voice] || 'autumn';
  const resp = await fetch('https://api.groq.com/openai/v1/audio/speech', {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${groqKey}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      model: 'canopylabs/orpheus-v1-english',
      input: text.slice(0, 190),
      voice: groqVoice,
      response_format: 'wav',
    }),
  });
  if (!resp.ok) {
    throw new Error(`Groq TTS HTTP ${resp.status}`);
  }
  return new Uint8Array(await resp.arrayBuffer());
}

async function synthesizeLine(env: Env, text: string, voice: string): Promise<Uint8Array> {
  const validVoices = ['Kore', 'Puck', 'Charon', 'Fenrir', 'Zephyr'];
  const voiceName = validVoices.includes(voice) ? voice : 'Kore';

  if (env.GEMINI_API_KEY && Date.now() >= geminiTtsBlockedUntil) {
    try {
      const resp = await fetch(
        `https://generativelanguage.googleapis.com/v1beta/models/${GEMINI_TTS_MODEL}:generateContent?key=${env.GEMINI_API_KEY}`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            contents: [{ parts: [{ text: text.slice(0, MAX_SYNTH_CHARS) }] }],
            generationConfig: {
              responseModalities: ['AUDIO'],
              speechConfig: { voiceConfig: { prebuiltVoiceConfig: { voiceName } } },
            },
          }),
        },
      );
      if (resp.ok) {
        const data: any = await resp.json();
        const b64 = data.candidates?.[0]?.content?.parts?.[0]?.inlineData?.data;
        if (b64) return pcmToWav(b64ToBytes(b64), 24000, 1);
      } else {
        const detail = await resp.text();
        // Daily quota or a dead key: park Gemini for the rest of its window so
        // the next turn does not spend 20s to learn the same thing.
        if (resp.status === 429) {
          geminiTtsBlockedUntil = Date.now() + parseRetryAfterMs(detail);
        } else if (resp.status === 401 || resp.status === 403) {
          geminiTtsBlockedUntil = Date.now() + 24 * 3_600_000;
        }
        if (!env.GROQ_API_KEY) {
          const friendly = friendlyUpstreamError(resp.status, detail, 'Gemini', GEMINI_TTS_MODEL);
          throw new Error(friendly.error);
        }
      }
    } catch (err) {
      if (!env.GROQ_API_KEY) throw err;
    }
  }

  if (env.GROQ_API_KEY) {
    try {
      return await synthesizeWithGroq(env.GROQ_API_KEY, text, voiceName);
    } catch (err: any) {
      // Groq's Orpheus voices answer 400 `model_terms_required` until an org
      // admin accepts the terms; say so instead of a bare status code.
      const message = String(err?.message || 'Groq TTS failed');
      throw new Error(
        message.includes('400')
          ? 'Studio voice unavailable (provider terms not accepted) — the player will use this device\'s voice.'
          : `Studio voice unavailable (${message}) — the player will use this device's voice.`,
      );
    }
  }
  throw new Error('No TTS API key configured on the server.');
}

async function callGeminiScript(apiKey: string, model: string, prompt: string): Promise<any> {
  const resp = await fetch(
    `https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent?key=${apiKey}`,
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      // Bound each attempt so a stalled model cannot eat the whole 65s HUD budget.
      signal: AbortSignal.timeout(20_000),
      body: JSON.stringify({
        contents: [{ parts: [{ text: prompt }] }],
        generationConfig: { temperature: 0.7, maxOutputTokens: 2400, responseMimeType: 'application/json' },
      }),
    },
  );
  if (!resp.ok) {
    const friendly = friendlyUpstreamError(resp.status, await resp.text(), 'Gemini', model);
    throw new Error(friendly.error);
  }
  const data: any = await resp.json();
  const rawText: string = data.candidates?.[0]?.content?.parts?.map((p: any) => p.text || '').join('') || '{}';
  return parseJsonSalvage(rawText);
}

async function callGroqScript(groqKey: string, prompt: string): Promise<any> {
  const resp = await fetch('https://api.groq.com/openai/v1/chat/completions', {
    method: 'POST',
    headers: {
      Authorization: `Bearer ${groqKey}`,
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      model: GROQ_SCRIPT_MODEL,
      messages: [
        { role: 'system', content: 'You are an award-winning racing podcast scriptwriter. Return ONLY valid JSON.' },
        { role: 'user', content: prompt },
      ],
      temperature: 0.7,
      max_tokens: 2000,
      response_format: { type: 'json_object' },
    }),
  });
  if (!resp.ok) {
    const friendly = friendlyUpstreamError(resp.status, await resp.text(), 'Groq', GROQ_SCRIPT_MODEL);
    throw new Error(friendly.error);
  }
  const data: any = await resp.json();
  const rawText = data.choices?.[0]?.message?.content || '{}';
  return parseJsonSalvage(rawText);
}

function parseJsonSalvage(rawText: string): any {
  const cleaned = rawText.replace(/```json/g, '').replace(/```/g, '').trim();
  try {
    return JSON.parse(cleaned);
  } catch {
    const salvaged = cleaned
      .replace(/,\s*\{[^{}]*$/, '')
      .replace(/,\s*"[^"]*$|,\s*\[[^\]]*$/, '');
    try {
      return JSON.parse(salvaged.endsWith('}') ? salvaged : salvaged + ']}');
    } catch {
      return JSON.parse(cleaned);
    }
  }
}

async function fetchModalIntelContext(track: string, raceNumber: string): Promise<string> {
  try {
    const qs = new URLSearchParams({ track, raceNumber }).toString();
    const resp = await fetch(`${MODAL_ORIGIN}/api/podcast/context?${qs}`, {
      headers: { Accept: 'application/json' },
      signal: AbortSignal.timeout(2500),
    });
    if (!resp.ok) return '';
    const data: any = await resp.json();
    return typeof data?.summaryText === 'string' ? data.summaryText : '';
  } catch {
    return '';
  }
}

async function persistEpisodeToModal(env: Env, episode: any): Promise<void> {
  if (!env.BACKEND_API_KEY) return;
  try {
    await fetch(`${MODAL_ORIGIN}/api/podcast/episodes`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'X-API-KEY': env.BACKEND_API_KEY,
      },
      body: JSON.stringify({ episode, kind: 'manual' }),
    });
  } catch {
    // Non-fatal: client also caches locally if Modal is cold
  }
}

export const onRequest: PagesFunction<Env> = async (context) => {
  const { request, env } = context;
  const url = new URL(request.url);
  if (request.method === 'OPTIONS') {
    return new Response(null, { status: 204, headers: corsHeaders(url.origin) });
  }
  const path = url.pathname;

  if (request.method === 'GET' && path.endsWith('/roster')) {
    return Response.json(SWARM_ROSTER, { headers: corsHeaders(url.origin) });
  }

  if (request.method === 'GET' && path.endsWith('/episodes')) {
    // A Modal cold start can answer 200 with an empty list (or 500) on the
    // first hit, which used to render an empty Saved strip for a whole page
    // load. Retry once, each attempt bounded so the Function still answers
    // quickly instead of hanging on a minutes-long cold start.
    for (let attempt = 0; attempt < 2; attempt++) {
      try {
        const upstream = await fetch(`${MODAL_ORIGIN}/api/podcast/episodes`, {
          headers: { Accept: 'application/json' },
          signal: AbortSignal.timeout(attempt === 0 ? 8_000 : 12_000),
        });
        if (upstream.ok) {
          const data: any = await upstream.json();
          if (Array.isArray(data?.episodes) && data.episodes.length > 0) {
            return Response.json(data, { headers: corsHeaders(url.origin) });
          }
        }
      } catch {
        // fall through to the retry
      }
      if (attempt === 0) await new Promise((r) => setTimeout(r, 400));
    }
    return Response.json({ episodes: [], count: 0 }, { headers: corsHeaders(url.origin) });
  }

  const ip = request.headers.get('cf-connecting-ip') || 'unknown';
  const isSynth = request.method === 'POST' && path.endsWith('/synthesize-line');
  if (hitRate(ip, isSynth ? SYNTH_RATE_MAX : GENERATE_RATE_MAX)) {
    return Response.json({ error: 'Too Many Requests' }, { status: 429, headers: { ...corsHeaders(url.origin), 'Retry-After': '60' } });
  }

  if (request.method === 'POST' && path.endsWith('/generate')) {
    try {
      const payload = await request.json() as any;
      const track = payload.track || 'Kenilworth';
      const raceNumber = payload.raceNumber || 'Race 7';
      const topic = payload.topic || 'Feature Value Edge & Exotic Bankroll Permutations';
      const engine = String(payload.engine || 'gemini').toLowerCase();
      const runnersList = payload.runners?.length
        ? payload.runners.slice(0, 10).map((r: any) => `- ${r.name}: Odds ${r.odds}${r.edge ? `, Edge ${r.edge}%` : ''}${r.form ? `, Form ${r.form}` : ''}`).join('\n')
        : `- Firealley: Odds 4.2, Edge 8.4%, Form 1-2-1\n- Master Archie: Odds 6.5, Edge 6.1%, Form 3-1-4\n- Gimme A Prince: Odds 2.8, Market Favourite, Form 1-1-2\n- Silver Operator: Odds 14.0, Longshot Outsider, Form 5-4-3`;

      const intelSummary = await fetchModalIntelContext(track, raceNumber);
      const intelBlock = intelSummary ? `\nCached PDF Form, Tipping Sheets & Telegram Scan Intelligence:\n${intelSummary}\n` : '';

      const prompt = `You are producing an episode of the "Strike Swarm Racing Podcast" — an autonomous, lively thoroughbred racing intelligence show.
Show Context:
- Track: ${track}
- Focus: ${raceNumber} (${topic})
- Key Contenders:
${runnersList}
${intelBlock}
The Swarm cast features 4 autonomous AI personalities:
1. "host" (Sipho Ndlovu): Energetic paddock anchor, moderates the discussion, frames the odds, keeps banter tight.
2. "analyst" (Gareth Vance): Veteran track analyst, studies draw bias, turn of foot, course geometry, and jockey strike rates.
3. "stats" (Dr. Elena Becker): Quantitative Bayesian modeler, talks probability edges, Half-Kelly bankroll exposure, market implied prices.
4. "scout" (Tebogo Molefe): Paddock scout reporting on the ground (going pen reading, sweat, pre-race parade demeanor, rail bias).

Write an exciting, crisp 6 to 8 turn podcast dialogue discussing value, threats, and banker selections.
Format your output as valid JSON matching this exact structure:
{"title": "Short catchy episode title", "headline": "One sentence punchy summary", "summary": ["Key takeaway 1", "Key takeaway 2", "Key takeaway 3"], "dialogue": [{"speaker": "host", "text": "..."}, {"speaker": "analyst", "text": "..."}]}
Output raw JSON only.`;

      const attempts = engine === 'groq'
        ? ['groq', 'gemini', 'gemini_safe']
        : engine === 'gemma4'
          ? ['gemma4', 'gemini', 'gemini_safe']
          : ['gemini', 'gemini_safe', 'gemma4', 'groq'];

      let parsed: any = null;
      let lastErr: any = null;

      for (const att of attempts) {
        try {
          if (att === 'groq' && env.GROQ_API_KEY) {
            parsed = await callGroqScript(env.GROQ_API_KEY, prompt);
            break;
          }
          if (att === 'gemma4' && env.GEMINI_API_KEY) {
            parsed = await callGeminiScript(env.GEMINI_API_KEY, GEMMA4_SCRIPT_MODEL, prompt);
            break;
          }
          if (att === 'gemini_safe' && env.GEMINI_API_KEY) {
            parsed = await callGeminiScript(env.GEMINI_API_KEY, GEMINI_SAFE_MODEL, prompt);
            break;
          }
          if (att === 'gemini' && env.GEMINI_API_KEY) {
            parsed = await callGeminiScript(env.GEMINI_API_KEY, GEMINI_SCRIPT_MODEL, prompt);
            break;
          }
        } catch (err) {
          lastErr = err;
        }
      }

      if (!parsed) {
        throw lastErr || new Error('No AI provider keys configured on the server.');
      }

      const dialogue: SwarmAgentDialogue[] = (parsed.dialogue || []).slice(0, 10).map((turn: any) => {
        const roleKey = String(turn.speaker || 'host').toLowerCase();
        const meta = SWARM_ROSTER[roleKey] || SWARM_ROSTER.host;
        return {
          speaker: roleKey as any,
          speakerName: meta.name,
          roleTitle: meta.title,
          voice: meta.voice as any,
          avatar: meta.avatar,
          text: String(turn.text || '').slice(0, MAX_SYNTH_CHARS),
        };
      });

      const episode = {
        id: `pod-${Date.now()}`,
        kind: 'manual',
        title: parsed.title || `${track} ${raceNumber} Swarm Roundtable`,
        track,
        raceFocus: raceNumber,
        headline: parsed.headline || 'Autonomous racing agent consensus and value edge breakdown.',
        durationEst: `${Math.max(1, Math.round(dialogue.length * 0.4))}m ${((dialogue.length * 24) % 60)}s`,
        timestamp: new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }),
        createdAt: new Date().toISOString(),
        dialogue,
        summary: parsed.summary || [
          'Positive probability edge identified against market consensus',
          'Disciplined Half-Kelly bankroll allocation recommended',
          'Turf conditions favor early tactical speed from middle draws',
        ],
      };

      context.waitUntil(persistEpisodeToModal(env, episode));
      return Response.json(episode, { headers: corsHeaders(url.origin) });
    } catch (err: any) {
      return Response.json({ error: err.message || 'Failed to generate podcast episode' }, { status: 500, headers: corsHeaders(url.origin) });
    }
  }

  if (request.method === 'POST' && path.endsWith('/synthesize-line')) {
    try {
      const body: any = await request.json();
      if (!body.text) {
        return Response.json({ error: 'Text is required' }, { status: 400, headers: corsHeaders(url.origin) });
      }
      const wav = await synthesizeLine(env, String(body.text), body.voice || 'Kore');
      return new Response(wav.buffer as ArrayBuffer, {
        headers: {
          'Content-Type': 'audio/wav',
          'Content-Length': String(wav.length),
          'Cache-Control': 'public, max-age=86400',
          ...corsHeaders(url.origin),
        },
      });
    } catch (err: any) {
      // 502 (not 503) on purpose: the client's apiFetch retries 429/503, and a
      // quota wall would burn three round-trips per turn. The player treats
      // this as "use the device voice" instead.
      return Response.json(
        { error: err.message || 'Audio synthesis failed', code: 'TTS_UNAVAILABLE' },
        { status: 502, headers: corsHeaders(url.origin) },
      );
    }
  }

  return Response.json({ error: 'Not Found' }, { status: 404, headers: corsHeaders(url.origin) });
};
