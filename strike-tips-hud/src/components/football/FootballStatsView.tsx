import React, { useEffect, useMemo, useState } from 'react';
import { ArrowDown, ArrowUp, ArrowUpDown, Bell, RefreshCw, Volume2, VolumeX } from 'lucide-react';
import { apiFetch } from '../../lib/api-fetch';
import { STORAGE_KEYS, loadCachedEntry, saveCachedEntry } from '../../lib/local-prefs';
import { useFootballAlertPrefs, useFootballStatsAlertWatcher } from '../../hooks/useFootballAlerts';
import { ClubBadge } from './ClubBadge';
import { LiveMatchesStatsPanel } from './LiveMatchesStatsPanel';
import { MatchCenterDrawer } from './MatchCenterDrawer';
import { LEAGUE_ORDER, LEAGUES, type CoreLeague, type SampleFixture } from './sampleData';

type StatsTab = 'overview' | 'matches' | 'table' | 'halftime' | 'discipline';

interface StandingRow {
  pos: number;
  team: { name: string; code: string; logoUrl?: string; primaryColor?: string; accentColor?: string };
  played: number;
  won: number;
  drawn: number;
  lost: number;
  gf: number;
  ga: number;
  gd: number;
  pts: number;
  note?: string | null;
}

interface LeagueStanding {
  league: CoreLeague;
  label: string;
  short: string;
  table: StandingRow[];
}

interface FootballStatsViewProps {
  onOpenLiveMatches?: () => void;
}

const TAB_ITEMS: Array<{ id: StatsTab; label: string }> = [
  { id: 'overview', label: 'League Pulse' },
  { id: 'matches', label: 'Live Matches' },
  { id: 'table', label: 'Standings' },
  { id: 'halftime', label: 'Half-Time Split' },
  { id: 'discipline', label: 'Discipline & Referees' },
];

function SortIndicator({ active, dir }: { active: boolean; dir: 'asc' | 'desc' }) {
  if (!active) return <ArrowUpDown className="w-3 h-3 opacity-35 inline ml-1" />;
  return dir === 'asc' ? <ArrowUp className="w-3 h-3 text-emerald-400 inline ml-1" /> : <ArrowDown className="w-3 h-3 text-emerald-400 inline ml-1" />;
}

function sanitizeStandings(list: unknown): LeagueStanding[] {
  if (!Array.isArray(list)) return [];
  return list.filter((s: any) => s && LEAGUES[s.league as CoreLeague]) as LeagueStanding[];
}

export const FootballStatsView: React.FC<FootballStatsViewProps> = ({ onOpenLiveMatches }) => {
  const bootStandings = useMemo(() => {
    const cached = loadCachedEntry<any[]>(STORAGE_KEYS.FOOTBALL_STANDINGS_CACHE);
    if (!cached || !Array.isArray(cached.data)) return null;
    const list = sanitizeStandings(cached.data);
    return list.length > 0 ? { savedAt: cached.savedAt, standings: list } : null;
  }, []);

  const [league, setLeague] = useState<CoreLeague>('EPL');
  const [activeTab, setActiveTab] = useState<StatsTab>('overview');
  const [standings, setStandings] = useState<LeagueStanding[]>(() => bootStandings?.standings ?? []);
  const [loading, setLoading] = useState(() => !bootStandings);
  const [error, setError] = useState<string | null>(null);
  const [usingCache, setUsingCache] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<string | null>(() => bootStandings?.savedAt ?? null);
  const [sort, setSort] = useState<{ key: 'pos' | 'pts' | 'gd' | 'gf' | 'ga' | 'played'; dir: 'asc' | 'desc' }>({ key: 'pos', dir: 'asc' });
  const [testFeedback, setTestFeedback] = useState<string | null>(null);
  const [selectedFixture, setSelectedFixture] = useState<SampleFixture | null>(null);

  const {
    prefs: alertPrefs,
    permission: notifPermission,
    updateAudioPref,
    setAllAudio,
    toggleBrowserNotifications,
    sendTest,
  } = useFootballAlertPrefs();

  useFootballStatsAlertWatcher(alertPrefs);

  const audioOn = alertPrefs.audioGoals || alertPrefs.audioOddsShifts;

  const handleQuickAudioToggle = () => {
    setAllAudio(!audioOn);
  };

  const handleTestAlert = async () => {
    const showedSystem = await sendTest();
    setTestFeedback(
      showedSystem
        ? 'Played chime and sent notification.'
        : 'Played notification chime.',
    );
    window.setTimeout(() => setTestFeedback(null), 2600);
  };

  const load = async () => {
    try {
      setLoading(true);
      setError(null);
      const res = await apiFetch('/api/football/standings');
      if (!res.ok) throw new Error(`Standings request failed (${res.status})`);
      const data = await res.json();
      const list = sanitizeStandings(data?.standings);
      setStandings(list);
      if (list.length > 0) {
        saveCachedEntry(STORAGE_KEYS.FOOTBALL_STANDINGS_CACHE, list);
      }
      setLastUpdated(typeof data?.fetched_at === 'string' ? data.fetched_at : new Date().toISOString());
      setUsingCache(false);
    } catch (e: any) {
      const cached = loadCachedEntry<any[]>(STORAGE_KEYS.FOOTBALL_STANDINGS_CACHE);
      const cachedList = cached ? sanitizeStandings(cached.data) : [];
      if (cachedList.length > 0) {
        setStandings(cachedList);
        setLastUpdated(cached?.savedAt ?? null);
        setUsingCache(true);
        setError(null);
      } else {
        setError(e?.message || 'Failed to load standings');
        setStandings((prev) => prev);
      }
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    void load();
    const onOnline = () => { void load(); };
    const onOffline = () => setUsingCache(true);
    window.addEventListener('online', onOnline);
    window.addEventListener('offline', onOffline);
    return () => {
      window.removeEventListener('online', onOnline);
      window.removeEventListener('offline', onOffline);
    };
  }, []);

  const leagueMeta = LEAGUES[league];
  const current = standings.find((s) => s.league === league) || null;
  const rows = useMemo(() => {
    const base = [...(current?.table || [])];
    base.sort((a: any, b: any) => {
      const av = Number(a[sort.key] ?? 0);
      const bv = Number(b[sort.key] ?? 0);
      return sort.dir === 'asc' ? av - bv : bv - av;
    });
    return base;
  }, [current, sort]);

  const toggleSort = (key: typeof sort.key) => {
    setSort((prev) => prev.key === key ? { key, dir: prev.dir === 'asc' ? 'desc' : 'asc' } : { key, dir: key === 'pos' || key === 'ga' ? 'asc' : 'desc' });
  };

  const totals = useMemo(() => {
    const table = current?.table || [];
    const played = table.reduce((s, r) => s + (r.played || 0), 0);
    const goals = table.reduce((s, r) => s + (r.gf || 0), 0);
    const matches = played / 2;
    return { teams: table.length, matches: Math.round(matches), goals, goalsPerGame: matches > 0 ? goals / matches : 0 };
  }, [current]);

  return (
    <div className="flex flex-col gap-5 w-full pb-20">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div className="min-w-0">
          <h1 className="text-2xl sm:text-3xl font-bold tracking-tight text-theme-primary text-balance">Football Stats</h1>
          <p className="text-xs sm:text-sm text-theme-secondary opacity-75 mt-1">Real league standings · no mock data{lastUpdated ? <span className="tabular"> · {usingCache ? 'saved' : 'updated'} {new Date(lastUpdated).toLocaleString()}</span> : null}</p>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          <button
            type="button"
            onClick={handleQuickAudioToggle}
            aria-pressed={audioOn}
            className={`inline-flex items-center gap-1.5 px-3 py-2 min-h-[40px] rounded-xl border text-xs font-semibold transition-colors whitespace-nowrap shrink-0 ${
              audioOn
                ? 'border-emerald-500/50 bg-emerald-500/15 text-emerald-400'
                : 'border-theme bg-theme-panel text-theme-secondary hover:text-theme-primary hover:border-emerald-500/40'
            }`}
          >
            {audioOn ? <Volume2 className="w-3.5 h-3.5" /> : <VolumeX className="w-3.5 h-3.5" />}
            <span>{audioOn ? 'Audio On' : 'Audio Off'}</span>
          </button>
          <button type="button" onClick={() => void load()} className="inline-flex items-center gap-1.5 px-3 py-2 min-h-[40px] rounded-xl border border-theme bg-theme-panel hover:border-emerald-500/40 text-xs font-semibold text-theme-primary transition-colors whitespace-nowrap">
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} /> Refresh
          </button>
          {onOpenLiveMatches && (
            <button type="button" onClick={onOpenLiveMatches} className="inline-flex items-center gap-1.5 px-3.5 py-2 min-h-[40px] rounded-xl border border-theme bg-theme-panel hover:border-emerald-500/40 text-xs font-semibold text-theme-primary transition-colors whitespace-nowrap shrink-0">
              <span>Live Matches & Slip</span>
            </button>
          )}
        </div>
      </div>

      <section aria-label="Football live audio and notification settings" className="rounded-2xl border border-theme bg-theme-panel p-4 flex flex-col gap-3">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div className="min-w-0">
            <h2 className="text-sm font-bold text-theme-primary flex items-center gap-2">
              <Bell className="w-4 h-4 text-emerald-400 shrink-0" />
              <span>Live Football Alerts</span>
            </h2>
            <p className="text-xs text-theme-secondary opacity-75 mt-0.5">
              Uses the same StrikeTips notification chime for live goals and odds shifts.
            </p>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            {testFeedback && (
              <span className="text-xs text-emerald-400 whitespace-nowrap">{testFeedback}</span>
            )}
            <button
              type="button"
              onClick={() => void handleTestAlert()}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 min-h-[34px] rounded-lg border border-theme bg-theme-secondary hover:border-emerald-500/40 text-xs font-semibold text-theme-primary transition-colors whitespace-nowrap shrink-0"
            >
              <Volume2 className="w-3.5 h-3.5 text-emerald-400" />
              <span>Test alert</span>
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-2.5">
          <button
            type="button"
            role="switch"
            aria-checked={alertPrefs.audioGoals}
            onClick={() => updateAudioPref('audioGoals')}
            className={`px-3.5 py-2.5 rounded-xl border text-left flex items-center justify-between gap-3 transition-colors ${
              alertPrefs.audioGoals
                ? 'border-emerald-500/50 bg-emerald-500/10'
                : 'border-theme bg-theme-secondary hover:border-emerald-500/30'
            }`}
          >
            <div className="min-w-0">
              <p className="text-xs font-semibold text-theme-primary">Goal Audio</p>
              <p className="text-[11px] text-theme-secondary opacity-75 truncate">Chime on live score changes</p>
            </div>
            <span className={`w-9 h-5 rounded-full p-0.5 transition-colors shrink-0 flex items-center ${alertPrefs.audioGoals ? 'bg-emerald-500 justify-end' : 'bg-theme-panel border border-theme justify-start'}`}>
              <span className="w-4 h-4 rounded-full bg-white shadow-sm" />
            </span>
          </button>

          <button
            type="button"
            role="switch"
            aria-checked={alertPrefs.audioOddsShifts}
            onClick={() => updateAudioPref('audioOddsShifts')}
            className={`px-3.5 py-2.5 rounded-xl border text-left flex items-center justify-between gap-3 transition-colors ${
              alertPrefs.audioOddsShifts
                ? 'border-emerald-500/50 bg-emerald-500/10'
                : 'border-theme bg-theme-secondary hover:border-emerald-500/30'
            }`}
          >
            <div className="min-w-0">
              <p className="text-xs font-semibold text-theme-primary">Odds Shift Audio</p>
              <p className="text-[11px] text-theme-secondary opacity-75 truncate">Chime on moves ≥ 0.05</p>
            </div>
            <span className={`w-9 h-5 rounded-full p-0.5 transition-colors shrink-0 flex items-center ${alertPrefs.audioOddsShifts ? 'bg-emerald-500 justify-end' : 'bg-theme-panel border border-theme justify-start'}`}>
              <span className="w-4 h-4 rounded-full bg-white shadow-sm" />
            </span>
          </button>

          <button
            type="button"
            role="switch"
            aria-checked={alertPrefs.browserNotifications && notifPermission === 'granted'}
            disabled={notifPermission === 'unsupported'}
            onClick={() => void toggleBrowserNotifications()}
            className={`px-3.5 py-2.5 rounded-xl border text-left flex items-center justify-between gap-3 transition-colors ${
              notifPermission === 'unsupported'
                ? 'border-theme bg-theme-secondary opacity-55 cursor-not-allowed'
                : alertPrefs.browserNotifications && notifPermission === 'granted'
                ? 'border-emerald-500/50 bg-emerald-500/10'
                : 'border-theme bg-theme-secondary hover:border-emerald-500/30'
            }`}
          >
            <div className="min-w-0">
              <p className="text-xs font-semibold text-theme-primary">Browser &amp; App Pop-ups</p>
              <p className="text-[11px] text-theme-secondary opacity-75 truncate">
                {notifPermission === 'unsupported'
                  ? 'Not supported in this browser'
                  : notifPermission === 'denied'
                  ? 'Blocked — allow in App info or browser'
                  : notifPermission === 'granted'
                  ? 'Allowed · sound follows App info / OS'
                  : 'Prompt for OS & PWA notifications'}
              </p>
            </div>
            <span className={`w-9 h-5 rounded-full p-0.5 transition-colors shrink-0 flex items-center ${alertPrefs.browserNotifications && notifPermission === 'granted' ? 'bg-emerald-500 justify-end' : 'bg-theme-panel border border-theme justify-start'}`}>
              <span className="w-4 h-4 rounded-full bg-white shadow-sm" />
            </span>
          </button>
        </div>

        <p className="text-[11px] text-theme-secondary opacity-70">
          On installed Android/PWA builds, sound, vibration, badge, and lock-screen pop-ups follow your device&apos;s <span className="font-semibold text-theme-primary">App info → Notifications</span> settings (or browser site settings).
        </p>
      </section>

      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="flex items-center gap-1 p-1 rounded-xl bg-theme-panel border border-theme overflow-x-auto custom-scrollbar">
          {LEAGUE_ORDER.map((code) => {
            const meta = LEAGUES[code];
            const active = league === code;
            return (
              <button key={code} type="button" onClick={() => setLeague(code)} className={`inline-flex items-center gap-1.5 px-3 py-2 min-h-[38px] text-xs font-semibold rounded-lg transition-colors whitespace-nowrap shrink-0 ${active ? 'bg-emerald-600 text-white' : 'text-theme-secondary hover:text-theme-primary'}`}>
                <ClubBadge name={meta.label} code={meta.shortLabel} primaryColor={meta.primaryColor} accentColor={meta.accentColor} logoUrl={meta.logoUrl} size="xs" variant="league" />
                <span>{meta.shortLabel}</span>
              </button>
            );
          })}
        </div>
        <div className="flex items-center gap-2 text-xs text-theme-secondary opacity-80">
          <ClubBadge name={leagueMeta.label} code={leagueMeta.shortLabel} primaryColor={leagueMeta.primaryColor} accentColor={leagueMeta.accentColor} logoUrl={leagueMeta.logoUrl} size="xs" variant="league" />
          <span className="tabular">{leagueMeta.label} · {totals.teams} teams</span>
        </div>
      </div>

      <nav aria-label="Football stats sections" className="flex items-center gap-1 border-b border-theme overflow-x-auto custom-scrollbar">
        {TAB_ITEMS.map((tab) => {
          const active = activeTab === tab.id;
          return <button key={tab.id} type="button" onClick={() => setActiveTab(tab.id)} className={`px-4 py-3 text-sm font-semibold border-b-2 transition-colors whitespace-nowrap shrink-0 ${active ? 'border-emerald-500 text-theme-primary' : 'border-transparent text-theme-secondary opacity-70 hover:opacity-100'}`}>{tab.label}</button>;
        })}
      </nav>

      {usingCache && standings.length > 0 && (
        <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-4 py-3 text-sm text-amber-200">
          Offline — showing last saved standings{lastUpdated ? ` from ${new Date(lastUpdated).toLocaleString()}` : ''}. Reconnect to refresh.
        </div>
      )}

      {error && <div className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-4 py-3 text-sm text-rose-300">Standings feed unavailable: {error}</div>}

      {activeTab === 'overview' && (
        <div className="flex flex-col gap-5">
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3.5">
            <div className="rounded-2xl border border-theme bg-theme-panel p-4"><p className="text-xs text-theme-secondary opacity-75">Teams</p><p className="text-2xl font-bold tabular text-theme-primary">{totals.teams > 0 ? totals.teams : '—'}</p></div>
            <div className="rounded-2xl border border-theme bg-theme-panel p-4"><p className="text-xs text-theme-secondary opacity-75">Matches (est.)</p><p className="text-2xl font-bold tabular text-theme-primary">{totals.teams > 0 ? totals.matches : '—'}</p></div>
            <div className="rounded-2xl border border-theme bg-theme-panel p-4"><p className="text-xs text-theme-secondary opacity-75">Goals</p><p className="text-2xl font-bold tabular text-theme-primary">{totals.teams > 0 ? totals.goals : '—'}</p></div>
            <div className="rounded-2xl border border-theme bg-theme-panel p-4"><p className="text-xs text-theme-secondary opacity-75">Goals / game</p><p className="text-2xl font-bold tabular text-theme-primary">{totals.matches > 0 ? totals.goalsPerGame.toFixed(2) : '—'}</p></div>
          </div>
          <section className="rounded-2xl border border-theme bg-theme-panel p-4 sm:p-5">
            <h2 className="text-base font-bold text-theme-primary">Real-data note</h2>
            <p className="text-sm text-theme-secondary opacity-80 mt-2">This view uses real standings for {leagueMeta.label}. Use the Live Matches tab for team/league search, ESPN team-schedule form &amp; streaks, and browser-recorded live goals &amp; odds-swings timelines. Half-time splits and referee discipline stay hidden until a verified real source is connected.</p>
          </section>
        </div>
      )}

      {activeTab === 'matches' && (
        <LiveMatchesStatsPanel
          selectedLeague={league}
          onOpenMatchCenter={(fixture) => setSelectedFixture(fixture)}
        />
      )}

      {activeTab === 'table' && (
        <section className="rounded-2xl border border-theme bg-theme-panel overflow-hidden">
          <div className="p-4 sm:p-5 border-b border-theme flex items-center justify-between gap-3">
            <div>
              <h2 className="text-base font-bold text-theme-primary">{leagueMeta.label} Standings</h2>
              <p className="text-xs text-theme-secondary opacity-75 mt-0.5">Live standings (real data)</p>
            </div>
          </div>
          {loading && rows.length === 0 ? <div className="px-4 py-10 text-sm text-theme-secondary opacity-80">Loading standings…</div> : rows.length === 0 ? <div className="px-4 py-10 text-sm text-theme-secondary opacity-80">No standings available for this league right now.</div> : (
            <div className="overflow-x-auto">
              <table className="w-full text-xs sm:text-sm">
                <thead>
                  <tr className="text-left text-xs text-theme-secondary opacity-75 border-b border-theme">
                    <th className="py-3 pl-4 pr-2 font-semibold"># <button type="button" onClick={() => toggleSort('pos')}><SortIndicator active={sort.key==='pos'} dir={sort.dir} /></button></th>
                    <th className="py-3 px-2 font-semibold">Club</th>
                    <th className="py-3 px-2 font-semibold text-right">P <button type="button" onClick={() => toggleSort('played')}><SortIndicator active={sort.key==='played'} dir={sort.dir} /></button></th>
                    <th className="py-3 px-2 font-semibold text-right">W</th>
                    <th className="py-3 px-2 font-semibold text-right">D</th>
                    <th className="py-3 px-2 font-semibold text-right">L</th>
                    <th className="py-3 px-2 font-semibold text-right">GF <button type="button" onClick={() => toggleSort('gf')}><SortIndicator active={sort.key==='gf'} dir={sort.dir} /></button></th>
                    <th className="py-3 px-2 font-semibold text-right">GA <button type="button" onClick={() => toggleSort('ga')}><SortIndicator active={sort.key==='ga'} dir={sort.dir} /></button></th>
                    <th className="py-3 px-2 font-semibold text-right">GD <button type="button" onClick={() => toggleSort('gd')}><SortIndicator active={sort.key==='gd'} dir={sort.dir} /></button></th>
                    <th className="py-3 pl-2 pr-4 font-semibold text-right">Pts <button type="button" onClick={() => toggleSort('pts')}><SortIndicator active={sort.key==='pts'} dir={sort.dir} /></button></th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={`${row.team.code}-${row.pos}`} className="border-b border-theme last:border-b-0 hover:bg-theme-secondary transition-colors">
                      <td className="py-3 pl-4 pr-2 tabular font-semibold text-theme-secondary">{row.pos}</td>
                      <td className="py-3 px-2 font-semibold text-theme-primary"><span className="inline-flex items-center gap-2 min-w-0"><ClubBadge name={row.team.name} code={row.team.code} primaryColor={row.team.primaryColor || '#334155'} accentColor={row.team.accentColor || '#94a3b8'} logoUrl={row.team.logoUrl} size="xs" /><span className="truncate">{row.team.name}</span></span></td>
                      <td className="py-3 px-2 text-right tabular text-theme-secondary">{row.played}</td>
                      <td className="py-3 px-2 text-right tabular text-theme-secondary">{row.won}</td>
                      <td className="py-3 px-2 text-right tabular text-theme-secondary">{row.drawn}</td>
                      <td className="py-3 px-2 text-right tabular text-theme-secondary">{row.lost}</td>
                      <td className="py-3 px-2 text-right tabular text-theme-secondary">{row.gf}</td>
                      <td className="py-3 px-2 text-right tabular text-theme-secondary">{row.ga}</td>
                      <td className="py-3 px-2 text-right tabular text-theme-secondary">{row.gd > 0 ? `+${row.gd}` : row.gd}</td>
                      <td className="py-3 pl-2 pr-4 text-right tabular font-bold text-theme-primary">{row.pts}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {activeTab === 'halftime' && (
        <section className="rounded-2xl border border-theme bg-theme-panel p-6">
          <h2 className="text-base font-bold text-theme-primary">Half-Time Split</h2>
          <p className="text-sm text-theme-secondary opacity-80 mt-2">No verified real half-time split source is connected yet. This section stays empty rather than showing mock data.</p>
        </section>
      )}

      {activeTab === 'discipline' && (
        <section className="rounded-2xl border border-theme bg-theme-panel p-6">
          <h2 className="text-base font-bold text-theme-primary">Discipline & Referees</h2>
          <p className="text-sm text-theme-secondary opacity-80 mt-2">No verified real referee discipline source is connected yet. This section stays empty rather than showing mock data.</p>
        </section>
      )}

      <MatchCenterDrawer
        fixture={selectedFixture}
        oddsFormat="decimal"
        onClose={() => setSelectedFixture(null)}
        onJumpToValue={() => {
          setSelectedFixture(null);
          onOpenLiveMatches?.();
        }}
      />
    </div>
  );
};
