import { useCallback, useEffect, useRef, useState } from 'react';
import { initAudio, playFootballGoalTone, playFootballOddsShiftTone } from '../engine/audio';
import { apiFetch } from '../lib/api-fetch';
import {
  FOOTBALL_ALERTS_EVENT,
  detectFootballAlertEvents,
  dispatchFootballGoalAlert,
  dispatchFootballOddsShiftAlert,
  getBrowserNotificationPermission,
  loadFootballAlertPrefs,
  normalizeSnapshotEntry,
  requestBrowserNotificationPermission,
  saveFootballAlertPrefs,
  triggerTestFootballAlert,
  type BrowserNotificationState,
  type DetectedFootballGoal,
  type FootballAlertPrefs,
  type FootballSnapshotEntry,
} from '../lib/football-alerts';
import {
  normalizeOddsHistoryFromRawFixture,
  recordOddsSnapshots,
} from '../lib/football-odds-history';

export function useFootballAlertPrefs() {
  const [prefs, setPrefs] = useState<FootballAlertPrefs>(() => loadFootballAlertPrefs());
  const [permission, setPermission] = useState<BrowserNotificationState>(() =>
    getBrowserNotificationPermission(),
  );

  useEffect(() => {
    const sync = () => {
      setPrefs(loadFootballAlertPrefs());
      setPermission(getBrowserNotificationPermission());
    };
    window.addEventListener(FOOTBALL_ALERTS_EVENT, sync);
    window.addEventListener('storage', sync);
    return () => {
      window.removeEventListener(FOOTBALL_ALERTS_EVENT, sync);
      window.removeEventListener('storage', sync);
    };
  }, []);

  const updateAudioPref = useCallback((key: 'audioGoals' | 'audioOddsShifts', nextValue?: boolean) => {
    const current = loadFootballAlertPrefs();
    const value = nextValue ?? !current[key];
    const next = { ...current, [key]: value };
    saveFootballAlertPrefs(next);
    setPrefs(next);
    if (value) {
      initAudio();
      if (key === 'audioGoals') playFootballGoalTone(true);
      else playFootballOddsShiftTone(true);
    }
  }, []);

  const setAllAudio = useCallback((enabled: boolean) => {
    const current = loadFootballAlertPrefs();
    const next = { ...current, audioGoals: enabled, audioOddsShifts: enabled };
    saveFootballAlertPrefs(next);
    setPrefs(next);
    if (enabled) {
      initAudio();
      playFootballGoalTone(true);
    }
  }, []);

  const toggleBrowserNotifications = useCallback(async () => {
    const current = loadFootballAlertPrefs();
    if (current.browserNotifications) {
      const next = { ...current, browserNotifications: false };
      saveFootballAlertPrefs(next);
      setPrefs(next);
      return;
    }
    const currentPerm = getBrowserNotificationPermission();
    let finalPerm = currentPerm;
    if (currentPerm === 'default') {
      finalPerm = await requestBrowserNotificationPermission();
    }
    setPermission(finalPerm);
    if (finalPerm === 'granted') {
      const next = { ...current, browserNotifications: true };
      saveFootballAlertPrefs(next);
      setPrefs(next);
      initAudio();
      await triggerTestFootballAlert(next);
    } else {
      const next = { ...current, browserNotifications: false };
      saveFootballAlertPrefs(next);
      setPrefs(next);
    }
  }, []);

  const sendTest = useCallback(() => {
    return triggerTestFootballAlert(prefs);
  }, [prefs]);

  const anyEnabled = prefs.audioGoals || prefs.audioOddsShifts || prefs.browserNotifications;

  return {
    prefs,
    permission,
    anyEnabled,
    updateAudioPref,
    setAllAudio,
    toggleBrowserNotifications,
    sendTest,
  };
}

/**
 * Watches real fixture snapshots passed in from FootballView without extra fetches.
 * First snapshot only seeds the baseline so page load never fires false alerts.
 */
export function useFootballLiveAlertWatcher(
  entries: FootballSnapshotEntry[],
  prefs: FootballAlertPrefs,
  onGoalDetected?: (goal: DetectedFootballGoal) => void,
) {
  const prevMapRef = useRef<Map<string, FootballSnapshotEntry> | null>(null);
  const prefsRef = useRef(prefs);
  const onGoalRef = useRef(onGoalDetected);
  prefsRef.current = prefs;
  onGoalRef.current = onGoalDetected;

  useEffect(() => {
    if (entries.length === 0) return;
    if (prevMapRef.current === null) {
      prevMapRef.current = new Map(entries.map((e) => [e.id, e]));
      return;
    }
    const { goals, oddsShifts } = detectFootballAlertEvents(prevMapRef.current, entries);
    prevMapRef.current = new Map(entries.map((e) => [e.id, e]));

    const activePrefs = prefsRef.current;
    if (goals.length > 0) {
      onGoalRef.current?.(goals[0]);
      dispatchFootballGoalAlert(goals[0], activePrefs);
    } else if (oddsShifts.length > 0) {
      dispatchFootballOddsShiftAlert(oddsShifts[0], activePrefs);
    }
  }, [entries]);
}

/**
 * Lightweight live watcher for FootballStatsView: only polls while at least one
 * football alert toggle is enabled so idle stats browsing costs zero extra requests.
 */
export function useFootballStatsAlertWatcher(prefs: FootballAlertPrefs) {
  const prevMapRef = useRef<Map<string, FootballSnapshotEntry> | null>(null);
  const prefsRef = useRef(prefs);
  prefsRef.current = prefs;

  const active = prefs.audioGoals || prefs.audioOddsShifts || prefs.browserNotifications;

  useEffect(() => {
    if (!active) {
      prevMapRef.current = null;
      return;
    }
    let cancelled = false;
    const poll = async () => {
      if (cancelled || document.visibilityState === 'hidden') return;
      try {
        const res = await apiFetch('/api/football/fixtures?source=live&include_prices=true&limit=120');
        if (!res.ok) return;
        const data = await res.json();
        const rawList = Array.isArray(data?.fixtures) ? data.fixtures : [];
        const historySnaps = rawList
          .map(normalizeOddsHistoryFromRawFixture)
          .filter(Boolean) as NonNullable<ReturnType<typeof normalizeOddsHistoryFromRawFixture>>[];
        recordOddsSnapshots(historySnaps);
        const entries = rawList
          .map(normalizeSnapshotEntry)
          .filter(Boolean) as FootballSnapshotEntry[];
        if (entries.length === 0 || cancelled) return;

        if (prevMapRef.current === null) {
          prevMapRef.current = new Map(entries.map((e) => [e.id, e]));
          return;
        }
        const { goals, oddsShifts } = detectFootballAlertEvents(prevMapRef.current, entries);
        prevMapRef.current = new Map(entries.map((e) => [e.id, e]));

        const activePrefs = prefsRef.current;
        if (goals.length > 0) {
          dispatchFootballGoalAlert(goals[0], activePrefs);
        } else if (oddsShifts.length > 0) {
          dispatchFootballOddsShiftAlert(oddsShifts[0], activePrefs);
        }
      } catch {
        // Silent background check failure; UI retains honest standings state.
      }
    };

    void poll();
    const id = window.setInterval(() => { void poll(); }, 90_000);
    return () => {
      cancelled = true;
      window.clearInterval(id);
    };
  }, [active]);
}
