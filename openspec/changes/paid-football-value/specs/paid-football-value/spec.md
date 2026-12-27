# paid-football-value Specification

## Purpose
Defines Strike Tips football live intelligence as a paid/UI-gated feature set: real fixtures/odds/results/standings ingestion, Dixon-Coles fair-odds edge evaluation with Half-Kelly staking (5% cap), live goal/odds-shift alerts using the StrikeTips chime, autonomous copy-trading personas, and Betway-ready autonomous multis. Football is additive and must not bypass horse-racing bankroll protections or claim automatic Betway bet placement.

## ADDED Requirements

### Requirement: Live football data is real and honestly labeled
The system SHALL serve football fixtures, market odds, results, standings, match-center, and team-form data from real sources (Betway ZA feeds primary via Cloudflare Worker proxy/D1 cache, Betway Global odds fallback, ESPN standings/results/match-center/form/fixture fallback). The system SHALL NOT fabricate fixtures, scores, odds, or stats. When a bookmaker price or stat is unavailable, the payload/UI SHALL keep a null/placeholder value rather than inventing one.

#### Scenario: Unpriced or upstream-blocked row
- **WHEN** a fixture has no valid bookmaker price or an upstream source is blocked/unavailable
- **THEN** the fixture/result/standing response remains valid, odds/fields that are missing are `null`/omitted as defined by the endpoint, and the UI renders an honest placeholder or last-saved snapshot banner instead of mock data.

#### Scenario: ZA feed served through Worker cache
- **WHEN** Modal/cloud egress cannot safely read Betway ZA feeds directly
- **THEN** the backend uses the allowlisted Worker `/api/fetch-football-feed?u=<base64url>` path and the Worker serves fresh D1-cached ZA event/EMOP rows or stale cached rows when upstream refresh fails.

### Requirement: Dixon-Coles Poisson fair probabilities
The football model SHALL produce a normalized Dixon-Coles-adjusted Poisson scoreline matrix whose 1X2 probabilities sum to `1.0`, Over/Under 2.5 sum to `1.0`, and BTTS Yes/No sum to `1.0` within floating-point tolerance (`1e-6`).

#### Scenario: Equal teams retain home advantage
- **GIVEN** two teams with identical `attack=1.0, defense=1.0` and `home_advantage=1.18`
- **WHEN** `evaluate_fixture` computes probabilities
- **THEN** `HOME_WIN` probability SHALL exceed `AWAY_WIN` probability.

### Requirement: Conservative Half-Kelly stake cap
The model SHALL recommend `kelly_fraction = 0.0` when `edge < 0.05` and SHALL cap `kelly_fraction <= 0.05` even for extreme positive edges. Football stake sizing is independent of the horse-racing `BankrollGovernor`.

#### Scenario: Huge theoretical edge stays capped
- **GIVEN** `fair_prob = 0.80` and `book_odds = 4.00`
- **WHEN** `evaluate_market_edge` executes
- **THEN** `confidence` SHALL be `STRONG_VALUE` and `kelly_fraction` SHALL equal `0.05`.

#### Scenario: Below edge threshold
- **GIVEN** a market edge below 5%
- **WHEN** the evaluation is produced
- **THEN** `kelly_fraction` SHALL be `0.0`.

### Requirement: Paid football endpoints fail closed
Paid football evaluation/alert-check endpoints SHALL require a valid Supabase Bearer JWT and an active `football` or `pro_bundle` entitlement row with a future/current valid period. Missing/expired/errored entitlement checks SHALL fail closed with HTTP `402`. The Paystack webhook SHALL verify raw-body HMAC-SHA512 using `PAYSTACK_SECRET_KEY`, return `503` when unset, and reject invalid signatures with `401`.

#### Scenario: Expired entitlement denied
- **GIVEN** a row with `status='active'` and `current_period_end` in the past
- **WHEN** `is_entitlement_row_active` evaluates it
- **THEN** it SHALL return `False` and the paid route SHALL deny access.

#### Scenario: Tampered webhook rejected
- **GIVEN** a valid JSON body with a mismatched `x-paystack-signature` header
- **WHEN** `verify_paystack_signature` runs
- **THEN** it SHALL return `False`.

### Requirement: Live football alerts use StrikeTips chime semantics
The HUD SHALL detect live football goals and material odds shifts from real fixture snapshots, seed a baseline on the first snapshot to avoid false alerts, and emit at most one alert per snapshot (goal first, otherwise odds shift). Goal audio SHALL reuse the existing StrikeTips value-bet chime and odds-shift audio SHALL reuse the existing StrikeTips alert chime. Alert audio SHALL respect football alert preferences and audio-unlock behaviour.

#### Scenario: First snapshot does not alert
- **GIVEN** the watcher receives its first fixture snapshot
- **WHEN** no previous baseline exists
- **THEN** it SHALL store the baseline and emit no goal/odds-shift alert.

#### Scenario: Goal and odds shift in same snapshot
- **GIVEN** a live fixture score increases and a market also moves by `>= 0.05`
- **WHEN** the watcher processes the snapshot
- **THEN** it SHALL emit only the goal alert for that snapshot.

### Requirement: Autonomous copy-trading agents are gated and auditable
The football agents feed SHALL expose configured personas with ROI/CLV/win-streak/slip state. Agent selection SHALL enforce the global 3–12% edge gate and persona-specific market/league/odds/sample constraints. Stake sizing SHALL use fractional Kelly multipliers capped by persona max stake and a per-slate 8% exposure cap. The feed SHALL auto-lock due slips and run stale sweeps opportunistically; store-read failures SHALL return an honest retryable error (HTTP 503) rather than an empty default feed that hides existing slips.

#### Scenario: Store temporarily unreadable
- **WHEN** the agent store cannot be decoded/read during a feed or run request
- **THEN** the API SHALL return HTTP `503` with a retry-later message and SHALL NOT silently reseed/return an empty default store.

#### Scenario: Copied slip scaling
- **GIVEN** a valid agent slip and a positive user bankroll
- **WHEN** the user copies the slip
- **THEN** the API SHALL return a bankroll-scaled stake and record the copy for an authenticated UUID user (anonymous copies do not create a Supabase `user_copied_slips` row).

### Requirement: Autonomous multis are Betway-ready but manual
The Autonomous Multis builder SHALL compose soccer multis (4–11 legs) from OPEN gatekeeper agent slips (one best leg per fixture) and racing multis (4–8 legs) from live HUD runners with model edge >= 3%. Tickets SHALL be balanced, exclude weakest legs rather than emitting under-minimum tickets, and show combined odds/EV/quarter-Kelly (capped 2.5%). Output SHALL be copy-ready Betway multibet text or HUD slip legs only.

#### Scenario: Racing board lacks priced edges
- **WHEN** fewer than 4 upcoming races have a priced runner with model edge >= 3%
- **THEN** the racing multis UI SHALL show an honest empty state and SHALL NOT fabricate legs.

#### Scenario: Manual placement only
- **WHEN** a user copies a multi ticket
- **THEN** the system SHALL provide Betway-formatted text and/or HUD slip legs and SHALL NOT place a bookmaker bet automatically.