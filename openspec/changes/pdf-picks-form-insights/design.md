# Design: PDF Picks

## 1. The naming

The surface shipped internally as **Closer Box** — a racing term for the closing
betting moves, and a name that means nothing to a customer looking for a
printable card. The user-facing name is **PDF Picks**: it says the format and
the content in two words.

| Thing | Value |
|---|---|
| View id / route | `pdf-picks` → `/pdf-picks` |
| Sidebar label | `PDF Picks` |
| Retired path | `/closer-box` → alias to `pdf-picks` (bookmarks survive) |
| Download filename | `strike-tips-pdf-picks-<track>-<day>-<edition>.pdf` |
| Beta env var | `VITE_BETA_PDF_PICKS` (legacy `VITE_BETA_CLOSER_BOX` still read) |

Ids stay stable when labels move: the route id is `pdf-picks`, the alias table
in `src/lib/routes.ts` absorbs the old path, and a test asserts the retired id
is not a view again.

## 2. Summarising a Form Insight without writing a new one

**Decision: extract whole sentences, deterministically. No LLM.**

An LLM rewrite would read more smoothly and could — on a bad day — add "looks
well handicapped" to a note that never said it. A paid racing document that
invents a word of form commentary is worse than a long one. So:

- The source is split into sentences on `[.!?]` followed by a capital or digit,
  so `6.5f` and `C&D` survive intact, and abbreviations that split a fragment
  are re-glued (`U.S.` + `winner`).
- Sentences are classified `run` / `pedigree` / `outlook` / `other` by signal
  words. Run form is checked first: only a sentence with an explicit recency
  marker (`debut`, `ago`, `C&D`, `last time`) counts as a run sentence.
- One sentence per class is chosen, then topped up by score, up to **3**.
  Chosen sentences are re-emitted in **source order**; nothing is reordered and
  nothing is truncated mid-clause.
- A sales-price opener (`85,000 gns …`) scores down, so it is the first sentence
  to drop when space is tight.

Reference case (`DEFAULT_MAX_SENTENCES = 3`):

```
in  : 85,000 gns War Front colt. Half-brother to smart Canadian 6.5f/1m winner
      El Tormenta and useful US 5f/6.5f winner Zero Tolerance. Dam Canadian
      6.5f/1m winner. Confirmed the promise of his Kempton debut when a ready
      winner over C&D 3 weeks ago. Opening mark calls for more but he's open to
      progress.
out : Half-brother to smart Canadian 6.5f/1m winner El Tormenta and useful US
      5f/6.5f winner Zero Tolerance. Confirmed the promise of his Kempton debut
      when a ready winner over C&D 3 weeks ago. Opening mark calls for more but
      he's open to progress.
```

`5 sentences → 3 kept`. The test asserts every emitted sentence appears in the
source, which is the property that matters.

## 3. Which text is allowed to be called a Form Insight

`Runner.timeForm` is the published TimeForm prose — the dashboard labels it
**Form Insight**. `swarmInsight` is a separate thing (researched or generated),
and `runner_comments` is the racecard's own comment field.

Precedence, and the label each one earns on the page:

| Source | Label |
|---|---|
| `timeForm` | `Form Insight (extract)` |
| `swarmInsight` with `insightSource` = `web` / `chroma` | `Swarm Insight (extract)` |
| `swarmInsight` with `insightSource` = `field_only` | `Field note` |
| `runner_comments` | `Racecard comment` |
| nothing | block omitted for that runner |

A generated field blurb is never dressed up as form study. This mirrors the
dashboard's own rule (`PicksView`: "Real form commentary only (timeForm). Swarm
blurbs are never sent here").

## 4. Form codes → plain English

`3121/30` decodes to `Last 6: 3rd, won, 2nd, won / 3rd, unplaced (3121/30)`:
plain English first, published code in brackets so a reader can audit it.

Only `/^[0-9/]+$/` is decoded. `P5`, `F`, `U`, `-` and friends mean different
things in different jurisdictions, so an undecodable code prints exactly as
published with an `(as published)` marker, and a bare dash prints
`Not published`. Guessing at letters would be worse than printing the code.

Digits: `1` won, `2` second, `3` third, `4`–`9` ordinal, `0` unplaced; `/` is a
season break. The legend is printed once in the notes block.

The dashboard keeps `FORM: 3121/30` untouched.

## 5. Layout: notes as a block, not a column

A fourth prose column would wreck a dense A4 table. The notes go in a **Form
Notes** block under each race's table: a green rule, `draw. Horse` in bold, the
source label in gold, the extract in italic beneath. Caps:

- 12 notes per race, then *"N further runner notes for this race are on the
  dashboard"* — the page never silently drops a note it claims to have.
- Page breaks are measured before drawing, so a heading never strands at the
  foot of a page and a note is never split.

A `DAYS` column was added to the runner table because "20d since last run" is
part of how form is read, and it was already in the snapshot. Column widths are
tuned so no header wraps (`DRAW`, not `DRA W`).

## 6. Honesty rails expressed as code

| Rule | Where it is enforced |
|---|---|
| No price captured → `—` | `realOdds()` returns `null` for `"SP"`, `"-"`, `0` |
| No rating → `—` | `speed_fig` stays `null` |
| No form code → `Not published` | `realForm()` rejects `N/A`/`?`/`none` |
| Going never invented | `going` is always `null`; the banner omits the line |
| Exotic never invented | `exotic_play` is `''` — pools come from the exotics board |
| No bookmaker named | no source name is printed that contains one; the test greps the card JSON |
| No hardcoded confidence | edge/probability only, computed; the verifier rejects `HIGH (84%)` |

## 7. Download on three device classes

Same bytes everywhere; two delivery paths.

1. **Web Share Level 2** — `File` + `navigator.canShare({files})` +
   `navigator.share()`. This is the native *Save to Files* (iOS) / *Downloads*
   (Android) route on phones and tablets. An `AbortError` means the user closed
   the sheet, so we return `cancelled` and do **not** then shove a download at
   them.
2. **Blob URL + `<a download>`** — desktop, and any phone whose share sheet
   refuses files. The object URL is revoked after 60 s because revoking
   immediately breaks Safari's download handoff.

`jspdf` is dynamically imported inside the click handler: the view chunk stays
~18 kB, and the 440 kB engine only arrives when somebody actually wants a file.

## 8. Beta flag, not paywall

`isBetaEnabled('pdfPicks')` resolves `?beta=` → `VITE_BETA_PDF_PICKS` →
default `true`. It is a **UI gate**, never an entitlement: turning it off veils
the screen and disables the button. Paid access, when it exists, will be decided
server-side by an active row in `premium_entitlements` — a different change.

The locked state says "invite-only, the beta is full" and quotes **no price**,
because there is no price yet.

## 9. Tip jar vs paid product — the boundary

The tip jar (`prod_ukwXZTvjTAhn4`, $3/$9/$17 once-off) stays a donation to
infrastructure. It does not unlock anything, and its plan IDs are never reused
for entitlements.

To keep the two from blurring:

- Wording: `/support` speaks of *chip in / keeps the lights on*; PDF Picks
  speaks of *access*. No "supporter" badge on the card, no "unlock" on Support.
- Separate Whop products, separate checkouts, separate webhook events.
- The premium tables and Whop webhook belong to the follow-up change
  (`premium-pdf-picks-access`), together with the Terms/FAQ/Disclaimer edit that
  narrows — not breaks — the "no paywalls" promise: **the board stays free; the
  card is an optional product**.
