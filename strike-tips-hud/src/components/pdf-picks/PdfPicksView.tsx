import React, { useEffect, useMemo, useState } from 'react';
import {
  FileText,
  Download,
  Loader2,
  Check,
  AlertTriangle,
  Lock,
  MapPin,
  Clock,
  Share2,
  Sparkles,
} from 'lucide-react';
import { useHUD } from '../../hooks/useHUD';
import type { RaceEvent } from '../../types';
import { applyBetaUrlOverride, isBetaEnabled, BETA_DISCLAIMER } from '../../lib/beta';
import {
  buildRacecardData,
  listRacecardMeetings,
  type RacecardMeeting,
} from '../../utils/racecardData.ts';
// jsPDF (~450 kB) is imported on demand inside the click handler, not here:
// the preview must open instantly on a phone, and most visits never download.
import { racecardFilename } from '../../utils/racecardFilename.ts';
import type { PdfEnrichmentData, RacecardExoticPlay, RacecardPdfData } from '../../types/racecard.ts';

type SaveState = 'idle' | 'working' | 'done' | 'error';

function humanSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function dash(value: string | undefined | null): string {
  const text = String(value ?? '').trim();
  return text || '—';
}

/** Show a published source timestamp in SAST (UTC+2) so tips are traceable. */
function sastStamp(iso: string | undefined | null): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const shifted = new Date(d.getTime() + 2 * 60 * 60 * 1000);
  const text = shifted.toISOString();
  return `${text.slice(0, 10)} ${text.slice(11, 16)} SAST`;
}

/** One KPI cell in the on-screen preview — mirrors the PDF card. */
const KpiCell: React.FC<{ label: string; value: string; sub: string }> = ({ label, value, sub }) => (
  <div className="flex-1 min-w-0 px-3 first:pl-0">
    <p className="text-[9px] font-black uppercase tracking-widest text-amber-500">{label}</p>
    <p className="mt-1 text-sm font-black text-theme-primary truncate">{value}</p>
    <p className="mt-0.5 text-[10px] text-theme-secondary truncate">{sub}</p>
  </div>
);

export const PdfPicksView: React.FC = () => {
  const { events } = useHUD();

  // A `?beta=1` link from an invite email must survive the first render. The
  // flag is read as state (not a memo) because a URL override only lands after
  // the effect runs.
  const [betaOn, setBetaOn] = useState<boolean>(() => isBetaEnabled('pdfPicks'));
  useEffect(() => {
    applyBetaUrlOverride();
    setBetaOn(isBetaEnabled('pdfPicks'));
  }, []);

  const eventList = useMemo<RaceEvent[]>(() => Object.values(events ?? {}), [events]);
  const meetings = useMemo<RacecardMeeting[]>(() => listRacecardMeetings(eventList), [eventList]);

  const [selected, setSelected] = useState<string>('');
  const [saveState, setSaveState] = useState<SaveState>('idle');
  const [shareState, setShareState] = useState<SaveState>('idle');
  const [message, setMessage] = useState<string | null>(null);
  const [fileSize, setFileSize] = useState<number | null>(null);
  const [enrichment, setEnrichment] = useState<PdfEnrichmentData | null>(null);
  const [enrichmentLoading, setEnrichmentLoading] = useState<boolean>(false);
  const [logoDataUrl, setLogoDataUrl] = useState<string | null>(null);
  const [exotics, setExotics] = useState<RacecardExoticPlay[]>([]);

  const activeMeeting = meetings.find((m) => m.key === selected) ?? meetings[0] ?? null;

  useEffect(() => {
    let cancelled = false;
    fetch('/logo-128.png')
      .then((res) => (res.ok ? res.arrayBuffer() : null))
      .then((buf) => {
        if (!buf || cancelled) return;
        const bytes = new Uint8Array(buf);
        let binary = '';
        for (let i = 0; i < bytes.length; i += 1) {
          binary += String.fromCharCode(bytes[i]);
        }
        setLogoDataUrl(`data:image/png;base64,${btoa(binary)}`);
      })
      .catch(() => {
        // Logo is optional; PDF banner falls back cleanly without it.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (!activeMeeting || !activeMeeting.track || activeMeeting.raceDay === 'Unknown') {
      setEnrichment(null);
      setEnrichmentLoading(false);
      return;
    }

    const controller = new AbortController();
    setEnrichmentLoading(true);
    const params = new URLSearchParams({
      track: activeMeeting.track,
      race_day: activeMeeting.raceDay,
    });

    fetch(`/api/racing/pdf-enrichment?${params.toString()}`, { signal: controller.signal })
      .then((res) => (res.ok ? (res.json() as Promise<PdfEnrichmentData>) : null))
      .then((payload) => {
        if (!controller.signal.aborted) {
          setEnrichment(payload && payload.available ? payload : null);
          setEnrichmentLoading(false);
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) {
          setEnrichment(null);
          setEnrichmentLoading(false);
        }
      });

    return () => {
      controller.abort();
    };
  }, [activeMeeting?.track, activeMeeting?.raceDay]);

  useEffect(() => {
    if (!activeMeeting || !activeMeeting.track || activeMeeting.raceDay === 'Unknown') {
      setExotics([]);
      return;
    }
    const controller = new AbortController();
    fetch('/api/racing/exotics', { signal: controller.signal })
      .then((res) => (res.ok ? (res.json() as Promise<any[]>) : []))
      .then((rows) => {
        if (controller.signal.aborted) return;
        const track = String(activeMeeting.track ?? '').trim().toLowerCase();
        const day = activeMeeting.raceDay;
        const candidates = (Array.isArray(rows) ? rows : []).filter((p: any) => {
          const pTrack = String(p?._track ?? '').trim().toLowerCase();
          const sameTrack = Boolean(pTrack) && (
            pTrack === track || pTrack.includes(track) || track.includes(pTrack)
          );
          const sameDay = !p?.event_date || p.event_date === day;
          const hasTabRef = Boolean(p?.official && Object.keys(p.official).length > 0);
          const isAi = ['ai', 'pdf+ai', 'pdf'].includes(String(p?.source ?? '').toLowerCase());
          return sameTrack && sameDay && (hasTabRef || isAi);
        });
        // One play per pool, preferring the official TAB-referenced PDF+AI ticket
        // over lower-confidence duplicates the board may also carry.
        const score = (p: any): number => {
          const hasTabRef = Boolean(p?.official && Object.keys(p.official).length > 0);
          const source = String(p?.source ?? '').toLowerCase();
          if (hasTabRef && source === 'pdf+ai') return 4;
          if (hasTabRef) return 3;
          if (source === 'pdf+ai') return 2;
          return 1;
        };
        const byPool = new Map<string, any>();
        for (const p of candidates) {
          const key = String(p?.pool ?? '').trim().toLowerCase();
          if (!key) continue;
          const prev = byPool.get(key);
          if (!prev || score(p) > score(prev)) byPool.set(key, p);
        }
        const filtered = [...byPool.values()].map((p: any) => ({
          pool: String(p?.pool ?? ''),
          legs: Array.isArray(p?.legs) ? p.legs : [],
          combinations: Array.isArray(p?.combinations) ? p.combinations : null,
          estimated_combinations: typeof p?.estimated_combinations === 'number' ? p.estimated_combinations : null,
          estimated_dividend: typeof p?.estimated_dividend === 'number' ? p.estimated_dividend : null,
          reasoning: p?.reasoning ?? null,
          source: p?.source ?? null,
          official: p?.official ?? null,
          event_date: p?.event_date ?? null,
          track: p?._track ?? null,
        }));
        setExotics(filtered);
      })
      .catch(() => {
        if (!controller.signal.aborted) setExotics([]);
      });
    return () => controller.abort();
  }, [activeMeeting?.track, activeMeeting?.raceDay]);

  const data = useMemo<RacecardPdfData | null>(() => {
    if (!activeMeeting) return null;
    return buildRacecardData(eventList, activeMeeting.key, {
      edition: 'single',
      enrichment,
      logoDataUrl,
      exotics,
    });
  }, [eventList, activeMeeting, enrichment, logoDataUrl, exotics]);

  const filename = data ? racecardFilename(data) : null;

  const buildBlob = async () => {
    if (!data) throw new Error('No meeting selected.');
    const { racecardBlob, downloadRacecardPdf, loadStrikeTipsLogoDataUrl } = await import(
      '../../utils/racecardPdf.ts'
    );
    const resolvedLogo = logoDataUrl ?? (await loadStrikeTipsLogoDataUrl());
    const blob = racecardBlob(data, { logoDataUrl: resolvedLogo });
    setFileSize(blob.size);
    return { blob, downloadRacecardPdf, resolvedLogo };
  };

  const handleSave = async () => {
    if (!data) return;
    setSaveState('working');
    setMessage(null);
    try {
      const { blob, downloadRacecardPdf } = await buildBlob();
      const outcome = await downloadRacecardPdf(data, { blob, preferShare: false });
      setSaveState('done');
      setMessage(
        outcome === 'downloaded'
          ? 'PDF downloaded — check your browser Downloads.'
          : outcome === 'cancelled'
            ? 'Nothing saved. The card is still here when you want it.'
            : 'Share sheet opened.',
      );
    } catch (err) {
      setSaveState('error');
      setMessage(
        err instanceof Error
          ? `Could not build the PDF on this device: ${err.message}`
          : 'Could not build the PDF on this device.',
      );
    }
  };

  const handleShare = async () => {
    if (!data) return;
    setShareState('working');
    setMessage(null);
    try {
      const { blob, downloadRacecardPdf } = await buildBlob();
      const outcome = await downloadRacecardPdf(data, { blob, preferShare: true });
      setShareState('done');
      setMessage(
        outcome === 'shared'
          ? 'Share sheet opened — pick an app or “Save to Files”.'
          : outcome === 'cancelled'
            ? 'Share cancelled. The card is still here.'
            : 'PDF downloaded — sharing is not available on this browser.',
      );
    } catch (err) {
      setShareState('error');
      setMessage(
        err instanceof Error
          ? `Could not share the PDF: ${err.message}`
          : 'Could not share the PDF on this device.',
      );
    }
  };

  const locked = !betaOn;

  return (
    <div className="w-full flex flex-col gap-5">
      {/* ── Header ─────────────────────────────────────────────────────── */}
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <FileText className="w-5 h-5 text-amber-400" />
            <h1 className="text-xl font-black tracking-tight text-theme-primary">PDF Picks</h1>
            <span className="px-2 py-0.5 rounded-full text-[9px] font-black uppercase tracking-widest bg-amber-500/15 text-amber-400 border border-amber-500/30">
              Beta
            </span>
            {activeMeeting && (
              <span
                className={`px-2 py-0.5 rounded-full text-[9px] font-black uppercase tracking-wider border ${
                  enrichment?.available
                    ? 'bg-emerald-500/15 text-emerald-400 border-emerald-500/30'
                    : 'bg-theme-secondary text-theme-secondary border-theme'
                }`}
              >
                {enrichmentLoading
                  ? 'Checking enrichment…'
                  : enrichment?.available
                    ? enrichment.winning_form?.available
                      ? enrichment.source_pdf
                        ? 'Computaform + Winning Form enriched'
                        : 'Winning Form enriched'
                      : 'Computaform SA/UK enriched'
                    : 'Board snapshot only'}
              </span>
            )}
          </div>
          <p className="mt-1 text-xs text-theme-secondary max-w-xl">
            An A4 racecard with a readable form note for every runner: the published insight as
            a verbatim extract, form codes in plain English, and the evidence behind every
            number. What the board can&apos;t measure prints as a dash — never an estimate.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <select
            value={activeMeeting?.key ?? ''}
            onChange={(e) => {
              setSelected(e.target.value);
              setSaveState('idle');
              setMessage(null);
            }}
            disabled={meetings.length === 0}
            aria-label="Select meeting"
            className="max-w-[240px] px-3 py-2.5 rounded-xl bg-theme-secondary border border-theme text-xs font-bold text-theme-primary disabled:opacity-50"
          >
            {meetings.length === 0 && <option value="">No meetings on the board</option>}
            {meetings.map((m) => (
              <option key={m.key} value={m.key}>
                {m.track} · {m.raceDay} · {m.races} race{m.races === 1 ? '' : 's'}
              </option>
            ))}
          </select>
        </div>
      </div>

      {/* ── The card ───────────────────────────────────────────────────── */}
      <div className="relative rounded-2xl overflow-hidden border border-theme bg-theme-secondary">
        {/* Dark banner — the same shape the PDF opens with. */}
        <div className="bg-[#141a22] px-4 sm:px-5 py-4">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0">
              <p className="text-[9px] font-black uppercase tracking-[0.2em] text-amber-400">
                Strike Tips
              </p>
              <p className="mt-1 text-lg sm:text-xl font-black text-white truncate">
                {activeMeeting?.track ?? 'No meeting selected'}
              </p>
              <p className="mt-0.5 text-[11px] text-white/60 truncate">
                {activeMeeting
                  ? `${activeMeeting.raceDay} · ${activeMeeting.races} race${activeMeeting.races === 1 ? '' : 's'} · Single Card`
                  : 'Waiting for the race board'}
              </p>
            </div>
            <div className="text-right shrink-0">
              <p className="text-[9px] font-black uppercase tracking-[0.2em] text-amber-400">
                PDF Picks
              </p>
              <p className="mt-1 text-[10px] text-white/50">A4 · print or save</p>
            </div>
          </div>
        </div>

        {/* KPI card */}
        <div className="px-4 sm:px-5 py-3 border-b border-theme">
          <div className="flex divide-x divide-theme">
            <KpiCell
              label="NAP"
              value={dash(data?.headline?.nap)}
              sub={data?.headline?.race_label ?? 'No race'}
            />
            <KpiCell
              label="Next Best"
              value={dash(data?.headline?.next_best)}
              sub={
                data?.summaryRows[0]?.edge_pct != null
                  ? `Edge +${data.summaryRows[0].edge_pct.toFixed(1)}%`
                  : 'Edge not measured'
              }
            />
            <KpiCell
              label="Best Exotic"
              value={dash(data?.headline?.best_exotic)}
              sub="From the exotics board"
            />
          </div>
        </div>

        {/* Overview preview */}
        <div className="px-4 sm:px-5 py-3">
          <p className="text-[9px] font-black uppercase tracking-widest text-theme-secondary mb-2">
            Meeting overview
          </p>

          {data && data.summaryRows.length > 0 ? (
            <div className="overflow-x-auto -mx-1 px-1">
              <table className="w-full text-left border-collapse min-w-[560px]">
                <thead>
                  <tr className="bg-emerald-900/80 dark:bg-emerald-950">
                    {['Race', 'Top selection', 'Value danger', 'Angle', 'Edge', 'Top win%'].map((h) => (
                      <th
                        key={h}
                        className="px-2 py-1.5 text-[9px] font-black uppercase tracking-wider text-emerald-50 first:rounded-l-md last:rounded-r-md"
                      >
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {data.summaryRows.slice(0, 8).map((row) => (
                    <tr key={row.race} className="border-b border-theme/60 last:border-0">
                      <td className="px-2 py-1.5 text-[11px] font-black text-theme-primary">
                        {row.race}
                      </td>
                      <td className="px-2 py-1.5 text-[11px] text-theme-primary font-bold">
                        {dash(row.top_pick)}
                      </td>
                      <td className="px-2 py-1.5 text-[11px] text-theme-secondary">
                        {dash(row.value_danger)}
                      </td>
                      <td className="px-2 py-1.5 text-[11px] text-theme-secondary line-clamp-2 max-w-[260px]">
                        {dash(row.angle)}
                      </td>
                      <td
                        className={`px-2 py-1.5 text-[11px] font-black tabular-nums ${
                          row.edge_pct === null
                            ? 'text-theme-secondary'
                            : row.edge_pct > 0
                              ? 'text-emerald-400'
                              : 'text-rose-400'
                        }`}
                      >
                        {row.edge_pct === null
                          ? '—'
                          : `${row.edge_pct > 0 ? '+' : ''}${row.edge_pct.toFixed(1)}%`}
                      </td>
                      <td className="px-2 py-1.5 text-[11px] font-black tabular-nums text-theme-primary">
                        {row.probability === null ? '—' : `${Math.round(row.probability * 100)}%`}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="rounded-xl border border-dashed border-theme px-4 py-8 text-center">
              <MapPin className="w-5 h-5 mx-auto text-theme-secondary opacity-50" />
              <p className="mt-2 text-xs font-bold text-theme-primary">No race board yet</p>
              <p className="mt-1 text-[11px] text-theme-secondary">
                The card builds from the live snapshot. It will appear as soon as the odds
                monitor has published a meeting.
              </p>
            </div>
          )}

          {data && data.runnerRows.length > 0 && (
            <p className="mt-2 text-[10px] text-theme-secondary">
              {data.runnerRows.length} runner rows across {data.summaryRows.length} races ·{' '}
              {data.runnerRows.filter((r) => r.odds !== null).length} with a captured price ·{' '}
              {data.runnerRows.filter((r) => Boolean(r.insight)).length} form notes
            </p>
          )}

          {data?.winning_form?.available && (
            <p className="mt-1 text-[10px] text-theme-secondary">
              Published Winning Form tips and strike rates included in the PDF · source: Winning
              Form · as of {sastStamp(data.winning_form.as_of)}
              {data.winning_form.stale ? ' · stale cache' : ''}
            </p>
          )}
          {enrichment?.winning_form && !enrichment.winning_form.available && (
            <p className="mt-1 text-[10px] text-amber-500/90">
              Winning Form: not cached for this meeting yet
              {enrichment.winning_form.refresh_queued ? ' (refresh queued — reopen/retry shortly)' : ''}
              {enrichment.winning_form.reason && enrichment.winning_form.reason !== 'not_cached'
                ? ` · ${String(enrichment.winning_form.reason)}`
                : ''}
              .
            </p>
          )}
        </div>

        {/* Locked veil — only when the beta flag is off. */}
        {locked && (
          <div className="absolute inset-0 bg-theme-primary/80 backdrop-blur-[2px] flex items-center justify-center p-6">
            <div className="max-w-sm text-center">
              <Lock className="w-6 h-6 mx-auto text-amber-400" />
              <p className="mt-3 text-sm font-black text-theme-primary">PDF Picks is invite-only</p>
              <p className="mt-1 text-[11px] text-theme-secondary">
                The beta is full. Free dashboard access is unchanged — the full race board and
                every existing view stay free.
              </p>
            </div>
          </div>
        )}
      </div>

      {/* ── Download / share row ───────────────────────────────────────── */}
      <div className="flex flex-col sm:flex-row sm:items-center gap-3">
        <button
          type="button"
          onClick={handleSave}
          disabled={locked || !data || saveState === 'working'}
          className="inline-flex items-center justify-center gap-2 px-5 py-3 rounded-xl bg-amber-500 hover:bg-amber-400 disabled:bg-theme-secondary disabled:text-theme-secondary disabled:cursor-not-allowed text-[#141a22] text-xs font-black uppercase tracking-wider transition-colors touch-manipulation"
        >
          {saveState === 'working' ? (
            <Loader2 className="w-4 h-4 animate-spin" />
          ) : locked ? (
            <Lock className="w-4 h-4" />
          ) : (
            <Download className="w-4 h-4" />
          )}
          {saveState === 'working'
            ? 'Building PDF…'
            : saveState === 'done'
              ? 'Download again'
              : 'Download racecard PDF'}
        </button>

        <button
          type="button"
          onClick={handleShare}
          disabled={locked || !data || shareState === 'working'}
          className="inline-flex items-center justify-center gap-2 px-5 py-3 rounded-xl border border-theme bg-theme-secondary hover:bg-theme-primary/10 disabled:opacity-50 disabled:cursor-not-allowed text-theme-primary text-xs font-black uppercase tracking-wider transition-colors touch-manipulation"
          title="Share the PDF to another app (WhatsApp, Drive, Files...)"
        >
          {shareState === 'working' ? (
            <Loader2 className="w-4 h-4 animate-spin" />
          ) : (
            <Share2 className="w-4 h-4" />
          )}
          {shareState === 'working' ? 'Preparing…' : 'Share'}
        </button>

        {data && !locked && filename && (
          <p className="text-[10px] text-theme-secondary break-all">
            {fileSize !== null ? `${humanSize(fileSize)} · ` : ''}
            {filename}
          </p>
        )}

        {message && (
          <p
            className={`inline-flex items-center gap-1.5 text-[11px] font-bold ${
              saveState === 'error' || shareState === 'error' ? 'text-rose-400' : 'text-emerald-400'
            }`}
          >
            {saveState === 'error' || shareState === 'error' ? (
              <AlertTriangle className="w-3.5 h-3.5" />
            ) : (
              <Check className="w-3.5 h-3.5" />
            )}
            {message}
          </p>
        )}
      </div>

      {/* ── How it saves, per device ───────────────────────────────────── */}
      <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
        {[
          {
            icon: Download,
            title: 'Phones & tablets',
            body: 'Download saves the PDF to your browser Downloads. Use Share to send it to Drive, Notes, WhatsApp or another app.',
          },
          {
            icon: Download,
            title: 'Desktop',
            body: 'Saves straight to your downloads folder as a print-ready A4 PDF.',
          },
          {
            icon: Clock,
            title: 'Same card, same numbers',
            body: 'The file is built once from the captured snapshot, so what you save matches what you see.',
          },
        ].map((item) => (
          <div key={item.title} className="rounded-xl border border-theme bg-theme-secondary p-3">
            <item.icon className="w-4 h-4 text-amber-400" />
            <p className="mt-2 text-[11px] font-black text-theme-primary">{item.title}</p>
            <p className="mt-1 text-[10px] leading-relaxed text-theme-secondary">{item.body}</p>
          </div>
        ))}
      </div>

      <p className="inline-flex items-start gap-1.5 text-[10px] text-theme-secondary">
        <Sparkles className="w-3.5 h-3.5 mt-px shrink-0 text-amber-400" />
        <span>{BETA_DISCLAIMER}</span>
      </p>
    </div>
  );
};
