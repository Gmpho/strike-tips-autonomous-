# Tasks: USA racecard prices

## 1. Sheet extraction (`strike_tips._races_from_tab_fields_pdf`)

- [x] 1.1 Extract with PyMuPDF `get_text("text", sort=True)`; keep the unsorted pass out of the path
- [x] 1.2 When the parse yields 0 races, retry with pypdf (`PdfReader` → `extract_text`), lazily imported
- [x] 1.3 Log `[TAB-PDF] <meeting>: <extractor> -> N race(s), P/T priced`; log an explicit hard failure when all extractors give 0
- [ ] 1.4 Unit test: a column-major fixture parses with the sorted extractor and fails with the unsorted one

## 2. No fabricated market (`strike_tips._races_from_market_snapshot`)

- [x] 2.1 Remove `odds = 5.0`; keep `0.0` for `SP`/missing prices
- [x] 2.2 Stamp `prices_available` on the race and `price_source` per runner
- [x] 2.3 `_slim_race_for_prompt` sends `odds: null` for unpriced runners and the prompt forbids an edge without a price
- [x] 2.4 `_validate_value_bets` / `_apply_live_odds` drop any selection without a real price (regression: no `5.0` value bets)
- [x] 2.5 Test: an all-`SP` card yields zero value bets and `prices_available: false`

## 3. Provenance

- [x] 3.1 TAB sheet runners tagged `price_source: "tab_forecast"`
- [x] 3.2 HUD renders "forecast" for `tab_forecast`, the number for live sources, "no prices yet" for unpriced
- [x] 3.3 Test: source tag survives into the snapshot payload

## 4. Report hygiene

- [x] 4.1 Title-case meeting names from the manifest slug (`Gulfstream_Park` → `Gulfstream Park`)
- [x] 4.2 Reason text for an empty meeting: no sheet today / sheet parsed 0 races / no field published
- [ ] 4.3 Test: the digest line for an unreadable meeting contains both the name and the reason

## 5. racing-odds parser (`skills/parsers/racing_odds_api.py`)

- [x] 5.1 `_parse_race_detail` accepts decimal, fractional and `evs`; reads `a.ro-racecard__best` and `a.ro-odds-cell[data-bookie]`; ignores `SP`
- [x] 5.2 `_parse_meeting_page(slug)` returns today's `/daily/<slug>/<date>/<HH-MM>` links
- [x] 5.3 `scan_all` becomes windowed: only races inside `PRICE_WINDOW_MINUTES` are fetched, `MAX_DETAILS_PER_PASS` cap, ≥2s spacing, per-race cache
- [x] 5.4 Learned slug map for USA/CA meetings (woodbine, mountaineer, charles-town, turfway-park, …), unknown meetings resolved by slugifying the track name
- [ ] 5.5 Tests: decimal parse, SP-only page yields nothing, window excludes far-off races, spacing/cap respected, 403 sets the 6h backoff

## 6. Merge (`adaptive_odds_monitor._merge_ro_into`)

- [x] 6.1 Write `runner["odds"]` (not just `ro_odds`) where the runner has no real price, with `price_source: "racing-odds"`
- [x] 6.2 Never overwrite a Betway/Betfair/SportyBet price
- [x] 6.3 Course comparison tolerates suffix differences (`Gulfstream` ↔ `Gulfstream Park`)
- [x] 6.4 Test: additive fill, no overwrite, course-suffix match

## 7. Verification

- [ ] 7.1 Prod extractor over today's Gulfstream + Belmont sheets → 9 races each, prices present
- [ ] 7.2 Full `core_agent/tests/` suite green; coverage only grows
- [ ] 7.3 Deploy only on explicit request
