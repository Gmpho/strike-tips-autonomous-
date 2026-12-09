import React, { useState, useEffect, useRef } from 'react';
import {
  Radio,
  Play,
  Pause,
  RotateCcw,
  Sparkles,
  Volume2,
  VolumeX,
  FastForward,
  Loader2,
  Headphones,
  CheckCircle2,
  Calendar,
  Layers,
  Flame,
  Award,
  Clock,
  ChevronDown,
  ChevronUp,
  Mic,
  Smartphone,
} from 'lucide-react';
import { motion } from 'framer-motion';
import { useHUD } from '../hooks/useHUD';
import { apiFetch } from '../lib/api-fetch';
import { accessToken } from '../lib/supabase-auth';
import {
  episodeStamp,
  formatClock,
  totalRuntime,
  turnStamps,
} from '../lib/podcast-time';
import {
  cancelSpeech,
  deviceVoiceLabel,
  speakLine,
  speechAvailable,
} from '../lib/podcast-speech';

export interface SwarmAgentDialogue {
  speaker: 'host' | 'analyst' | 'stats' | 'scout';
  speakerName: string;
  roleTitle: string;
  voice: 'Kore' | 'Puck' | 'Charon' | 'Fenrir' | 'Zephyr';
  avatar: string;
  text: string;
  audioUrl?: string;
}

export interface PodcastEpisode {
  id: string;
  kind?: 'autonomous' | 'manual';
  regions?: string[];
  autonomousDate?: string;
  createdAt?: string;
  title: string;
  track: string;
  raceFocus: string;
  headline: string;
  durationEst: string;
  timestamp: string;
  dialogue: SwarmAgentDialogue[];
  summary: string[];
}

const EPISODE_STORAGE_KEY = 'strike-podcast-episodes-v1';
const AUDIO_CACHE_NAME = 'strike-podcast-audio-v1';

function hashText(s: string): string {
  let h = 2166136261;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0).toString(36);
}

function loadLocalEpisodes(): PodcastEpisode[] {
  try {
    const raw = localStorage.getItem(EPISODE_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed.filter((e) => e && e.id && Array.isArray(e.dialogue)) : [];
  } catch {
    return [];
  }
}

function saveLocalEpisodes(eps: PodcastEpisode[]): void {
  try {
    localStorage.setItem(EPISODE_STORAGE_KEY, JSON.stringify(eps.slice(0, 20)));
  } catch {
    // Ignore quota errors
  }
}

function mergeEpisodes(primary: PodcastEpisode[], secondary: PodcastEpisode[]): PodcastEpisode[] {
  const seen = new Set<string>();
  const out: PodcastEpisode[] = [];
  for (const ep of [...primary, ...secondary]) {
    if (!ep?.id || seen.has(ep.id)) continue;
    seen.add(ep.id);
    out.push(ep);
  }
  return out.slice(0, 30);
}

const DEFAULT_EPISODE: PodcastEpisode = {
  id: 'pod-live-01',
  title: 'Kenilworth Feature Roundtable: Firealley Edge & Banker Breakdown',
  track: 'Kenilworth',
  raceFocus: 'Race 7 (Pinnacle Stakes)',
  headline: 'Autonomous 4-agent swarm consensus confirms an 8.4% Bayesian edge on Firealley over market favourite Gimme A Prince.',
  durationEst: '3m 12s',
  timestamp: 'Live Trackside',
  summary: [
    'Firealley holds +8.4% model edge against market opening price of 4.2',
    'Middle draw (Stall 4) offers tactical run into Kenilworth straight',
    'Kelly Governor allocates conservative 2.5% half-Kelly staking bankroll',
  ],
  dialogue: [
    {
      speaker: 'host',
      speakerName: 'Sipho Ndlovu',
      roleTitle: 'Lead Paddock Presenter',
      voice: 'Kore',
      avatar: '🎙️',
      text: "Welcome trackside to the Strike Swarm Racing Podcast! We are locked onto Race 7 at Kenilworth. The betting exchanges are turbulent, and our multi-agent model pipeline has flagged an extraordinary edge. Gareth, what is your turn-of-foot model revealing?",
    },
    {
      speaker: 'analyst',
      speakerName: 'Gareth Vance',
      roleTitle: 'Senior Form & Speed Analyst',
      voice: 'Charon',
      avatar: '🏇',
      text: "Sipho, look closely at Firealley in stall four. He clocked the fastest final 400m sectional over course and distance last month. The market is over-weighting Gimme A Prince carrying top weight on good-to-soft turf.",
    },
    {
      speaker: 'stats',
      speakerName: 'Dr. Elena Becker',
      roleTitle: 'Bayesian Edge & Kelly Modeler',
      voice: 'Zephyr',
      avatar: '📊',
      text: "Mathematically, the market implies a 23.8% win rate at 4.2 odds. Our Bayesian Monte Carlo simulation scores Firealley at 32.2%. That gives us a clean 8.4% positive edge — triggering a half-Kelly stake allocation.",
    },
    {
      speaker: 'scout',
      speakerName: 'Tebogo Molefe',
      roleTitle: 'Trackside Scout & Going Reporter',
      voice: 'Puck',
      avatar: '🔍',
      text: "Paddock check confirms Elena's numbers. Firealley is walking calmly, coat is gleaming with zero pre-race agitation, and the rail is running true. He's primed for a massive effort.",
    },
    {
      speaker: 'host',
      speakerName: 'Sipho Ndlovu',
      roleTitle: 'Lead Paddock Presenter',
      voice: 'Kore',
      avatar: '🎙️',
      text: "Superb consensus from the swarm. For all exotic players, Firealley acts as our prime Pick 6 banker, with Silver Operator as the high-odds multiplier. Let's send it to the stalls!",
    },
  ],
};

const SWARM_BADGES: Record<string, { color: string; border: string; bg: string }> = {
  host: { color: 'text-purple-400', border: 'border-purple-500/40', bg: 'bg-purple-500/10' },
  analyst: { color: 'text-amber-400', border: 'border-amber-500/40', bg: 'bg-amber-500/10' },
  stats: { color: 'text-emerald-400', border: 'border-emerald-500/40', bg: 'bg-emerald-500/10' },
  scout: { color: 'text-cyan-400', border: 'border-cyan-500/40', bg: 'bg-cyan-500/10' },
  gemma: { color: 'text-pink-400', border: 'border-pink-500/40', bg: 'bg-pink-500/10' },
};

const FALLBACK_PRESETS: Array<{
  id: string;
  course: string;
  raceNumber: string;
  t: string;
  distance_m: number;
  runners: any[];
  complexity?: 'LOW_RISK' | 'MEDIUM_RISK' | 'HIGH_RISK';
  dsi?: number;
}> = [
  {
    id: 'preset-kenilworth-r7',
    course: 'Kenilworth',
    raceNumber: '7',
    t: '15:45',
    distance_m: 1600,
    complexity: 'MEDIUM_RISK',
    dsi: 1.0,
    runners: [
      { name: 'Firealley', odds: 4.2, edge: 8.4, form: '1-2-1', draw: 4, jockeyName: 'R. Fourie', trainerName: 'J. Snaith', gear: 'Blinkers' },
      { name: 'Master Archie', odds: 6.5, edge: 6.1, form: '3-1-4', draw: 1, jockeyName: 'C. Zackey', trainerName: 'P. Peter' },
      { name: 'Gimme A Prince', odds: 2.8, edge: -1.2, form: '1-1-2', draw: 8, jockeyName: 'K. de Melo', trainerName: 'D. Kannemeyer' },
      { name: 'Silver Operator', odds: 14.0, edge: 3.5, form: '5-4-3', draw: 11, jockeyName: 'G. van Niekerk', trainerName: 'V. Marshall', gear: 'Pacifiers' },
    ],
  },
  {
    id: 'preset-greyville-r4',
    course: 'Greyville',
    raceNumber: '4',
    t: '14:10',
    distance_m: 1200,
    complexity: 'LOW_RISK',
    dsi: 0.75,
    runners: [
      { name: 'Gladatorian', odds: 3.5, edge: 7.2, form: '2-1-1', draw: 2, jockeyName: 'S. Khumalo', trainerName: 'S. Tarry' },
      { name: 'Coin Spinner', odds: 5.0, edge: 4.8, form: '1-4-2', draw: 5, jockeyName: 'A. Mgudlwa', trainerName: 'T. Rivalland' },
      { name: 'Sun Blushed', odds: 8.0, edge: 5.1, form: '3-2-3', draw: 7, jockeyName: 'R. Venniker', trainerName: 'M. Roberts' },
    ],
  },
  {
    id: 'preset-turffontein-r6',
    course: 'Turffontein',
    raceNumber: '6',
    t: '15:20',
    distance_m: 1160,
    complexity: 'HIGH_RISK',
    dsi: 1.25,
    runners: [
      { name: 'Main Defender', odds: 2.1, edge: 9.5, form: '1-1-1', draw: 3, jockeyName: 'C. Maujean', trainerName: 'T. Peter' },
      { name: 'Thunderstruck', odds: 4.8, edge: 5.0, form: '2-1-3', draw: 6, jockeyName: 'P. Strydom', trainerName: 'S. Tarry' },
      { name: 'Rulership', odds: 11.0, edge: 3.2, form: '4-3-1', draw: 9, jockeyName: 'K. Matsunyane', trainerName: 'M. de Kock' },
    ],
  },
];

export const SwarmPodcastView: React.FC = () => {
  const state = useHUD();
  const [savedEpisodes, setSavedEpisodes] = useState<PodcastEpisode[]>(() => loadLocalEpisodes());
  const [episode, setEpisode] = useState<PodcastEpisode>(() => loadLocalEpisodes()[0] || DEFAULT_EPISODE);
  const [currentLineIndex, setCurrentLineIndex] = useState<number>(0);
  const [isPlaying, setIsPlaying] = useState<boolean>(false);
  const [isSynthesizing, setIsSynthesizing] = useState<boolean>(false);
  const [isGenerating, setIsGenerating] = useState<boolean>(false);
  const [muted, setMuted] = useState<boolean>(false);
  const [selectedEngine, setSelectedEngine] = useState<'gemini' | 'groq' | 'gemma4'>('gemini');
  const [errorNote, setErrorNote] = useState<string | null>(null);
  // Measured audio length per `${episodeId}:${turnIndex}`, used for real
  // timestamps once a turn has played.
  const [durations, setDurations] = useState<Record<string, number>>({});
  // Which engine is actually speaking: server TTS or the device voice.
  const [voiceMode, setVoiceMode] = useState<'server' | 'device' | null>(null);
  const [expandedTurns, setExpandedTurns] = useState<Record<number, boolean>>({});

  const audioRef = useRef<HTMLAudioElement | null>(null);
  const audioCacheRef = useRef<Map<string, string>>(new Map());
  const inFlightFetches = useRef<Map<string, Promise<string | null>>>(new Map());
  const limitedUntilRef = useRef<Map<string, number>>(new Map());
  const fallbackTimerRef = useRef<number | null>(null);
  const activeEpisodeIdRef = useRef<string>(episode.id);
  // Server TTS is quota-bound (Gemini free tier: 10 lines/day, Groq needs an
  // org terms acceptance). Two failed lines trip a circuit so the remaining
  // turns go straight to the device voice instead of six doomed round-trips.
  const ttsFailuresRef = useRef<number>(0);
  const ttsBlockedUntilRef = useRef<number>(0);
  // Playback closures outlive a render, so mute must be readable at call time.
  const mutedRef = useRef<boolean>(muted);
  mutedRef.current = muted;
  // Increments on every stop/seek. A device utterance that resolves after the
  // user paused must not advance the broadcast.
  const playTokenRef = useRef<number>(0);

  const clearFallbackTimer = () => {
    if (fallbackTimerRef.current !== null) {
      window.clearTimeout(fallbackTimerRef.current);
      fallbackTimerRef.current = null;
    }
  };

  // Load persisted autonomous + user-generated episodes on mount.
  // A Modal cold start can answer 200 with an empty list, which used to leave
  // the Saved strip blank for a whole page load — retry once before believing it.
  useEffect(() => {
    let alive = true;

    const apply = (data: any): boolean => {
      if (!alive || !data?.episodes?.length) return false;
      const merged = mergeEpisodes(data.episodes, loadLocalEpisodes());
      setSavedEpisodes(merged);
      saveLocalEpisodes(merged);
      // Replace default Kenilworth demo if user hasn't started playing/generating
      setEpisode((curr) => (curr.id === DEFAULT_EPISODE.id ? merged[0] : curr));
      return true;
    };

    const load = async () => {
      try {
        const token = await accessToken();
        const headers: HeadersInit | undefined = token ? { Authorization: `Bearer ${token}` } : undefined;
        const res = await apiFetch('/api/podcast/episodes', { headers });
        const data = res.ok ? await res.json() : null;
        if (apply(data)) return;
      } catch {
        // fall through to the retry
      }
      await new Promise((r) => window.setTimeout(r, 1200));
      if (!alive) return;
      try {
        const token = await accessToken();
        const headers: HeadersInit | undefined = token ? { Authorization: `Bearer ${token}` } : undefined;
        const res = await apiFetch('/api/podcast/episodes', { headers });
        if (res.ok) apply(await res.json());
      } catch {
        // keep the locally cached episodes
      }
    };

    void load();
    return () => {
      alive = false;
    };
  }, []);

  // Collect live races from HUD state or fall back to verified presets
  const rawRaces = Object.values(state.events || {});
  const displayRaces = rawRaces.length > 0 ? rawRaces : FALLBACK_PRESETS;
  const [selectedRaceId, setSelectedRaceId] = useState<string>(() => displayRaces[0]?.id || 'preset-kenilworth-r7');

  // Resolve currently active race and its deep metadata
  const activeRace = displayRaces.find(r => (r.id || `${r.course}-${r.raceNumber}`) === selectedRaceId) || displayRaces[0];
  const courseName = activeRace?.course || 'Kenilworth';
  const raceNum = activeRace?.raceNumber ? `Race ${activeRace.raceNumber}` : 'Race 7';
  const distanceM = activeRace?.distance_m;
  const raceTime = activeRace?.t;
  const runnerCount = activeRace?.runners?.length || 0;
  const topEdgeRunner = (activeRace?.runners || []).slice().sort((a, b) => (Number(b.edge) || 0) - (Number(a.edge) || 0))[0];

  const currentDialogue = episode.dialogue[currentLineIndex];

  // Stop audio, device speech & timers on unmount
  useEffect(() => {
    return () => {
      clearFallbackTimer();
      cancelSpeech();
      if (audioRef.current) {
        audioRef.current.pause();
        audioRef.current = null;
      }
    };
  }, []);

  // A new episode starts with fresh timing and a collapsed script.
  useEffect(() => {
    setDurations({});
    setExpandedTurns({});
    setVoiceMode(null);
    ttsFailuresRef.current = 0;
  }, [episode.id]);

  const lineCacheKey = (ep: PodcastEpisode, lineIdx: number): string => {
    const line = ep.dialogue[lineIdx];
    return `${ep.id}:${lineIdx}:${line?.voice || 'Kore'}:${hashText(line?.text || '')}`;
  };

  // Proactive audio fetcher with Cache API + in-flight deduplication
  const fetchLineAudio = (lineIdx: number, targetEp: PodcastEpisode = episode): Promise<string | null> => {
    if (lineIdx < 0 || lineIdx >= targetEp.dialogue.length) return Promise.resolve(null);
    const key = lineCacheKey(targetEp, lineIdx);
    if (audioCacheRef.current.has(key)) {
      return Promise.resolve(audioCacheRef.current.get(key)!);
    }
    const limitedUntil = limitedUntilRef.current.get(key) || 0;
    if (Date.now() < limitedUntil) return Promise.resolve(null);
    // Circuit open: the TTS key is out of quota, so every further line would
    // burn a round-trip and come back empty. Speak with the device instead.
    if (Date.now() < ttsBlockedUntilRef.current) return Promise.resolve(null);
    if (inFlightFetches.current.has(key)) {
      return inFlightFetches.current.get(key)!;
    }

    const line = targetEp.dialogue[lineIdx];
    const cacheReqUrl = `https://strike.local/tts/${encodeURIComponent(line.voice)}/${hashText(line.text)}`;
    const promise = (async () => {
      try {
        // Check persistent browser Cache API first for 0ms replay
        if (typeof caches !== 'undefined') {
          try {
            const cache = await caches.open(AUDIO_CACHE_NAME);
            const cached = await cache.match(cacheReqUrl);
            if (cached) {
              const blob = await cached.blob();
              const audioUrl = URL.createObjectURL(blob);
              audioCacheRef.current.set(key, audioUrl);
              return audioUrl;
            }
          } catch {}
        }

        const res = await apiFetch('/api/podcast/synthesize-line', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            text: line.text,
            voice: line.voice,
          }),
        });

        if (!res.ok) {
          if (res.status === 429) limitedUntilRef.current.set(key, Date.now() + 60000);
          ttsFailuresRef.current += 1;
          if (ttsFailuresRef.current >= 2) {
            ttsBlockedUntilRef.current = Date.now() + 15 * 60_000;
          }
          throw new Error(`TTS service returned ${res.status}`);
        }

        ttsFailuresRef.current = 0;
        const blob = await res.blob();
        if (typeof caches !== 'undefined') {
          try {
            const cache = await caches.open(AUDIO_CACHE_NAME);
            await cache.put(cacheReqUrl, new Response(blob, { headers: { 'Content-Type': 'audio/wav' } }));
          } catch {}
        }
        const audioUrl = URL.createObjectURL(blob);
        audioCacheRef.current.set(key, audioUrl);
        return audioUrl;
      } catch (err) {
        console.warn(`[Podcast Audio Pre-fetch failed line ${lineIdx}]`, err);
        return null;
      } finally {
        inFlightFetches.current.delete(key);
      }
    })();

    inFlightFetches.current.set(key, promise);
    return promise;
  };

  // Pre-fetch all dialogue turns in a 2-wide worker queue so later turns never stall
  useEffect(() => {
    activeEpisodeIdRef.current = episode.id;
    let cancelled = false;
    const total = episode.dialogue.length;
    if (total === 0) return;

    let nextIdx = 0;
    const worker = async () => {
      while (!cancelled && nextIdx < total) {
        const idx = nextIdx++;
        await fetchLineAudio(idx, episode);
      }
    };
    void Promise.all([worker(), worker()]);
    return () => {
      cancelled = true;
    };
  }, [episode]);

  const recordDuration = (epId: string, lineIdx: number, seconds: number) => {
    if (!(seconds > 0.2)) return;
    setDurations((prev) => {
      const key = `${epId}:${lineIdx}`;
      if (Math.abs((prev[key] || 0) - seconds) < 0.4) return prev;
      return { ...prev, [key]: seconds };
    });
  };

  // Advance the broadcast after a turn finishes (server audio or device voice).
  const finishTurn = (lineIdx: number, epId: string) => {
    if (activeEpisodeIdRef.current !== epId) return;
    if (lineIdx + 1 < episode.dialogue.length) {
      void playLineAudio(lineIdx + 1);
    } else {
      setIsPlaying(false);
      setCurrentLineIndex(0);
    }
  };

  // Device-voice path: used whenever server synthesis is unavailable, so a
  // quota wall never turns the roundtable silent.
  const playDeviceVoice = async (lineIdx: number, epId: string, token: number) => {
    const line = episode.dialogue[lineIdx];
    if (!speechAvailable() || mutedRef.current) {
      // Nothing to play: pace the turn so the script still advances in order.
      const ms = Math.max(2200, line.text.length * 55);
      fallbackTimerRef.current = window.setTimeout(() => {
        fallbackTimerRef.current = null;
        if (playTokenRef.current !== token) return;
        finishTurn(lineIdx, epId);
      }, ms);
      return;
    }
    setIsPlaying(true);
    setVoiceMode('device');
    const seconds = await speakLine(line.text, line.voice, { muted: mutedRef.current });
    if (activeEpisodeIdRef.current !== epId || playTokenRef.current !== token) return;
    recordDuration(epId, lineIdx, seconds);
    finishTurn(lineIdx, epId);
  };

  // Play dialogue line audio with pre-buffered readiness
  const playLineAudio = async (lineIdx: number) => {
    clearFallbackTimer();
    cancelSpeech();
    const token = ++playTokenRef.current;
    if (lineIdx < 0 || lineIdx >= episode.dialogue.length) {
      setIsPlaying(false);
      return;
    }

    const key = lineCacheKey(episode, lineIdx);
    const epId = episode.id;
    setCurrentLineIndex(lineIdx);

    // Ensure next 2 lines are prioritized if not yet cached
    if (lineIdx + 1 < episode.dialogue.length) void fetchLineAudio(lineIdx + 1, episode);
    if (lineIdx + 2 < episode.dialogue.length) void fetchLineAudio(lineIdx + 2, episode);

    try {
      let audioUrl = audioCacheRef.current.get(key);

      if (!audioUrl) {
        setIsSynthesizing(true);
        audioUrl = (await fetchLineAudio(lineIdx, episode)) || undefined;
        setIsSynthesizing(false);
      }

      if (activeEpisodeIdRef.current !== epId) return;
      if (!audioUrl) {
        throw new Error('Server voice unavailable for line ' + lineIdx);
      }

      if (!audioRef.current) {
        audioRef.current = new Audio();
        audioRef.current.preload = 'auto';
      }

      const audio = audioRef.current;
      audio.pause();
      audio.src = audioUrl;
      audio.muted = mutedRef.current;
      // Server TTS (Gemini) can run slow; nudge to a natural broadcast pace.
      audio.playbackRate = 1.12;

      if (audio.readyState < 3) {
        await new Promise<void>((resolve) => {
          const done = () => {
            audio.removeEventListener('canplay', done);
            audio.removeEventListener('error', done);
            resolve();
          };
          audio.addEventListener('canplay', done, { once: true });
          audio.addEventListener('error', done, { once: true });
          window.setTimeout(done, 1500);
        });
      }

      audio.onended = () => {
        if (playTokenRef.current !== token) return;
        recordDuration(epId, lineIdx, audio.duration);
        finishTurn(lineIdx, epId);
      };

      await audio.play();
      setVoiceMode('server');
      setIsPlaying(true);
    } catch (err: any) {
      console.warn('[Podcast Audio Fallback]', err);
      setIsSynthesizing(false);
      await playDeviceVoice(lineIdx, epId, token);
    }
  };

  const togglePlayback = () => {
    clearFallbackTimer();
    if (isPlaying) {
      // Invalidate the in-flight turn so a cancelled device utterance cannot
      // auto-advance after the user pressed pause.
      playTokenRef.current += 1;
      cancelSpeech();
      if (audioRef.current) audioRef.current.pause();
      setIsPlaying(false);
    } else {
      void playLineAudio(currentLineIndex);
    }
  };

  const handleSkipNext = () => {
    clearFallbackTimer();
    cancelSpeech();
    if (audioRef.current) audioRef.current.pause();
    const nextIdx = Math.min(episode.dialogue.length - 1, currentLineIndex + 1);
    void playLineAudio(nextIdx);
  };

  const handleRestart = () => {
    clearFallbackTimer();
    cancelSpeech();
    if (audioRef.current) audioRef.current.pause();
    setCurrentLineIndex(0);
    void playLineAudio(0);
  };

  const selectSavedEpisode = (ep: PodcastEpisode) => {
    clearFallbackTimer();
    playTokenRef.current += 1;
    cancelSpeech();
    if (audioRef.current) audioRef.current.pause();
    setIsPlaying(false);
    setIsSynthesizing(false);
    setCurrentLineIndex(0);
    setEpisode(ep);
  };

  // Generate new episode on chosen live race with live runners & full form context
  const handleGenerateEpisode = async () => {
    clearFallbackTimer();
    playTokenRef.current += 1;
    cancelSpeech();
    setIsGenerating(true);
    setErrorNote(null);
    if (audioRef.current) {
      audioRef.current.pause();
      setIsPlaying(false);
    }

    const runnersPayload = (activeRace?.runners || []).map(r => ({
      name: r.name,
      odds: r.odds,
      edge: typeof r.edge === 'number' ? r.edge : (r.edge ? parseFloat(String(r.edge)) : undefined),
      form: r.form,
      jockey: r.jockeyName,
      trainer: r.trainerName,
      draw: r.draw,
      gear: r.gear,
      daysSinceRun: r.daysSinceRun,
    }));

    try {
      const token = await accessToken();
      const res = await apiFetch('/api/podcast/generate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...(token ? { Authorization: `Bearer ${token}` } : {}) },
        body: JSON.stringify({
          track: courseName,
          raceNumber: raceNum,
          distanceM: distanceM,
          raceTime: raceTime,
          complexity: activeRace?.complexity,
          dsi: activeRace?.dsi,
          engine: selectedEngine,
          runners: runnersPayload,
        }),
      });

      if (!res.ok) {
        let detail = res.statusText;
        try {
          const body = await res.clone().json();
          if (body && typeof body.error === 'string' && body.error) detail = body.error;
        } catch {}
        throw new Error(detail ? `Failed to generate episode: ${detail}` : 'Failed to generate episode.');
      }

      const freshEpisode: PodcastEpisode = await res.json();
      setEpisode(freshEpisode);
      setSavedEpisodes((prev) => {
        const next = mergeEpisodes([freshEpisode], prev);
        saveLocalEpisodes(next);
        return next;
      });
      setCurrentLineIndex(0);
      setIsPlaying(false);
    } catch (err: any) {
      console.error('[Podcast Generation Failed]', err);
      setErrorNote(err.message || 'Generation failed. Check server connection.');
    } finally {
      setIsGenerating(false);
    }
  };

  const measuredDurations: Record<number, number> = {};
  episode.dialogue.forEach((_, idx) => {
    const seconds = durations[`${episode.id}:${idx}`];
    if (seconds) measuredDurations[idx] = seconds;
  });
  const stamps = turnStamps(
    episode.dialogue.map((turn) => turn.text),
    measuredDurations,
  );
  const runtimeSeconds = totalRuntime(stamps);
  const airStamp = episodeStamp(episode.createdAt, episode.autonomousDate);
  const allTurnsExpanded =
    episode.dialogue.length > 0 && episode.dialogue.every((_, idx) => expandedTurns[idx]);

  const toggleAllTurns = () => {
    if (allTurnsExpanded) {
      setExpandedTurns({});
      return;
    }
    const next: Record<number, boolean> = {};
    episode.dialogue.forEach((_, idx) => {
      next[idx] = true;
    });
    setExpandedTurns(next);
  };

  return (
    <div className="flex flex-col gap-5 sm:gap-6 w-full max-w-6xl mx-auto pb-12 min-w-0">
      {/* Header Banner */}
      <div className="relative overflow-hidden rounded-3xl bg-linear-to-br from-[#120826] via-[#0d071a] to-black border border-purple-500/20 p-4 sm:p-6 lg:p-8 shadow-2xl">
        <div className="absolute top-0 right-0 w-96 h-96 bg-purple-600/10 rounded-full blur-3xl pointer-events-none" />
        <div className="absolute bottom-0 left-0 w-80 h-80 bg-emerald-600/10 rounded-full blur-3xl pointer-events-none" />

        <div className="relative z-10 flex flex-col lg:flex-row lg:items-center justify-between gap-4 sm:gap-6">
          <div className="flex flex-col gap-2 max-w-2xl">
            <div className="flex items-center gap-2">
              <span className="px-2.5 py-1 rounded-full bg-purple-500/20 border border-purple-500/30 text-purple-300 text-xs font-black uppercase tracking-wider flex items-center gap-1.5">
                <Radio className="w-3.5 h-3.5 animate-pulse text-purple-400" />
                Autonomous Swarm Podcast
              </span>
              <span className="px-2 py-0.5 rounded-md bg-emerald-500/10 border border-emerald-500/20 text-emerald-400 text-[10px] font-black uppercase">
                Live Turf Intelligence
              </span>
            </div>
            <h1 className="text-2xl sm:text-3xl lg:text-4xl font-black text-white tracking-tight">
              The Strike Swarm Roundtable
            </h1>
            <p className="text-sm text-theme-secondary leading-relaxed">
              Real-time thoroughbred podcast featuring 5 autonomous racing specialists: Paddock Anchor,
              Form Analyst, Bayesian Edge Modeler, Trackside Scout, and Gemma AI analyzing live South African turf.
            </p>
          </div>

          {/* Episode Control Actions */}
          <div className="flex flex-col sm:flex-row sm:flex-wrap items-stretch sm:items-center gap-2.5 sm:gap-3 w-full lg:w-auto lg:shrink-0">
            <select
              value={selectedRaceId}
              onChange={(e) => setSelectedRaceId(e.target.value)}
              className="bg-black/60 border border-purple-500/30 rounded-2xl px-3 py-3 text-sm text-white font-bold focus:outline-none focus:ring-2 focus:ring-purple-500/50 min-h-[48px] w-full sm:w-auto sm:max-w-xs truncate"
              aria-label="Select live race for podcast preview"
            >
              {displayRaces.map((r) => {
                const id = r.id || `${r.course}-${r.raceNumber}`;
                const dist = r.distance_m ? `${r.distance_m}m` : '';
                const time = r.t ? `@ ${r.t}` : '';
                const count = r.runners?.length ? `${r.runners.length} runners` : '';
                return (
                  <option key={id} value={id} className="bg-[#0c0817] text-white">
                    🏇 {r.course} · Race {r.raceNumber || '1'} {time} {dist ? `(${dist})` : ''} {count ? `· ${count}` : ''}
                  </option>
                );
              })}
            </select>

            <select
              value={selectedEngine}
              onChange={(e) => setSelectedEngine(e.target.value as any)}
              className="bg-black/60 border border-purple-500/30 rounded-2xl px-3 py-3 text-sm text-purple-200 font-bold focus:outline-none focus:ring-2 focus:ring-purple-500/50 min-h-[48px] w-full sm:w-auto"
              aria-label="Select podcast scriptwriter engine"
            >
              <option value="gemini" className="bg-[#0c0817]">✨ Gemini 3.8 Flash (Search Grounded · Fast)</option>
              <option value="gemma4" className="bg-[#0c0817]">🧠 Gemma 4 (Google AI Studio · 1.5k Free)</option>
              <option value="groq" className="bg-[#0c0817]">⚡ Groq LPU (Ultra-Fast ~800ms)</option>
            </select>

            <button
              onClick={handleGenerateEpisode}
              disabled={isGenerating}
              className="px-5 py-3 rounded-2xl bg-purple-600 hover:bg-purple-500 text-white font-black text-sm tracking-wide transition-all shadow-lg shadow-purple-600/30 flex items-center justify-center gap-2 disabled:opacity-50 min-h-[48px] w-full sm:w-auto"
            >
              {isGenerating ? (
                <>
                  <Loader2 className="w-4 h-4 animate-spin" />
                  <span>Synthesizing Swarm...</span>
                </>
              ) : (
                <>
                  <Sparkles className="w-4 h-4" />
                  <span>Generate Episode</span>
                </>
              )}
            </button>
          </div>
        </div>

        {/* Live Race Targeted Status Strip */}
        <div className="mt-4 pt-4 border-t border-purple-500/20 flex flex-wrap items-center justify-between gap-3 text-xs">
          <div className="flex items-center gap-2 flex-wrap">
            <span className="px-2.5 py-0.5 rounded-full bg-red-500/20 border border-red-500/40 text-red-300 font-black uppercase text-[10px] flex items-center gap-1.5">
              <span className="w-2 h-2 rounded-full bg-red-500 animate-ping" />
              LIVE RACE TARGETED
            </span>
            <span className="text-white font-black text-sm">
              {courseName} · {raceNum}
            </span>
            {raceTime && (
              <span className="px-2 py-0.5 rounded-md bg-white/5 border border-white/10 text-slate-300">
                Post: <strong className="text-white">{raceTime} CAT</strong>
              </span>
            )}
            {distanceM && (
              <span className="px-2 py-0.5 rounded-md bg-purple-500/15 border border-purple-500/30 text-purple-200">
                {distanceM}m {distanceM <= 1200 ? 'Sprint' : distanceM <= 1600 ? 'Mile' : 'Route'}
              </span>
            )}
            <span className="px-2 py-0.5 rounded-md bg-emerald-500/15 border border-emerald-500/30 text-emerald-300 font-bold">
              {runnerCount} Runners in Field
            </span>
            {activeRace?.dsi !== undefined && (
              <span className="px-2 py-0.5 rounded-md bg-amber-500/15 border border-amber-500/30 text-amber-300 font-mono">
                DSI: {activeRace.dsi.toFixed(2)}x
              </span>
            )}
          </div>

          {topEdgeRunner && Number(topEdgeRunner.edge) > 0 && (
            <div className="flex items-center gap-1.5 text-xs bg-emerald-950/50 border border-emerald-500/40 px-3 py-1 rounded-xl">
              <span className="text-emerald-400 font-bold">Top Value:</span>
              <span className="text-white font-black">{topEdgeRunner.name}</span>
              <span className="px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 font-black">
                +{topEdgeRunner.edge}% Edge
              </span>
            </div>
          )}
        </div>

        {errorNote && (
          <div className="mt-4 p-3 rounded-xl bg-red-500/20 border border-red-500/30 text-xs text-red-200 font-bold">
            {errorNote}
          </div>
        )}
      </div>

      {/* Saved Episodes Strip (Autonomous Daily + User-Generated) */}
      {savedEpisodes.length > 0 && (
        <div className="flex items-center gap-2 overflow-x-auto pb-1 custom-scrollbar">
          <span className="text-[10px] font-black uppercase tracking-widest text-theme-secondary shrink-0 pr-1">
            Saved ({savedEpisodes.length})
          </span>
          {savedEpisodes.map((ep) => {
            const active = ep.id === episode.id;
            const isAuto = ep.kind === 'autonomous';
            const stamp = episodeStamp(ep.createdAt, ep.autonomousDate);
            return (
              <button
                key={ep.id}
                onClick={() => selectSavedEpisode(ep)}
                aria-pressed={active}
                title={`${ep.title} — ${stamp || ep.timestamp}`}
                className={`shrink-0 px-2.5 py-2 rounded-xl border text-left transition-all flex items-center gap-2 ${
                  active
                    ? 'bg-purple-600/25 border-purple-400 text-white shadow-md shadow-purple-500/15'
                    : 'bg-theme-panel/70 border-theme text-theme-secondary hover:text-white hover:border-purple-500/30'
                }`}
              >
                <span className={`text-[9px] font-black uppercase px-1.5 py-0.5 rounded shrink-0 ${
                  isAuto ? 'bg-emerald-500/20 text-emerald-300' : 'bg-purple-500/20 text-purple-300'
                }`}>
                  {isAuto ? 'Daily Auto' : 'Custom'}
                </span>
                <span className="flex flex-col items-start leading-tight min-w-0">
                  <span className="text-xs font-bold max-w-[150px] sm:max-w-[200px] truncate">{ep.track}</span>
                  <span className="text-[9px] opacity-70 font-mono whitespace-nowrap">
                    {stamp || ep.timestamp}
                  </span>
                </span>
              </button>
            );
          })}
        </div>
      )}

      {/* Main Player & Live Dialogue Layout */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        {/* Left Column: Player Console & Swarm Roster */}
        <div className="lg:col-span-5 flex flex-col gap-6">
          {/* Master Episode Player Card */}
          <div className="rounded-3xl bg-theme-panel/90 border border-theme p-4 sm:p-6 flex flex-col gap-4 sm:gap-5 shadow-xl min-w-0">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-white/10 pb-3 sm:pb-4">
              <div className="flex items-center gap-2 text-[11px] sm:text-xs font-bold text-theme-secondary min-w-0">
                <Calendar className="w-3.5 h-3.5 text-purple-400 shrink-0" />
                <span className="truncate">{episode.track} · {episode.raceFocus}</span>
              </div>
              <span className="text-[11px] sm:text-xs font-mono font-bold text-emerald-400 flex items-center gap-1 shrink-0">
                <Flame className="w-3.5 h-3.5 fill-emerald-400" />
                Est. {episode.durationEst}
              </span>
            </div>

            <div className="flex flex-col gap-1.5 min-w-0">
              <h2 className="text-base sm:text-lg font-black text-white leading-snug">
                {episode.title}
              </h2>
              <p className="text-xs text-theme-secondary line-clamp-2">
                {episode.headline}
              </p>
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1 mt-1 text-[10px] font-mono text-theme-secondary">
                {airStamp && (
                  <span className="inline-flex items-center gap-1">
                    <Clock className="w-3 h-3 text-purple-400" />
                    {airStamp}
                  </span>
                )}
                <span className="inline-flex items-center gap-1">
                  <Headphones className="w-3 h-3 text-purple-400" />
                  {episode.dialogue.length} turns · ≈ {formatClock(runtimeSeconds)}
                </span>
                {voiceMode === 'device' && (
                  <span className="inline-flex items-center gap-1 text-amber-300">
                    <Smartphone className="w-3 h-3" />
                    Device voice
                  </span>
                )}
                {voiceMode === 'server' && (
                  <span className="inline-flex items-center gap-1 text-emerald-300">
                    <Mic className="w-3 h-3" />
                    Studio voice
                  </span>
                )}
              </div>
            </div>

            {/* Visual Waveform / Speaker Status */}
            <div className="p-3 sm:p-4 rounded-2xl bg-black/50 border border-white/5 flex flex-col gap-3">
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2.5">
                  <span className="text-2xl">{currentDialogue?.avatar || '🎙️'}</span>
                  <div>
                    <div className="text-xs font-black text-white">
                      {currentDialogue?.speakerName}
                    </div>
                    <div className="text-[10px] text-theme-secondary uppercase tracking-wider">
                      {currentDialogue?.roleTitle}
                    </div>
                  </div>
                </div>

                {isPlaying && (
                  <div className="flex items-center gap-1 h-4">
                    {[0.6, 1, 0.4, 0.9, 0.7].map((_, i) => (
                      <motion.div
                        key={i}
                        className="w-1 bg-purple-400 rounded-full"
                        animate={{ height: ['4px', '16px', '4px'] }}
                        transition={{ repeat: Infinity, duration: 0.8, delay: i * 0.15 }}
                      />
                    ))}
                  </div>
                )}
              </div>

              {/* Progress Bar */}
              <div className="w-full bg-white/10 rounded-full h-1.5 overflow-hidden mt-1">
                <motion.div
                  className="bg-linear-to-r from-purple-500 to-emerald-400 h-full rounded-full"
                  animate={{
                    width: `${((currentLineIndex + 1) / episode.dialogue.length) * 100}%`,
                  }}
                  transition={{ duration: 0.3 }}
                />
              </div>
              <div className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 text-[10px] font-mono text-theme-secondary">
                <span>
                  Turn {currentLineIndex + 1} of {episode.dialogue.length}
                  <span className="opacity-70"> · ≈ {formatClock(stamps[currentLineIndex]?.start ?? 0)}</span>
                </span>
                <span>{isSynthesizing ? 'Buffering voice...' : isPlaying ? 'Broadcasting' : 'Ready'}</span>
              </div>
            </div>

            {/* Playback Controls */}
            <div className="flex items-center justify-between gap-2 pt-1">
              <button
                onClick={() => setMuted(!muted)}
                aria-label={muted ? "Unmute podcast" : "Mute podcast"}
                className="p-3 rounded-2xl bg-white/5 border border-white/10 text-theme-secondary hover:text-white transition-all"
              >
                {muted ? <VolumeX className="w-4 h-4 text-red-400" /> : <Volume2 className="w-4 h-4" />}
              </button>

              <div className="flex items-center gap-2 sm:gap-3">
                <button
                  onClick={handleRestart}
                  aria-label="Restart episode"
                  title="Restart episode from beginning"
                  className="p-3 rounded-2xl bg-white/5 border border-white/10 text-theme-secondary hover:text-white transition-all active:scale-95"
                >
                  <RotateCcw className="w-4 h-4" />
                </button>

                <button
                  onClick={togglePlayback}
                  disabled={isSynthesizing}
                  aria-label={isPlaying ? "Pause podcast" : "Play podcast"}
                  className="w-14 h-14 rounded-2xl bg-purple-600 hover:bg-purple-500 text-white flex items-center justify-center transition-all shadow-lg shadow-purple-600/40 active:scale-95"
                >
                  {isSynthesizing ? (
                    <Loader2 className="w-6 h-6 animate-spin" />
                  ) : isPlaying ? (
                    <Pause className="w-6 h-6 fill-white" />
                  ) : (
                    <Play className="w-6 h-6 fill-white ml-0.5" />
                  )}
                </button>

                <button
                  onClick={handleSkipNext}
                  aria-label="Next speaker turn"
                  title="Skip to next speaker"
                  className="p-3 rounded-2xl bg-white/5 border border-white/10 text-theme-secondary hover:text-white transition-all active:scale-95"
                >
                  <FastForward className="w-4 h-4" />
                </button>
              </div>

              <div className="p-3 rounded-2xl bg-white/5 border border-white/10 text-purple-400">
                <Headphones className="w-4 h-4" />
              </div>
            </div>
          </div>

          {/* Episode Intelligence Consensus Points */}
          <div className="rounded-3xl bg-theme-panel/70 border border-theme p-4 sm:p-6 flex flex-col gap-4">
            <div className="flex items-center gap-2 text-xs font-black uppercase tracking-wider text-purple-400">
              <Award className="w-4 h-4" />
              <span>Swarm Verdict Consensus</span>
            </div>
            <div className="flex flex-col gap-2.5">
              {episode.summary.map((point, i) => (
                <div key={i} className="flex items-start gap-2.5 text-xs text-theme-secondary leading-relaxed">
                  <CheckCircle2 className="w-4 h-4 text-emerald-400 shrink-0 mt-0.5" />
                  <span>{point}</span>
                </div>
              ))}
            </div>
          </div>

          {/* Autonomous Cast Roster Info */}
          <div className="rounded-3xl bg-theme-panel/50 border border-theme p-4 sm:p-5 flex flex-col gap-3">
            <div className="text-[11px] font-black uppercase tracking-wider text-theme-secondary">
              Swarm Specialists Cast
            </div>
            <div className="grid grid-cols-1 min-[380px]:grid-cols-2 gap-2.5">
              {[
                { name: 'Sipho Ndlovu', role: 'Presenter', geminiVoice: 'Kore', color: 'border-purple-500/30' },
                { name: 'Gareth Vance', role: 'Form Analyst', geminiVoice: 'Charon', color: 'border-amber-500/30' },
                { name: 'Dr. Elena Becker', role: 'Bayesian Edge', geminiVoice: 'Zephyr', color: 'border-emerald-500/30' },
                { name: 'Tebogo Molefe', role: 'Track Scout', geminiVoice: 'Puck', color: 'border-cyan-500/30' },
              ].map((c, idx) => (
                <div key={idx} className={`p-2.5 rounded-xl bg-black/40 border ${c.color} flex flex-col gap-0.5`}>
                  <span className="text-xs font-bold text-white truncate">{c.name}</span>
                  <span className="text-[10px] text-theme-secondary truncate">{c.role}</span>
                  <span className="text-[9px] font-mono text-purple-400/80 truncate">
                    {voiceMode === 'device'
                      ? deviceVoiceLabel(c.geminiVoice)
                      : `Gemini ${c.geminiVoice}`}
                  </span>
                </div>
              ))}
            </div>
          </div>
        </div>

        {/* Right Column: Live Broadcast Interactive Transcript */}
        <div className="lg:col-span-7 flex flex-col gap-3 sm:gap-4 min-w-0">
          <div className="flex items-center justify-between gap-2 px-1 sm:px-2">
            <div className="flex items-center gap-2 min-w-0">
              <Layers className="w-4 h-4 text-purple-400 shrink-0" />
              <h3 className="text-xs sm:text-sm font-black text-white uppercase tracking-wider truncate">
                Live Broadcast Script
              </h3>
              <span className="hidden md:inline text-[10px] font-mono text-theme-secondary whitespace-nowrap">
                {episode.dialogue.length} turns · ≈ {formatClock(runtimeSeconds)}
              </span>
            </div>
            <button
              onClick={toggleAllTurns}
              aria-expanded={allTurnsExpanded}
              className="shrink-0 inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-white/5 border border-theme text-[10px] font-black uppercase tracking-wider text-theme-secondary hover:text-white transition-all"
            >
              {allTurnsExpanded ? <ChevronUp className="w-3 h-3" /> : <ChevronDown className="w-3 h-3" />}
              {allTurnsExpanded ? 'Collapse' : 'Expand all'}
            </button>
          </div>
          <p className="px-1 sm:px-2 text-[10px] text-theme-secondary/80 -mt-1.5 sm:-mt-2">
            Tap a turn to listen · ≈ marks a timestamp estimated until that turn has played
          </p>

          <div className="flex flex-col gap-2.5 sm:gap-3 max-h-[62vh] lg:max-h-[680px] overflow-y-auto pr-0.5 sm:pr-1 custom-scrollbar">
            {episode.dialogue.map((turn, idx) => {
              const isTurnActive = idx === currentLineIndex;
              const badge = SWARM_BADGES[turn.speaker] || SWARM_BADGES.host;
              const expanded = !!expandedTurns[idx];
              const clamp = !expanded && !isTurnActive;
              const stamp = stamps[idx];

              return (
                <motion.div
                  key={idx}
                  role="button"
                  tabIndex={0}
                  aria-label={`Play turn ${idx + 1}, ${turn.speakerName}`}
                  onClick={() => playLineAudio(idx)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      void playLineAudio(idx);
                    }
                  }}
                  className={`p-3 sm:p-5 rounded-2xl border transition-all cursor-pointer relative overflow-hidden focus:outline-none focus-visible:ring-2 focus-visible:ring-purple-500/60 ${
                    isTurnActive
                      ? 'bg-purple-900/25 border-purple-500/60 shadow-lg shadow-purple-500/10 ring-1 ring-purple-500/40'
                      : 'bg-theme-panel/70 border-theme hover:bg-theme-panel hover:border-purple-500/30'
                  }`}
                  whileHover={{ scale: 1.005 }}
                  transition={{ duration: 0.15 }}
                >
                  {isTurnActive && (
                    <div className="absolute top-0 left-0 bottom-0 w-1 bg-purple-500 animate-pulse" />
                  )}

                  <div className="flex items-start gap-2.5 sm:gap-3.5">
                    <span className="text-xl sm:text-2xl shrink-0 select-none mt-0.5">{turn.avatar}</span>
                    <div className="flex flex-col gap-1 flex-1 min-w-0">
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                        <span className="text-[11px] sm:text-xs font-black text-white truncate max-w-[50%] sm:max-w-none">
                          {turn.speakerName}
                        </span>
                        <span className={`px-1.5 sm:px-2 py-0.5 rounded-md text-[8px] sm:text-[9px] font-black uppercase tracking-wider ${badge.bg} ${badge.color} border ${badge.border} max-w-[60%] truncate`}>
                          {turn.roleTitle}
                        </span>
                        <span className="ml-auto inline-flex items-center gap-1 text-[9px] sm:text-[10px] font-mono text-theme-secondary opacity-80 whitespace-nowrap">
                          <Clock className="w-2.5 h-2.5" />
                          {stamp?.approximate ? '≈' : ''}{formatClock(stamp?.start ?? 0)}
                        </span>
                      </div>

                      <p className={`text-[11px] sm:text-sm leading-relaxed mt-1 break-words ${
                        isTurnActive ? 'text-purple-100 font-medium' : 'text-theme-secondary'
                      } ${clamp ? 'line-clamp-3' : ''}`}>
                        "{turn.text}"
                      </p>

                      <div className="flex items-center justify-between gap-2 mt-0.5">
                        {turn.text.length > 180 ? (
                          <button
                            onClick={(e) => {
                              e.stopPropagation();
                              setExpandedTurns((prev) => ({ ...prev, [idx]: !prev[idx] }));
                            }}
                            className="text-[10px] font-black uppercase tracking-wider text-purple-300 hover:text-purple-200"
                          >
                            {expanded ? 'Show less' : 'Read full turn'}
                          </button>
                        ) : (
                          <span />
                        )}
                        <span className="text-[9px] sm:text-[10px] font-mono text-theme-secondary opacity-60 truncate">
                          {turn.voice}
                        </span>
                      </div>
                    </div>
                  </div>
                </motion.div>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
};
