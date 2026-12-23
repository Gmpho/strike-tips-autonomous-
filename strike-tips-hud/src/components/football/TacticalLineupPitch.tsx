import React, { useMemo, useState } from 'react';
import { ArrowDownRight, ArrowUpRight } from 'lucide-react';
import { ClubBadge } from './ClubBadge';
import type { LineupPlayer, SampleFixture, SubstitutionEvent } from './sampleData';

type PitchScope = 'both' | 'home' | 'away';

interface TacticalLineupPitchProps {
  fixture: SampleFixture;
}

interface PositionedNode {
  key: string;
  side: 'home' | 'away';
  teamName: string;
  primaryColor: string;
  accentColor: string;
  player: LineupPlayer;
  cx: number;
  cy: number;
}

interface CombinedSub extends SubstitutionEvent {
  side: 'home' | 'away';
  teamName: string;
  teamCode: string;
  primaryColor: string;
  accentColor: string;
  logoUrl?: string;
}

const shortName = (name: string): string => {
  const parts = name.trim().split(' ');
  const last = parts[parts.length - 1] ?? name;
  return last.length > 10 ? `${last.slice(0, 9)}.` : last;
};

const ratingBg = (rating: number): string => {
  if (rating >= 7.5) return '#059669'; // emerald-600
  if (rating >= 6.8) return '#334155'; // slate-700
  return '#be123c'; // rose-700
};

const ratingTextClass = (rating: number): string => {
  if (rating >= 7.5) return 'text-emerald-400';
  if (rating >= 6.8) return 'text-theme-primary';
  return 'text-rose-400';
};

export const TacticalLineupPitch: React.FC<TacticalLineupPitchProps> = ({ fixture }) => {
  const [scope, setScope] = useState<PitchScope>('both');
  const [selectedKey, setSelectedKey] = useState<string | null>(null);

  const hasAnyStarters =
    fixture.lineups.home.starters.length > 0 ||
    fixture.lineups.away.starters.length > 0;
  const hasAnyCoords =
    fixture.lineups.home.starters.some((p) => typeof p.x === 'number' && typeof p.y === 'number') ||
    fixture.lineups.away.starters.some((p) => typeof p.x === 'number' && typeof p.y === 'number');
  const hasAnyRatings =
    fixture.lineups.home.starters.some((p) => typeof p.rating === 'number') ||
    fixture.lineups.away.starters.some((p) => typeof p.rating === 'number');

  const nodes = useMemo<PositionedNode[]>(() => {
    if (!hasAnyCoords) return [];
    const mapHome = (p: LineupPlayer): PositionedNode => ({
      key: `home-${p.number}-${p.name}`,
      side: 'home',
      teamName: fixture.home.name,
      primaryColor: fixture.home.primaryColor,
      accentColor: fixture.home.accentColor,
      player: p,
      cx: p.x ?? 50,
      cy: scope === 'home' ? 10 + (p.y ?? 50) * 0.8 : 6.5 + (p.y ?? 50) * 0.415,
    });

    const mapAway = (p: LineupPlayer): PositionedNode => ({
      key: `away-${p.number}-${p.name}`,
      side: 'away',
      teamName: fixture.away.name,
      primaryColor: fixture.away.primaryColor,
      accentColor: fixture.away.accentColor,
      player: p,
      cx: scope === 'away' ? (p.x ?? 50) : 100 - (p.x ?? 50),
      cy: scope === 'away' ? 10 + (p.y ?? 50) * 0.8 : 93.5 - (p.y ?? 50) * 0.415,
    });

    if (scope === 'home') return fixture.lineups.home.starters.map(mapHome);
    if (scope === 'away') return fixture.lineups.away.starters.map(mapAway);
    return [
      ...fixture.lineups.home.starters.map(mapHome),
      ...fixture.lineups.away.starters.map(mapAway),
    ];
  }, [fixture, scope, hasAnyCoords]);

  const substitutions = useMemo<CombinedSub[]>(() => {
    const homeSubs: CombinedSub[] = fixture.lineups.home.substitutions.map((s) => ({
      ...s,
      side: 'home',
      teamName: fixture.home.name,
      teamCode: fixture.home.code,
      primaryColor: fixture.home.primaryColor,
      accentColor: fixture.home.accentColor,
      logoUrl: fixture.home.logoUrl,
    }));
    const awaySubs: CombinedSub[] = fixture.lineups.away.substitutions.map((s) => ({
      ...s,
      side: 'away',
      teamName: fixture.away.name,
      teamCode: fixture.away.code,
      primaryColor: fixture.away.primaryColor,
      accentColor: fixture.away.accentColor,
      logoUrl: fixture.away.logoUrl,
    }));
    return [...homeSubs, ...awaySubs].sort((a, b) => a.minute - b.minute);
  }, [fixture]);

  const selectedNode = useMemo(
    () => nodes.find((n) => n.key === selectedKey) ?? null,
    [nodes, selectedKey],
  );

  const isFullPitch = scope === 'both';
  const viewH = isFullPitch ? 148 : 92;
  const toSvgY = (pctY: number) => (pctY / 100) * viewH;

  return (
    <div className="flex flex-col gap-4">
      {/* Formation & Team Summary Header */}
      <div className="rounded-xl border border-theme bg-theme-secondary p-3 flex flex-col gap-3">
        <div className="grid grid-cols-[1fr_auto_1fr] items-center gap-2">
          <div className="flex items-center gap-2 min-w-0">
            <ClubBadge
              name={fixture.home.name}
              code={fixture.home.code}
              primaryColor={fixture.home.primaryColor}
              accentColor={fixture.home.accentColor}
              logoUrl={fixture.home.logoUrl}
              size="sm"
            />
            <div className="min-w-0">
              <p className="text-xs font-bold text-theme-primary truncate">{fixture.home.name}</p>
              <p className="text-[11px] text-theme-secondary opacity-75 truncate">
                {fixture.lineups.home.coach}
              </p>
            </div>
          </div>

          <div className="text-center tabular text-[11px] font-bold text-theme-primary px-1.5">
            <div>{fixture.lineups.home.formation}</div>
            <div className="text-[10px] opacity-55 font-normal">vs</div>
            <div>{fixture.lineups.away.formation}</div>
          </div>

          <div className="flex items-center justify-end gap-2 min-w-0 text-right">
            <div className="min-w-0">
              <p className="text-xs font-bold text-theme-primary truncate">{fixture.away.name}</p>
              <p className="text-[11px] text-theme-secondary opacity-75 truncate">
                {fixture.lineups.away.coach}
              </p>
            </div>
            <ClubBadge
              name={fixture.away.name}
              code={fixture.away.code}
              primaryColor={fixture.away.primaryColor}
              accentColor={fixture.away.accentColor}
              logoUrl={fixture.away.logoUrl}
              size="sm"
            />
          </div>
        </div>

        {/* Scope switcher */}
        <div className="grid grid-cols-3 gap-1 p-1 rounded-lg bg-theme-panel border border-theme">
          {([
            { id: 'both', label: 'Both XIs' },
            { id: 'home', label: fixture.home.code },
            { id: 'away', label: fixture.away.code },
          ] as const).map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => {
                setScope(item.id);
                setSelectedKey(null);
              }}
              className={`py-1.5 px-2 rounded-md text-xs font-semibold transition-colors whitespace-nowrap ${
                scope === item.id
                  ? 'bg-emerald-600 text-white'
                  : 'text-theme-secondary hover:text-theme-primary'
              }`}
            >
              {item.label}
            </button>
          ))}
        </div>
      </div>

      {!hasAnyStarters ? (
        <div className="py-8 text-center text-xs text-theme-secondary opacity-75 border border-dashed border-theme rounded-xl">
          Confirmed lineups are not available from the live feed yet.
        </div>
      ) : hasAnyCoords ? (
      <>
      {/* Tactical SVG Pitch Graphic */}
      <div className="rounded-2xl overflow-hidden border border-emerald-500/30 bg-[#0f4c36] shadow-inner">
        <svg
          viewBox={`0 0 100 ${viewH}`}
          className="w-full h-auto block select-none"
          role="img"
          aria-label={`Tactical formation pitch for ${fixture.home.name} (${fixture.lineups.home.formation}) vs ${fixture.away.name} (${fixture.lineups.away.formation})`}
        >
          {/* Mowed grass stripes */}
          {Array.from({ length: isFullPitch ? 10 : 6 }).map((_, i, arr) => {
            const stripeH = viewH / arr.length;
            return (
              <rect
                key={i}
                x="0"
                y={i * stripeH}
                width="100"
                height={stripeH}
                fill={i % 2 === 0 ? '#0f4c36' : '#145a40'}
              />
            );
          })}

          {/* Pitch outer boundary */}
          <rect
            x="3"
            y="3"
            width="94"
            height={viewH - 6}
            fill="none"
            stroke="rgba(255,255,255,0.34)"
            strokeWidth="0.6"
          />

          {isFullPitch ? (
            <>
              <line
                x1="3"
                y1={viewH / 2}
                x2="97"
                y2={viewH / 2}
                stroke="rgba(255,255,255,0.34)"
                strokeWidth="0.6"
              />
              <circle
                cx="50"
                cy={viewH / 2}
                r="11"
                fill="none"
                stroke="rgba(255,255,255,0.34)"
                strokeWidth="0.6"
              />
              <circle cx="50" cy={viewH / 2} r="0.9" fill="rgba(255,255,255,0.55)" />

              <rect x="24" y="3" width="52" height="19" fill="none" stroke="rgba(255,255,255,0.34)" strokeWidth="0.6" />
              <rect x="37" y="3" width="26" height="7.5" fill="none" stroke="rgba(255,255,255,0.34)" strokeWidth="0.6" />
              <circle cx="50" cy="15.5" r="0.7" fill="rgba(255,255,255,0.5)" />
              <path d="M 42 22 A 9 9 0 0 0 58 22" fill="none" stroke="rgba(255,255,255,0.34)" strokeWidth="0.55" />
              <rect x="44" y="1.4" width="12" height="1.6" fill="none" stroke="rgba(255,255,255,0.55)" strokeWidth="0.5" />

              <rect x="24" y={viewH - 22} width="52" height="19" fill="none" stroke="rgba(255,255,255,0.34)" strokeWidth="0.6" />
              <rect x="37" y={viewH - 10.5} width="26" height="7.5" fill="none" stroke="rgba(255,255,255,0.34)" strokeWidth="0.6" />
              <circle cx="50" cy={viewH - 15.5} r="0.7" fill="rgba(255,255,255,0.5)" />
              <path
                d={`M 42 ${viewH - 22} A 9 9 0 0 1 58 ${viewH - 22}`}
                fill="none"
                stroke="rgba(255,255,255,0.34)"
                strokeWidth="0.55"
              />
              <rect x="44" y={viewH - 3} width="12" height="1.6" fill="none" stroke="rgba(255,255,255,0.55)" strokeWidth="0.5" />
            </>
          ) : (
            <>
              <rect x="22" y="3" width="56" height="22" fill="none" stroke="rgba(255,255,255,0.34)" strokeWidth="0.6" />
              <rect x="36" y="3" width="28" height="8.5" fill="none" stroke="rgba(255,255,255,0.34)" strokeWidth="0.6" />
              <circle cx="50" cy="18" r="0.8" fill="rgba(255,255,255,0.55)" />
              <path d="M 41 25 A 10 10 0 0 0 59 25" fill="none" stroke="rgba(255,255,255,0.34)" strokeWidth="0.6" />
              <rect x="44" y="1.4" width="12" height="1.6" fill="none" stroke="rgba(255,255,255,0.55)" strokeWidth="0.5" />
              <path
                d={`M 39 ${viewH - 3} A 11 11 0 0 1 61 ${viewH - 3}`}
                fill="none"
                stroke="rgba(255,255,255,0.34)"
                strokeWidth="0.6"
              />
            </>
          )}

          {isFullPitch && (
            <>
              <text x="6" y="8.2" fill="rgba(255,255,255,0.55)" fontSize="2.8" fontWeight="700">
                {fixture.home.code} · {fixture.lineups.home.formation}
              </text>
              <text x="6" y={viewH - 5.2} fill="rgba(255,255,255,0.55)" fontSize="2.8" fontWeight="700">
                {fixture.away.code} · {fixture.lineups.away.formation}
              </text>
            </>
          )}

          {/* Players with Rating Pills, Yellow/Red Cards, Goal Dot, Sub-Off Badge */}
          {nodes.map((node) => {
            const x = node.cx;
            const y = toSvgY(node.cy);
            const isSelected = node.key === selectedKey;
            const isGk = node.player.position === 'GK';
            const radius = isFullPitch ? 3.85 : 4.5;
            const labelOffset = isFullPitch ? (node.side === 'home' ? 6.6 : -5.4) : 7.5;
            const hasRating = typeof node.player.rating === 'number';
            const ratingOffset = isFullPitch ? (node.side === 'home' ? -5.1 : 5.3) : -5.8;

            return (
              <g
                key={node.key}
                transform={`translate(${x}, ${y})`}
                onClick={() => setSelectedKey(isSelected ? null : node.key)}
                className="cursor-pointer"
                role="button"
                tabIndex={0}
                aria-label={`${node.player.name} #${node.player.number}, ${node.player.position}, ${node.teamName}${hasRating ? `, rating ${node.player.rating!.toFixed(1)}` : ''}${node.player.red ? ', red card' : node.player.yellow ? ', yellow card' : ''}`}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    setSelectedKey(isSelected ? null : node.key);
                  }
                }}
              >
                {isSelected && (
                  <circle
                    r={radius + 1.5}
                    fill="none"
                    stroke="#34d399"
                    strokeWidth="0.9"
                  />
                )}
                <circle
                  r={radius}
                  fill={isGk ? '#0f172a' : node.primaryColor}
                  stroke={isGk ? '#fbbf24' : node.accentColor}
                  strokeWidth={isSelected ? '0.9' : '0.65'}
                  fillOpacity={node.player.red ? 0.6 : 1}
                />
                <text
                  textAnchor="middle"
                  dominantBaseline="central"
                  fill="#ffffff"
                  fontSize={isFullPitch ? '2.8' : '3.15'}
                  fontWeight="800"
                >
                  {node.player.number}
                </text>

                {/* Inline Rating Badge */}
                {hasRating && (
                  <g transform={`translate(0, ${ratingOffset})`}>
                    <rect
                      x="-3.1"
                      y="-1.55"
                      width="6.2"
                      height="3.1"
                      rx="1.2"
                      fill={ratingBg(node.player.rating!)}
                      stroke="rgba(255,255,255,0.45)"
                      strokeWidth="0.25"
                    />
                    <text
                      textAnchor="middle"
                      dominantBaseline="central"
                      fontSize="2.1"
                      fontWeight="800"
                      fill="#ffffff"
                    >
                      {node.player.rating!.toFixed(1)}
                    </text>
                  </g>
                )}

                {/* Goal marker (emerald dot) */}
                {Boolean(node.player.goals) && (
                  <circle
                    cx={radius * 0.88}
                    cy={-radius * 0.72}
                    r="1.3"
                    fill="#10b981"
                    stroke="#ffffff"
                    strokeWidth="0.35"
                  />
                )}

                {/* Red or Yellow card marker */}
                {node.player.red ? (
                  <rect
                    x={-radius * 1.15}
                    y={-radius * 1.05}
                    width="2.0"
                    height="2.65"
                    rx="0.35"
                    fill="#ef4444"
                    stroke="#ffffff"
                    strokeWidth="0.3"
                  />
                ) : node.player.yellow ? (
                  <rect
                    x={-radius * 1.15}
                    y={-radius * 1.05}
                    width="2.0"
                    height="2.65"
                    rx="0.35"
                    fill="#facc15"
                    stroke="#111827"
                    strokeWidth="0.25"
                  />
                ) : null}

                {/* Subbed off marker */}
                {typeof node.player.subbedOffMinute === 'number' && (
                  <g transform={`translate(${-radius * 0.9}, ${radius * 0.75})`}>
                    <circle r="1.45" fill="#e11d48" stroke="#ffffff" strokeWidth="0.28" />
                    <text
                      textAnchor="middle"
                      dominantBaseline="central"
                      fontSize="1.95"
                      fontWeight="900"
                      fill="#ffffff"
                    >
                      ↓
                    </text>
                  </g>
                )}

                {/* Captain marker */}
                {node.player.isCaptain && (
                  <g transform={`translate(${radius * 0.88}, ${radius * 0.75})`}>
                    <circle r="1.45" fill="#f8fafc" stroke="#0f172a" strokeWidth="0.3" />
                    <text
                      textAnchor="middle"
                      dominantBaseline="central"
                      fontSize="1.75"
                      fontWeight="900"
                      fill="#0f172a"
                    >
                      C
                    </text>
                  </g>
                )}

                <text
                  y={labelOffset}
                  textAnchor="middle"
                  fill="#f8fafc"
                  fontSize={isFullPitch ? '2.55' : '3.1'}
                  fontWeight="700"
                  style={{
                    paintOrder: 'stroke',
                    stroke: 'rgba(6,28,20,0.92)',
                    strokeWidth: '1.1px',
                    strokeLinejoin: 'round',
                  }}
                >
                  {shortName(node.player.name)}
                </text>
              </g>
            );
          })}
        </svg>
      </div>

      {/* Compact Legend */}
      <div className="flex flex-wrap items-center justify-center gap-x-4 gap-y-1.5 text-[11px] text-theme-secondary opacity-85 -mt-1">
        <span className="inline-flex items-center gap-1.5">
          <span className="w-2.5 h-3 rounded-[2px] bg-yellow-400 inline-block" /> Yellow
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="w-2.5 h-3 rounded-[2px] bg-red-500 inline-block" /> Red
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="w-2.5 h-2.5 rounded-full bg-emerald-500 inline-block" /> Goal
        </span>
        <span className="inline-flex items-center gap-1.5">
          <span className="w-3 h-3 rounded-full bg-rose-600 text-white text-[9px] font-bold inline-flex items-center justify-center">↓</span> Subbed off
        </span>
      </div>

      {/* Selected Player Quick Readout */}
      {selectedNode ? (
        <div className="rounded-xl border border-emerald-500/40 bg-emerald-500/10 p-3 flex items-center justify-between gap-3 text-xs">
          <div className="flex items-center gap-2.5 min-w-0">
            <span
              className="w-8 h-8 rounded-full flex items-center justify-center font-bold tabular text-white text-xs shrink-0 border border-white/25"
              style={{ backgroundColor: selectedNode.primaryColor }}
            >
              {selectedNode.player.number}
            </span>
            <div className="min-w-0">
              <p className="font-bold text-theme-primary truncate">
                {selectedNode.player.name}
                {selectedNode.player.isCaptain ? ' (C)' : ''}
              </p>
              <p className="text-theme-secondary opacity-80 truncate">
                {selectedNode.teamName} · {selectedNode.player.position}
                {selectedNode.player.goals ? ` · ${selectedNode.player.goals} goal` : ''}
                {selectedNode.player.red ? ' · Red card' : selectedNode.player.yellow ? ' · Yellow card' : ''}
                {typeof selectedNode.player.subbedOffMinute === 'number'
                  ? ` · Off ${selectedNode.player.subbedOffMinute}'`
                  : ''}
              </p>
            </div>
          </div>
          {typeof selectedNode.player.rating === 'number' && (
            <div className="text-right shrink-0">
              <p className="text-[10px] text-theme-secondary opacity-70">Rating</p>
              <p className={`text-sm font-bold tabular ${ratingTextClass(selectedNode.player.rating)}`}>
                {selectedNode.player.rating.toFixed(1)}
              </p>
            </div>
          )}
        </div>
      ) : (
        <p className="text-[11px] text-theme-secondary opacity-70 text-center -mt-1">
          Tap any shirt to inspect {hasAnyRatings ? 'rating, ' : ''}discipline, and sub status.
        </p>
      )}
      </>
      ) : (
        <p className="text-xs text-theme-secondary opacity-75 -mt-1">
          Pitch coordinates are not provided by the live feed; showing confirmed squads below.
        </p>
      )}

      {/* Substitutions Log */}
      <div className="rounded-xl border border-theme bg-theme-secondary p-3.5 flex flex-col gap-2.5">
        <div className="flex items-center justify-between gap-2">
          <h3 className="text-xs font-semibold text-theme-primary">Substitutions Log</h3>
          <span className="text-[11px] text-theme-secondary opacity-70 tabular">
            {substitutions.length} {substitutions.length === 1 ? 'change' : 'changes'}
          </span>
        </div>

        {substitutions.length === 0 ? (
          <p className="text-xs text-theme-secondary opacity-70">
            No substitutions made yet.
          </p>
        ) : (
          <div className="flex flex-col">
            {substitutions.map((sub, idx) => (
              <div
                key={`${sub.side}-${sub.minute}-${(sub.inPlayer ?? sub.playerIn ?? '')}-${idx}`}
                className="py-2.5 border-b border-theme last:border-b-0 flex items-start gap-2.5 text-xs"
              >
                <span className="tabular font-bold text-theme-secondary w-8 shrink-0 pt-0.5">
                  {sub.minute}&apos;
                </span>
                <ClubBadge
                  name={sub.teamName}
                  code={sub.teamCode}
                  primaryColor={sub.primaryColor}
                  accentColor={sub.accentColor}
                  logoUrl={sub.logoUrl}
                  size="xs"
                />
                <div className="min-w-0 flex-1 flex flex-col gap-0.5">
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                    <span className="inline-flex items-center gap-0.5 font-semibold text-emerald-400">
                      <ArrowUpRight className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                      {(sub.inPlayer ?? sub.playerIn ?? '')}
                    </span>
                    <span className="inline-flex items-center gap-0.5 text-rose-400">
                      <ArrowDownRight className="w-3.5 h-3.5 shrink-0" aria-hidden="true" />
                      {(sub.outPlayer ?? sub.playerOut ?? '')}
                    </span>
                  </div>
                  {(sub.reason ?? '') && (
                    <p className="text-[11px] text-theme-secondary opacity-75">{(sub.reason ?? '')}</p>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Starting XI Ratings & Cards Summary */}
      {hasAnyStarters && (
      <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-1 border-t border-theme">
        {[
          { label: fixture.home.name, players: fixture.lineups.home.starters },
          { label: fixture.away.name, players: fixture.lineups.away.starters },
        ].map((group) => (
          <div key={group.label}>
            <p className="text-xs font-semibold text-theme-secondary mb-1.5 truncate">
              {group.label} {hasAnyRatings ? 'Ratings' : 'Starting XI'}
            </p>
            <div className="flex flex-col">
              {group.players.map((p) => (
                <div
                  key={`${group.label}-${p.number}-${p.name}`}
                  className="py-1.5 border-b border-theme last:border-b-0 flex items-center justify-between gap-2 text-xs"
                >
                  <span className="truncate text-theme-primary inline-flex items-center gap-1.5 min-w-0">
                    <span className="tabular font-semibold opacity-60 w-5 shrink-0">{p.number}</span>
                    <span className="truncate">{p.name}</span>
                    {p.red ? (
                      <span className="w-2 h-2.5 rounded-[1px] bg-red-500 shrink-0" title="Red card" />
                    ) : p.yellow ? (
                      <span className="w-2 h-2.5 rounded-[1px] bg-yellow-400 shrink-0" title="Yellow card" />
                    ) : null}
                    {typeof p.subbedOffMinute === 'number' && (
                      <span className="text-[10px] text-rose-400 tabular shrink-0">
                        ↓{p.subbedOffMinute}&apos;
                      </span>
                    )}
                  </span>
                  {typeof p.rating === 'number' ? (
                    <span className={`tabular font-bold shrink-0 ${ratingTextClass(p.rating)}`}>
                      {p.rating.toFixed(1)}
                    </span>
                  ) : (
                    <span className="text-[10px] text-theme-secondary opacity-50 shrink-0">
                      {p.position}
                    </span>
                  )}
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
      )}

      {/* Substitutes Bench */}
      {(fixture.lineups.home.bench.length > 0 || fixture.lineups.away.bench.length > 0) && (
      <div className="grid grid-cols-2 gap-3 pt-2 border-t border-theme">
        <div>
          <p className="text-xs font-semibold text-theme-secondary mb-2 truncate">
            {fixture.home.name} Bench
          </p>
          <div className="flex flex-col">
            {fixture.lineups.home.bench.map((sub) => (
              <div
                key={`hb-${sub.number}-${sub.name}`}
                className="py-1.5 border-b border-theme last:border-b-0 flex items-center justify-between gap-2 text-xs"
              >
                <span className="truncate text-theme-primary">
                  <span className="tabular font-semibold opacity-65 mr-1.5">{sub.number}</span>
                  {sub.name}
                </span>
                <span className="text-[10px] text-theme-secondary opacity-65 shrink-0">
                  {sub.position}
                </span>
              </div>
            ))}
          </div>
        </div>

        <div>
          <p className="text-xs font-semibold text-theme-secondary mb-2 truncate">
            {fixture.away.name} Bench
          </p>
          <div className="flex flex-col">
            {fixture.lineups.away.bench.map((sub) => (
              <div
                key={`ab-${sub.number}-${sub.name}`}
                className="py-1.5 border-b border-theme last:border-b-0 flex items-center justify-between gap-2 text-xs"
              >
                <span className="truncate text-theme-primary">
                  <span className="tabular font-semibold opacity-65 mr-1.5">{sub.number}</span>
                  {sub.name}
                </span>
                <span className="text-[10px] text-theme-secondary opacity-65 shrink-0">
                  {sub.position}
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>
      )}
    </div>
  );
};
