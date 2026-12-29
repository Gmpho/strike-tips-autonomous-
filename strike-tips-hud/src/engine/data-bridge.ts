import { hudStore } from '../store/hud-store';
import { BETTING_ENDPOINTS } from '../lib/api-prefixes';
import { playAlertTone, playSettleTone, playValueBetTone } from './audio';
import { apiFetch } from '../lib/api-fetch';
import { isRacingBrowserNotificationsEnabled, sendAppNotification } from '../lib/app-notifications';
import { MODAL_ORIGIN } from '../lib/backend-origin';
import { resolveSnapshotHash } from '../lib/snapshot-hash';

const FAST_INTERVAL = 10000;
const SLOW_INTERVAL = 60000;
const MAX_FAST_BACKOFF = 60000;
const MAX_SLOW_BACKOFF = 120000;
// Per-leg bound for the fast batch: the racecard sync can stall for tens of
// seconds on a cold origin (Page Function 25s proxy cap). The balance/health
// pill must never wait on it — each leg races its own timeout and settles
// independently, so the slowest leg degrades alone instead of gating the tick.
const FAST_LEG_TIMEOUT_MS = 8000;
// A single timed-out/cold leg must not flip the status pill: Modal containers
// can take a few seconds to cold-start after a replacement (Dec-2026: one
// 8s health timeout painted OFFLINE while the backend was healthy again).
// Require consecutive failed ticks before showing OFFLINE.
const OFFLINE_AFTER_FAILURES = 2;
// NOTE: the SSE stream (/api/monitoring/stream) was retired 2026-09-15: one
// long-lived connection per open tab billed a 24/7 Modal execution. Snapshot,
// movers, predictor, results, news, and telemetry now arrive via hash-first
// polling (syncSnapshot) + the view-gated slow poll. The backend keeps the
// endpoint for rollback.

export class DataBridge {
  private fastTimer: number | null = null;
  private slowTimer: number | null = null;
  private prevEventCount = 0;
  private prevBetCount = 0;
  private playedValueBets = new Set<string>();
  private fastBackoffMs = FAST_INTERVAL;
  private slowBackoffMs = SLOW_INTERVAL;
  private fastFailures = 0;
  private lastSnapshotHash: string | null = null;
  private refCount = 0;
  /** Epoch ms of the first snapshot this tab received with fetch_ok:false.
   *  Reset to null by the first live cycle, so the banner can age honestly. */
  private staleSinceMs: number | null = null;

  start() {
    this.refCount++;
    if (this.refCount > 1) return;
    this.hydrateFeeds();
    // Balance and health paint on first paint (~1s), not after the first 10s
    // tick. runFast fetches the light legs once and then schedules itself.
    void this.runFast();
    this.scheduleSlow();
    // Browsers throttle background timers to minutes, so a tab that was left
    // open (or a phone that was locked) came back showing stale races, news,
    // Live-Ops and Vitals. Refresh immediately when the tab is visible again
    // instead of waiting out the 10s/60s timers.
    if (typeof document !== 'undefined') {
      document.addEventListener('visibilitychange', this.refreshNow);
      window.addEventListener('focus', this.refreshNow);
    }
  }

  stop() {
    this.refCount--;
    if (this.refCount > 0) return;
    if (this.fastTimer) clearTimeout(this.fastTimer);
    if (this.slowTimer) clearTimeout(this.slowTimer);
    this.fastTimer = null;
    this.slowTimer = null;
    if (typeof document !== 'undefined') {
      document.removeEventListener('visibilitychange', this.refreshNow);
      window.removeEventListener('focus', this.refreshNow);
    }
  }

  /** Immediate out-of-band refresh (focus/visibility) — resets backoff. */
  private refreshNow = () => {
    if (typeof document !== 'undefined' && document.hidden) return;
    if (this.fastTimer) clearTimeout(this.fastTimer);
    if (this.slowTimer) clearTimeout(this.slowTimer);
    this.fastTimer = null;
    this.slowTimer = null;
    this.fastBackoffMs = FAST_INTERVAL;
    this.slowBackoffMs = SLOW_INTERVAL;
    void this.runFast();
    void this.runSlow();
  };

  /** Hash-first snapshot sync: tiny hash poll each tick, full download only
   * on change. Replaces the SSE stream (which billed a 24/7 execution per
   * open tab on Modal) with ~10s polling at ~9k invocations/day. */
  private async syncSnapshot() {
    try {
      const hashRes = await apiFetch('/api/monitoring/snapshot-hash');
      if (!hashRes.ok) return;
      const { snapshot_hash } = await hashRes.json();
      // The Worker answers "none" whenever no published card exists (both KV
      // keys expire after 5 minutes, and the home monitor can be off for
      // hours). "none" is a *state*, not a version — see lib/snapshot-hash.ts.
      // When the Worker has no card, ask Modal for its own tiny hash so the
      // ~900 KB card is downloaded only when it actually moves (Dec-2026:
      // treating "none" as a version re-downloaded it every 10s tick).
      let modalHash: unknown;
      if (typeof snapshot_hash !== 'string' || !snapshot_hash || snapshot_hash === 'none') {
        try {
          const modalHashRes = await fetch(`${MODAL_ORIGIN}/api/monitoring/snapshot-hash`);
          if (modalHashRes.ok) {
            modalHash = (await modalHashRes.json())?.snapshot_hash;
          }
        } catch {
          // Backend unreachable — keep the current card and retry next tick.
        }
      }
      const { hash: effectiveHash, fromModal } = resolveSnapshotHash(
        snapshot_hash,
        modalHash
      );
      if (!effectiveHash || effectiveHash === this.lastSnapshotHash) return;
      const fullRes = fromModal
        ? await fetch(`${MODAL_ORIGIN}/api/monitoring/snapshot`)
        : await apiFetch('/api/monitoring/snapshot');
      if (!fullRes.ok) return;
      let data = await fullRes.json();
      // A Worker card can be present but empty (first publish, or a monitor
      // cycle that produced no races). Modal's volume still holds the last
      // good card — fall back rather than blanking the whole dashboard.
      if (!fromModal && (!data?.events || Object.keys(data.events).length === 0)) {
        // Worker has no usable card (first publish / monitor gap). Modal's
        // volume holds the last good card — fall back, but if that request
        // fails/returns nothing usable, keep the card we already rendered
        // instead of blanking the dashboard on a transient outage.
        try {
          const fallback = await fetch(`${MODAL_ORIGIN}/api/monitoring/snapshot`);
          if (!fallback.ok) return;
          const backup = await fallback.json();
          if (!backup || typeof backup !== 'object') return;
          data = backup;
        } catch {
          return;
        }
      }
      if (!data || typeof data !== 'object') return;
      const current = hudStore.getState();
      // Drop finished AND expired races at ingestion: `expires_at` (epoch
      // secs = off-time + grace) is stamped server-side, so a snapshot that
      // arrives minutes after it was written still cannot render a race that
      // has already run (Sep-2026: dashboard showed 126 morning races while
      // the monitor had pruned the card to 58). Belt-and-braces alongside the
      // server-side prune in snapshot_writer.
      const nowSecs = Date.now() / 1000;
      const rawEvents =
        data.events && typeof data.events === 'object' ? data.events : {};
      const isLiveEvent = (e: unknown): boolean => {
        const ev = e as any;
        if (!ev || ev.isFinished) return false;
        const expires = Number(ev.expires_at);
        if (Number.isFinite(expires) && expires > 0 && expires < nowSecs) return false;
        return true;
      };
      let events: Record<string, unknown> = Object.fromEntries(
        Object.entries(rawEvents).filter(([, e]) => isLiveEvent(e))
      );
      const incomingEmpty = Object.keys(rawEvents).length === 0;
      if (incomingEmpty) {
        // Empty snapshot from an authoritative-but-transient source (monitor
        // restart / refresh failure) must not wipe visible races. Keep the
        // last-good card, pruning only races that genuinely expired.
        const kept = Object.entries(current.events || {}).filter(([, e]) => isLiveEvent(e));
        events = Object.fromEntries(kept);
      }
      const keepIncomingCard = incomingEmpty && Object.keys(events).length > 0;
      if (!keepIncomingCard) this.lastSnapshotHash = effectiveHash;
      // Backend stamps naive UTC ISO strings ("2026-11-20T17:36:37.480507").
      // Date.parse treats a naive string as LOCAL time, which inflated the
      // outage age by the client's UTC offset (SAST +2h showed "2h 0m" for a
      // 10-minute outage). Treat any zone-less timestamp as UTC.
      const parseServerTs = (v: unknown): number => {
        if (typeof v !== 'string' || !v) return NaN;
        const iso = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(v) ? v : `${v}Z`;
        return Date.parse(iso);
      };
      const feedDown = data.stale === true || data.fetch_ok === false;
      if (feedDown) {
        // Prefer the server's outage start so the banner shows true outage
        // duration, not "time since this tab first noticed".
        const serverStaleSince = parseServerTs(data.stale_since);
        const staleMs = Number.isFinite(serverStaleSince) ? serverStaleSince : Date.now();
        if (this.staleSinceMs == null) {
          this.staleSinceMs = staleMs;
        } else if (Number.isFinite(serverStaleSince)) {
          // Keep the earliest known outage start across polls/tabs.
          this.staleSinceMs = Math.min(this.staleSinceMs, staleMs);
        }
      } else {
        this.staleSinceMs = null;
      }
      const patch: Record<string, unknown> = {
        events,
        alerts: data.alerts || [],
        // Stamped on every real card download so the views can show how fresh
        // the "live" races are instead of implying liveness.
        lastSyncTs: Date.now(),
        // Feed health (Nov-2026). `fetch_ok:false` = the monitor could not
        // refresh prices this cycle (upstream 403 waves) and is serving the last
        // card it had. Tracked here so the banner can say *how long* we have
        // been non-live instead of only that we are.
        feedOk: typeof data.fetch_ok === 'boolean' ? data.fetch_ok : null,
        feedStale: data.stale === true,
        feedError: typeof data.fetch_error === 'string' && data.fetch_error ? data.fetch_error : null,
        feedStaleSince: feedDown ? this.staleSinceMs : null,
      };
      const unwrap = (v: unknown): unknown[] | null => {
        // Bundle files wrap arrays ({movers: [...], timestamp}); SSE used to
        // send bare arrays. Accept both shapes.
        if (Array.isArray(v)) return v;
        if (v && typeof v === 'object') {
          const o = v as Record<string, unknown>;
          for (const k of ['movers', 'predictions', 'results', 'items', 'events']) {
            if (Array.isArray(o[k])) return o[k] as unknown[];
          }
        }
        return null;
      };
      const movers = unwrap(data.movers);
      if (movers) patch.marketMovers = movers;
      const predictions = unwrap(data.predictor);
      if (predictions) patch.predictions = predictions;
      const results = unwrap(data.results);
      if (results) patch.results = results;
      const newsItems = Array.isArray(data.news) ? data.news : data.news?.items;
      if (Array.isArray(newsItems) && newsItems.length > 0) patch.news = newsItems;
      if (Array.isArray(data.telemetry)) this.mergeTelemetry(data.telemetry);
      hudStore.updateState(patch);
      this.playSoundsForChanges(data, null, { bets: current.betHistory });
    } catch (err) {
      console.error('Snapshot sync failed:', err);
    }
  }

  private mergeTelemetry(fresh: Array<{ engine: string; badge: string; message: string; ts: number }>) {
    if (!Array.isArray(fresh) || fresh.length === 0) return;
    const existing = hudStore.getState().telemetry || [];
    const seen = new Set(existing.map(t => `${t.engine}|${t.message}|${t.ts}`));
    const merged = [...fresh.filter(t => !seen.has(`${t.engine}|${t.message}|${t.ts}`)), ...existing].slice(0, 30);
    hudStore.updateState({ telemetry: merged });
  }

  /** One-shot REST hydration for news, telemetry and side feeds on startup. */
  private async hydrateFeeds() {
    // Run feed hydration in parallel — the sequential await here delayed
    // telemetry by however long the (slow) news fetch took.
    await Promise.all([
      this.hydrateNews(),
      this.hydrateTelemetry(),
      this.hydrateSideFeeds(),
    ]);
  }

  /** Hydrate movers/predictor/results independently of the racecard snapshot.
   *
   * The Worker KV card only carries races, and the hash-first sync prefers it
   * for freshness. That left marketMovers/predictions/results permanently
   * empty in the HUD (the views read the store and never fetch themselves).
   * This tiny Modal endpoint bundles just those three feeds.
   */
  private async hydrateSideFeeds() {
    try {
      const res = await apiFetch('/api/monitoring/side-feeds');
      if (!res.ok) return;
      const data = await res.json();
      const extract = (v: unknown): unknown[] | null => {
        if (Array.isArray(v)) return v;
        if (v && typeof v === 'object') {
          const o = v as Record<string, unknown>;
          for (const k of ['movers', 'predictions', 'results', 'items', 'events']) {
            if (Array.isArray(o[k])) return o[k] as unknown[];
          }
        }
        return null;
      };
      const patch: Record<string, unknown> = {};
      const movers = extract(data?.movers);
      if (movers) patch.marketMovers = movers;
      const predictions = extract(data?.predictor);
      if (predictions) patch.predictions = predictions;
      const results = extract(data?.results);
      if (results) patch.results = results;
      if (Object.keys(patch).length > 0) hudStore.updateState(patch);
    } catch {
      // Side feeds are non-blocking; the next slow tick retries.
    }
  }

  private async hydrateTelemetry() {
    try {
      const telRes = await apiFetch('/api/telemetry');
      if (telRes.ok) {
        const data = await telRes.json();
        if (Array.isArray(data.events)) hudStore.updateState({ telemetry: data.events.slice(0, 30) });
      }
    } catch (err) {
      console.error('Telemetry hydration failed:', err);
    }
  }

  async refreshNews() {
    await this.hydrateNews();
  }

  private async hydrateNews() {
    try {
      // apiFetch (not raw fetch): routes /api/news direct to Modal via
      // backend-origin. Raw fetch stayed same-origin and ate Pages' SPA
      // fallback HTML — the '<!DOCTYPE is not valid JSON' runSlow spam.
      const res = await apiFetch('/api/news');
      if (res.ok) {
        const data = await res.json();
        if (Array.isArray(data.items) && data.items.length > 0) {
          hudStore.updateState({ news: data.items });
        }
      }
    } catch {
      // SSE news events cover this path when REST is unavailable
    }
  }

  private scheduleFast() {
    this.fastTimer = window.setTimeout(() => this.runFast(), this.fastBackoffMs);
  }

  private scheduleSlow() {
    this.slowTimer = window.setTimeout(() => this.runSlow(), this.slowBackoffMs);
  }

  private playSoundsForChanges(snapshot: any, _bankroll: any, history: any) {
    const pushEnabled = isRacingBrowserNotificationsEnabled();
    const eventCount = Object.keys(snapshot.events || {}).length;
    if (eventCount > this.prevEventCount && this.prevEventCount > 0) {
      playAlertTone();
      if (pushEnabled) {
        void sendAppNotification(
          'Horse Racing Card Updated',
          `${eventCount} active races are now live on StrikeTips.`,
          'racing-card-update',
          '/picks',
        );
      }
    }
    this.prevEventCount = eventCount;

    const bets = history.bets || [];
    const settledCount = bets.filter((b: any) => b.settled).length;
    const prevSettled = this.prevBetCount;
    if (settledCount > prevSettled && prevSettled > 0) {
      const newSettled = bets.filter((b: any) => b.settled);
      const last = newSettled[newSettled.length - 1];
      const won = last?.won ?? false;
      playSettleTone(won);
      if (pushEnabled) {
        const label = last?.selection || last?.horse_name || last?.horse || 'Selection';
        void sendAppNotification(
          won ? 'Horse Racing Bet Won' : 'Horse Racing Bet Settled',
          String(label),
          `racing-settle-${settledCount}`,
          '/results',
        );
      }
    }
    this.prevBetCount = settledCount;

    // Priority Edge Alerts logic
    try {
      const valueBetAlertsEnabled = localStorage.getItem('strike_value_bet_alerts') === 'true';
      if (valueBetAlertsEnabled) {
        // Iterate through all runners in all active events
        Object.values(snapshot.events || {}).forEach((event: any) => {
          const course = event.course || 'Unknown';
          const raceNum = event.raceNumber || '';
          (event.runners || []).forEach((runner: any) => {
            const edge = runner.edge;
            // Check if edge is greater than or equal to 15%
            if (edge && edge >= 15) {
              const key = `${course}_${raceNum}_${runner.name}`;
              if (!this.playedValueBets.has(key)) {
                this.playedValueBets.add(key);
                playValueBetTone();
                if (pushEnabled) {
                  void sendAppNotification(
                    'Priority Racing Edge',
                    `${runner.name} · ${course}${raceNum ? ` R${raceNum}` : ''} (+${Number(edge).toFixed(1)}% edge)`,
                    `racing-edge-${key}`,
                    '/picks',
                  );
                }
              }
            }
          });
        });
      }
    } catch (e) {
      console.error('Error processing priority edge alerts sound:', e);
    }
  }

  /** Map the raw bankroll payload into store shape (null-safe). */
  private mapBankroll(bankroll: any, openBets: any) {
    if (!bankroll) return null;
    return {
      balance: bankroll.balance ?? null,
      // Numeric guards: a partial/error payload must never hand the views
      // undefined (Sep-2026: bankroll?.dailyLimit.toFixed crashed the
      // bankroll page into a blank screen on a slow poll).
      dailyLimit: bankroll.dailyLimit ?? bankroll.daily_limit ?? 0,
      dailyLoss: bankroll.dailyLoss ?? bankroll.daily_loss ?? 0,
      maxStake: bankroll.maxStake ?? bankroll.max_stake ?? 0,
      totalExposure: bankroll.totalExposure ?? bankroll.total_exposure ?? openBets?.bets?.reduce((acc: any, b: any) => acc + (b.stake || 0), 0) ?? 0,
      // Preserve ledger identity on every poll — dropping these flips the
      // UI to LIVE and hides the paper/real split (Sep-2026 bug).
      paperMode: bankroll.paperMode,
      paperBalance: bankroll.paperBalance,
      realBalance: bankroll.realBalance,
    };
  }

  /** One fetch leg with its own timeout — never rejects, resolves null on
   * timeout/failure so sibling legs proceed. */
  private async leg(input: string): Promise<Response | null> {
    try {
      const res = await Promise.race([
        apiFetch(input),
        new Promise<null>((resolve) => setTimeout(() => resolve(null), FAST_LEG_TIMEOUT_MS)),
      ]);
      return res;
    } catch {
      return null;
    }
  }

  private async runFast() {
    // A hidden tab keeps polling on the browser's throttled timer, which made
    // every forgotten tab its own 6-req/min client (Nov-2026: 39 polls/min per
    // path across a handful of open tabs, tripping the API limiter). Nothing
    // here is needed off-screen: `refreshNow` paints the moment the tab is
    // visible again, so skipping the fetch costs no freshness at all.
    if (typeof document !== 'undefined' && document.hidden) {
      this.scheduleFast();
      return;
    }
    const start = performance.now();
    try {
      // One light-leg batch per tick (was fetched twice: once in a
      // balance-only pass and again here — doubling health/account/open load).
      const [healthRes, bankrollRes, betsRes] = await Promise.all([
        this.leg('/api/system/health'),
        this.leg(BETTING_ENDPOINTS.accountSummary),
        this.leg(BETTING_ENDPOINTS.open),
      ]);
      // Snapshot sync rides along but can no longer stall the tick past its
      // own internal budget — fire and forget, the pill is updated below.
      void this.syncSnapshot();

      if (!healthRes?.ok) throw new Error('Backend link severed');

      const health = await healthRes.json().catch(() => null);
      if (!health) throw new Error('Backend health unreadable');
      const bankroll = bankrollRes?.ok ? await bankrollRes.json().catch(() => null) : null;
      const openBets = betsRes?.ok ? await betsRes.json().catch(() => ({ bets: [] })) : { bets: [] };

      const latency = performance.now() - start;
      const current = hudStore.getState();
      const mapped = this.mapBankroll(bankroll, openBets);

      this.fastFailures = 0;
      hudStore.updateState({
        systemHealth: {
          cpu: health?.cpu_usage_percent || 0,
          memory: health?.memory_usage_percent || 0,
          latency: Math.round(latency),
          status: 'ONLINE',
        },
        bankroll: mapped ?? current.bankroll,
      });

      this.fastBackoffMs = FAST_INTERVAL;
    } catch {
      this.fastFailures += 1;
      if (this.fastFailures >= OFFLINE_AFTER_FAILURES) {
        hudStore.updateState({
          systemHealth: {
            ...hudStore.getState().systemHealth,
            status: 'OFFLINE',
            latency: 0,
          },
        });
      }
      this.fastBackoffMs = Math.min(this.fastBackoffMs * 2, MAX_FAST_BACKOFF);
    } finally {
      this.scheduleFast();
    }
  }

  private async runSlow() {
    // Same rationale as runFast: a hidden tab has nobody reading the news
    // feed or the Live-Ops vitals, and `refreshNow` re-hydrates on return.
    if (typeof document !== 'undefined' && document.hidden) {
      this.scheduleSlow();
      return;
    }
    try {
      // Decoupled feeds (Sep-2026): telemetry + news + Side feeds do NOT change the race
      // snapshot hash, so gating them on syncSnapshot left LiveOps/news
      // frozen for hours. Refresh ungated every slow tick (tiny payloads).
      await Promise.allSettled([
        this.hydrateTelemetry(),
        this.refreshNews(),
        this.hydrateSideFeeds(),
      ]);
      const activeView = typeof localStorage !== 'undefined' ? localStorage.getItem('strike_active_view') : 'dashboard';

      const needStats = ['analytics', 'bankroll'].includes(activeView || '');
      // NOTE: 'exotics' must stay here — its Settle Ledger reads betHistory.
      const needHistory = ['bankroll', 'analytics', 'exotics'].includes(activeView || '');
      const needRoi = ['analytics'].includes(activeView || '');
      const needLogs = ['logs'].includes(activeView || '');
      const needHealing = ['healing'].includes(activeView || '');
      const needVitals = ['vitals'].includes(activeView || '');
      const needMemory = ['agents'].includes(activeView || '');

      // Paint-fast ledger window on bankroll (Sep-2026: the full 455 KB /
      // 1.4k-row history blocked LCP). Other views keep the full payload.
      // Once the user expands past the window, polls stay full.
      const wantFull = activeView !== 'bankroll' || hudStore.getState().betHistoryFull;
      const historyUrl = wantFull
        ? BETTING_ENDPOINTS.history
        : `${BETTING_ENDPOINTS.history}?limit=120`;
      const [historyRes, statsRes, roiRes, roiOddsRes, logsRes, healingRes, selectorsRes, vitalsRes, bankrollHistRes, memoryRes] = await Promise.all([
        needHistory ? apiFetch(historyUrl) : Promise.resolve(null),
        needStats ? apiFetch(BETTING_ENDPOINTS.stats) : Promise.resolve(null),
        needRoi ? apiFetch('/api/betting/learning/roi-by-track') : Promise.resolve(null),
        needRoi ? apiFetch('/api/betting/learning/roi-by-odds-range') : Promise.resolve(null),
        needLogs ? apiFetch('/api/logs?tail=100') : Promise.resolve(null),
        needHealing ? apiFetch('/api/healing/activity') : Promise.resolve(null),
        needHealing ? apiFetch('/api/healing/selectors') : Promise.resolve(null),
        needVitals ? apiFetch('/api/system/vitals') : Promise.resolve(null),
        needHistory || needRoi ? apiFetch('/api/betting/bankroll-history') : Promise.resolve(null),
        needMemory ? apiFetch('/api/agent/memory') : Promise.resolve(null),
      ]);

      const currentState = hudStore.getState();

      // Every .json() guarded: any leg that answers HTML (Pages fallback) or
      // dies mid-parse falls back to current state instead of throwing the
      // whole slow tick into the outer catch (the runSlow error spam).
      const history = (historyRes && historyRes.ok) ? await historyRes.json().catch(() => ({ bets: currentState.betHistory })) : { bets: currentState.betHistory };
      const stats = (statsRes && statsRes.ok) ? await statsRes.json().catch(() => currentState.betStats) : currentState.betStats;
      const roiRaw = (roiRes && roiRes.ok) ? await roiRes.json().catch(() => ({ roiByTrack: currentState.learning?.roiByTrack, accuracy: currentState.learning?.accuracy })) : { roiByTrack: currentState.learning?.roiByTrack, accuracy: currentState.learning?.accuracy };
      const roiByTrack = roiRaw.roiByTrack ?? roiRaw;
      const roiAccuracy = roiRaw.accuracy ?? 0;
      const roiOdds = (roiOddsRes && roiOddsRes.ok) ? await roiOddsRes.json().catch(() => currentState.learning?.roiByOddsRange) : currentState.learning?.roiByOddsRange;
      const logs = (logsRes && logsRes.ok) ? await logsRes.json().catch(() => ({ logs: currentState.logs })) : { logs: currentState.logs };
      const healing = (healingRes && healingRes.ok) ? await healingRes.json().catch(() => ({ internal_events: currentState.healing.events, github_runs: currentState.healing.githubRuns })) : { internal_events: currentState.healing.events, github_runs: currentState.healing.githubRuns };
      const selectors = (selectorsRes && selectorsRes.ok) ? await selectorsRes.json().catch(() => ({ report: currentState.healing.selectors })) : { report: currentState.healing.selectors };
      const vitals = (vitalsRes && vitalsRes.ok) ? await vitalsRes.json().catch(() => ({ vitals: currentState.vitals.docker })) : { vitals: currentState.vitals.docker };
      const bankrollHist = (bankrollHistRes && bankrollHistRes.ok) ? await bankrollHistRes.json().catch(() => ({ history: currentState.bankrollHistory })) : { history: currentState.bankrollHistory };
      const memoryData = (memoryRes && memoryRes.ok) ? await memoryRes.json().catch(() => null) : null;

      hudStore.updateState({
        betHistory: history.bets || [],
        betHistoryTotal: history.count ?? (history.bets || []).length,
        // Ledger skeletons retire only on a resolved fetch (CLS, Sep-2026).
        ...(historyRes && historyRes.ok ? { betHistoryReady: true } : {}),
        betStats: stats,
        logs: logs.logs || [],
        learning: {
          totalRoi: stats?.roi || 0,
          samples: stats?.totalBets || 0,
          topTrack: roiRaw.topTrack || Object.entries(roiByTrack).sort((a: any, b: any) => b[1] - a[1])[0]?.[0] || 'N/A',
          accuracy: roiAccuracy,
          roiByTrack,
          roiByOddsRange: roiOdds,
          trackStats: roiRaw.trackStats,
          bestTrack: roiRaw.bestTrack ?? null,
          worstTrack: roiRaw.worstTrack ?? null,
          minSample: roiRaw.minSample,
          recencyDays: roiRaw.recencyDays,
          // The track cards rank on a jackpot-capped ROI, and the analytics
          // page reports real money and paper separately — carry both.
          roiCappedByTrack: roiRaw.roiCappedByTrack,
          cap: roiRaw.cap,
          books: roiRaw.books ?? undefined,
          calibration: roiRaw.calibration ?? undefined,
        },
        bankrollHistory: bankrollHist.history || [],
        honcho: memoryData ? {
          status: memoryData.status || 'no_data_yet',
          context: memoryData.context || '',
          dreamContext: memoryData.dream_context || '',
        } : currentState.honcho,
        healing: {
          events: healing.internal_events || [],
          selectors: selectors.report || {},
          githubRuns: healing.github_runs || [],
        },
        vitals: {
          docker: vitals.vitals || [],
        },
      });

      this.slowBackoffMs = SLOW_INTERVAL;
    } catch (e) {
      console.error('DataBridge runSlow error:', e);
      this.slowBackoffMs = Math.min(this.slowBackoffMs * 2, MAX_SLOW_BACKOFF);
    } finally {
      this.scheduleSlow();
    }
  }
}

export const dataBridge = new DataBridge();
