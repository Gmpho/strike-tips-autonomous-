// Beta flags for features that ship before the paywall they'll eventually sit
// behind.
//
// A flag is resolved from three places, highest priority first:
//   1. a URL override — `?beta=1` / `?beta=0` (persisted to localStorage so a
//      tester keeps the state while clicking around)
//   2. the build-time env var, e.g. `VITE_BETA_PDF_PICKS=0`
//   3. the default below
//
// The point is to be able to turn a half-finished premium surface on for the
// beta cohort and off for everyone else without a code change. There is no
// secret in here: a flag is a UI gate, never an entitlement check — paid access
// is decided server-side by an active row in `premium_entitlements`.

export type BetaFlag = 'pdfPicks' | 'football';

interface FlagConfig {
  /** Default when no env var and no URL override is present. */
  default: boolean;
  /** Env var read at build time. */
  envKey: string;
  /** Earlier env var names, still honoured so a live deploy keeps its setting. */
  legacyEnvKeys?: string[];
}

const FLAGS: Record<BetaFlag, FlagConfig> = {
  pdfPicks: { default: true, envKey: 'VITE_BETA_PDF_PICKS', legacyEnvKeys: ['VITE_BETA_CLOSER_BOX'] },
  football: { default: true, envKey: 'VITE_BETA_FOOTBALL' },
};

const STORAGE_PREFIX = 'strike_beta_';

function envValue(key: string): string | undefined {
  try {
    const env = import.meta.env as Record<string, string | undefined>;
    return env[key];
  } catch {
    return undefined;
  }
}

function parseFlag(raw: string | null | undefined): boolean | null {
  if (raw === null || raw === undefined) return null;
  const v = raw.trim().toLowerCase();
  if (['1', 'true', 'on', 'yes', 'enabled'].includes(v)) return true;
  if (['0', 'false', 'off', 'no', 'disabled'].includes(v)) return false;
  return null;
}

function readOverride(flag: BetaFlag): boolean | null {
  try {
    return parseFlag(localStorage.getItem(STORAGE_PREFIX + flag));
  } catch {
    return null;
  }
}

/**
 * Run once on boot so a `?beta=` link from the beta email survives navigation.
 * Returns the override that is now in effect, if any.
 */
export function applyBetaUrlOverride(
  search: string = typeof window !== 'undefined' ? window.location.search : '',
): void {
  try {
    const params = new URLSearchParams(search);
    for (const flag of Object.keys(FLAGS) as BetaFlag[]) {
      const value = parseFlag(params.get('beta'));
      if (value !== null) localStorage.setItem(STORAGE_PREFIX + flag, value ? '1' : '0');
    }
  } catch {
    // Storage disabled (private mode / blocked cookies): flags fall back to env.
  }
}

export function isBetaEnabled(flag: BetaFlag): boolean {
  const override = readOverride(flag);
  if (override !== null) return override;
  const config = FLAGS[flag];
  for (const key of [config.envKey, ...(config.legacyEnvKeys ?? [])]) {
    const fromEnv = parseFlag(envValue(key));
    if (fromEnv !== null) return fromEnv;
  }
  return config.default;
}

/** Force a flag on or off for this device (null clears the override). */
export function setBetaOverride(flag: BetaFlag, value: boolean | null): void {
  try {
    if (value === null) localStorage.removeItem(STORAGE_PREFIX + flag);
    else localStorage.setItem(STORAGE_PREFIX + flag, value ? '1' : '0');
  } catch {
    // Nothing to do — the flag simply stays at its env/default value.
  }
}

export const BETA_TAG = 'BETA';
export const BETA_DISCLAIMER =
  'Beta surface: free while it is being tested. Pricing and access rules can change before launch.';
