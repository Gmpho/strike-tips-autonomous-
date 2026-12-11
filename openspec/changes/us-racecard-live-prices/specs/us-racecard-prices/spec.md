# Capability: us-racecard-prices

## Purpose

Give every USA race a price that exists, say where it came from, and never
manufacture a market out of an absent one.

## ADDED Requirements

### Requirement: An absent price is never a price

The scan SHALL represent a runner with no market price as unpriced (`0.0`), and
SHALL NOT substitute a numeric placeholder. A race whose whole field is
unpriced SHALL be marked `prices_available: false`.

#### Scenario: Betway returns SP for every USA runner

- **WHEN** the card carries `SP`/0 for every runner in a race
- **THEN** each runner's `odds_decimal` is `0.0` and the race is stamped
  `prices_available: false`
- **AND** no value bet, edge percentage or "STRONG VALUE" ticket is emitted for
  that race

#### Scenario: A priced runner and an unpriced runner share a race

- **WHEN** the sheet prices some runners and leaves others blank
- **THEN** only the priced runners can carry an edge
- **AND** an unpriced runner is dropped from the selection list with a log line
  naming it

### Requirement: Prices carry provenance

Every runner price SHALL carry a `price_source` value naming how it was
obtained, and the HUD SHALL visibly distinguish a forecast from a live price.

#### Scenario: TAB fields-sheet price

- **WHEN** a price comes from the TAB fields sheet
- **THEN** it is tagged `price_source: "tab_forecast"`
- **AND** the HUD labels the column "forecast" rather than presenting it as a
  bookmaker price

#### Scenario: Live comparison-site price

- **WHEN** racing-odds supplies a price for a runner that had none
- **THEN** it is tagged `price_source: "racing-odds"` and rendered as a normal
  live price

#### Scenario: No price at all

- **WHEN** no source has a price for a runner
- **THEN** the card shows "no prices yet" and never a fabricated number

### Requirement: Sheet extraction is verified, not assumed

The TAB fields-sheet reader SHALL extract text in reading order, SHALL retry
with a second extractor when the first yields no races, and SHALL log which
extractor produced the parse.

#### Scenario: Column-major PDF

- **WHEN** the unsorted text stream yields 0 races for a sheet that contains
  races
- **THEN** the reader retries sorted extraction (and pypdf if needed)
- **AND** logs `[TAB-PDF] <meeting>: <extractor> -> N race(s)`

#### Scenario: Genuinely empty sheet

- **WHEN** every extractor yields 0 races
- **THEN** the scan continues down its fallbacks and the report states that the
  sheet could not be read

### Requirement: Live US prices are bounded and additive

The racing-odds integration SHALL discover a meeting by its racecourse page,
SHALL fetch a race detail only inside the pre-off price window, SHALL space
requests, and SHALL only fill prices that are missing.

#### Scenario: Races hours away

- **WHEN** a meeting's races are more than ~2.5h from the off
- **THEN** no detail page is fetched for them

#### Scenario: Meeting absent from the US index

- **WHEN** a meeting (e.g. Woodbine) is not listed on `/us-racecards`
- **THEN** it is still discovered through `/racecourse/<slug>` and priced

#### Scenario: Betway already has a live price

- **WHEN** a runner already carries a Betway price
- **THEN** racing-odds never overwrites it

#### Scenario: The site refuses us

- **WHEN** a request returns 403/429 or a challenge page
- **THEN** the existing 6h backoff applies and the card is unaffected

### Requirement: The report names the meeting and the reason

The region report SHALL render meeting names as proper names and SHALL state
why a meeting has no analysis instead of printing a bare "unavailable".

#### Scenario: Meeting with no readable card

- **WHEN** a meeting produced no races
- **THEN** the report reads `<Meeting Name> — no card (fields sheet unreadable)`
  or the specific reason (no sheet today / parsed 0 races / no field published)
