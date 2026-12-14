## Purpose

Define **PDF Picks**: a printable A4 racecard generated from the live board,
carrying the published form commentary as readable English, a source line for
every printed figure, and an honest gap wherever the board has nothing to say.

## ADDED Requirements

### Requirement: PDF Picks builds a card from the live board

The system SHALL provide a `PDF Picks` surface at `/pdf-picks` that lists the
meetings on the live snapshot and renders the selected meeting as an A4
racecard. The card SHALL contain a meeting banner, a headline KPI card, a
one-row-per-race meeting overview, one runner table per race with a repeated
header, a form-notes block per race, an evidence block, and a `Page X of Y`
footer on every page.

#### Scenario: A meeting on the board renders
- **WHEN** the snapshot holds at least one race for the selected meeting
- **THEN** the card renders every race of that meeting, ordered by race number,
  with the runners of each race in their own table

#### Scenario: A meeting with no published races
- **WHEN** the selected meeting has no races
- **THEN** the surface shows an empty state and the download is disabled,
  rather than producing a blank document

#### Scenario: A full meeting paginates
- **WHEN** the card carries more races or runners than fit on one page
- **THEN** the card breaks across pages without clipping a row, and every page
  carries its running header and `Page X of Y` footer

### Requirement: Published form commentary is quoted, not rewritten

The system SHALL print each runner's published Form Insight as an extract of
whole sentences drawn from the source. The extract SHALL NOT contain a sentence
the source did not contain, and SHALL NOT cut a sentence mid-clause. The full
note SHALL remain on the dashboard.

#### Scenario: A long published note is shortened
- **WHEN** a runner's published note is longer than three sentences
- **THEN** the card prints at most three whole sentences from that note, in
  their original order, and the dashboard still shows the full note

#### Scenario: A short published note is kept whole
- **WHEN** the published note is three sentences or fewer
- **THEN** the card prints it in full

### Requirement: Every note names the source it came from

The system SHALL label each form note with its real provenance: `Form Insight
(extract)` for published timeform commentary, `Swarm Insight (extract)` for
researched commentary, `Field note` for text generated from the runner's own
fields, and `Racecard comment` for the racecard comment field. Generated text
SHALL NOT be labelled as published form study.

#### Scenario: A generated blurb is not passed off as form
- **WHEN** a runner has no published note and only a field-generated blurb
- **THEN** the card labels that text `Field note`

#### Scenario: A runner with no note
- **WHEN** a runner has no note from any source
- **THEN** the card omits that runner from the form-notes block

### Requirement: Form codes are readable on the card

The system SHALL print a decodable form code as plain English with the
published code retained for audit, e.g. `Last 6: 3rd, won, 2nd, won / 3rd,
unplaced (3121/30)`, and SHALL print the legend `1 = won … / marks a season
break` once in the notes. A code containing anything other than digits and `/`
SHALL be printed exactly as published with an `(as published)` marker. The
dashboard SHALL continue to show the raw code unchanged.

#### Scenario: A squashed code is decoded
- **WHEN** a runner's form is `3121/30`
- **THEN** the runner table prints the plain-English line with the raw code in
  brackets

#### Scenario: A letter code is left alone
- **WHEN** a runner's form is `P5`
- **THEN** the card prints `P5 (as published)` and does not attempt a decode

### Requirement: Missing data is printed as a gap

The system SHALL print a dash where a price, rating or day count is unknown,
`Not published` where no form code exists, and SHALL NOT infer a going, a
venue, an exotic pool, a result or a price that the snapshot does not carry.

#### Scenario: No price was captured
- **WHEN** a runner's price is absent or a placeholder such as `SP`
- **THEN** the price column prints `—` and no price-based angle is claimed

#### Scenario: Going is not published by the board
- **WHEN** the snapshot carries no going
- **THEN** the banner omits the going line

#### Scenario: Exotic pools live on another board
- **WHEN** the exotics board has not supplied a play for a race
- **THEN** the exotic column prints `—`

### Requirement: Every printed figure is traceable

The system SHALL include an evidence block naming the source and as-of date of
the data behind the card. The card SHALL NOT name a bookmaker, SHALL NOT print
a hardcoded confidence grade, and SHALL NOT imply a stake, a ticket or a
guaranteed outcome.

#### Scenario: The evidence block names its sources
- **WHEN** the card contains published form commentary
- **THEN** the evidence block names that source with its as-of date

#### Scenario: A bookmaker name is never printed
- **WHEN** any card is generated
- **THEN** no bookmaker name appears anywhere in the document

### Requirement: The card saves on desktop, phone and tablet

The system SHALL save the same bytes on every device class: through the Web
Share sheet with the PDF attached where the browser supports file sharing
(native *Save to Files* / *Downloads*), otherwise through a Blob URL and a
download anchor. A cancelled share SHALL leave the card on screen and SHALL NOT
trigger a download. The filename SHALL be filesystem-safe on every platform and
SHALL carry the track and the race day.

#### Scenario: A phone with file sharing
- **WHEN** the user taps Download on a browser that supports sharing files
- **THEN** the share sheet opens with the PDF attached

#### Scenario: The user closes the share sheet
- **WHEN** the share is cancelled
- **THEN** no download starts and the card stays on screen

#### Scenario: A desktop browser
- **WHEN** the user taps Download on a browser without file sharing
- **THEN** the file is downloaded directly with a safe filename

### Requirement: The surface ships behind a beta flag, not a paywall

The system SHALL gate the surface behind a beta flag resolved from a URL
override, then a build-time environment variable, then a default. The flag
SHALL be a UI gate only and SHALL NOT be treated as an entitlement. While the
flag is off the card SHALL be veiled and SHALL NOT quote a price.

#### Scenario: The flag is off
- **WHEN** the beta flag resolves to false
- **THEN** the card is veiled, the download is disabled, and no price is shown

#### Scenario: The flag is on
- **WHEN** the beta flag resolves to true
- **THEN** the surface renders the card with a beta badge
