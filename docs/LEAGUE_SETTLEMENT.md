# League Results Feed & Settlement

How Predictor League picks move from **pending** to **settled** (or **void**) —
and the limits we enforce so a result is never guessed.

> **Status:** December 2026. League picks live on the Modal volume in
> `/app/data/league_picks.jsonl`; confirmed official cards live in
> `/app/data/confirmed_results.jsonl`. Settlement never touches the bankroll
> governor, `result_tracker`, or the bets ledger — league points are separate
> from money.

---

## 1. Pipeline at a glance

```
Punter submits pick (POST /api/league/picks, Supabase JWT)
        │  one pick per race, locks 5 minutes before off
        ▼
data/league_picks.jsonl  (settled=false, pending)

Official race cards
  ├─ SA meetings     → Raceform (raceform.co.za/horse-racing-results)
  ├─ UK/IE/HK/USA …  → Offtrackbetting fallback (json.offtrackbetting.com)
  ├─ ATR card        → data/atr_results_snapshot.json (rolling snapshot)
  └─ Operator/card   → POST /api/league/ingest-results or ingest_card CLI
        │
        ▼
append_confirmed_results() → data/confirmed_results.jsonl (append-only, idempotent)
        │
        ▼
settle_open_picks()  ── reads confirmed cards + ATR snapshot + settled_winners
        │                 resolves race identity, scores 1st–4th, voids non-runners
        │                 expires unprovable picks after 7 days
        ▼
data/league_picks.jsonl updated (atomic merge + volume commit)
        │
        ▼
Leaderboard / Picks board / tipster profile reflect the settled rows
```

### Scheduled backfill and settlement

The Modal **odds monitor** (`run_odds_monitor`) runs every 5 minutes and carries
the league settlement piggyback tick, fully guarded so it can never break the
monitor cycle:

1. `backfill_missing_results("/app/data", days=14, limit=2)` — fetch official
   cards only for meetings that still have pending picks (at most 2 meetings and
   default `limit` per cycle). The 14-day lookback leaves room for the fixed
   results feed to recover older meetings before the 7-day expiry voids them.
2. `settle_open_picks("/app/data")` — settle or expire open picks.
3. `data_volume.commit()` when anything settled, so API containers see the
   result.

Manual run:

```bash
python -m core_agent.skills.league.results_feed --backfill --days 14 --data-dir /app/data
```

---

## 2. Evidence sources

| Source | File | What it carries | How settlement may use it |
|--------|------|-----------------|---------------------------|
| **Confirmed card** | `confirmed_results.jsonl` | Dated meeting, race number, full runner list with finishing position, SP/odds, non-runners; `source` is `raceform`, `offtrackbetting`, or `operator` | Authoritative. Can prove a win, a placing, a loss, or a non-runner refund. |
| **ATR snapshot** | `atr_results_snapshot.json` | Rolling ATR results card | Used as evidence, but only when the card proves the top 4 (see below). |
| **Winner archive** | `settled_winners.jsonl` | Winner name only | Can **confirm a win**; cannot prove a loss or a placing (a winner-only record says nothing about 2nd–4th). |
| **Operator ingestion** | `confirmed_results.jsonl` | Cards entered through `/api/league/ingest-results` or the `ingest_card` CLI | Same authority as a fetched card. |

- **Raceform** covers South African meetings — finishing order, saddle numbers
  and starting prices for every runner.
- **Offtrackbetting** is the fallback for cards ATR/Raceform do not cover
  (notably UK/IE, Hong Kong and the USA).
- `append_confirmed_results()` is append-only and idempotent by
  `(date, course, race_number)` — re-ingesting a corrected card updates the
  stored rows without duplicating them.

---

## 3. Settlement rules (never guess)

`core_agent/skills/league/settlement.py`:

- **Only the top 4 score.** 1st = `field_size + SP bonus`; 2nd = half the field;
  3rd = a quarter; 4th = an eighth; 5th or worse = 0 points. A non-scoring
  finisher still counts as a settled tip. (See
  `core_agent/skills/league/scoring.py`.)
- **A loss needs proof of the top 4.** If a card does not place the pick *and*
  does not prove who finished 1st–4th (`_card_proves_top4`), the pick stays
  **pending** rather than being marked lost — the horse could still have been
  2nd, 3rd or 4th.
- **Winner-only evidence can only award a win.** A name in
  `settled_winners.jsonl` confirms 1st if it matches the pick; absence from
  that file is never treated as a loss.
- **Non-runners are voided.** A full card marking the picked horse
  `non_runner` settles the pick as `void` with `void_reason="non_runner"` and
  zero points (stake/points equivalent of a refund).
- **Unverifiable picks expire honestly after 7 days.**
  `PICK_EXPIRY_DAYS = 7`. The expiry check applies to **both** missing evidence
  and partial/unprovable cards — not only when no race exists at all. The pick
  becomes `settled=true`, `void=true`, `void_reason="expired"`,
  `won=false`, `points=0`. This stops a truncated card from pinning a pick
  pending forever.
- **Race identity is resolved carefully (`_resolve_pick_race`).**
  - If the off-time card holds the picked horse, that card is the race.
  - If the numbered card holds the picked horse, that card is trusted even
    when the stored off time collides with another race (Dec-2026:
    Wolverhampton R5–R9 repeated R1–R5 off times, so the time card was a
    different race).
  - If the numbered and off-time cards disagree and neither names the horse,
    the race identity is in dispute and **no card may settle the pick**.
- **Re-scoring settled picks:** already-settled rows without a finish position
  are re-examined first (`rescore_settled_picks`), so a verdict based on
  incomplete evidence is upgraded once a full card lands.
- **Volume safety:** settlement reloads the freshest volume copy, writes
  atomically (`tmp` + `os.replace`) and merges onto the latest log so a stale
  container view cannot drop picks submitted by the API container.

---

## 4. Backfill behaviour

`core_agent/skills/league/results_feed.py`:

- `backfill_missing_results(data_dir, days, limit)` only touches meetings that
  still have pending picks.
- **SA meetings** are fetched from Raceform (`fetch_meeting`).
- **Remaining meetings** are fetched through the Offtrackbetting fallback
  (`pending_meetings_otb` → `offtrackbetting.get_results_for_track`).
- A per-meeting cooldown marker (`_mark_fetched`) prevents hammering a meeting
  that is not published yet; failures leave picks pending and are returned in
  `errors`.
- The CLI default lookback is 3 days; the Modal scheduled tick passes **14
  days** with a limit of 2 meetings per cycle.

### Offtrackbetting parser notes

`core_agent/skills/parsers/offtrackbetting.py` stores a weekly-refreshed course
catalogue (`track_index`) and fetches the dated JSON card per meeting. The
parser:

- reads the course catalogue embedded as JSON in the results index (not just
  HTML links), and preserves duplicate course IDs newest-first;
- accepts both live **snake_case** fields and legacy **camelCase** payloads;
- resolves courses using the region-aware lookup, so duplicate/ambiguous slugs
  resolve to the right meeting.

---

## 5. Offtrackbetting from Modal — current caveat

**Offtrackbetting works when fetched from the host network**; the completed
December 2026 recovery fetched the affected UK cards from the host and ingested
them into the Modal volume.

**Modal egress is currently blocked by Offtrackbetting:**

| Endpoint | Result from Modal |
|----------|-------------------|
| `json.offtrackbetting.com/tracks/v2/{meetno}/{YYYYMMDD}.json` | HTTP **403** (even with `curl_cffi` browser impersonation) |
| `www.offtrackbetting.com/results/` (course index) | HTTP **403** |
| Live API `.../today/v2?meetno=…` for a past date | HTTP 200 but `{}` (empty) |

Consequences and workaround:

- Automatic future OTB fetches **from the Modal cron** will keep missing cards
  until egress is restored or replaced.
- **Current workaround:** fetch the card from a host/network that OTB permits,
  then ingest it into Modal with `POST /api/league/ingest-results` (API key) or
  the `ingest_card` CLI.
- **Longer-term options:** an alternate results source for the affected
  regions, or a Cloudflare Worker proxy that fetches OTB from an egress OTB
  accepts and forwards the confirmed card to Modal.
- Recovery completed Dec-2026: 18 OTB cards (Kempton Dec-9, Wolverhampton
  Dec-14) were ingested into `confirmed_results.jsonl`; all 13 previously
  pending UK/IE picks were settled (12 from confirmed cards, 1 older
  unverifiable pick expired). A mis-settled Kempton R8 pick was reopened and
  re-settled as a loss from the confirmed card (winner `THECOFFEEPODDOTCO`).

---

## 6. Operator ingestion & recovery

### HTTP (protected by `X-API-KEY` / Bearer machine key)

```http
POST /api/league/ingest-results
X-API-KEY: <STRIKE_TIPS_API_KEY>
Content-Type: application/json

{
  "races": [
    {
      "date": "2026-12-09",
      "course": "Kempton",
      "race_number": "8",
      "source": "offtrackbetting",
      "runners": [
        {"number": 1, "name": "Go On My Son", "position": 5, "odds_decimal": 9.0},
        {"number": 4, "name": "THECOFFEEPODDOTCO", "position": 1, "odds_decimal": 3.5}
      ]
    }
  ]
}
```

The endpoint appends/updates `confirmed_results.jsonl`, runs
`settle_open_picks`, commits the volume and returns
`{ok, races_ingested, settlement}`.

### CLI (inside the container or against a mounted data dir)

```bash
# Single race finish
python -m core_agent.skills.league.ingest_card \
  --course kempton --date 2026-12-09 --race 8 \
  --winner "THECOFFEEPODDOTCO" --sp 3.5 \
  --place2 "Second Horse" --place3 "Third Horse" --place4 "Fourth Horse"

# Batch from JSON file
python -m core_agent.skills.league.ingest_card --file results.json

# Backfill pending meetings (SA via Raceform, rest via OTB)
python -m core_agent.skills.league.results_feed --backfill --days 14
```

### Checking production state

- Open picks: read `league_picks.jsonl` and count rows with
  `settled == false` (the Dec-2026 recovery ended at **997 picks, 0 pending**).
- Confirmed cards: count rows in `confirmed_results.jsonl` (**392 rows** after
  recovery).
- Modal logs: look for `League results backfill: ...` and
  `League settle pass: ...`.

---

## 7. Invariants

1. **Never fabricate or guess a result.** No card → stays pending → expires as
   `expired` after 7 days, never as a loss.
2. **League settlement is isolated from money.** It does not write the bankroll
   governor, bets ledger, or `result_tracker`.
3. **A partial card can never settle a loss** — only an explicit top-4 proof
   can.
4. **Picks are bound to a race identity**, not just a stored race number or
   off time; ambiguous identity leaves the pick pending.
