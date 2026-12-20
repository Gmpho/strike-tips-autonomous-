# Spec: Paid Football Value & Entitlements

## Requirements

### Requirement: Dixon-Coles Poisson Fair Probabilities
The football model SHALL produce a normalized scoreline probability matrix whose 1X2 probabilities sum to `1.0`, Over/Under 2.5 sum to `1.0`, and BTTS Yes/No sum to `1.0` within floating-point tolerance (`1e-6`).

#### Scenario: Equal teams have home advantage
- **GIVEN** two teams with identical `attack=1.0, defense=1.0` and `home_advantage=1.18`
- **WHEN** `evaluate_fixture` computes probabilities
- **THEN** `HOME_WIN` probability SHALL exceed `AWAY_WIN` probability.

### Requirement: Conservative Half-Kelly Stake Cap
The model SHALL recommend `kelly_fraction = 0.0` when `edge < 0.05` and SHALL cap `kelly_fraction <= 0.05` even for extreme positive edges.

#### Scenario: Huge theoretical edge stays capped
- **GIVEN** `fair_prob = 0.80` and `book_odds = 4.00`
- **WHEN** `evaluate_market_edge` executes
- **THEN** `confidence` SHALL be `STRONG_VALUE` and `kelly_fraction` SHALL equal `0.05`.

### Requirement: Touchline-Style Alert Rule Matching
The alert engine SHALL emit alerts only when all rule filters (league, tied state, shots on target, minute window, and minimum edge) are satisfied.

#### Scenario: Late tied match with high pressure triggers alert
- **GIVEN** a live EPL fixture at minute `75`, score `1-1`, total shots on target `9`
- **WHEN** a rule requires `min_minute=70`, `require_tied=True`, `min_total_shots_on_target=8`, `min_edge_pct=0`
- **THEN** one `TriggeredAlert` SHALL be returned.

### Requirement: Paystack Webhook Verification & Fail-Closed Entitlements
Webhook updates SHALL be rejected unless HMAC-SHA512 matches `PAYSTACK_SECRET_KEY`. Entitlement lookups SHALL fail closed when expired, canceled, missing, or when the database raises an exception.

#### Scenario: Tampered webhook rejected
- **GIVEN** a valid JSON body with a mismatched `x-paystack-signature` header
- **WHEN** `verify_paystack_signature` runs
- **THEN** it SHALL return `False`.

#### Scenario: Expired entitlement denies access
- **GIVEN** a row with `status='active'` and `current_period_end` in the past
- **WHEN** `is_entitlement_row_active` evaluates it
- **THEN** it SHALL return `False`.

### Requirement: Football System Filter Presets & Dynamic KPI Rollups
`FootballView` SHALL support toggleable result filters (`BTTS`, `Over 2.5`, `Over 3.5`, `Clean Sheet`, and `H/D/A` outcome), built-in and user-saved presets persisted in `localStorage` (`st_football_presets_v1`), and dynamic KPI rollups (sample count, BTTS %, Over 2.5 %, Avg Goals, H/D/A %) computed strictly from the currently filtered results.

#### Scenario: Zero matching results displays honest empty metrics
- **GIVEN** active system filters that match `0` recent results
- **WHEN** `resultRollup` recalculates
- **THEN** sample count SHALL show `0/<total>` and percentage/average rollups SHALL render `—` with no `NaN`.

### Requirement: Match Center Goal Scorers Timeline & Tactical Lineup Pitch
The `MatchCenterDrawer` SHALL display a goal scorers timeline with minute stamps, scorer names, assists, and goal type (`open_play`, `penalty`, `own_goal`), alongside a `Lineups` tab containing a tactical SVG formation pitch showing individual player ratings, yellow/red card markers, substitution-off badges, a substitutions log, and starting XI ratings.

#### Scenario: Goal type and discipline markers stay visible
- **GIVEN** a live fixture containing penalty/own-goal events and a player with a red card or substitution minute
- **WHEN** the user opens `MatchCenterDrawer` and switches between `Tracker` and `Lineups`
- **THEN** the goal timeline SHALL label the goal type and the lineup pitch/list SHALL render the card and substitution markers.

### Requirement: Multi-Bet, Each-Way, Odds Converter, and Dutching Calculators
`BetSlipWidget` SHALL compute Singles, Doubles, Trebles, Accumulator, Yankee (`11` bets), and Lucky 15 (`15` bets) returns with optional Each-Way staking (`2x` total stake), convert Decimal/Fractional/American odds with implied probability, and calculate Dutching stake splits with overround percentage and edge flag.

#### Scenario: Lucky 15 Each-Way doubles stake accurately
- **GIVEN** 4 valid selections with decimal odds and unit stake `10` with Each-Way enabled
- **WHEN** `calculateMultiBet('lucky15', ...)` runs
- **THEN** `betsCount` SHALL equal `15`, `totalStake` SHALL equal `150`, and `ewTotalStake` SHALL equal `300`.

### Requirement: Temperature-Scaled Softmax Win-Probability Normalization
`runSoftmaxPrediction` SHALL normalize runner win probabilities to sum to exactly `100.0%`, adjust `trackFit` for track condition (going) shifts, and classify each runner as `Value` (`>= +3%`), `Short` (`<= -3%`), `Fair`, or `No Odds`.

#### Scenario: Probabilities always reconcile to 100.0%
- **GIVEN** any non-empty runner list, weight settings, sharpness in `[0.2, 3.0]`, and going condition
- **WHEN** `runSoftmaxPrediction` completes
- **THEN** the sum of `winProbPct` across all returned runners SHALL equal `100.0`.

### Requirement: Local-First Client Persistence
Bet slip selections/stake (`st_bet_slip_v1`), calculator preferences (`st_calc_prefs_v1`), football system presets (`st_football_presets_v1`), and Softmax weights/going (`st_predictor_weights_v1`) SHALL persist safely in `localStorage` without throwing when storage is unavailable and SHALL never bypass backend authorization.

#### Scenario: Storage errors degrade gracefully
- **GIVEN** `window.localStorage` throws a quota or security error
- **WHEN** `loadLocalJson` or `saveLocalJson` is invoked
- **THEN** no exception SHALL propagate to the React tree.

### Requirement: Chronological SAST Off-Time Timeline Map
`PicksView` SHALL offer a `By Meeting | Timeline` toggle rendering a proportional multi-track swimlane map aligned to South African wall-clock (`UTC+2`) time via `offTimeLocal`, with preview anchors, status filters (`All`, `Upcoming`, `Off`), jump-to-race action, and an honest empty state when no live races exist.

#### Scenario: Empty race feed shows honest state
- **GIVEN** `/api/league/races` returns zero races for the active region
- **WHEN** the user switches to `Timeline`
- **THEN** `RaceTimeline` SHALL render an empty-state notice without fabricating placeholder races.

### Requirement: Query Simplification & Zero-Key RSS Search Fallback
When Tavily, Exa, and DDGS return no results, `core_agent/skills/search_service.py` SHALL simplify the query (`<= 7` prioritized tokens), parse RSS 2.0 XML via stdlib `xml.etree.ElementTree`, skip `_blocked` URLs, and try Bing Web RSS followed by Google News UK RSS while reporting the actual provider (`bing_rss` or `google_news_rss`).

#### Scenario: Bing empty triggers Google News RSS fallback
- **GIVEN** Bing Web RSS returns an empty channel and Google News UK RSS returns valid `<item>` entries
- **WHEN** `_rss_search` runs
- **THEN** it SHALL return parsed non-blocked items with provider `google_news_rss`.

### Requirement: Dedicated Paid Football Stats Surface & Match Center Period Breakdown
Paid Football navigation (`isBetaEnabled('football')`) SHALL separate live betting workflows (`/football`, `FootballView`) from heavy league analytics (`/football-stats`, `FootballStatsView`) across `PSL`, `EPL`, `UCL`, and `La Liga`, providing clickable column sorting on Extended Standings (`SOT`, `SOTA`, `CRN`, `U2.5%`, `GD`, `Pts`), `First Half` vs `Second Half` split records (`Combined`, `Home`, `Away`), and a sortable Referee & Discipline leaderboard. `MatchCenterDrawer` (`Stats` tab) SHALL additionally render per-period average goals (`15'` through `90'`) and Corners / Shots-on-Target reference markets.

#### Scenario: Extended standings sort preserves tabular numeric accuracy
- **GIVEN** the user opens `/football-stats` under **Paid Features** and switches to `Extended Table`
- **WHEN** the user clicks the `SOT` or `U2.5%` column header
- **THEN** rows SHALL re-order numerically in descending or ascending order without altering club metrics or clipping mobile table scrolling.

#### Scenario: Football hub navigates cleanly to Football Stats
- **GIVEN** the user is on `/football` (`FootballView`)
- **WHEN** the user clicks **Enhanced Stats** (or **Football Stats** in the **Paid Features** sidebar)
- **THEN** the router SHALL resolve `football-stats` via `viewFromPath('/football-stats')` and render `FootballStatsView`.

### Requirement: Resilient SA-Racing-Style Football Source Ingestion (Planned)
When live football ingestion replaces `sampleData.ts`, bookmaker odds parsers (primary **Betway ZA/UK** sportsbook JSON; deferred **SoccerShop Ambernet** & **SportyBet**) SHALL run independently from live-score/telemetry parsers (primary **SofaScore** pushed via accepted residential/`curl_cffi` egress plus a cloud-safe fallback such as **ESPN** or **API-Football** when Varnish returns `HTTP 403`), persisting snapshots to Supabase Postgres rather than exhausting Cloudflare KV free-tier write quotas.

#### Scenario: SofaScore cloud 403 triggers fallback telemetry source
- **GIVEN** cloud datacenter egress receives `HTTP 403` from `api.sofascore.com` Varnish
- **WHEN** a scheduled sync cycle runs without an edge/residential snapshot
- **THEN** ingestion SHALL fall back cleanly to the configured cloud-safe fixture/stats feed or retain last-known fresh data without raising an unhandled exception or fabricating match stats.


