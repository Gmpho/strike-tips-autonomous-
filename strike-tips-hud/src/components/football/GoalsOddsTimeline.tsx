import React, { useMemo, useState } from 'react';
import type { OddsHistoryMarket, OddsHistoryTick } from '../../lib/football-odds-history';
import { getGoalTypeLabel, getGoalTypeShort, type MatchEvent } from './sampleData';

interface GoalsOddsTimelineProps {
  events: MatchEvent[];
  ticks: OddsHistoryTick[];
  homeName: string;
  awayName: string;
  homeCode: string;
  awayCode: string;
  isLive: boolean;
  currentMinute?: number;
  compact?: boolean;
}

const MARKET_OPTIONS: Array<{ key: OddsHistoryMarket; label: string; color: string }> = [
  { key: 'home', label: '1', color: '#10b981' },
  { key: 'draw', label: 'X', color: '#f59e0b' },
  { key: 'away', label: '2', color: '#f43f5e' },
  { key: 'over25', label: 'O2.5', color: '#38bdf8' },
];

export interface TimelinePoint {
  x: number;
  y: number;
  tick: OddsHistoryTick;
  value: number;
  label: string;
}

export interface TimelineGoalMarker {
  x: number;
  event: MatchEvent;
}

export function buildMinuteDomain(
  goals: MatchEvent[],
  ticks: OddsHistoryTick[],
  currentMinute: number,
  useWallClock: boolean,
): { min: number; max: number } {
  if (useWallClock && ticks.length >= 2) {
    const minTs = ticks[0].ts;
    const maxTs = ticks[ticks.length - 1].ts;
    return { min: minTs, max: maxTs > minTs ? maxTs : minTs + 60_000 };
  }
  const maxGoal = goals.reduce((acc, g) => Math.max(acc, g.minute || 0), 0);
  const maxTickMin = ticks.reduce((acc, t) => Math.max(acc, t.minute || 0), 0);
  const max = Math.max(90, maxGoal + 3, maxTickMin + 3, currentMinute + 3);
  return { min: 0, max };
}

function formatClockLabel(ts: number): string {
  try {
    return new Date(ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  } catch {
    return '';
  }
}

export const GoalsOddsTimeline: React.FC<GoalsOddsTimelineProps> = ({
  events,
  ticks,
  homeName,
  awayName,
  homeCode,
  awayCode,
  isLive,
  currentMinute = 0,
  compact = false,
}) => {
  const [selectedMarket, setSelectedMarket] = useState<OddsHistoryMarket>('home');
  const [hoveredIdx, setHoveredIdx] = useState<number | null>(null);
  const [hoveredGoalId, setHoveredGoalId] = useState<string | null>(null);

  const goals = useMemo(
    () =>
      [...events]
        .filter((ev) => ev.type === 'goal')
        .sort((a, b) => (a.minute || 0) - (b.minute || 0)),
    [events],
  );

  const validTicks = useMemo(
    () => ticks.filter((t) => typeof t[selectedMarket] === 'number' && (t[selectedMarket] as number) > 1),
    [ticks, selectedMarket],
  );

  // If all recorded ticks have minute === 0 (pre-match drift), plot chronologically by timestamp.
  const hasLiveMinuteTicks = validTicks.some((t) => t.minute > 0);
  const useWallClock = !isLive && goals.length === 0 && !hasLiveMinuteTicks && validTicks.length >= 2;

  const width = 460;
  const height = compact ? 132 : 168;
  const padLeft = 36;
  const padRight = 14;
  const padTop = 26;
  const padBottom = 26;
  const plotW = width - padLeft - padRight;
  const plotH = height - padTop - padBottom;

  const domain = useMemo(
    () => buildMinuteDomain(goals, validTicks, currentMinute, useWallClock),
    [goals, validTicks, currentMinute, useWallClock],
  );

  const yBounds = useMemo(() => {
    if (validTicks.length === 0) return { min: 1.5, max: 3.5 };
    const vals = validTicks.map((t) => t[selectedMarket] as number);
    const rawMin = Math.min(...vals);
    const rawMax = Math.max(...vals);
    const span = rawMax - rawMin;
    const pad = span > 0.01 ? span * 0.2 : 0.15;
    return {
      min: Math.max(1.01, rawMin - pad),
      max: rawMax + pad,
    };
  }, [validTicks, selectedMarket]);

  const toX = (raw: number) => {
    const ratio = (raw - domain.min) / Math.max(1, domain.max - domain.min);
    return padLeft + Math.max(0, Math.min(1, ratio)) * plotW;
  };

  const toY = (price: number) => {
    const ratio = (price - yBounds.min) / Math.max(0.01, yBounds.max - yBounds.min);
    return padTop + plotH - Math.max(0, Math.min(1, ratio)) * plotH;
  };

  const points: TimelinePoint[] = useMemo(
    () =>
      validTicks.map((tick) => {
        const value = tick[selectedMarket] as number;
        const xVal = useWallClock ? tick.ts : tick.minute;
        const label = useWallClock ? formatClockLabel(tick.ts) : `${tick.minute}'`;
        return { x: toX(xVal), y: toY(value), tick, value, label };
      }),
    [validTicks, selectedMarket, useWallClock, domain.min, domain.max, yBounds.min, yBounds.max],
  );

  const goalMarkers: TimelineGoalMarker[] = useMemo(
    () =>
      useWallClock
        ? []
        : goals.map((event) => ({ x: toX(event.minute || 0), event })),
    [goals, useWallClock, domain.min, domain.max],
  );

  const pathD = useMemo(() => {
    if (points.length < 2) return '';
    return points
      .map((p, idx) => `${idx === 0 ? 'M' : 'L'} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`)
      .join(' ');
  }, [points]);

  const activeMarketMeta = MARKET_OPTIONS.find((m) => m.key === selectedMarket) || MARKET_OPTIONS[0];
  const delta =
    validTicks.length >= 2
      ? (validTicks[validTicks.length - 1][selectedMarket] as number) - (validTicks[0][selectedMarket] as number)
      : null;

  const activePoint = hoveredIdx !== null ? points[hoveredIdx] ?? null : null;
  const activeGoal = hoveredGoalId ? goalMarkers.find((g) => g.event.id === hoveredGoalId) ?? null : null;

  const xAxisLabels = useWallClock
    ? [
        { x: padLeft, label: formatClockLabel(domain.min) },
        { x: padLeft + plotW / 2, label: formatClockLabel((domain.min + domain.max) / 2) },
        { x: padLeft + plotW, label: formatClockLabel(domain.max) },
      ]
    : [0, 15, 30, 45, 60, 75, 90]
        .filter((m) => m <= domain.max)
        .map((m) => ({ x: toX(m), label: `${m}'` }));

  const hasChartData = points.length >= 2 || goalMarkers.length > 0;

  return (
    <div className="rounded-xl border border-theme bg-theme-secondary p-3.5 flex flex-col gap-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="min-w-0">
          <h3 className="text-xs font-semibold text-theme-primary">
            Goals &amp; Odds Swings Timeline
          </h3>
          <p className="text-[11px] text-theme-secondary opacity-75 tabular">
            {goals.length} {goals.length === 1 ? 'goal' : 'goals'} · {validTicks.length}{' '}
            {validTicks.length === 1 ? 'odds tick' : 'odds ticks'} recorded
            {delta !== null ? (
              <span
                className={`ml-1.5 font-semibold ${
                  delta < -0.005
                    ? 'text-emerald-400'
                    : delta > 0.005
                    ? 'text-rose-400'
                    : 'text-theme-secondary'
                }`}
              >
                ({delta > 0 ? `+${delta.toFixed(2)}` : delta.toFixed(2)})
              </span>
            ) : null}
          </p>
        </div>
        <div className="flex items-center gap-1 p-0.5 rounded-lg bg-theme-panel border border-theme">
          {MARKET_OPTIONS.map((opt) => {
            const active = selectedMarket === opt.key;
            return (
              <button
                key={opt.key}
                type="button"
                onClick={() => {
                  setSelectedMarket(opt.key);
                  setHoveredIdx(null);
                }}
                className={`px-2 py-1 text-[11px] font-semibold rounded-md transition-colors whitespace-nowrap shrink-0 ${
                  active
                    ? 'bg-emerald-600 text-white'
                    : 'text-theme-secondary hover:text-theme-primary'
                }`}
              >
                {opt.label}
              </button>
            );
          })}
        </div>
      </div>

      {!hasChartData ? (
        <div className="py-5 px-3 text-center text-xs text-theme-secondary opacity-75 border border-dashed border-theme rounded-lg">
          {validTicks.length === 1
            ? `First live tick captured (${(validTicks[0][selectedMarket] as number).toFixed(2)}). Waiting for a second poll to plot swings.`
            : 'No goals or live odds swings recorded in this browser yet. Keep the app open during live play to record ticks.'}
        </div>
      ) : (
        <div className="flex flex-col gap-1.5">
          <svg
            viewBox={`0 0 ${width} ${height}`}
            className="w-full h-auto overflow-visible"
            role="img"
            aria-label={`Chronological goals and ${activeMarketMeta.label} odds swings timeline for ${homeName} vs ${awayName}`}
          >
            {/* Horizontal grid lines */}
            {[0, 0.5, 1].map((frac) => {
              const y = padTop + plotH * frac;
              const priceLabel = (yBounds.max - (yBounds.max - yBounds.min) * frac).toFixed(2);
              return (
                <g key={frac}>
                  <line
                    x1={padLeft}
                    y1={y}
                    x2={padLeft + plotW}
                    y2={y}
                    stroke="currentColor"
                    strokeOpacity="0.12"
                    strokeDasharray={frac === 1 ? undefined : '3 3'}
                  />
                  {points.length >= 2 && (
                    <text
                      x={padLeft - 6}
                      y={y + 3}
                      textAnchor="end"
                      fill="currentColor"
                      fillOpacity="0.55"
                      fontSize="9"
                      className="tabular"
                    >
                      {priceLabel}
                    </text>
                  )}
                </g>
              );
            })}

            {/* Halftime marker */}
            {!useWallClock && domain.max >= 45 && (
              <line
                x1={toX(45)}
                y1={padTop}
                x2={toX(45)}
                y2={padTop + plotH}
                stroke="currentColor"
                strokeOpacity="0.18"
                strokeDasharray="2 3"
              />
            )}

            {/* Goal minute vertical pins */}
            {goalMarkers.map(({ x, event }) => {
              const isHome = event.side === 'home';
              const stroke = isHome ? '#10b981' : '#f43f5e';
              const tag = getGoalTypeShort(event.goalType);
              return (
                <g
                  key={event.id}
                  onMouseEnter={() => setHoveredGoalId(event.id)}
                  onMouseLeave={() => setHoveredGoalId(null)}
                  onClick={() => setHoveredGoalId((prev) => (prev === event.id ? null : event.id))}
                  className="cursor-pointer"
                >
                  <line
                    x1={x}
                    y1={padTop - 4}
                    x2={x}
                    y2={padTop + plotH}
                    stroke={stroke}
                    strokeOpacity="0.55"
                    strokeWidth="1.5"
                    strokeDasharray="2 2"
                  />
                  <circle cx={x} cy={padTop - 10} r="7" fill={stroke} />
                  <text
                    x={x}
                    y={padTop - 7}
                    textAnchor="middle"
                    fill="#ffffff"
                    fontSize="8"
                    fontWeight="700"
                  >
                    {tag ? tag[0] : 'G'}
                  </text>
                </g>
              );
            })}

            {/* Odds swing path */}
            {pathD && (
              <path
                d={pathD}
                fill="none"
                stroke={activeMarketMeta.color}
                strokeWidth="2.2"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            )}

            {/* Odds tick nodes */}
            {points.map((pt, idx) => (
              <circle
                key={`${pt.tick.ts}-${idx}`}
                cx={pt.x}
                cy={pt.y}
                r={hoveredIdx === idx ? 4.5 : 2.8}
                fill={activeMarketMeta.color}
                stroke="#0f172a"
                strokeWidth="1"
                className="cursor-pointer"
                onMouseEnter={() => setHoveredIdx(idx)}
                onMouseLeave={() => setHoveredIdx(null)}
                onClick={() => setHoveredIdx((prev) => (prev === idx ? null : idx))}
              />
            ))}

            {/* X-axis ticks */}
            {xAxisLabels.map((tick, idx) => (
              <text
                key={`${tick.label}-${idx}`}
                x={tick.x}
                y={height - 6}
                textAnchor={idx === 0 ? 'start' : idx === xAxisLabels.length - 1 ? 'end' : 'middle'}
                fill="currentColor"
                fillOpacity="0.55"
                fontSize="9"
                className="tabular"
              >
                {tick.label}
              </text>
            ))}
          </svg>

          {/* Interactive readout line */}
          <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-theme-secondary min-h-[18px]">
            {activeGoal ? (
              <span className="tabular font-medium text-theme-primary">
                {activeGoal.event.minute}&apos; ·{' '}
                {activeGoal.event.side === 'home' ? homeCode : awayCode} Goal ({getGoalTypeLabel(activeGoal.event.goalType)}) · {activeGoal.event.player}
              </span>
            ) : activePoint ? (
              <span className="tabular font-medium text-theme-primary">
                {activePoint.label} · {activeMarketMeta.label}: {activePoint.value.toFixed(2)}
                {activePoint.tick.homeScore !== null && activePoint.tick.awayScore !== null
                  ? ` · Score ${activePoint.tick.homeScore}–${activePoint.tick.awayScore}`
                  : ''}
              </span>
            ) : (
              <span className="opacity-70">
                <span className="text-emerald-400 font-semibold">{homeCode}</span> /{' '}
                <span className="text-rose-400 font-semibold">{awayCode}</span> goal markers ·{' '}
                {points.length < 2
                  ? 'Waiting for 2+ live odds polls to draw line'
                  : 'Tracking live in this browser'}
              </span>
            )}
            <span className="opacity-65 tabular whitespace-nowrap">
              {activeMarketMeta.label} odds
            </span>
          </div>
        </div>
      )}
    </div>
  );
};
