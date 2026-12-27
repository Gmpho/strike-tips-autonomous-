// Human-readable football display helpers for Autonomous Copy-Trading Bots
// and Betway-ready multibet tickets.

export interface TeamBadgeInfo {
  name: string;
  code: string;
  primaryColor: string;
  accentColor: string;
  logoUrl?: string;
}

export type FixtureBadgeLookup = Map<string, { home: TeamBadgeInfo; away: TeamBadgeInfo }>;

const LEAGUE_LABELS: Record<string, string> = {
  EPL: 'EPL',
  PSL: 'PSL',
  CHAMPIONSHIP: 'Championship',
  LA_LIGA: 'La Liga',
  BUNDESLIGA: 'Bundesliga',
  SERIE_A: 'Serie A',
  LIGUE_1: 'Ligue 1',
  UCL: 'UCL',
};

const TEAM_PALETTES: Array<[string, string]> = [
  ['#0f172a', '#38bdf8'],
  ['#1e1b4b', '#a78bfa'],
  ['#064e3b', '#34d399'],
  ['#450a0a', '#fb7185'],
  ['#451a03', '#fbbf24'],
  ['#172554', '#60a5fa'],
  ['#3b0764', '#e879f9'],
  ['#134e4a', '#2dd4bf'],
];

function hashString(input: string): number {
  let hash = 0;
  for (let i = 0; i < input.length; i += 1) {
    hash = ((hash << 5) - hash + input.charCodeAt(i)) | 0;
  }
  return Math.abs(hash);
}

export function normalizeTeamKey(name: string): string {
  return String(name || '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ')
    .trim();
}

export function teamMonogram(name: string): string {
  const words = String(name || '')
    .replace(/[^a-zA-Z0-9\s]/g, ' ')
    .split(/\s+/)
    .filter((w) => w.length > 0 && !['fc', 'afc', 'sc', 'cf', 'ac'].includes(w.toLowerCase()));
  if (words.length === 0) return 'FC';
  if (words.length === 1) return words[0].slice(0, 3).toUpperCase();
  if (words.length === 2) return `${words[0][0]}${words[1].slice(0, 2)}`.toUpperCase();
  return words
    .slice(0, 3)
    .map((w) => w[0])
    .join('')
    .toUpperCase();
}

export function fallbackTeamBadge(name: string): TeamBadgeInfo {
  const safeName = String(name || 'Club').trim() || 'Club';
  const [primaryColor, accentColor] = TEAM_PALETTES[hashString(safeName) % TEAM_PALETTES.length];
  return {
    name: safeName,
    code: teamMonogram(safeName),
    primaryColor,
    accentColor,
  };
}

/** Build a lookup map keyed by fixture id and normalized team pair. */
export function buildFixtureBadgeLookup(rawFixtures: readonly unknown[]): FixtureBadgeLookup {
  const map: FixtureBadgeLookup = new Map();
  for (const raw of rawFixtures) {
    if (!raw || typeof raw !== 'object') continue;
    const f = raw as Record<string, unknown>;
    const homeRaw = (f.home && typeof f.home === 'object' ? f.home : {}) as Record<string, unknown>;
    const awayRaw = (f.away && typeof f.away === 'object' ? f.away : {}) as Record<string, unknown>;
    const homeName = String(homeRaw.name ?? '').trim();
    const awayName = String(awayRaw.name ?? '').trim();
    if (!homeName || !awayName) continue;

    const homeFb = fallbackTeamBadge(homeName);
    const awayFb = fallbackTeamBadge(awayName);
    const entry = {
      home: {
        name: homeName,
        code: String(homeRaw.code || homeFb.code),
        primaryColor: String(homeRaw.primaryColor || homeFb.primaryColor),
        accentColor: String(homeRaw.accentColor || homeFb.accentColor),
        logoUrl: typeof homeRaw.logoUrl === 'string' && homeRaw.logoUrl.trim() ? homeRaw.logoUrl.trim() : undefined,
      },
      away: {
        name: awayName,
        code: String(awayRaw.code || awayFb.code),
        primaryColor: String(awayRaw.primaryColor || awayFb.primaryColor),
        accentColor: String(awayRaw.accentColor || awayFb.accentColor),
        logoUrl: typeof awayRaw.logoUrl === 'string' && awayRaw.logoUrl.trim() ? awayRaw.logoUrl.trim() : undefined,
      },
    };

    const id = String(f.id ?? '').trim();
    if (id) map.set(`id:${id}`, entry);
    map.set(`pair:${normalizeTeamKey(homeName)}::${normalizeTeamKey(awayName)}`, entry);
  }
  return map;
}

export function resolveFixtureBadges(
  lookup: FixtureBadgeLookup | undefined,
  fixtureId: string | undefined,
  homeTeam: string,
  awayTeam: string,
): { home: TeamBadgeInfo; away: TeamBadgeInfo } {
  if (lookup) {
    if (fixtureId) {
      const byId = lookup.get(`id:${fixtureId.trim()}`);
      if (byId) return byId;
    }
    const byPair = lookup.get(`pair:${normalizeTeamKey(homeTeam)}::${normalizeTeamKey(awayTeam)}`);
    if (byPair) return byPair;
    // Also check reversed orientation just in case
    const byRev = lookup.get(`pair:${normalizeTeamKey(awayTeam)}::${normalizeTeamKey(homeTeam)}`);
    if (byRev) return { home: byRev.away, away: byRev.home };
  }
  return {
    home: fallbackTeamBadge(homeTeam),
    away: fallbackTeamBadge(awayTeam),
  };
}

export function formatLeagueLabel(raw?: string | null): string {
  const value = String(raw || '').trim();
  if (!value) return '';
  const upper = value.toUpperCase();
  if (LEAGUE_LABELS[upper]) return LEAGUE_LABELS[upper];
  return value
    .replace(/_/g, ' ')
    .toLowerCase()
    .replace(/\b\w/g, (ch) => ch.toUpperCase());
}

export function formatKickoffCompact(iso?: string | null): string {
  if (!iso) return '';
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return '';
  const date = new Date(ms);
  const datePart = new Intl.DateTimeFormat('en-GB', {
    weekday: 'short',
    day: 'numeric',
    month: 'short',
  }).format(date);
  const timePart = new Intl.DateTimeFormat('en-GB', {
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(date);
  return `${datePart} · ${timePart}`;
}

/** Strip a duplicated `"Home vs Away — "` or `"Home vs Away · "` prefix from raw labels. */
export function stripMatchPrefix(label: string, homeTeam: string, awayTeam: string): string {
  let out = String(label || '').trim();
  const pair = `${homeTeam} vs ${awayTeam}`.trim();
  if (!out || !homeTeam || !awayTeam) return out;
  const escapedPair = pair.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const prefixRe = new RegExp(`^${escapedPair}\\s*(?:—|–|-|·|:)\\s*`, 'i');
  out = out.replace(prefixRe, '').trim();
  return out;
}

/** Translate raw market codes (1, 2, X, BTTS Y, DNB 1, O2.5, etc.) into readable picks. */
export function formatSelectionLabel(
  marketKey: string | undefined | null,
  homeTeam: string,
  awayTeam: string,
  rawSelectionLabel?: string | null,
  marketCode?: string | null,
): string {
  const home = String(homeTeam || 'Home').trim();
  const away = String(awayTeam || 'Away').trim();

  const cleanedRaw = rawSelectionLabel ? stripMatchPrefix(rawSelectionLabel, home, away) : '';
  const candidate = String(marketKey || marketCode || cleanedRaw || '').trim();
  const token = candidate.toUpperCase().replace(/\s+/g, ' ');
  const code = String(marketCode || '').trim().toUpperCase();

  // Direct 1X2
  if (token === '1' || token === 'HOME' || code === 'HOME_WIN') return `${home} Win`;
  if (token === '2' || token === 'AWAY' || code === 'AWAY_WIN') return `${away} Win`;
  if (token === 'X' || token === 'DRAW' || code === 'DRAW') return 'Draw';

  // Double Chance
  if (token === '1X' || code === 'DC_1X') return `${home} or Draw`;
  if (token === 'X2' || code === 'DC_X2') return `${away} or Draw`;
  if (token === '12' || code === 'DC_12') return 'Either Team to Win';

  // Draw No Bet
  if (token === 'DNB 1' || token === 'DNB HOME' || code === 'DNB_HOME') return `${home} (DNB)`;
  if (token === 'DNB 2' || token === 'DNB AWAY' || code === 'DNB_AWAY') return `${away} (DNB)`;

  // Both Teams to Score
  if (token === 'BTTS Y' || token === 'BTTS YES' || code === 'BTTS_YES') return 'Both Teams to Score';
  if (token === 'BTTS N' || token === 'BTTS NO' || code === 'BTTS_NO') return 'BTTS — No';

  // Clean sheets & Win to Nil
  if (token === 'HOME CS' || code === 'HOME_CS') return `${home} Clean Sheet`;
  if (token === 'AWAY CS' || code === 'AWAY_CS') return `${away} Clean Sheet`;
  if (token === 'HOME WTN' || code === 'HOME_WTN') return `${home} Win to Nil`;
  if (token === 'AWAY WTN' || code === 'AWAY_WTN') return `${away} Win to Nil`;

  // Over / Under Goals
  const ouMatch = /^([OU]|OVER|UNDER)\s*(\d+(?:\.\d+)?)$/.exec(token);
  if (ouMatch) {
    const dir = ouMatch[1].startsWith('O') ? 'Over' : 'Under';
    return `${dir} ${ouMatch[2]} Goals`;
  }
  const codeOuMatch = /^(OVER|UNDER)_(\d)(\d)$/.exec(code);
  if (codeOuMatch) {
    const dir = codeOuMatch[1] === 'OVER' ? 'Over' : 'Under';
    return `${dir} ${codeOuMatch[2]}.${codeOuMatch[3]} Goals`;
  }

  // Combos like "1 & BTTS Y" or "2 & O2.5"
  if (token.includes('&')) {
    const parts = candidate.split('&').map((p) => formatSelectionLabel(p.trim(), home, away));
    return parts.join(' & ');
  }

  return cleanedRaw || candidate || 'Selection';
}
