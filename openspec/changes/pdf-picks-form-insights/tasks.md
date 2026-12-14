# Tasks: PDF Picks

## 0. Prerequisites

- [x] 0.1 Pin `jspdf@4.2.1` + `jspdf-autotable@5.0.9` (autotable peer allows
      jspdf `^4`); declared in `strike-tips-hud/package.json`
- [x] 0.2 Define the card data contract in `src/types/racecard.ts` — every
      printable figure either carries an `evidence` entry or prints as a gap

## 1. Naming

- [x] 1.1 Rename the surface **Closer Box → PDF Picks** (view, route, sidebar,
      filename, banner, doc title, running header)
- [x] 1.2 Route id `pdf-picks`; `/closer-box` kept as an alias so beta
      bookmarks still resolve
- [x] 1.3 Beta env var `VITE_BETA_PDF_PICKS`, with `VITE_BETA_CLOSER_BOX`
      still read so a live deploy keeps its setting
- [x] 1.4 Files renamed: `racecardPdf.ts`, `racecardData.ts`,
      `racecardFilename.ts`, `racecardFixture.ts`, `types/racecard.ts`,
      `components/pdf-picks/PdfPicksView.tsx`

## 2. Form commentary

- [x] 2.1 `src/utils/formInsight.ts` — sentence split that survives `6.5f` and
      `C&D`, run/pedigree/outlook classification, one sentence per class then
      score top-up, re-emitted in source order
- [x] 2.2 Reference case covered by test: the War Front colt note reduces
      5 sentences → 3, and every emitted sentence is asserted to appear in the
      source
- [x] 2.3 Insight precedence `timeForm` → researched swarm → field blurb →
      racecard comment, each with its own label
- [x] 2.4 Form-notes block under each race table (green rule, `draw. Horse`,
      gold source label, italic extract); 12 notes per race cap with an explicit
      "the rest is on the dashboard" line; page breaks measured before drawing
- [x] 2.5 Dashboard untouched — the full note and the raw code stay where they
      were

## 3. Form codes

- [x] 3.1 `src/utils/formCode.ts` — decode `^[0-9/]+$` to
      `Last 6: 3rd, won, 2nd, won / 3rd, unplaced`, keep the raw code in brackets
- [x] 3.2 Anything else prints as published (`P5 (as published)`); empty or a
      bare dash prints `Not published`
- [x] 3.3 Legend printed once in the notes block
- [x] 3.4 `DAYS` column added to the runner table

## 4. Renderer

- [x] 4.1 Banner, KPI card, colour-headed overview, per-race runner tables,
      evidence block, stamped `Page X of Y`
- [x] 4.2 Column widths tuned so no header wraps (`DRAW`, not `DRA W`)
- [x] 4.3 Nulls print as `—`; no going, no exotic pool, no price invented
- [x] 4.4 `jspdf` dynamically imported in the click handler — view chunk ~18 kB,
      engine 440 kB on demand

## 5. Saving

- [x] 5.1 Web Share Level 2 with a `File`; `AbortError` returns `cancelled`
      without starting a download
- [x] 5.2 Blob URL + `<a download>` fallback; object URL revoked after 60 s
- [x] 5.3 Filename `strike-tips-pdf-picks-<track>-<day>-<edition>.pdf`

## 6. Gate

- [x] 6.1 Beta flag (`?beta=`, env, default) as a UI gate only; locked state
      quotes no price

## 7. Verification

- [x] 7.1 `npx tsc --noEmit` clean
- [x] 7.2 `node --test "tests/*.test.ts"` — 139 pass, 19 of them new for PDF
      Picks
- [x] 7.3 `npm run build` green
- [x] 7.4 `scripts/verify-pdf-picks.py` extracts the rendered fixture with pypdf
      and asserts every heading, the footers, `Not published`, the em dash, the
      decoded form line, and the absence of bookmaker names, `SP`-as-a-price,
      hardcoded confidence and the retired name

## 8. Follow-up (separate change)

- [ ] 8.1 `premium-pdf-picks-access` — Supabase `premium_entitlements` +
      `premium_cards` with RLS and negative tests, Whop webhook in
      `core_agent/routes/premium.py` (HMAC + idempotent dedupe), plan cards, the
      daily 06:30 SAST publisher, the monthly verified-results review
- [ ] 8.2 Narrow the "no paywalls" promise in `docs/WHOP_TIP_JAR.md`, the
      tip-jar spec, Terms, FAQ, Disclaimer and the `support.ts` tier copy:
      **the board stays free; the card is an optional product**
- [ ] 8.3 Provide the Whop product ids and webhook secret; without them 8.1
      stops at the schema
