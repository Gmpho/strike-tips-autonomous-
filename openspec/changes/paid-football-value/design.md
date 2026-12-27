# Design: Paid Football Value & Entitlements (Live)

## Architecture
- **Backend-first math:** Dixon-Coles, alert evaluation, entitlement checks, and webhook verification live in Python (`core_agent/skills/football/`, `core_agent/routes/football.py`). Frontend computes only display/alert UX from real payloads.
- **No coupling to horse-racing money paths:** football does not touch `BankrollGovernor`/result tracker ledgers. Football enforces its own 5% single-bet cap and Half-Kelly fraction.
- **Mounted routes:** `football.router` is mounted in `core_agent/api_pkg/__init__.py`; `/api/football/*` is in `core_agent/core/security.py` allowlist because routes enforce their own auth (public reads, JWT+entitlement, Paystack HMAC, agent-run API key when configured).

## Data flow
1. Worker `football-za.ts` refreshes/caches Betway ZA Events + EMOP rows in D1 from a JNB-placed context (`azure:southafricanorth`, SELF-binding cron hop).
2. `sources.py` fetches ZA via Worker proxy (`u=` base64url target), falls back to Betway Global, and enriches/backs fills with ESPN standings/results/match center/team form. Missing prices remain null.
3. `FootballView`/`FootballStatsView` render live payloads, persist last-good snapshots in localStorage, and show explicit offline banners.
4. `poisson.py` evaluates edges; `/evaluate` and `/alerts/check` are entitlement-gated; `/webhooks/paystack` verifies raw HMAC before upserting `premium_entitlements`.
5. `copy_agents.py` builds persona slips (gatekeeper + Kelly + 8% slate cap), auto-locks/settles, and mirrors to Supabase where available.

## Security & fail-closed model
- Paystack webhook: raw bytes + HMAC-SHA512 + `hmac.compare_digest`; `503` when secret missing, `401` invalid signature.
- Entitlements: active/trialing row and valid period required; DB/network errors fail closed (`False` -> HTTP 402).
- Agent run: requires `x-api-key` when `STRIKE_TIPS_API_KEY` is configured.
- Agent store: decode/read failures raise `AgentStoreReadError` and return HTTP 503 (no silent empty reseed).
- RLS: users read own entitlements/copies; service role writes protected rows.

## Alerts design
- Baseline-seeded snapshot comparison (`football-alerts.ts`, `useFootballAlerts.ts`).
- Goal: live score increase with previous and next scores present.
- Odds shift: abs delta >= 0.05 across 1/X/2/O2.5/U2.5/BTTS Y/N.
- Max one emitted alert per snapshot (goal first).
- Sound: goal reuses `synthesizeValueBetTone`; odds shift reuses `synthesizeAlertTone`; AudioContext unlock on first interaction.

## UX boundaries
- No automatic Betway bet placement. Multis/copy actions produce Betway-format text or HUD slip legs.
- No fabricated data. Empty half-time/referee sections remain explicit until real verified sources exist.