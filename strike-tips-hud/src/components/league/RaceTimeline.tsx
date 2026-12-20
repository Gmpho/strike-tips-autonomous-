import React, { useEffect, useMemo, useState } from 'react';
import { Clock, CheckCircle2, ArrowRight, Radio } from 'lucide-react';
import { SAST_OFFSET_MINUTES, offTimeLocal } from '../../lib/race-time';

export interface TimelineRace {
  race_id: string;
  course: string;
  region: string;
  race_number: string | number;
  off: string;
  off_iso: string | null;
  field_size: number;
  is_finished: boolean;
}

interface RaceTimelineProps {
  races: TimelineRace[];
  myPicks: Record<string, number>;
  onJumpToRace: (raceId: string) => void;
}

type StatusFilter = 'ALL' | 'UPCOMING' | 'OFF';

const ANCHORS: Array<{ label: string; minutes: number | null }> = [
  { label: 'Live', minutes: null },
  { label: '12:00', minutes: 12 * 60 },
  { label: '14:00', minutes: 14 * 60 },
  { label: '16:00', minutes: 16 * 60 },
  { label: '18:00', minutes: 18 * 60 },
];

function parseHhMmToMinutes(value: string): number | null {
  const m = /^(\d{1,2}):(\d{2})$/.exec(value.trim());
  if (!m) return null;
  const h = Number(m[1]);
  const min = Number(m[2]);
  if (!Number.isFinite(h) || !Number.isFinite(min) || h > 23 || min > 59) return null;
  return h * 60 + min;
}

function getCurrentSastMinutes(): number {
  const sast = new Date(Date.now() + SAST_OFFSET_MINUTES * 60_000);
  return sast.getUTCHours() * 60 + sast.getUTCMinutes();
}

function formatMinutes(total: number): string {
  const wrapped = ((Math.round(total) % 1440) + 1440) % 1440;
  const h = String(Math.floor(wrapped / 60)).padStart(2, '0');
  const m = String(wrapped % 60).padStart(2, '0');
  return `${h}:${m}`;
}

export const RaceTimeline: React.FC<RaceTimelineProps> = ({
  races,
  myPicks,
  onJumpToRace,
}) => {
  const [liveSastMinutes, setLiveSastMinutes] = useState<number>(getCurrentSastMinutes);
  const [previewAnchor, setPreviewAnchor] = useState<number | null>(null);
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('ALL');

  // Keep the SAST wall-clock fresh every 30s without unnecessary 1s churn
  useEffect(() => {
    const timer = window.setInterval(() => {
      setLiveSastMinutes(getCurrentSastMinutes());
    }, 30_000);
    return () => window.clearInterval(timer);
  }, []);

  const activeMinutes = previewAnchor ?? liveSastMinutes;

  const enrichedRaces = useMemo(() => {
    return races
      .map((race) => {
        const sastLabel = offTimeLocal(race.off);
        const sastMinutes = parseHhMmToMinutes(sastLabel);
        const isOff =
          race.is_finished || (sastMinutes !== null && sastMinutes <= activeMinutes);
        return {
          ...race,
          sastLabel: sastLabel || race.off || 'TBA',
          sastMinutes,
          isOff,
        };
      })
      .sort((a, b) => {
        if (a.sastMinutes === null && b.sastMinutes === null) return 0;
        if (a.sastMinutes === null) return 1;
        if (b.sastMinutes === null) return -1;
        return a.sastMinutes - b.sastMinutes;
      });
  }, [races, activeMinutes]);

  const { windowStart, windowEnd, lanes } = useMemo(() => {
    const timed = enrichedRaces.filter((r) => r.sastMinutes !== null);
    const minM = timed.length ? Math.min(...timed.map((r) => r.sastMinutes!)) : 11 * 60;
    const maxM = timed.length ? Math.max(...timed.map((r) => r.sastMinutes!)) : 19 * 60;
    const start = Math.max(0, Math.floor((minM - 20) / 30) * 30);
    const end = Math.min(1440, Math.max(start + 120, Math.ceil((maxM + 30) / 30) * 30));

    const grouped = new Map<string, typeof enrichedRaces>();
    for (const r of enrichedRaces) {
      const list = grouped.get(r.course) ?? [];
      list.push(r);
      grouped.set(r.course, list);
    }
    return {
      windowStart: start,
      windowEnd: end,
      lanes: Array.from(grouped.entries()).sort((a, b) => a[0].localeCompare(b[0])),
    };
  }, [enrichedRaces]);

  const span = Math.max(60, windowEnd - windowStart);
  const pct = (m: number) => Math.max(0, Math.min(100, ((m - windowStart) / span) * 100));

  const tickMarks = useMemo(() => {
    const step = span <= 240 ? 30 : span <= 480 ? 60 : 120;
    const out: number[] = [];
    for (let t = Math.ceil(windowStart / step) * step; t <= windowEnd; t += step) {
      out.push(t);
    }
    return out;
  }, [windowStart, windowEnd, span]);

  const nextOff = useMemo(() => {
    return enrichedRaces.find((r) => !r.isOff && r.sastMinutes !== null) ?? null;
  }, [enrichedRaces]);

  const filteredList = useMemo(() => {
    return enrichedRaces.filter((r) => {
      if (statusFilter === 'UPCOMING') return !r.isOff;
      if (statusFilter === 'OFF') return r.isOff;
      return true;
    });
  }, [enrichedRaces, statusFilter]);

  if (races.length === 0) {
    return (
      <div className="rounded-2xl border border-theme bg-theme-panel p-8 text-center">
        <Clock className="w-8 h-8 mx-auto mb-2 text-theme-secondary opacity-50" />
        <p className="text-sm font-semibold text-theme-primary">
          No meetings loaded for this region yet
        </p>
        <p className="text-xs text-theme-secondary opacity-75 mt-1">
          The chronological SAST schedule map lights up automatically as soon as live cards arrive.
        </p>
      </div>
    );
  }

  const nextDiffMin =
    nextOff && nextOff.sastMinutes !== null ? nextOff.sastMinutes - activeMinutes : null;

  return (
    <div className="flex flex-col gap-4">
      {/* Clock, Countdown & Preview Anchors */}
      <section className="rounded-2xl border border-theme bg-theme-panel p-4 flex flex-col gap-3">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div className="flex items-center gap-3 flex-wrap">
            <span className="inline-flex items-center gap-1.5 text-sm font-bold tabular text-theme-primary">
              <Radio className="w-3.5 h-3.5 text-emerald-400" />
              {formatMinutes(activeMinutes)} SAST
              {previewAnchor !== null && (
                <span className="text-[11px] font-semibold text-amber-400">(preview)</span>
              )}
            </span>
            <span className="text-xs tabular text-theme-secondary opacity-85">
              {nextOff && nextDiffMin !== null
                ? `Next off: ${nextOff.course} R${nextOff.race_number} in ${nextDiffMin}m (${nextOff.sastLabel})`
                : 'All scheduled races are off'}
            </span>
          </div>

          <div className="flex items-center gap-1 flex-wrap">
            {ANCHORS.map((a) => {
              const active = previewAnchor === a.minutes;
              return (
                <button
                  key={a.label}
                  type="button"
                  onClick={() => setPreviewAnchor(a.minutes)}
                  className={`px-2.5 py-1 rounded-lg border text-xs font-semibold tabular transition-colors whitespace-nowrap ${
                    active
                      ? 'bg-emerald-600 border-emerald-500 text-white'
                      : 'bg-theme-secondary border-theme text-theme-secondary hover:text-theme-primary'
                  }`}
                >
                  {a.label}
                </button>
              );
            })}
          </div>
        </div>

        {/* Proportional Multi-Track Swimlane Map */}
        <div className="overflow-x-auto custom-scrollbar pt-2">
          <div className="min-w-[560px]">
            {/* Time axis */}
            <div className="flex items-end mb-2">
              <div className="w-32 shrink-0 text-[10px] font-semibold uppercase tracking-wide text-theme-secondary opacity-60">
                Course
              </div>
              <div className="relative flex-1 h-4">
                {tickMarks.map((tick) => (
                  <span
                    key={tick}
                    style={{ left: `${pct(tick)}%` }}
                    className="absolute -translate-x-1/2 text-[10px] tabular text-theme-secondary opacity-65"
                  >
                    {formatMinutes(tick)}
                  </span>
                ))}
              </div>
            </div>

            {/* Swimlanes */}
            <div className="relative flex flex-col gap-2">
              {lanes.map(([course, courseRaces]) => (
                <div key={course} className="flex items-center">
                  <div className="w-32 pr-2 shrink-0 text-xs font-semibold text-theme-primary truncate">
                    {course}
                  </div>
                  <div className="relative flex-1 h-8 rounded-lg bg-theme-secondary border border-theme">
                    {/* Now / preview cursor */}
                    {activeMinutes >= windowStart && activeMinutes <= windowEnd && (
                      <div
                        style={{ left: `${pct(activeMinutes)}%` }}
                        className="absolute top-0 bottom-0 w-0 border-l border-dashed border-amber-400 pointer-events-none z-10"
                      />
                    )}
                    {courseRaces.map((race) => {
                      if (race.sastMinutes === null) return null;
                      const picked = myPicks[race.race_id] !== undefined;
                      return (
                        <button
                          key={race.race_id}
                          type="button"
                          onClick={() => onJumpToRace(race.race_id)}
                          title={`${course} R${race.race_number} · ${race.sastLabel} SAST · ${race.field_size} runners`}
                          style={{ left: `${pct(race.sastMinutes)}%` }}
                          className={`absolute top-1/2 -translate-y-1/2 -translate-x-1/2 h-6 min-w-[26px] px-1 rounded-md text-[10px] font-bold tabular border transition-transform hover:scale-110 z-20 ${
                            picked
                              ? 'bg-amber-400 border-amber-300 text-slate-950'
                              : race.isOff
                              ? 'bg-theme-panel border-theme text-theme-secondary opacity-55'
                              : 'bg-emerald-600 border-emerald-400 text-white'
                          }`}
                        >
                          R{race.race_number}
                        </button>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>

            <div className="flex items-center gap-4 mt-2.5 text-[11px] text-theme-secondary opacity-75">
              <span className="inline-flex items-center gap-1.5">
                <span className="w-2.5 h-2.5 rounded-sm bg-emerald-600 inline-block" />
                Upcoming
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="w-2.5 h-2.5 rounded-sm bg-amber-400 inline-block" />
                Picked
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="w-2.5 h-2.5 rounded-sm bg-theme-panel border border-theme inline-block" />
                Off
              </span>
              <span className="inline-flex items-center gap-1.5">
                <span className="w-3 border-t border-dashed border-amber-400 inline-block" />
                SAST cursor
              </span>
            </div>
          </div>
        </div>
      </section>

      {/* Chronological Race List */}
      <section className="rounded-2xl border border-theme bg-theme-panel overflow-hidden">
        <div className="px-4 py-3 border-b border-theme flex items-center justify-between gap-2 flex-wrap">
          <h3 className="text-sm font-bold text-theme-primary">
            Chronological Off-Time Order ({filteredList.length})
          </h3>
          <div className="flex items-center gap-1 p-0.5 rounded-lg bg-theme-secondary border border-theme">
            {(['ALL', 'UPCOMING', 'OFF'] as const).map((status) => (
              <button
                key={status}
                type="button"
                onClick={() => setStatusFilter(status)}
                className={`px-2.5 py-1 rounded-md text-xs font-semibold transition-colors ${
                  statusFilter === status
                    ? 'bg-emerald-600 text-white'
                    : 'text-theme-secondary hover:text-theme-primary'
                }`}
              >
                {status === 'ALL' ? 'All' : status === 'UPCOMING' ? 'Upcoming' : 'Off'}
              </button>
            ))}
          </div>
        </div>

        {filteredList.length === 0 ? (
          <p className="p-6 text-center text-xs text-theme-secondary opacity-75">
            No races match this status at {formatMinutes(activeMinutes)} SAST.
          </p>
        ) : (
          <div className="flex flex-col">
            {filteredList.map((race) => {
              const myPick = myPicks[race.race_id];
              return (
                <div
                  key={race.race_id}
                  className="px-4 py-3 border-b border-theme last:border-b-0 flex items-center justify-between gap-3 hover:bg-theme-secondary transition-colors"
                >
                  <div className="flex items-center gap-3 min-w-0">
                    <span
                      className={`text-sm font-bold tabular w-12 shrink-0 ${
                        race.isOff ? 'text-theme-secondary opacity-60' : 'text-emerald-400'
                      }`}
                    >
                      {race.sastLabel}
                    </span>
                    <div className="min-w-0">
                      <p className="text-sm font-semibold text-theme-primary truncate">
                        {race.course} · R{race.race_number}
                      </p>
                      <p className="text-xs text-theme-secondary opacity-75">
                        {race.field_size} runners · {race.region}
                      </p>
                    </div>
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    {myPick !== undefined && (
                      <span className="inline-flex items-center gap-1 text-xs font-semibold text-amber-400">
                        <CheckCircle2 className="w-3.5 h-3.5" />
                        #{myPick}
                      </span>
                    )}
                    <button
                      type="button"
                      onClick={() => onJumpToRace(race.race_id)}
                      className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-theme bg-theme-secondary hover:border-emerald-500/40 text-xs font-semibold text-theme-primary transition-colors"
                    >
                      View Card
                      <ArrowRight className="w-3 h-3" />
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
};
