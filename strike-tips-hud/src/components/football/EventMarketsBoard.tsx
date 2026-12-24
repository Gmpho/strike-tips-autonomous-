import React, { useEffect, useMemo, useState } from 'react';
import { RefreshCw, Search, X } from 'lucide-react';
import { apiFetch } from '../../lib/api-fetch';
import {
  MARKET_CATEGORIES,
  formatEventMarketTitle,
  formatOdds,
  type CoreLeague,
  type EventMarketItem,
  type EventMarketOutcome,
  type EventMarketsPayload,
  type MarketCategoryId,
  type OddsFormat,
} from './sampleData';

interface EventMarketsBoardProps {
  league: CoreLeague;
  fixtureId: string;
  homeName: string;
  awayName: string;
  oddsFormat: OddsFormat;
  compact?: boolean;
  isOutcomeSelected?: (marketId: string, outcomeLabel: string) => boolean;
  onSelectOutcome?: (market: EventMarketItem, outcome: EventMarketOutcome) => void;
}

type CategoryFilter = 'all' | MarketCategoryId;

// Short-lived in-memory cache so expanding/re-opening the same fixture is instant.
const MARKET_CACHE = new Map<string, { ts: number; data: EventMarketsPayload }>();
const MARKET_CACHE_TTL_MS = 90_000;

export const EventMarketsBoard: React.FC<EventMarketsBoardProps> = ({
  league,
  fixtureId,
  homeName,
  awayName,
  oddsFormat,
  compact = false,
  isOutcomeSelected,
  onSelectOutcome,
}) => {
  const [category, setCategory] = useState<CategoryFilter>('all');
  const [query, setQuery] = useState('');
  const [loading, setLoading] = useState(false);
  const [payload, setPayload] = useState<EventMarketsPayload | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [reloadNonce, setReloadNonce] = useState(0);

  const cacheKey = `${league}:${fixtureId}`;

  useEffect(() => {
    let active = true;
    const cached = MARKET_CACHE.get(cacheKey);
    if (reloadNonce === 0 && cached && Date.now() - cached.ts < MARKET_CACHE_TTL_MS) {
      setPayload(cached.data);
      setError(null);
      setLoading(false);
      return;
    }

    const load = async () => {
      setLoading(true);
      setError(null);
      try {
        const params = new URLSearchParams({
          league,
          fixture_id: fixtureId,
          home: homeName,
          away: awayName,
        });
        const res = await apiFetch(`/api/football/event-markets?${params.toString()}`);
        if (!active) return;
        if (!res.ok) {
          setError('Live market categories are temporarily unavailable.');
          setLoading(false);
          return;
        }
        const json = (await res.json()) as EventMarketsPayload;
        if (!active) return;
        MARKET_CACHE.set(cacheKey, { ts: Date.now(), data: json });
        setPayload(json);
      } catch {
        if (!active) return;
        setError('Could not load extended live markets right now.');
      } finally {
        if (active) setLoading(false);
      }
    };

    void load();
    return () => {
      active = false;
    };
  }, [cacheKey, league, fixtureId, homeName, awayName, reloadNonce]);

  const markets: EventMarketItem[] = payload?.markets ?? [];

  const counts = useMemo(() => {
    const map: Record<MarketCategoryId, number> = {
      winner: 0,
      goals: 0,
      teams: 0,
      halves: 0,
      handicaps: 0,
      combos: 0,
      scores: 0,
      bookings: 0,
      corners: 0,
      player_specials: 0,
    };
    for (const m of markets) {
      const seen = new Set<MarketCategoryId>();
      const tags = m.tags?.length ? m.tags : [m.category];
      for (const tag of tags) {
        if (tag in map && !seen.has(tag)) {
          map[tag] += 1;
          seen.add(tag);
        }
      }
    }
    return map;
  }, [markets]);

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const titleOrder = new Map<string, number>();
    markets.forEach((m, idx) => {
      if (!titleOrder.has(m.title)) titleOrder.set(m.title, idx);
    });
    return markets
      .filter((m) => {
        if (category !== 'all') {
          const tags = m.tags?.length ? m.tags : [m.category];
          if (!tags.includes(category)) return false;
        }
        if (!q) return true;
        if (m.title.toLowerCase().includes(q)) return true;
        if (m.lineLabel && m.lineLabel.toLowerCase().includes(q)) return true;
        return m.outcomes.some((o) => o.label.toLowerCase().includes(q));
      })
      .sort((a, b) => {
        const orderDiff = (titleOrder.get(a.title) ?? 0) - (titleOrder.get(b.title) ?? 0);
        if (orderDiff !== 0) return orderDiff;
        return (a.handicap ?? 0) - (b.handicap ?? 0);
      });
  }, [markets, category, query]);

  const activeCategoryLabel =
    category === 'all'
      ? 'All'
      : MARKET_CATEGORIES.find((c) => c.id === category)?.label ?? category;

  return (
    <div className="flex flex-col gap-3">
      {/* Header + Search + Refresh */}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <h4 className="text-xs font-bold text-theme-primary">
            Live Market Categories
          </h4>
          <p className="text-[11px] text-theme-secondary opacity-75 mt-0.5">
            {onSelectOutcome
              ? 'Live Betway prices by category · bookmaker margin shown where the quoted book is complete · click any price to add to Slip'
              : 'Live Betway prices grouped by category · bookmaker margin shown where the quoted book is complete'}
          </p>
        </div>
        <div className="flex items-center gap-1.5">
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-theme-secondary opacity-60 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder="Filter markets…"
              className="pl-8 pr-7 py-1.5 text-xs rounded-lg border border-theme bg-theme-panel text-theme-primary placeholder:text-theme-secondary/50 focus:outline-none focus:border-emerald-500/50 w-40 sm:w-48"
            />
            {query && (
              <button
                type="button"
                onClick={() => setQuery('')}
                aria-label="Clear market search"
                className="absolute right-2 top-1/2 -translate-y-1/2 text-theme-secondary opacity-70 hover:opacity-100"
              >
                <X className="w-3 h-3" />
              </button>
            )}
          </div>
          <button
            type="button"
            onClick={() => setReloadNonce((n) => n + 1)}
            disabled={loading}
            aria-label="Refresh live market categories"
            className="p-1.5 rounded-lg border border-theme bg-theme-panel text-theme-secondary hover:text-theme-primary hover:border-emerald-500/40 disabled:opacity-50 transition-colors"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
          </button>
        </div>
      </div>

      {/* 10-Category Scrollable Filter Strip */}
      <div className="flex items-center gap-1.5 overflow-x-auto pb-1 -mx-0.5 px-0.5">
        <button
          type="button"
          onClick={() => setCategory('all')}
          className={`px-2.5 py-1.5 rounded-lg border text-[11px] font-semibold whitespace-nowrap shrink-0 transition-colors ${
            category === 'all'
              ? 'border-emerald-500/50 bg-emerald-500/15 text-emerald-400'
              : 'border-theme bg-theme-panel text-theme-secondary hover:text-theme-primary'
          }`}
        >
          All{markets.length > 0 ? ` (${markets.length})` : ''}
        </button>
        {MARKET_CATEGORIES.map((cat) => {
          const count = counts[cat.id];
          const active = category === cat.id;
          return (
            <button
              key={cat.id}
              type="button"
              onClick={() => setCategory(cat.id)}
              className={`px-2.5 py-1.5 rounded-lg border text-[11px] font-semibold whitespace-nowrap shrink-0 transition-colors ${
                active
                  ? 'border-emerald-500/50 bg-emerald-500/15 text-emerald-400'
                  : 'border-theme bg-theme-panel text-theme-secondary hover:text-theme-primary'
              }`}
            >
              {cat.label}
              {count > 0 ? ` (${count})` : ''}
            </button>
          );
        })}
      </div>

      {/* Body */}
      {loading && markets.length === 0 ? (
        <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
          {[0, 1, 2, 3].map((idx) => (
            <div
              key={idx}
              className="h-20 rounded-xl border border-theme bg-theme-panel/60 animate-pulse"
            />
          ))}
        </div>
      ) : error ? (
        <div className="rounded-xl border border-amber-500/30 bg-amber-500/10 px-3.5 py-3 text-xs text-amber-200">
          {error}
        </div>
      ) : markets.length === 0 ? (
        <div className="rounded-xl border border-theme bg-theme-panel/60 px-3.5 py-3.5 text-xs text-theme-secondary leading-relaxed">
          {payload?.note ||
            'No extended live market prices returned for this fixture right now. Score-matrix Model Fair odds are shown above for Winner, Goals, Teams, Handicaps, Combos, and Scores.'}
        </div>
      ) : filtered.length === 0 ? (
        <div className="rounded-xl border border-theme bg-theme-panel/60 px-3.5 py-3.5 text-xs text-theme-secondary">
          No live markets matched <strong className="text-theme-primary">{activeCategoryLabel}</strong>
          {query ? ` for "${query}"` : ''}.
        </div>
      ) : (
        <div
          className={`grid grid-cols-1 ${
            compact ? 'sm:grid-cols-2' : 'md:grid-cols-2 xl:grid-cols-3'
          } gap-2.5 max-h-[460px] overflow-y-auto pr-0.5`}
        >
          {filtered.map((market) => (
            <div
              key={market.id}
              className="rounded-xl border border-theme bg-theme-panel px-3 py-2.5 flex flex-col gap-2"
            >
              <div className="flex items-start justify-between gap-2">
                <p className="text-xs font-semibold text-theme-primary leading-snug">
                  {formatEventMarketTitle(market)}
                </p>
                <span
                  className={`text-[10px] font-semibold whitespace-nowrap shrink-0 flex flex-col items-end gap-0.5 ${
                    market.modelSupport === 'dixon_coles'
                      ? 'text-emerald-400'
                      : 'text-theme-secondary opacity-70'
                  }`}
                >
                  <span>{market.modelSupport === 'dixon_coles' ? 'Model + Mkt' : 'Mkt Only'}</span>
                  {typeof market.marginPct === 'number' && Number.isFinite(market.marginPct) ? (
                    <span className="text-[9px] font-medium text-theme-secondary opacity-70 tabular">
                      Mkt margin {market.marginPct.toFixed(1)}%
                    </span>
                  ) : null}
                </span>
              </div>
              <div className="grid grid-cols-2 gap-1.5">
                {market.outcomes.map((o, idx) => {
                  const selected = isOutcomeSelected?.(market.id, o.label) ?? false;
                  const canSelect = Boolean(onSelectOutcome) && Number.isFinite(o.odds) && o.odds > 1;
                  const cls = `rounded-lg border px-2.5 py-2 flex items-center justify-between gap-1.5 text-[11px] tabular text-left transition-colors ${
                    selected
                      ? 'border-emerald-500 bg-emerald-500/15 text-emerald-300 ring-1 ring-emerald-500/40'
                      : canSelect
                      ? 'border-theme bg-theme-secondary/50 hover:border-emerald-500/50 hover:bg-theme-secondary cursor-pointer'
                      : 'border-theme bg-theme-secondary/50'
                  }`;
                  const inner = (
                    <>
                      <span
                        className={`truncate ${selected ? 'text-emerald-200 font-semibold' : 'text-theme-secondary'}`}
                        title={o.label}
                      >
                        {o.label}
                      </span>
                      <span className="whitespace-nowrap shrink-0 flex items-center gap-1.5">
                        <span className={`text-[10px] ${selected ? 'text-emerald-300/80' : 'text-theme-secondary opacity-60'}`}>
                          {Math.round(o.impliedProb * 100)}%
                        </span>
                        <strong className={selected ? 'text-emerald-300' : 'text-theme-primary'}>
                          {formatOdds(o.odds, oddsFormat)}
                        </strong>
                      </span>
                    </>
                  );

                  if (canSelect) {
                    return (
                      <button
                        key={`${market.id}-${o.label}-${idx}`}
                        type="button"
                        onClick={() => onSelectOutcome?.(market, o)}
                        aria-pressed={selected}
                        title={`${selected ? 'Remove from' : 'Add to'} slip: ${formatEventMarketTitle(market)} · ${o.label}`}
                        className={cls}
                      >
                        {inner}
                      </button>
                    );
                  }

                  return (
                    <div key={`${market.id}-${o.label}-${idx}`} className={cls}>
                      {inner}
                    </div>
                  );
                })}
              </div>
            </div>
          ))}
        </div>
      )}
    </div>
  );
};
