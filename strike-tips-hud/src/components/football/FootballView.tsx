import React, { useEffect, useMemo, useState } from 'react';
import {
  Activity,
  BarChart2,
  Bell,
  Bookmark,
  ChevronDown,
  ChevronUp,
  Lock,
  RefreshCw,
  RotateCcw,
  Search,
  Trash2,
  Unlock,
} from 'lucide-react';
import { apiFetch } from '../../lib/api-fetch';
import { STORAGE_KEYS, loadLocalJson, saveLocalJson, loadCachedEntry, saveCachedEntry } from '../../lib/local-prefs';
import {
  BetSlipWidget,
  type BetSlipLeg,
  type ResolvedBetSlipLeg,
} from './BetSlipWidget';
import { ClubBadge } from './ClubBadge';
import { LiveScoreTicker } from './LiveScoreTicker';
import { MatchCenterDrawer } from './MatchCenterDrawer';
import { OddsButton } from './OddsButton';
import {
  DEFAULT_ALERT_RULES,
  LEAGUE_ORDER,
  LEAGUES,
  formatOdds,
  type AlertRuleConfig,
  type CoreLeague,
  type FootballMarketKey,
  type GoalAlert,
  type LeagueCode,
  type OddsFormat,
  type OddsQuote,
  type SampleFixture,
  type SampleResult,
} from './sampleData';

type FootballTab = 'today' | 'value' | 'alerts';
type ResultOutcomeFilter = 'ALL' | 'H' | 'D' | 'A';

interface FootballSystemFilters {
  btts: boolean;
  over25: boolean;
  over35: boolean;
  cleanSheet: boolean;
  outcome: ResultOutcomeFilter;
}

interface FootballSystemPreset {
  id: string;
  name: string;
  filters: FootballSystemFilters;
  builtIn?: boolean;
}

interface StoredSlipState {
  legs: BetSlipLeg[];
  stake: number;
}

const LEAGUE_OPTIONS: Array<{ code: LeagueCode; label: string }> = [
  { code: 'ALL', label: 'All' },
  ...LEAGUE_ORDER.map((code) => ({ code, label: LEAGUES[code].shortLabel })),
];

const TAB_OPTIONS: Array<{ id: FootballTab; label: string }> = [
  { id: 'today', label: 'Today' },
  { id: 'value', label: 'Value' },
  { id: 'alerts', label: 'Alerts' },
];

const DEFAULT_SYSTEM_FILTERS: FootballSystemFilters = {
  btts: false,
  over25: false,
  over35: false,
  cleanSheet: false,
  outcome: 'ALL',
};

const BUILT_IN_PRESETS: FootballSystemPreset[] = [
  { id: 'builtin-btts-o25', name: 'BTTS + O2.5', filters: { btts: true, over25: true, over35: false, cleanSheet: false, outcome: 'ALL' }, builtIn: true },
  { id: 'builtin-home-wins', name: 'Home Wins', filters: { btts: false, over25: false, over35: false, cleanSheet: false, outcome: 'H' }, builtIn: true },
  { id: 'builtin-clean-sheets', name: 'Clean Sheets', filters: { btts: false, over25: false, over35: false, cleanSheet: true, outcome: 'ALL' }, builtIn: true },
];

function parseResultScore(score: string): [number, number] | null {
  const m = /(\d+)\s*[–-]\s*(\d+)/.exec(score);
  if (!m) return null;
  return [Number(m[1]), Number(m[2])];
}

function sameSystemFilters(a: FootballSystemFilters, b: FootballSystemFilters): boolean {
  return a.btts === b.btts && a.over25 === b.over25 && a.over35 === b.over35 && a.cleanSheet === b.cleanSheet && a.outcome === b.outcome;
}

function asQuote(v: any): OddsQuote {
  const n = typeof v?.current === 'number' ? v.current : (typeof v === 'number' ? v : null);
  return { current: n && n > 1 ? n : null, previous: n && n > 1 ? n : null, direction: 'flat', changedAt: 0 };
}

function emptyStats() {
  return {
    possession: [0, 0] as [number, number],
    shots: [0, 0] as [number, number],
    onTarget: [0, 0] as [number, number],
    corners: [0, 0] as [number, number],
    dangerousAttacks: [0, 0] as [number, number],
    yellowCards: [0, 0] as [number, number],
    redCards: [0, 0] as [number, number],
  };
}

function normalizeFixture(raw: any): SampleFixture | null {
  if (!raw || typeof raw !== 'object') return null;
  const league = String(raw.league || '').toUpperCase() as CoreLeague;
  if (!LEAGUES[league]) return null;
  const markets = raw.markets || {};
  const best = raw.bestEdge || raw.best_edge || null;
  const bestMarket = (best?.market_key || '1') as FootballMarketKey;
  const bookOdds = Number(best?.book_odds || 0);
  const fairOdds = Number(best?.fair_odds || 0);
  const edgePct = Number(best?.edge_pct || 0);
  const kelly = Number(best?.kelly_fraction || 0) * 100;
  const home = raw.home || {};
  const away = raw.away || {};
  const score = raw.score || {};
  const status = String(raw.status || 'scheduled');
  const isLive = status === 'live' || raw.isLive === true;
  const isFinished = status === 'finished' || raw.isFinished === true;
  const phase = String(raw.phase || '').toLowerCase();
  const isHalftime = phase === 'halftime' || phase === 'half time';
  const liveClock = isHalftime ? 'HT' : `${Number(raw.minute || 0) || 'Live'}'`;
  return {
    id: String(raw.id || raw.fixture_id || ''),
    league,
    leagueLabel: String(raw.leagueLabel || LEAGUES[league].label),
    home: {
      name: String(home.name || 'Home'),
      code: String(home.code || 'HOM'),
      primaryColor: String(home.primaryColor || '#334155'),
      accentColor: String(home.accentColor || '#94a3b8'),
      logoUrl: home.logoUrl || undefined,
    },
    away: {
      name: String(away.name || 'Away'),
      code: String(away.code || 'AWY'),
      primaryColor: String(away.primaryColor || '#334155'),
      accentColor: String(away.accentColor || '#94a3b8'),
      logoUrl: away.logoUrl || undefined,
    },
    kickoff: String(raw.kickoffDisplay || raw.kickoff_iso || raw.kickoff || ''),
    countdown: isLive ? liveClock : (isFinished ? 'FT' : String(raw.kickoffDisplay || '')),
    bookmaker: String(raw.bookmaker || 'Market'),
    markets: {
      home: asQuote(markets.home),
      draw: asQuote(markets.draw),
      away: asQuote(markets.away),
      over25: asQuote(markets.over25),
      under25: asQuote(markets.under25),
      bttsYes: asQuote(markets.bttsYes),
      bttsNo: asQuote(markets.bttsNo),
    },
    fairOdds: { home: fairOdds || 0, draw: 0, away: 0 },
    bestMarket,
    bestBookOdds: bookOdds,
    bestFairOdds: fairOdds,
    bestFairProb: Number(best?.fair_prob || 0),
    bestEdgePct: edgePct,
    kellyPct: kelly,
    isFreePick: false,
    isLive,
    minute: Number(raw.minute || 0),
    score: {
      home: score.home === null || score.home === undefined ? null : Number(score.home),
      away: score.away === null || score.away === undefined ? null : Number(score.away),
    },
    stats: emptyStats(),
    momentum: [],
    events: [],
    h2h: { homeWins: 0, draws: 0, awayWins: 0, avgGoals: 0, bttsPct: 0, recent: [] },
    lineups: {
      home: { formation: '-', coach: '-', starters: [], bench: [], substitutions: [] },
      away: { formation: '-', coach: '-', starters: [], bench: [], substitutions: [] },
    },
  };
}

// Raw fixture payloads include repeated `edges` arrays (~1.2 MB for 300
// fixtures) which is too large for localStorage. Keep only the fields
// normalizeFixture() reads so the last snapshot fits comfortably offline.
function slimFixtureForCache(raw: any): any {
  const markets = raw?.markets || {};
  const q = (v: any) => (typeof v?.current === 'number' ? v.current : typeof v === 'number' ? v : null);
  const team = (t: any) => ({
    name: t?.name,
    code: t?.code,
    primaryColor: t?.primaryColor,
    accentColor: t?.accentColor,
    logoUrl: t?.logoUrl,
  });
  const best = raw?.bestEdge || raw?.best_edge || null;
  return {
    id: raw?.id ?? raw?.fixture_id,
    league: raw?.league,
    leagueLabel: raw?.leagueLabel,
    kickoff: raw?.kickoff,
    kickoffDisplay: raw?.kickoffDisplay,
    bookmaker: raw?.bookmaker,
    status: raw?.status,
    phase: raw?.phase,
    isLive: raw?.isLive,
    isFinished: raw?.isFinished,
    minute: raw?.minute,
    score: raw?.score,
    home: team(raw?.home),
    away: team(raw?.away),
    markets: {
      home: q(markets.home),
      draw: q(markets.draw),
      away: q(markets.away),
      over25: q(markets.over25),
      under25: q(markets.under25),
      bttsYes: q(markets.bttsYes),
      bttsNo: q(markets.bttsNo),
    },
    bestEdge: best
      ? {
          market_key: best.market_key,
          book_odds: best.book_odds,
          fair_odds: best.fair_odds,
          fair_prob: best.fair_prob,
          edge_pct: best.edge_pct,
          kelly_fraction: best.kelly_fraction,
        }
      : null,
  };
}

function normalizeResult(raw: any): SampleResult | null {
  if (!raw || typeof raw !== 'object') return null;
  const league = String(raw.league || '').toUpperCase() as CoreLeague;
  if (!LEAGUES[league]) return null;
  const home = raw.home || {};
  const away = raw.away || {};
  return {
    id: String(raw.id || `${league}-${home.name}-${away.name}-${raw.dateLabel}`),
    league,
    leagueLabel: String(raw.leagueLabel || LEAGUES[league].label),
    dateLabel: String(raw.dateLabel || ''),
    home: { name: String(home.name || 'Home'), code: String(home.code || 'HOM'), primaryColor: String(home.primaryColor || '#334155'), accentColor: String(home.accentColor || '#94a3b8'), logoUrl: home.logoUrl || undefined },
    away: { name: String(away.name || 'Away'), code: String(away.code || 'AWY'), primaryColor: String(away.primaryColor || '#334155'), accentColor: String(away.accentColor || '#94a3b8'), logoUrl: away.logoUrl || undefined },
    score: String(raw.score || '-'),
    htScore: String(raw.htScore || '-'),
    possession: [Number(raw.possession?.[0] || 0), Number(raw.possession?.[1] || 0)],
    shots: [Number(raw.shots?.[0] || 0), Number(raw.shots?.[1] || 0)],
    onTarget: [Number(raw.onTarget?.[0] || 0), Number(raw.onTarget?.[1] || 0)],
    yellowCards: [Number(raw.yellowCards?.[0] || 0), Number(raw.yellowCards?.[1] || 0)],
    corners: [Number(raw.corners?.[0] || 0), Number(raw.corners?.[1] || 0)],
  };
}

function getQuoteByMarket(fixture: SampleFixture, key: FootballMarketKey): OddsQuote {
  switch (key) {
    case '1': return fixture.markets.home;
    case 'X': return fixture.markets.draw;
    case '2': return fixture.markets.away;
    case 'O2.5': return fixture.markets.over25;
    case 'U2.5': return fixture.markets.under25;
    case 'BTTS Y': return fixture.markets.bttsYes;
    case 'BTTS N': return fixture.markets.bttsNo;
  }
}

interface FootballViewProps {
  onOpenStats?: () => void;
}

export const FootballView: React.FC<FootballViewProps> = ({ onOpenStats }) => {
  const bootFixtures = useMemo(() => {
    const cached = loadCachedEntry<any[]>(STORAGE_KEYS.FOOTBALL_FIXTURES_CACHE);
    if (!cached || !Array.isArray(cached.data)) return null;
    const normalized = cached.data.map(normalizeFixture).filter(Boolean) as SampleFixture[];
    return normalized.length > 0 ? { savedAt: cached.savedAt, fixtures: normalized } : null;
  }, []);
  const bootResults = useMemo(() => {
    const cached = loadCachedEntry<any[]>(STORAGE_KEYS.FOOTBALL_RESULTS_CACHE);
    if (!cached || !Array.isArray(cached.data)) return null;
    const normalized = cached.data.map(normalizeResult).filter(Boolean) as SampleResult[];
    return normalized.length > 0 ? { savedAt: cached.savedAt, results: normalized } : null;
  }, []);

  const [fixtures, setFixtures] = useState<SampleFixture[]>(() => bootFixtures?.fixtures ?? []);
  const [results, setResults] = useState<SampleResult[]>(() => bootResults?.results ?? []);
  const [loading, setLoading] = useState(() => !bootFixtures);
  const [error, setError] = useState<string | null>(null);
  const [resultsError, setResultsError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<string | null>(() => bootFixtures?.savedAt ?? null);
  const [usingCache, setUsingCache] = useState(false);

  const [goalAlert, setGoalAlert] = useState<GoalAlert | null>(null);
  const [selectedFixtureId, setSelectedFixtureId] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<FootballTab>('today');
  const [leagueFilter, setLeagueFilter] = useState<LeagueCode>('ALL');
  const [query, setQuery] = useState('');
  const [oddsFormat, setOddsFormat] = useState<OddsFormat>('decimal');
  const [previewPro, setPreviewPro] = useState(false);
  const [expandedResultId, setExpandedResultId] = useState<string | null>(() => bootResults?.results[0]?.id ?? null);
  const [rules, setRules] = useState<AlertRuleConfig[]>(DEFAULT_ALERT_RULES);

  const [slipLegs, setSlipLegs] = useState<BetSlipLeg[]>(() => {
    const saved = loadLocalJson<StoredSlipState | null>(STORAGE_KEYS.BET_SLIP, null);
    return Array.isArray(saved?.legs) ? saved.legs : [];
  });
  const [slipStake, setSlipStake] = useState<number>(() => {
    const saved = loadLocalJson<StoredSlipState | null>(STORAGE_KEYS.BET_SLIP, null);
    return typeof saved?.stake === 'number' && saved.stake > 0 ? saved.stake : 100;
  });
  const [isSlipOpen, setIsSlipOpen] = useState<boolean>(false);

  const [systemFilters, setSystemFilters] = useState<FootballSystemFilters>(DEFAULT_SYSTEM_FILTERS);
  const [customPresets, setCustomPresets] = useState<FootballSystemPreset[]>(() => {
    const saved = loadLocalJson<FootballSystemPreset[]>(STORAGE_KEYS.FOOTBALL_PRESETS, []);
    return Array.isArray(saved) ? saved.filter((p) => p && typeof p.name === 'string') : [];
  });
  const [newPresetName, setNewPresetName] = useState('');
  const [showPresetForm, setShowPresetForm] = useState(false);

  useEffect(() => { saveLocalJson<StoredSlipState>(STORAGE_KEYS.BET_SLIP, { legs: slipLegs, stake: slipStake }); }, [slipLegs, slipStake]);
  useEffect(() => { saveLocalJson(STORAGE_KEYS.FOOTBALL_PRESETS, customPresets); }, [customPresets]);

  const loadFixtures = async (signal?: AbortSignal) => {
    try {
      setError(null);
      const res = await apiFetch('/api/football/fixtures?source=live&include_prices=true&limit=300', { signal });
      if (!res.ok) throw new Error(`Fixtures request failed (${res.status})`);
      const data = await res.json();
      const list = Array.isArray(data?.fixtures) ? data.fixtures : [];
      const normalized = list.map(normalizeFixture).filter(Boolean) as SampleFixture[];
      setFixtures(normalized);
      if (normalized.length > 0) {
        saveCachedEntry(STORAGE_KEYS.FOOTBALL_FIXTURES_CACHE, list.map(slimFixtureForCache));
      }
      setLastUpdated(typeof data?.fetched_at === 'string' ? data.fetched_at : new Date().toISOString());
      setUsingCache(false);
    } catch (e: any) {
      if (e?.name === 'AbortError') return;
      const cached = loadCachedEntry<any[]>(STORAGE_KEYS.FOOTBALL_FIXTURES_CACHE);
      const cachedNormalized = cached && Array.isArray(cached.data)
        ? cached.data.map(normalizeFixture).filter(Boolean) as SampleFixture[]
        : [];
      if (cachedNormalized.length > 0) {
        // Offline / backend unreachable: paint the last saved snapshot so
        // Today, Value and Alerts remain viewable instead of blanking.
        setFixtures(cachedNormalized);
        setLastUpdated(cached?.savedAt ?? null);
        setUsingCache(true);
        setError(null);
      } else {
        setError(e?.message || 'Failed to load fixtures');
        setFixtures((prev) => prev);
      }
    } finally {
      setLoading(false);
    }
  };

  const loadResults = async (signal?: AbortSignal) => {
    try {
      setResultsError(null);
      const res = await apiFetch('/api/football/results?days=5&limit=60', { signal });
      if (!res.ok) throw new Error(`Results request failed (${res.status})`);
      const data = await res.json();
      const list = Array.isArray(data?.results) ? data.results : [];
      const normalized = list.map(normalizeResult).filter(Boolean) as SampleResult[];
      setResults(normalized);
      if (normalized.length > 0) {
        saveCachedEntry(STORAGE_KEYS.FOOTBALL_RESULTS_CACHE, list);
      }
      setExpandedResultId((prev) => prev && normalized.some((r) => r.id === prev) ? prev : (normalized[0]?.id ?? null));
    } catch (e: any) {
      if (e?.name === 'AbortError') return;
      const cached = loadCachedEntry<any[]>(STORAGE_KEYS.FOOTBALL_RESULTS_CACHE);
      const cachedNormalized = cached && Array.isArray(cached.data)
        ? cached.data.map(normalizeResult).filter(Boolean) as SampleResult[]
        : [];
      if (cachedNormalized.length > 0) {
        setResults(cachedNormalized);
        setExpandedResultId((prev) => prev && cachedNormalized.some((r) => r.id === prev) ? prev : (cachedNormalized[0]?.id ?? null));
        setResultsError(null);
      } else {
        setResultsError(e?.message || 'Failed to load results');
        setResults((prev) => prev);
      }
    }
  };

  useEffect(() => {
    const ctrl = new AbortController();
    void loadFixtures(ctrl.signal);
    void loadResults(ctrl.signal);
    const t = window.setInterval(() => { void loadFixtures(); }, 90000);
    const onOnline = () => { void loadFixtures(); void loadResults(); };
    const onOffline = () => setUsingCache(true);
    window.addEventListener('online', onOnline);
    window.addEventListener('offline', onOffline);
    return () => {
      ctrl.abort();
      window.clearInterval(t);
      window.removeEventListener('online', onOnline);
      window.removeEventListener('offline', onOffline);
    };
  }, []);

  const normalizedQuery = query.trim().toLowerCase();

  const filteredFixtures = useMemo(() => {
    return fixtures.filter((f) => {
      if (leagueFilter !== 'ALL' && f.league !== leagueFilter) return false;
      if (!normalizedQuery) return true;
      return (
        f.home.name.toLowerCase().includes(normalizedQuery) ||
        f.away.name.toLowerCase().includes(normalizedQuery) ||
        f.leagueLabel.toLowerCase().includes(normalizedQuery)
      );
    });
  }, [fixtures, leagueFilter, normalizedQuery]);

  const leagueSearchResults = useMemo(() => {
    return results.filter((r) => {
      if (leagueFilter !== 'ALL' && r.league !== leagueFilter) return false;
      if (!normalizedQuery) return true;
      return (
        r.home.name.toLowerCase().includes(normalizedQuery) ||
        r.away.name.toLowerCase().includes(normalizedQuery) ||
        r.leagueLabel.toLowerCase().includes(normalizedQuery)
      );
    });
  }, [results, leagueFilter, normalizedQuery]);

  const filteredResults = useMemo(() => {
    return leagueSearchResults.filter((r) => {
      const parsed = parseResultScore(r.score);
      if (!parsed) return true;
      const [h, a] = parsed;
      const total = h + a;
      if (systemFilters.btts && !(h > 0 && a > 0)) return false;
      if (systemFilters.over25 && total <= 2) return false;
      if (systemFilters.over35 && total <= 3) return false;
      if (systemFilters.cleanSheet && !(h === 0 || a === 0)) return false;
      if (systemFilters.outcome === 'H' && h <= a) return false;
      if (systemFilters.outcome === 'D' && h !== a) return false;
      if (systemFilters.outcome === 'A' && a <= h) return false;
      return true;
    });
  }, [leagueSearchResults, systemFilters]);

  const resultRollup = useMemo(() => {
    const count = filteredResults.length;
    if (count === 0) return { count: 0, bttsPct: 0, over25Pct: 0, avgGoals: 0, homePct: 0, drawPct: 0, awayPct: 0 };
    let btts = 0, over25 = 0, goals = 0, home = 0, draw = 0, away = 0;
    for (const r of filteredResults) {
      const parsed = parseResultScore(r.score);
      if (!parsed) continue;
      const [h, a] = parsed;
      goals += h + a;
      if (h > 0 && a > 0) btts += 1;
      if (h + a > 2) over25 += 1;
      if (h > a) home += 1;
      else if (h === a) draw += 1;
      else away += 1;
    }
    return { count, bttsPct: Math.round((btts / count) * 100), over25Pct: Math.round((over25 / count) * 100), avgGoals: goals / count, homePct: Math.round((home / count) * 100), drawPct: Math.round((draw / count) * 100), awayPct: Math.round((away / count) * 100) };
  }, [filteredResults]);

  const hasActiveSystemFilter = !sameSystemFilters(systemFilters, DEFAULT_SYSTEM_FILTERS);
  const allPresets = useMemo(() => [...BUILT_IN_PRESETS, ...customPresets], [customPresets]);

  const saveCurrentPreset = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = newPresetName.trim();
    if (!trimmed) return;
    setCustomPresets((prev) => [...prev, { id: `custom-${Date.now()}`, name: trimmed.slice(0, 28), filters: { ...systemFilters } }]);
    setNewPresetName('');
    setShowPresetForm(false);
  };

  const deleteCustomPreset = (id: string) => setCustomPresets((prev) => prev.filter((p) => p.id !== id));

  const topEdge = useMemo(() => {
    const pool = (filteredFixtures.length ? filteredFixtures : fixtures).filter((f) => f.bestEdgePct > 0);
    return [...pool].sort((a, b) => b.bestEdgePct - a.bestEdgePct)[0] ?? null;
  }, [filteredFixtures, fixtures]);

  const selectedFixture = useMemo(() => {
    if (!selectedFixtureId) return null;
    return fixtures.find((f) => f.id === selectedFixtureId) ?? null;
  }, [fixtures, selectedFixtureId]);

  const triggeredAlerts = useMemo(() => {
    const hits: Array<{ rule: AlertRuleConfig; fixture: SampleFixture; reason: string }> = [];
    for (const rule of rules) {
      if (!rule.enabled) continue;
      for (const fixture of fixtures) {
        if (rule.league !== 'ALL' && fixture.league !== rule.league) continue;
        const totalSot = fixture.stats.onTarget[0] + fixture.stats.onTarget[1];
        if (rule.requireTiedLate) {
          const tied = fixture.score.home === fixture.score.away;
          if (!fixture.isLive || !tied || fixture.minute < 70) continue;
          if (totalSot < (rule.minSot ?? 0)) continue;
          hits.push({ rule, fixture, reason: `${fixture.minute}' tied ${fixture.score.home}–${fixture.score.away} · ${totalSot} SOT` });
          continue;
        }
        if (fixture.bestEdgePct >= rule.minEdgePct) {
          hits.push({ rule, fixture, reason: `${fixture.bestMarket} edge +${fixture.bestEdgePct.toFixed(1)}% · Fair ${formatOdds(fixture.bestFairOdds, oddsFormat)} vs ${formatOdds(fixture.bestBookOdds, oddsFormat)}` });
        }
      }
    }
    return hits;
  }, [fixtures, rules, oddsFormat]);

  const toggleRule = (id: string) => setRules((prev) => prev.map((r) => (r.id === id ? { ...r, enabled: !r.enabled } : r)));

  const isSelectionActive = (fixtureId: string, marketKey: FootballMarketKey) => slipLegs.some((leg) => leg.fixtureId === fixtureId && leg.marketKey === marketKey);

  const toggleSlipSelection = (fixture: SampleFixture, marketKey: FootballMarketKey, marketLabel: string, odds: number) => {
    if (!odds || odds <= 1) return;
    setSlipLegs((prev) => {
      const existsSame = prev.some((leg) => leg.fixtureId === fixture.id && leg.marketKey === marketKey);
      if (existsSame) return prev.filter((leg) => leg.fixtureId !== fixture.id);
      const next = prev.filter((leg) => leg.fixtureId !== fixture.id);
      if (prev.length === 0 && typeof window !== 'undefined' && window.innerWidth >= 1024) setIsSlipOpen(true);
      return [...next, { fixtureId: fixture.id, marketKey, marketLabel, oddsAtAdd: odds }];
    });
  };

  const resolvedSlipLegs = useMemo<ResolvedBetSlipLeg[]>(() => {
    return slipLegs.map((leg) => {
      const fixture = fixtures.find((f) => f.id === leg.fixtureId) ?? null;
      if (!fixture) return { ...leg, fixture: null, liveOdds: leg.oddsAtAdd, direction: 'flat' };
      const liveQuote = getQuoteByMarket(fixture, leg.marketKey);
      const liveOdds = typeof liveQuote.current === 'number' && liveQuote.current > 1 ? liveQuote.current : leg.oddsAtAdd;
      return { ...leg, fixture, liveOdds, direction: liveQuote.direction };
    });
  }, [slipLegs, fixtures]);

  const topEdgeLeague = topEdge ? LEAGUES[topEdge.league] : null;

  return (
    <div className="flex flex-col gap-5 w-full pb-24">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div className="min-w-0">
          <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-theme-primary text-balance">Football</h1>
          <p className="text-xs sm:text-sm text-theme-secondary opacity-75 mt-1">
            Live fixtures & market odds · standings/results · Dixon-Coles edge model
            {lastUpdated ? <span className="tabular"> · updated {new Date(lastUpdated).toLocaleTimeString()}</span> : null}
          </p>
        </div>

        <div className="flex items-center gap-2 shrink-0 flex-wrap">
          <button type="button" onClick={() => { void loadFixtures(); void loadResults(); }} className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-semibold rounded-lg border border-theme bg-theme-secondary text-theme-primary hover:border-emerald-500/40 transition-colors whitespace-nowrap shrink-0">
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            <span>Refresh</span>
          </button>
          {onOpenStats && (
            <button type="button" onClick={onOpenStats} className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-semibold rounded-lg border border-theme bg-theme-secondary text-theme-primary hover:border-emerald-500/40 transition-colors whitespace-nowrap shrink-0">
              <BarChart2 className="w-3.5 h-3.5 text-emerald-400" />
              <span>Enhanced Stats</span>
            </button>
          )}
          <div className="flex items-center p-1 rounded-lg bg-theme-secondary border border-theme" role="group" aria-label="Odds format">
            <button type="button" onClick={() => setOddsFormat('decimal')} className={`px-3 py-1.5 text-xs font-semibold rounded-md transition-colors whitespace-nowrap shrink-0 ${oddsFormat === 'decimal' ? 'bg-emerald-600 text-white' : 'text-theme-secondary hover:text-theme-primary'}`}>Decimal</button>
            <button type="button" onClick={() => setOddsFormat('fractional')} className={`px-3 py-1.5 text-xs font-semibold rounded-md transition-colors whitespace-nowrap shrink-0 ${oddsFormat === 'fractional' ? 'bg-emerald-600 text-white' : 'text-theme-secondary hover:text-theme-primary'}`}>Fractional</button>
          </div>
          <button type="button" onClick={() => setPreviewPro((v) => !v)} className={`inline-flex items-center gap-1.5 px-3 py-2 text-xs font-semibold rounded-lg border transition-colors whitespace-nowrap shrink-0 ${previewPro ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-400' : 'bg-theme-secondary border-theme text-theme-secondary hover:text-theme-primary'}`}>
            {previewPro ? <Unlock className="w-3.5 h-3.5" /> : <Lock className="w-3.5 h-3.5" />}
            {previewPro ? 'Pro view' : 'Free view'}
          </button>
        </div>
      </div>

      <LiveScoreTicker
        fixtures={fixtures}
        isPlaying={false}
        onTogglePlay={() => { /* live data mode: no simulation */ }}
        onSelectFixture={(id) => setSelectedFixtureId(id)}
        goalAlert={goalAlert}
        onDismissAlert={() => setGoalAlert(null)}
      />

      <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
        <div className="relative flex-1 max-w-md">
          <Search className="w-4 h-4 text-theme-secondary opacity-60 absolute left-3.5 top-1/2 -translate-y-1/2 pointer-events-none" />
          <input type="search" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search league or club..." aria-label="Search football leagues or clubs" className="w-full h-11 pl-10 pr-4 rounded-xl bg-theme-panel border border-theme text-sm text-theme-primary placeholder:text-theme-secondary placeholder:opacity-50 focus:outline-none focus:border-emerald-500/60" />
        </div>
        <div className="flex items-center gap-1 p-1 rounded-xl bg-theme-panel border border-theme overflow-x-auto custom-scrollbar">
          {LEAGUE_OPTIONS.map((opt) => {
            const leagueMeta = opt.code === 'ALL' ? null : LEAGUES[opt.code as CoreLeague];
            return (
              <button key={opt.code} type="button" onClick={() => setLeagueFilter(opt.code)} className={`inline-flex items-center gap-1.5 px-3 py-2 min-h-[38px] text-xs font-semibold rounded-lg transition-colors whitespace-nowrap shrink-0 ${leagueFilter === opt.code ? 'bg-theme-secondary text-theme-primary border border-emerald-500/40' : 'text-theme-secondary opacity-75 hover:opacity-100 border border-transparent'}`}>
                {leagueMeta && <ClubBadge name={leagueMeta.label} code={leagueMeta.shortLabel} primaryColor={leagueMeta.primaryColor} accentColor={leagueMeta.accentColor} logoUrl={leagueMeta.logoUrl} size="xs" variant="league" />}
                <span>{opt.label}</span>
              </button>
            );
          })}
        </div>
      </div>

      {usingCache && fixtures.length > 0 && (
        <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-200">
          Offline — showing last saved football data{lastUpdated ? ` from ${new Date(lastUpdated).toLocaleString()}` : ''}. Value and Alerts use this saved snapshot; reconnect to refresh.
        </div>
      )}

      {error && !(usingCache && fixtures.length > 0) && (
        <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">
          Live football feed unavailable: {error}
        </div>
      )}

      {topEdge && topEdgeLeague && (
        <section className="rounded-2xl border border-theme bg-theme-panel p-4 sm:p-6">
          <div className="flex flex-col gap-4 md:flex-row md:items-center md:justify-between">
            <div className="min-w-0">
              <div className="flex items-center gap-2 text-xs text-emerald-400 font-semibold">
                <ClubBadge name={topEdgeLeague.label} code={topEdgeLeague.shortLabel} primaryColor={topEdgeLeague.primaryColor} accentColor={topEdgeLeague.accentColor} logoUrl={topEdgeLeague.logoUrl} size="xs" variant="league" />
                <span className="truncate">Best Edge · {topEdge.leagueLabel} · {topEdge.isLive ? `Live ${topEdge.countdown}` : topEdge.kickoff}</span>
              </div>
              <div className="flex items-center gap-2.5 mt-2 flex-wrap">
                <span className="inline-flex items-center gap-2 text-lg sm:text-2xl font-bold text-theme-primary">
                  <ClubBadge name={topEdge.home.name} code={topEdge.home.code} primaryColor={topEdge.home.primaryColor} accentColor={topEdge.home.accentColor} logoUrl={topEdge.home.logoUrl} size="md" />
                  <span>{topEdge.home.name}</span>
                </span>
                <span className="text-sm sm:text-base tabular font-bold text-theme-secondary opacity-70">{topEdge.isLive ? `${topEdge.score.home}–${topEdge.score.away}` : 'vs'}</span>
                <span className="inline-flex items-center gap-2 text-lg sm:text-2xl font-bold text-theme-primary">
                  <span>{topEdge.away.name}</span>
                  <ClubBadge name={topEdge.away.name} code={topEdge.away.code} primaryColor={topEdge.away.primaryColor} accentColor={topEdge.away.accentColor} logoUrl={topEdge.away.logoUrl} size="md" />
                </span>
              </div>
              <p className="text-xs sm:text-sm text-theme-secondary opacity-80 mt-2">
                Market {topEdge.bestMarket} · {topEdge.bookmaker} price <span className="tabular font-semibold text-theme-primary">{formatOdds(topEdge.bestBookOdds, oddsFormat)}</span> vs fair <span className="tabular font-semibold text-theme-primary">{formatOdds(topEdge.bestFairOdds, oddsFormat)}</span>
              </p>
            </div>
            <div className="flex items-center gap-4 shrink-0 flex-wrap">
              <div><p className="text-xs text-theme-secondary opacity-65">Edge</p><p className="text-xl font-bold tabular text-emerald-400">+{topEdge.bestEdgePct.toFixed(1)}%</p></div>
              <div><p className="text-xs text-theme-secondary opacity-65">Half-Kelly</p><p className="text-xl font-bold tabular text-theme-primary">{topEdge.kellyPct.toFixed(1)}%</p></div>
              <button type="button" onClick={() => setSelectedFixtureId(topEdge.id)} className="px-3.5 py-2.5 min-h-[44px] rounded-xl border border-theme bg-theme-secondary hover:border-emerald-500/40 text-theme-primary text-xs font-semibold transition-colors whitespace-nowrap shrink-0 inline-flex items-center gap-1.5"><Activity className="w-3.5 h-3.5 text-emerald-400" />Match Center</button>
              <button type="button" onClick={() => setActiveTab('value')} className="px-4 py-2.5 min-h-[44px] rounded-xl bg-emerald-600 hover:bg-emerald-500 text-white text-xs font-semibold transition-colors whitespace-nowrap shrink-0">Open Value Board</button>
            </div>
          </div>
        </section>
      )}

      <nav aria-label="Football sections" className="flex items-center gap-1 border-b border-theme overflow-x-auto custom-scrollbar">
        {TAB_OPTIONS.map((tab) => {
          const active = activeTab === tab.id;
          return (
            <button key={tab.id} type="button" onClick={() => setActiveTab(tab.id)} className={`px-4 py-3 text-sm font-semibold border-b-2 transition-colors whitespace-nowrap shrink-0 ${active ? 'border-emerald-500 text-theme-primary' : 'border-transparent text-theme-secondary opacity-70 hover:opacity-100'}`}>
              {tab.label}{tab.id === 'value' && !previewPro ? ' (Pro)' : ''}
            </button>
          );
        })}
      </nav>

      {activeTab === 'today' && (
        <div className="flex flex-col gap-5">
          <section className="rounded-2xl border border-theme bg-theme-panel p-4 flex flex-col gap-3">
            <div className="flex flex-col gap-2.5 lg:flex-row lg:items-center lg:justify-between">
              <div className="flex items-center gap-1.5 flex-wrap">
                <span className="inline-flex items-center gap-1 text-xs font-semibold text-theme-secondary mr-1"><Bookmark className="w-3.5 h-3.5 text-emerald-400" />Systems:</span>
                {allPresets.map((preset) => {
                  const active = sameSystemFilters(systemFilters, preset.filters);
                  return (
                    <span key={preset.id} className="inline-flex items-center">
                      <button type="button" onClick={() => setSystemFilters(active ? DEFAULT_SYSTEM_FILTERS : { ...preset.filters })} className={`px-2.5 py-1.5 text-xs font-semibold border transition-colors whitespace-nowrap ${preset.builtIn ? 'rounded-lg' : 'rounded-l-lg'} ${active ? 'bg-emerald-600 border-emerald-500 text-white' : 'bg-theme-secondary border-theme text-theme-secondary hover:text-theme-primary'}`}>{preset.name}</button>
                      {!preset.builtIn && <button type="button" onClick={() => deleteCustomPreset(preset.id)} aria-label={`Delete preset ${preset.name}`} className="px-1.5 py-1.5 text-xs border border-l-0 border-theme rounded-r-lg bg-theme-secondary text-theme-secondary hover:text-rose-400 transition-colors"><Trash2 className="w-3 h-3" /></button>}
                    </span>
                  );
                })}
                <button type="button" onClick={() => setShowPresetForm((v) => !v)} className="px-2.5 py-1.5 rounded-lg border border-dashed border-theme text-xs font-semibold text-emerald-400 hover:bg-theme-secondary transition-colors whitespace-nowrap">{showPresetForm ? 'Cancel' : '+ Save Preset'}</button>
                {hasActiveSystemFilter && <button type="button" onClick={() => setSystemFilters(DEFAULT_SYSTEM_FILTERS)} className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg text-xs font-semibold text-theme-secondary hover:text-theme-primary transition-colors"><RotateCcw className="w-3 h-3" />Reset</button>}
              </div>
              {showPresetForm && (
                <form onSubmit={saveCurrentPreset} className="flex items-center gap-2">
                  <input type="text" value={newPresetName} onChange={(e) => setNewPresetName(e.target.value)} placeholder="Preset name (e.g. High Goals)" maxLength={28} className="h-8 px-2.5 rounded-lg bg-theme-secondary border border-theme text-xs text-theme-primary placeholder:text-theme-secondary placeholder:opacity-50 focus:outline-none focus:border-emerald-500/60" />
                  <button type="submit" disabled={!newPresetName.trim()} className="h-8 px-3 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white text-xs font-semibold transition-colors whitespace-nowrap">Save</button>
                </form>
              )}
            </div>
            <div className="flex items-center gap-1.5 flex-wrap">
              {([{ key: 'btts', label: 'BTTS' }, { key: 'over25', label: 'Over 2.5' }, { key: 'over35', label: 'Over 3.5' }, { key: 'cleanSheet', label: 'Clean Sheet' }] as const).map((chip) => {
                const active = systemFilters[chip.key];
                return <button key={chip.key} type="button" onClick={() => setSystemFilters((prev) => ({ ...prev, [chip.key]: !prev[chip.key] }))} aria-pressed={active} className={`px-2.5 py-1 rounded-lg border text-xs font-semibold transition-colors whitespace-nowrap ${active ? 'bg-emerald-500/15 border-emerald-500/40 text-emerald-400' : 'bg-theme-secondary border-theme text-theme-secondary hover:text-theme-primary'}`}>{chip.label}</button>;
              })}
              <div className="inline-flex items-center p-0.5 rounded-lg bg-theme-secondary border border-theme ml-1">
                {([{ id: 'ALL', label: 'All' }, { id: 'H', label: 'H' }, { id: 'D', label: 'D' }, { id: 'A', label: 'A' }] as const).map((opt) => (
                  <button key={opt.id} type="button" onClick={() => setSystemFilters((prev) => ({ ...prev, outcome: opt.id }))} aria-pressed={systemFilters.outcome === opt.id} className={`px-2 py-1 text-xs font-semibold rounded-md transition-colors ${systemFilters.outcome === opt.id ? 'bg-theme-panel text-theme-primary shadow-sm' : 'text-theme-secondary opacity-70 hover:opacity-100'}`}>{opt.label}</button>
                ))}
              </div>
            </div>
            <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2.5 pt-2 border-t border-theme">
              <div><p className="text-[11px] text-theme-secondary opacity-65">Sample</p><p className="text-sm font-bold tabular text-theme-primary">{resultRollup.count} matches</p></div>
              <div><p className="text-[11px] text-theme-secondary opacity-65">BTTS %</p><p className="text-sm font-bold tabular text-emerald-400">{resultRollup.bttsPct}%</p></div>
              <div><p className="text-[11px] text-theme-secondary opacity-65">Over 2.5 %</p><p className="text-sm font-bold tabular text-theme-primary">{resultRollup.over25Pct}%</p></div>
              <div><p className="text-[11px] text-theme-secondary opacity-65">Avg Goals</p><p className="text-sm font-bold tabular text-theme-primary">{resultRollup.avgGoals.toFixed(2)}</p></div>
              <div><p className="text-[11px] text-theme-secondary opacity-65">Home Win %</p><p className="text-sm font-bold tabular text-theme-primary">{resultRollup.homePct}%</p></div>
              <div><p className="text-[11px] text-theme-secondary opacity-65">Draw / Away %</p><p className="text-sm font-bold tabular text-theme-primary">{resultRollup.drawPct}% <span className="opacity-60">/</span> {resultRollup.awayPct}%</p></div>
            </div>
          </section>

          <section className="rounded-2xl border border-theme bg-theme-panel overflow-hidden">
            <div className="px-4 sm:px-5 py-4 border-b border-theme flex items-center justify-between gap-3">
              <div>
                <h2 className="text-base font-bold text-theme-primary">Fixtures & Odds</h2>
                <p className="text-xs text-theme-secondary opacity-75 mt-0.5">Live market prices · click odds to add to slip · open Match Center for details</p>
              </div>
              <span className="text-xs text-theme-secondary opacity-70 tabular">{filteredFixtures.length} fixtures</span>
            </div>

            {loading ? (
              <div className="px-4 py-10 text-sm text-theme-secondary opacity-80">Loading live fixtures…</div>
            ) : filteredFixtures.length === 0 ? (
              <div className="px-4 py-10 text-sm text-theme-secondary opacity-80">
                No fixtures available for this filter right now. {error ? 'The live feed returned an error.' : 'Try another league or refresh.'}
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-sm">
                  <thead>
                    <tr className="text-left text-xs text-theme-secondary opacity-75 border-b border-theme">
                      <th className="py-3 pl-4 pr-3 font-semibold">League</th>
                      <th className="py-3 px-3 font-semibold">Kickoff / Status</th>
                      <th className="py-3 px-3 font-semibold">Match</th>
                      <th className="py-3 px-3 font-semibold">1</th>
                      <th className="py-3 px-3 font-semibold">X</th>
                      <th className="py-3 px-3 font-semibold">2</th>
                      <th className="py-3 px-3 font-semibold">Best Edge</th>
                      <th className="py-3 pl-3 pr-4 font-semibold text-right">Action</th>
                    </tr>
                  </thead>
                  <tbody>
                    {filteredFixtures.map((fixture) => {
                      const locked = !previewPro && !fixture.isFreePick && fixture.bestEdgePct >= 8;
                      const leagueMeta = LEAGUES[fixture.league];
                      return (
                        <tr key={fixture.id} className="border-b border-theme last:border-b-0 hover:bg-theme-secondary transition-colors">
                          <td className="py-3.5 pl-4 pr-3">
                            <span className="inline-flex items-center gap-2 text-xs font-semibold text-theme-primary whitespace-nowrap">
                              <ClubBadge name={leagueMeta.label} code={leagueMeta.shortLabel} primaryColor={leagueMeta.primaryColor} accentColor={leagueMeta.accentColor} logoUrl={leagueMeta.logoUrl} size="xs" variant="league" />
                              <span>{leagueMeta.shortLabel}</span>
                            </span>
                          </td>
                          <td className="py-3.5 px-3 text-theme-secondary whitespace-nowrap">
                            {fixture.isLive ? <span className="text-emerald-400 font-semibold tabular">{fixture.countdown === 'HT' ? 'HT' : `Live ${fixture.minute ? `${fixture.minute}'` : ''}`}</span> : <span className="tabular">{fixture.kickoff}</span>}
                          </td>
                          <td className="py-3.5 px-3 font-semibold text-theme-primary min-w-[280px]">
                            <div className="flex items-center gap-2">
                              <ClubBadge name={fixture.home.name} code={fixture.home.code} primaryColor={fixture.home.primaryColor} accentColor={fixture.home.accentColor} logoUrl={fixture.home.logoUrl} size="sm" />
                              <span className="truncate">{fixture.home.name}</span>
                              <span className="text-theme-secondary opacity-50 font-normal text-xs shrink-0 tabular">{fixture.score.home != null && fixture.score.away != null ? `${fixture.score.home}–${fixture.score.away}` : 'vs'}</span>
                              <span className="truncate">{fixture.away.name}</span>
                              <ClubBadge name={fixture.away.name} code={fixture.away.code} primaryColor={fixture.away.primaryColor} accentColor={fixture.away.accentColor} logoUrl={fixture.away.logoUrl} size="sm" />
                            </div>
                          </td>
                          <td className="py-3.5 px-3 min-w-[84px]"><OddsButton label="1" quote={fixture.markets.home} format={oddsFormat} compact selected={isSelectionActive(fixture.id, '1')} onClick={() => toggleSlipSelection(fixture, '1', 'Home Win (1)', fixture.markets.home.current ?? 0)} /></td>
                          <td className="py-3.5 px-3 min-w-[84px]"><OddsButton label="X" quote={fixture.markets.draw} format={oddsFormat} compact selected={isSelectionActive(fixture.id, 'X')} onClick={() => toggleSlipSelection(fixture, 'X', 'Draw (X)', fixture.markets.draw.current ?? 0)} /></td>
                          <td className="py-3.5 px-3 min-w-[84px]"><OddsButton label="2" quote={fixture.markets.away} format={oddsFormat} compact selected={isSelectionActive(fixture.id, '2')} onClick={() => toggleSlipSelection(fixture, '2', 'Away Win (2)', fixture.markets.away.current ?? 0)} /></td>
                          <td className="py-3.5 px-3">
                            {locked ? (
                              <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-amber-400"><Lock className="w-3.5 h-3.5" />Pro</span>
                            ) : fixture.bestEdgePct > 0 ? (
                              <span className="text-emerald-400 font-bold tabular">+{fixture.bestEdgePct.toFixed(1)}%</span>
                            ) : (
                              <span className="text-theme-secondary opacity-60 text-xs">No priced edge</span>
                            )}
                          </td>
                          <td className="py-3.5 pl-3 pr-4 text-right">
                            <button type="button" onClick={() => setSelectedFixtureId(fixture.id)} className="px-3 py-2 min-h-[38px] rounded-lg border border-theme bg-theme-secondary text-xs font-semibold text-theme-primary hover:border-emerald-500/40 transition-colors whitespace-nowrap">Match Center</button>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          <section className="rounded-2xl border border-theme bg-theme-panel overflow-hidden">
            <div className="px-4 sm:px-5 py-4 border-b border-theme flex items-center justify-between gap-3">
              <div>
                <h2 className="text-base font-bold text-theme-primary">Recent Results</h2>
                <p className="text-xs text-theme-secondary opacity-75 mt-0.5">Real finished matches (last 5 days)</p>
              </div>
              <span className="text-xs text-theme-secondary opacity-70 tabular">{filteredResults.length} shown</span>
            </div>
            {resultsError && <div className="px-4 py-3 text-sm text-rose-300 border-b border-theme bg-rose-500/10">Results feed unavailable: {resultsError}</div>}
            {filteredResults.length === 0 ? (
              <div className="px-4 py-10 text-sm text-theme-secondary opacity-80">No recent results for this filter.</div>
            ) : (
              <div className="divide-y divide-theme/70">
                {filteredResults.map((res) => {
                  const expanded = expandedResultId === res.id;
                  const [h, a] = parseResultScore(res.score) ?? [0, 0];
                  const totalGoals = h + a;
                  return (
                    <div key={res.id}>
                      <button type="button" onClick={() => setExpandedResultId(expanded ? null : res.id)} className="w-full text-left px-4 sm:px-5 py-3.5 flex flex-col gap-3 md:flex-row md:items-center hover:bg-theme-secondary transition-colors">
                        <div className="md:w-44 shrink-0">
                          <p className="text-[11px] font-semibold uppercase tracking-wide text-theme-secondary opacity-70">{res.leagueLabel}</p>
                          <p className="text-xs text-theme-secondary opacity-60 mt-0.5 tabular">{res.dateLabel}</p>
                        </div>
                        <div className="flex-1 min-w-0">
                          <div className="flex items-center gap-2 flex-wrap">
                            <span className="text-xs font-semibold text-theme-secondary opacity-70">FT</span>
                            <span className="text-sm font-bold text-theme-primary tabular">{res.score}</span>
                            <span className="text-xs text-theme-secondary opacity-55">(HT {res.htScore})</span>
                          </div>
                          <div className="flex items-center gap-2 mt-1.5 text-sm font-bold text-theme-primary flex-wrap">
                            <span className="inline-flex items-center gap-1.5"><ClubBadge name={res.home.name} code={res.home.code} primaryColor={res.home.primaryColor} accentColor={res.home.accentColor} logoUrl={res.home.logoUrl} size="xs" /><span>{res.home.name}</span></span>
                            <span className="opacity-45 font-normal text-xs">vs</span>
                            <span className="inline-flex items-center gap-1.5"><ClubBadge name={res.away.name} code={res.away.code} primaryColor={res.away.primaryColor} accentColor={res.away.accentColor} logoUrl={res.away.logoUrl} size="xs" /><span>{res.away.name}</span></span>
                          </div>
                        </div>
                        <div className="flex items-center gap-2 shrink-0">
                          <span className={`px-2 py-1 rounded-md text-[11px] font-semibold border ${h > 0 && a > 0 ? 'text-emerald-400 border-emerald-500/30 bg-emerald-500/10' : 'text-theme-secondary border-theme bg-theme-secondary'}`}>BTTS {h > 0 && a > 0 ? 'Yes' : 'No'}</span>
                          <span className={`px-2 py-1 rounded-md text-[11px] font-semibold border ${totalGoals > 2 ? 'text-emerald-400 border-emerald-500/30 bg-emerald-500/10' : 'text-theme-secondary border-theme bg-theme-secondary'}`}>O2.5 {totalGoals > 2 ? 'Yes' : 'No'}</span>
                          {expanded ? <ChevronUp className="w-4 h-4 text-theme-secondary" /> : <ChevronDown className="w-4 h-4 text-theme-secondary" />}
                        </div>
                      </button>
                      {expanded && (
                        <div className="px-4 sm:px-5 pb-4 pt-1 bg-theme-secondary/30 border-t border-theme/60">
                          <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 text-xs">
                            <div><p className="text-theme-secondary opacity-70">Shots (SOT)</p><p className="font-semibold text-theme-primary tabular">{res.shots[0]} ({res.onTarget[0]}) – {res.shots[1]} ({res.onTarget[1]})</p></div>
                            <div><p className="text-theme-secondary opacity-70">Possession</p><p className="font-semibold text-theme-primary tabular">{res.possession[0]}% – {res.possession[1]}%</p></div>
                            <div><p className="text-theme-secondary opacity-70">Corners</p><p className="font-semibold text-theme-primary tabular">{res.corners[0]} – {res.corners[1]}</p></div>
                            <div><p className="text-theme-secondary opacity-70">Cards</p><p className="font-semibold text-theme-primary tabular">{res.yellowCards[0]} – {res.yellowCards[1]} yellow</p></div>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </section>
        </div>
      )}

      {activeTab === 'value' && (
        <section className="rounded-2xl border border-theme bg-theme-panel overflow-hidden">
          <div className="px-4 sm:px-5 py-4 border-b border-theme flex items-center justify-between gap-3">
            <div>
              <h2 className="text-base font-bold text-theme-primary">Value Board</h2>
              <p className="text-xs text-theme-secondary opacity-75 mt-0.5">Live market prices vs Dixon-Coles fair odds (standings-based strengths)</p>
            </div>
            {!previewPro && <span className="text-[11px] px-2 py-1 rounded-md border border-amber-500/30 bg-amber-500/10 text-amber-300">Pro preview mode off</span>}
          </div>
          {filteredFixtures.filter((f) => f.bestEdgePct > 0).length === 0 ? (
            <div className="px-4 py-10 text-sm text-theme-secondary opacity-80">No priced value edges right now. This is honest — no fake picks.</div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left text-xs text-theme-secondary opacity-75 border-b border-theme">
                    <th className="py-3 pl-4 pr-3 font-semibold">Match</th>
                    <th className="py-3 px-3 font-semibold">Market</th>
                    <th className="py-3 px-3 font-semibold">Book</th>
                    <th className="py-3 px-3 font-semibold">Fair</th>
                    <th className="py-3 px-3 font-semibold">Edge</th>
                    <th className="py-3 px-3 font-semibold">Kelly</th>
                    <th className="py-3 pl-3 pr-4 font-semibold text-right">Action</th>
                  </tr>
                </thead>
                <tbody>
                  {[...filteredFixtures].filter((f) => f.bestEdgePct > 0).sort((a,b) => b.bestEdgePct - a.bestEdgePct).map((fixture) => {
                    const locked = !previewPro && !fixture.isFreePick && fixture.bestEdgePct >= 8;
                    return (
                      <tr key={fixture.id} className="border-b border-theme last:border-b-0 hover:bg-theme-secondary transition-colors">
                        <td className="py-3.5 pl-4 pr-3 min-w-[260px]">
                          <div className="flex items-center gap-2">
                            <span className="text-xs font-semibold text-theme-secondary opacity-70 w-10 shrink-0">{LEAGUES[fixture.league].shortLabel}</span>
                            <span className="font-semibold text-theme-primary truncate">{fixture.home.name} <span className="opacity-50 font-normal">vs</span> {fixture.away.name}</span>
                          </div>
                          <p className="text-[11px] text-theme-secondary opacity-65 mt-0.5 tabular">{fixture.kickoff}</p>
                        </td>
                        <td className="py-3.5 px-3 font-semibold text-theme-primary">{fixture.bestMarket}</td>
                        <td className="py-3.5 px-3 tabular">{locked ? <span className="text-theme-secondary opacity-50">—</span> : formatOdds(fixture.bestBookOdds, oddsFormat)}</td>
                        <td className="py-3.5 px-3 tabular">{locked ? <span className="text-theme-secondary opacity-50">—</span> : formatOdds(fixture.bestFairOdds, oddsFormat)}</td>
                        <td className="py-3.5 px-3">{locked ? <span className="inline-flex items-center gap-1.5 text-xs font-semibold text-amber-400"><Lock className="w-3.5 h-3.5" />Pro</span> : <span className="text-emerald-400 font-bold tabular">+{fixture.bestEdgePct.toFixed(1)}%</span>}</td>
                        <td className="py-3.5 px-3 tabular text-theme-primary">{locked ? '—' : `${fixture.kellyPct.toFixed(1)}%`}</td>
                        <td className="py-3.5 pl-3 pr-4 text-right"><button type="button" onClick={() => setSelectedFixtureId(fixture.id)} className="px-3 py-2 min-h-[38px] rounded-lg border border-theme bg-theme-secondary text-xs font-semibold text-theme-primary hover:border-emerald-500/40 transition-colors whitespace-nowrap">Match Center</button></td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {activeTab === 'alerts' && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
          <section className="rounded-2xl border border-theme bg-theme-panel overflow-hidden">
            <div className="px-4 sm:px-5 py-4 border-b border-theme">
              <h2 className="text-base font-bold text-theme-primary">Alert Rules</h2>
              <p className="text-xs text-theme-secondary opacity-75 mt-0.5">Local rules evaluated against live fixture data (no mock alerts)</p>
            </div>
            <div className="divide-y divide-theme/70">
              {rules.map((rule) => (
                <label key={rule.id} className="px-4 sm:px-5 py-3.5 flex items-start gap-3 cursor-pointer hover:bg-theme-secondary/40 transition-colors">
                  <input type="checkbox" checked={rule.enabled} onChange={() => toggleRule(rule.id)} className="mt-1 accent-emerald-500" />
                  <div className="min-w-0">
                    <p className="text-sm font-semibold text-theme-primary">{rule.name}</p>
                    <p className="text-xs text-theme-secondary opacity-75 mt-0.5">{rule.description}</p>
                  </div>
                  <span className="ml-auto text-[11px] text-theme-secondary opacity-60 whitespace-nowrap">{rule.league === 'ALL' ? 'All leagues' : rule.league}</span>
                </label>
              ))}
            </div>
          </section>
          <section className="rounded-2xl border border-theme bg-theme-panel overflow-hidden">
            <div className="px-4 sm:px-5 py-4 border-b border-theme flex items-center gap-2">
              <Bell className="w-4 h-4 text-emerald-400" />
              <div>
                <h2 className="text-base font-bold text-theme-primary">Triggered Alerts</h2>
                <p className="text-xs text-theme-secondary opacity-75 mt-0.5">Based on current live feed</p>
              </div>
            </div>
            {triggeredAlerts.length === 0 ? (
              <div className="px-4 py-10 text-sm text-theme-secondary opacity-80">No alerts triggered right now.</div>
            ) : (
              <div className="divide-y divide-theme/70">
                {triggeredAlerts.slice(0, 30).map((hit, idx) => (
                  <button key={`${hit.rule.id}-${hit.fixture.id}-${idx}`} type="button" onClick={() => setSelectedFixtureId(hit.fixture.id)} className="w-full text-left px-4 sm:px-5 py-3.5 hover:bg-theme-secondary/40 transition-colors">
                    <p className="text-sm font-semibold text-theme-primary">{hit.rule.name}</p>
                    <p className="text-xs text-theme-secondary opacity-80 mt-0.5">{hit.fixture.home.name} vs {hit.fixture.away.name} · {hit.reason}</p>
                  </button>
                ))}
              </div>
            )}
          </section>
        </div>
      )}

      <BetSlipWidget
        legs={resolvedSlipLegs}
        stake={slipStake}
        oddsFormat={oddsFormat}
        isOpen={isSlipOpen}
        onToggleOpen={() => setIsSlipOpen((v) => !v)}
        onStakeChange={setSlipStake}
        onRemoveLeg={(fixtureId) => setSlipLegs((prev) => prev.filter((l) => l.fixtureId !== fixtureId))}
        onClearAll={() => setSlipLegs([])}
        onSelectFixture={(id) => setSelectedFixtureId(id)}
      />

      <MatchCenterDrawer
        fixture={selectedFixture}
        oddsFormat={oddsFormat}
        onClose={() => setSelectedFixtureId(null)}
        onJumpToValue={() => { setSelectedFixtureId(null); setActiveTab('value'); }}
        isSelectionActive={isSelectionActive}
        onToggleSelection={toggleSlipSelection}
      />
    </div>
  );
};
