import React, { useEffect, useMemo, useState } from 'react';
import { Plus, RotateCcw, Sliders, Trash2 } from 'lucide-react';
import { STORAGE_KEYS, loadLocalJson, saveLocalJson } from '../../lib/local-prefs';
import {
  DEFAULT_PREDICTION_WEIGHTS,
  GOING_CONDITIONS,
  runSoftmaxPrediction,
  type GoingCondition,
  type PredictionWeights,
  type RunnerModelInput,
} from '../../lib/prediction-engine';
import { offTimeLocal } from '../../lib/race-time';
import type { RaceEvent } from '../../types';

interface SoftmaxLabProps {
  events: RaceEvent[];
}

interface StoredPredictorPrefs {
  weights: PredictionWeights;
  sharpness: number;
  going: GoingCondition;
}

const DEFAULT_PREFS: StoredPredictorPrefs = {
  weights: DEFAULT_PREDICTION_WEIGHTS,
  sharpness: 1.0,
  going: 'Good',
};

const STARTER_RUNNERS: RunnerModelInput[] = [
  {
    id: 'sample-1',
    name: 'Cape Lightning',
    oddsInput: '3.20',
    formScore: 8.4,
    tipsterScore: 8.0,
    trackFit: 7.8,
    connectionsScore: 8.2,
    note: 'fast speed',
  },
  {
    id: 'sample-2',
    name: 'Highveld Storm',
    oddsInput: '4.50',
    formScore: 7.6,
    tipsterScore: 7.4,
    trackFit: 7.2,
    connectionsScore: 7.8,
    note: 'soft stamina',
  },
  {
    id: 'sample-3',
    name: 'Durban Breeze',
    oddsInput: '6.00',
    formScore: 7.0,
    tipsterScore: 6.8,
    trackFit: 6.9,
    connectionsScore: 7.1,
    note: '',
  },
  {
    id: 'sample-4',
    name: 'Karoo Gold',
    oddsInput: '9.50',
    formScore: 6.2,
    tipsterScore: 6.0,
    trackFit: 6.5,
    connectionsScore: 6.4,
    note: 'soft wet',
  },
];

const WEIGHT_FIELDS: Array<{ key: keyof PredictionWeights; label: string }> = [
  { key: 'form', label: 'Form Guide' },
  { key: 'tipsters', label: 'Tipster Consensus' },
  { key: 'track', label: 'Track & Going' },
  { key: 'connections', label: 'Connections' },
  { key: 'market', label: 'Market Odds' },
];

export const SoftmaxLab: React.FC<SoftmaxLabProps> = ({ events }) => {
  const [prefs, setPrefs] = useState<StoredPredictorPrefs>(() => {
    const saved = loadLocalJson<Partial<StoredPredictorPrefs> | null>(
      STORAGE_KEYS.PREDICTOR_WEIGHTS,
      null,
    );
    return {
      weights: saved?.weights ? { ...DEFAULT_PREDICTION_WEIGHTS, ...saved.weights } : DEFAULT_PREFS.weights,
      sharpness: typeof saved?.sharpness === 'number' ? saved.sharpness : DEFAULT_PREFS.sharpness,
      going: saved?.going && GOING_CONDITIONS.includes(saved.going) ? saved.going : DEFAULT_PREFS.going,
    };
  });

  const [runners, setRunners] = useState<RunnerModelInput[]>(STARTER_RUNNERS);
  const [sourceLabel, setSourceLabel] = useState<string>('Editable sandbox card');
  const [newName, setNewName] = useState('');
  const [newOdds, setNewOdds] = useState('5.00');

  useEffect(() => {
    saveLocalJson(STORAGE_KEYS.PREDICTOR_WEIGHTS, prefs);
  }, [prefs]);

  const predictions = useMemo(
    () => runSoftmaxPrediction(runners, prefs.weights, prefs.sharpness, prefs.going, 'Good'),
    [runners, prefs],
  );

  const probSum = useMemo(
    () => predictions.reduce((sum, p) => sum + p.winProbPct, 0),
    [predictions],
  );

  const importableEvents = useMemo(
    () => events.filter((ev) => Array.isArray(ev.runners) && ev.runners.length >= 2).slice(0, 12),
    [events],
  );

  const loadFromEvent = (eventId: string) => {
    const ev = importableEvents.find((e) => e.id === eventId);
    if (!ev || !ev.runners) return;
    const mapped: RunnerModelInput[] = ev.runners.slice(0, 14).map((r, idx) => {
      const star = typeof r.starRating === 'number' && r.starRating > 0 ? r.starRating : 3;
      const base = Math.min(9.5, Math.max(4.5, 4.5 + star * 0.9));
      const oddsVal = typeof r.odds === 'number' && r.odds > 0 ? r.odds.toFixed(2) : '';
      return {
        id: `ev-${ev.id}-${idx}`,
        name: r.name || `Runner ${idx + 1}`,
        oddsInput: oddsVal,
        formScore: Number(base.toFixed(1)),
        tipsterScore: Number(Math.max(4, base - 0.3).toFixed(1)),
        trackFit: 6.5,
        connectionsScore: 6.8,
        note: r.timeForm || '',
      };
    });
    setRunners(mapped);
    setSourceLabel(`${ev.course} ${ev.t ? `· ${offTimeLocal(ev.t)} SAST` : ''}`);
  };

  const updateRunner = (id: string, patch: Partial<RunnerModelInput>) => {
    setRunners((prev) => prev.map((r) => (r.id === id ? { ...r, ...patch } : r)));
  };

  const addRunner = (e: React.FormEvent) => {
    e.preventDefault();
    const trimmed = newName.trim();
    if (!trimmed) return;
    setRunners((prev) => [
      ...prev,
      {
        id: `custom-${Date.now()}`,
        name: trimmed,
        oddsInput: newOdds.trim(),
        formScore: 6.5,
        tipsterScore: 6.5,
        trackFit: 6.5,
        connectionsScore: 6.5,
        note: '',
      },
    ]);
    setNewName('');
  };

  const removeRunner = (id: string) => {
    setRunners((prev) => (prev.length > 1 ? prev.filter((r) => r.id !== id) : prev));
  };

  return (
    <div className="flex flex-col gap-4 min-h-0 overflow-y-auto custom-scrollbar pr-1">
      {/* Going & Weights Control Card */}
      <section className="rounded-2xl border border-theme bg-theme-panel p-4 flex flex-col gap-4">
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h3 className="text-sm font-bold text-theme-primary flex items-center gap-2">
              <Sliders className="w-4 h-4 text-emerald-400" />
              Softmax Win-Probability Lab
            </h3>
            <p className="text-xs text-theme-secondary opacity-75 mt-0.5">
              {sourceLabel} · Weights & going saved locally · Always sums to 100.0%
            </p>
          </div>

          <div className="flex items-center gap-2 flex-wrap">
            {importableEvents.length > 0 && (
              <select
                defaultValue=""
                onChange={(e) => {
                  if (e.target.value) loadFromEvent(e.target.value);
                  e.target.value = '';
                }}
                aria-label="Import live race runners"
                className="h-8 px-2.5 rounded-lg bg-theme-secondary border border-theme text-xs text-theme-primary focus:outline-none focus:border-emerald-500/60"
              >
                <option value="">Import live race...</option>
                {importableEvents.map((ev) => (
                  <option key={ev.id} value={ev.id}>
                    {ev.course} R{ev.raceNumber} {ev.t ? offTimeLocal(ev.t) : ''} ({ev.runners?.length ?? 0})
                  </option>
                ))}
              </select>
            )}
            <button
              type="button"
              onClick={() => setPrefs(DEFAULT_PREFS)}
              className="inline-flex items-center gap-1 h-8 px-2.5 rounded-lg bg-theme-secondary border border-theme text-xs font-semibold text-theme-secondary hover:text-theme-primary transition-colors"
            >
              <RotateCcw className="w-3 h-3" />
              Reset
            </button>
          </div>
        </div>

        {/* Track Condition (Going) Selector */}
        <div className="flex flex-col gap-1.5">
          <span className="text-[11px] font-semibold text-theme-secondary opacity-80">
            Track Condition (Going)
          </span>
          <div className="flex items-center gap-1.5 flex-wrap">
            {GOING_CONDITIONS.map((g) => (
              <button
                key={g}
                type="button"
                onClick={() => setPrefs((prev) => ({ ...prev, going: g }))}
                className={`px-2.5 py-1 rounded-lg border text-xs font-semibold transition-colors whitespace-nowrap ${
                  prefs.going === g
                    ? 'bg-emerald-600 border-emerald-500 text-white'
                    : 'bg-theme-secondary border-theme text-theme-secondary hover:text-theme-primary'
                }`}
              >
                {g}
              </button>
            ))}
          </div>
        </div>

        {/* Factor Weight Sliders + Temperature Sharpness */}
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
          {WEIGHT_FIELDS.map(({ key, label }) => (
            <label key={key} className="flex flex-col gap-1">
              <span className="flex items-center justify-between text-xs text-theme-secondary">
                <span>{label}</span>
                <span className="tabular font-bold text-theme-primary">{prefs.weights[key]}</span>
              </span>
              <input
                type="range"
                min={0}
                max={60}
                step={5}
                value={prefs.weights[key]}
                onChange={(e) =>
                  setPrefs((prev) => ({
                    ...prev,
                    weights: { ...prev.weights, [key]: Number(e.target.value) },
                  }))
                }
                className="accent-emerald-500"
              />
            </label>
          ))}

          <label className="flex flex-col gap-1">
            <span className="flex items-center justify-between text-xs text-theme-secondary">
              <span>Sharpness (Temp)</span>
              <span className="tabular font-bold text-emerald-400">
                {prefs.sharpness.toFixed(1)}×
              </span>
            </span>
            <input
              type="range"
              min={0.2}
              max={3.0}
              step={0.1}
              value={prefs.sharpness}
              onChange={(e) =>
                setPrefs((prev) => ({ ...prev, sharpness: Number(e.target.value) }))
              }
              className="accent-emerald-500"
            />
          </label>
        </div>
      </section>

      {/* Ranked Softmax Probabilities Output */}
      <section className="rounded-2xl border border-theme bg-theme-panel overflow-hidden">
        <div className="px-4 py-3 border-b border-theme flex items-center justify-between gap-2">
          <h4 className="text-sm font-bold text-theme-primary">Model Win Probabilities</h4>
          <span className="text-xs font-bold tabular text-emerald-400">
            Sum: {probSum.toFixed(1)}%
          </span>
        </div>

        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-left text-theme-secondary opacity-75 border-b border-theme">
                <th className="py-2.5 px-4 font-semibold">Runner</th>
                <th className="py-2.5 px-3 font-semibold text-right">Win %</th>
                <th className="py-2.5 px-3 font-semibold text-right">Fair</th>
                <th className="py-2.5 px-3 font-semibold text-right">Odds</th>
                <th className="py-2.5 px-3 font-semibold text-right">Edge</th>
                <th className="py-2.5 px-4 font-semibold text-right">Signal</th>
              </tr>
            </thead>
            <tbody>
              {predictions.map((row) => {
                const signalClass =
                  row.signal === 'Value'
                    ? 'text-emerald-400'
                    : row.signal === 'Short'
                    ? 'text-rose-400'
                    : 'text-theme-secondary';
                return (
                  <tr
                    key={row.id}
                    className="border-b border-theme last:border-b-0 hover:bg-theme-secondary transition-colors"
                  >
                    <td className="py-2.5 px-4">
                      <div className="font-semibold text-theme-primary">{row.name}</div>
                      <div className="w-28 h-1.5 rounded-full bg-theme-secondary overflow-hidden mt-1">
                        <div
                          className="h-full bg-emerald-500 rounded-full"
                          style={{ width: `${Math.min(100, row.winProbPct)}%` }}
                        />
                      </div>
                    </td>
                    <td className="py-2.5 px-3 text-right tabular font-bold text-theme-primary">
                      {row.winProbPct.toFixed(1)}%
                    </td>
                    <td className="py-2.5 px-3 text-right tabular text-theme-secondary">
                      {row.fairDecimalOdds.toFixed(2)} ({row.fairFractionalOdds})
                    </td>
                    <td className="py-2.5 px-3 text-right tabular text-theme-primary">
                      {row.decimalOdds ? row.decimalOdds.toFixed(2) : '—'}
                    </td>
                    <td className={`py-2.5 px-3 text-right tabular font-semibold ${signalClass}`}>
                      {row.edgePct !== null
                        ? `${row.edgePct > 0 ? '+' : ''}${row.edgePct.toFixed(1)}%`
                        : '—'}
                    </td>
                    <td className={`py-2.5 px-4 text-right font-bold ${signalClass}`}>
                      {row.signal}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>

      {/* Editable Runner Ratings Table */}
      <section className="rounded-2xl border border-theme bg-theme-panel p-4 flex flex-col gap-3">
        <h4 className="text-sm font-bold text-theme-primary">Edit Runner Ratings (1–10)</h4>
        <div className="overflow-x-auto">
          <table className="w-full text-xs">
            <thead>
              <tr className="text-left text-theme-secondary opacity-75 border-b border-theme">
                <th className="py-2 pr-2 font-semibold">Horse</th>
                <th className="py-2 px-1.5 font-semibold">Odds</th>
                <th className="py-2 px-1.5 font-semibold">Form</th>
                <th className="py-2 px-1.5 font-semibold">Tips</th>
                <th className="py-2 px-1.5 font-semibold">Track</th>
                <th className="py-2 px-1.5 font-semibold">Conn.</th>
                <th className="py-2 pl-2 font-semibold text-right">Del</th>
              </tr>
            </thead>
            <tbody>
              {runners.map((r) => (
                <tr key={r.id} className="border-b border-theme last:border-b-0">
                  <td className="py-2 pr-2 min-w-[140px]">
                    <input
                      type="text"
                      value={r.name}
                      onChange={(e) => updateRunner(r.id, { name: e.target.value })}
                      className="w-full h-7 px-2 rounded-md bg-theme-secondary border border-theme text-xs text-theme-primary focus:outline-none focus:border-emerald-500/60"
                    />
                  </td>
                  <td className="py-2 px-1.5 w-20">
                    <input
                      type="text"
                      value={r.oddsInput}
                      onChange={(e) => updateRunner(r.id, { oddsInput: e.target.value })}
                      placeholder="5/2"
                      className="w-16 h-7 px-1.5 rounded-md bg-theme-secondary border border-theme text-xs tabular text-theme-primary focus:outline-none focus:border-emerald-500/60"
                    />
                  </td>
                  {(
                    ['formScore', 'tipsterScore', 'trackFit', 'connectionsScore'] as const
                  ).map((field) => (
                    <td key={field} className="py-2 px-1.5 w-16">
                      <input
                        type="number"
                        min={1}
                        max={10}
                        step={0.1}
                        value={r[field]}
                        onChange={(e) =>
                          updateRunner(r.id, { [field]: Number(e.target.value) || 1 })
                        }
                        className="w-14 h-7 px-1.5 rounded-md bg-theme-secondary border border-theme text-xs tabular text-theme-primary focus:outline-none focus:border-emerald-500/60"
                      />
                    </td>
                  ))}
                  <td className="py-2 pl-2 text-right">
                    <button
                      type="button"
                      onClick={() => removeRunner(r.id)}
                      disabled={runners.length <= 1}
                      aria-label={`Remove ${r.name}`}
                      className="p-1 text-theme-secondary hover:text-rose-400 disabled:opacity-30 transition-colors"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <form onSubmit={addRunner} className="flex items-center gap-2 flex-wrap pt-2 border-t border-theme">
          <input
            type="text"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            placeholder="Add horse name..."
            className="flex-1 min-w-[140px] h-8 px-2.5 rounded-lg bg-theme-secondary border border-theme text-xs text-theme-primary placeholder:text-theme-secondary placeholder:opacity-50 focus:outline-none focus:border-emerald-500/60"
          />
          <input
            type="text"
            value={newOdds}
            onChange={(e) => setNewOdds(e.target.value)}
            placeholder="Odds (e.g. 5/2)"
            className="w-28 h-8 px-2.5 rounded-lg bg-theme-secondary border border-theme text-xs tabular text-theme-primary placeholder:text-theme-secondary placeholder:opacity-50 focus:outline-none focus:border-emerald-500/60"
          />
          <button
            type="submit"
            disabled={!newName.trim()}
            className="inline-flex items-center gap-1 h-8 px-3 rounded-lg bg-emerald-600 hover:bg-emerald-500 disabled:opacity-40 text-white text-xs font-semibold transition-colors whitespace-nowrap"
          >
            <Plus className="w-3.5 h-3.5" />
            Add Runner
          </button>
        </form>
      </section>
    </div>
  );
};
