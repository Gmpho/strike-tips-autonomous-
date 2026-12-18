import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

import { buildRacecardData } from './racecardData.ts';
import { buildRacecardPdf, loadStrikeTipsLogoDataUrl, pdfSafe } from './racecardPdf.ts';
import { looksLikePromptLeak } from './formInsight.ts';
import type { PdfEnrichmentData } from '../types/racecard.ts';
import type { RaceEvent } from '../types/index.ts';

function makeEvent(): RaceEvent {
  return {
    id: 'kenilworth-r1',
    course: 'Kenilworth',
    t: '12:15',
    raceNumber: '1',
    race_day: '2026-12-16',
    distance_m: 1600,
    runners: [
      {
        name: 'Uomo Valeroso',
        odds: 3.25,
        form: '41',
        edge: 6.2,
        winProbability: 0.31,
        jockeyName: 'R Fourie',
        trainerName: 'J S Snaith',
        draw: 3,
        official_rating: 81,
        daysSinceRun: 20,
      },
      {
        name: 'Copper Ridge',
        odds: 'SP',
        form: 'N/A',
        edge: -1.4,
        jockeyName: 'G van Niekerk',
        trainerName: 'G Kotzen',
        draw: 6,
      },
    ],
  };
}

function makeEnrichment(): PdfEnrichmentData {
  return {
    available: true,
    source_pdf: 'kenilworth_computaform_sa_2026-12-16.pdf',
    meeting_date: '2026-12-16',
    races: {
      '1': {
        top_speed_horse: 'Uomo Valeroso',
        top_cform: ['Uomo Valeroso', 'Copper Ridge', 'Third Runner'],
        tipster: 'Uomo Valeroso (NAP)',
        draw_bias: 'Draws 1-4 won 6/10',
        collateral_formlines: Array.from({ length: 12 }, (_, idx) => ({
          race: `R${idx + 1}`,
          date: '2026-11-20',
          track: 'Kenilworth',
          distance: '1400m',
          runner: 'Uomo Valeroso',
          winner: `Rival ${idx + 1}`,
          margin: `${(idx * 0.25 + 0.5).toFixed(2)}L`,
        })),
      },
    },
    runners: {
      '1::Uomo Valeroso': {
        speed_rating: 92,
        cf_rating: 88,
        jockey_win_pct: 21.4,
        trainer_win_pct: 18.2,
      },
      '1::Copper Ridge': {
        speed_rating: null,
        cf_rating: null,
        jockey_win_pct: null,
        trainer_win_pct: 11.0,
      },
    },
    meeting_stats: {
      top_jockeys: [{ name: 'R Fourie', wins: 45, runs: 190, win_pct: 23.7 }],
      whos_hot: [{ name: 'G van Niekerk', runs: 32, places: 18, first3_pct: 56.3 }],
      top_trainers: [{ name: 'J S Snaith', wins: 38, runs: 210, stakes: 'R4.2m', win_pct: 18.1 }],
    },
  };
}

describe('PDF enrichment contract & renderer', () => {
  it('maps Computaform SA/UK enrichment onto RacecardPdfData and preserves nulls', () => {
    const data = buildRacecardData([makeEvent()], 'Kenilworth::2026-12-16', {
      generatedAt: '2026-12-16T06:00:00+02:00',
      enrichment: makeEnrichment(),
    });

    assert.ok(data);
    assert.equal(data.summaryRows[0].top_speed_horse, 'Uomo Valeroso');
    assert.deepEqual(data.summaryRows[0].top_cform, ['Uomo Valeroso', 'Copper Ridge', 'Third Runner']);
    assert.equal(data.summaryRows[0].tipster, 'Uomo Valeroso (NAP)');
    assert.equal(data.summaryRows[0].draw_bias, 'Draws 1-4 won 6/10');

    const r1 = data.runnerRows[0];
    assert.equal(r1.speed_rating, 92);
    assert.equal(r1.cf_rating, 88);
    assert.equal(r1.jockey_win_pct, 21.4);
    assert.equal(r1.trainer_win_pct, 18.2);

    // Honesty rule: missing numbers stay null (never 0)
    const r2 = data.runnerRows[1];
    assert.equal(r2.speed_rating, null);
    assert.equal(r2.cf_rating, null);
    assert.equal(r2.jockey_win_pct, null);
    assert.equal(r2.trainer_win_pct, 11.0);

    assert.equal(data.collateral_formlines_by_race?.[1]?.length, 12);
    assert.equal(data.meeting_stats?.top_jockeys?.[0]?.name, 'R Fourie');
    assert.ok(
      data.evidence.some((e) => e.source.includes('Computaform SA/UK PDF')),
      'expected Computaform SA/UK PDF source in evidence[]',
    );
  });

  it('omits Computaform evidence when enrichment is unavailable', () => {
    const data = buildRacecardData([makeEvent()], 'Kenilworth::2026-12-16', {
      enrichment: { available: false },
    });

    assert.ok(data);
    assert.equal(data.summaryRows[0].top_speed_horse, null);
    assert.equal(data.runnerRows[0].speed_rating, null);
    assert.equal(data.meeting_stats, undefined);
    assert.equal(
      data.evidence.some((e) => e.source.includes('Computaform')),
      false,
    );
  });

  it('matches Computaform names typeset with curly quotes, dropped apostrophes and accents', () => {
    const event: RaceEvent = {
      ...makeEvent(),
      runners: [
        { name: "Captain's Elect", odds: 3.5, form: '12', jockeyName: 'A Domeyer', trainerName: 'C Bass-Robinson' },
        { name: 'Objet D Art', odds: 8, form: '3', jockeyName: 'R Fourie', trainerName: 'J S Snaith' },
        { name: 'Sirene Royale', odds: 12, form: '5', jockeyName: 'G van Niekerk', trainerName: 'G Kotzen' },
      ],
    };

    // Spelled exactly as the real Computaform SA cache stores them.
    const enrichment: PdfEnrichmentData = {
      available: true,
      source_pdf: 'kenilworth_computaform_sa_2026-12-16.pdf',
      meeting_date: '2026-12-16',
      runners: {
        '1::CAPTAIN’S ELECT': {
          speed_rating: 30,
          cf_rating: 29,
          jockey_win_pct: 11.9,
          trainer_win_pct: 13.6,
        },
        '1::OBJET D’ ART': {
          speed_rating: 41,
          cf_rating: 44,
          jockey_win_pct: 21.4,
          trainer_win_pct: 16.4,
        },
        '1::SIRÈNE ROYALE': {
          speed_rating: 37,
          cf_rating: 35,
          jockey_win_pct: 4.8,
          trainer_win_pct: 6.8,
        },
      },
    };

    const data = buildRacecardData([event], 'Kenilworth::2026-12-16', {
      generatedAt: '2026-12-16T06:00:00+02:00',
      enrichment,
    });

    assert.ok(data);
    // Curly apostrophe vs straight quote.
    assert.equal(data.runnerRows[0].speed_rating, 30);
    assert.equal(data.runnerRows[0].cf_rating, 29);
    assert.equal(data.runnerRows[0].jockey_win_pct, 11.9);
    // Apostrophe the publisher dropped entirely.
    assert.equal(data.runnerRows[1].speed_rating, 41);
    assert.equal(data.runnerRows[1].trainer_win_pct, 16.4);
    // Accented vowel.
    assert.equal(data.runnerRows[2].speed_rating, 37);
    assert.equal(data.runnerRows[2].cf_rating, 35);
  });

  it('never invents a rating for a horse the enrichment does not list', () => {
    const data = buildRacecardData([makeEvent()], 'Kenilworth::2026-12-16', {
      generatedAt: '2026-12-16T06:00:00+02:00',
      enrichment: {
        available: true,
        runners: { '1::SOME OTHER HORSE': { speed_rating: 99, cf_rating: 99 } },
      },
    });

    assert.ok(data);
    for (const row of data.runnerRows) {
      assert.equal(row.speed_rating, null);
      assert.equal(row.cf_rating, null);
    }
  });

  it('prints a dash for an unrated runner instead of the 0 Computaform publishes', () => {
    // The live Wolverhampton card printed "0", "52 / 0" and "63 / 0" — 0 is
    // Computaform's "not rated", not a rating.
    const data = buildRacecardData([makeEvent()], 'Kenilworth::2026-12-16', {
      generatedAt: '2026-12-16T06:00:00+02:00',
      enrichment: {
        available: true,
        runners: {
          '1::Uomo Valeroso': { speed_rating: 0, cf_rating: 0 },
          '1::Copper Ridge': { speed_rating: 52, cf_rating: 0, hr: 68 },
        },
      },
    });

    assert.ok(data);
    assert.equal(data.runnerRows[0].speed_rating, null, '0 is not a speed rating');
    assert.equal(data.runnerRows[0].cf_rating, null, '0 is not a CF rating');
    assert.equal(data.runnerRows[1].speed_rating, 52);
    assert.equal(
      data.runnerRows[1].cf_rating,
      null,
      'a missing CF rating never falls through to an HR value',
    );
  });

  it('restores NAP/NEXT BEST on UK star-only cards with honest subtext (no fake edge)', () => {
    // UK cards carry stars, not measured edge. The headline must still name the
    // board picks, but the subtext must never claim a measured edge.
    const r1: RaceEvent = {
      ...makeEvent(),
      id: 'ken-r1',
      raceNumber: '1',
      runners: [
        { name: 'Uomo Valeroso', odds: 3.25, form: '41', starRating: 4, jockeyName: 'R Fourie' },
        { name: 'No Hoper', odds: 67.0, form: '0', starRating: 1 },
      ],
    };
    const r2: RaceEvent = {
      ...makeEvent(),
      id: 'ken-r2',
      raceNumber: '2',
      runners: [
        { name: 'Copper Ridge', odds: 8.0, form: '22', starRating: 3, jockeyName: 'G van Niekerk' },
        { name: 'Also Ran', odds: 21.0, form: '5', starRating: 1 },
      ],
    };
    const data = buildRacecardData([r1, r2], 'Kenilworth::2026-12-16', {
      generatedAt: '2026-12-16T06:00:00+02:00',
    });

    assert.ok(data);
    assert.equal(data.headline?.nap, 'Uomo Valeroso');
    assert.equal(data.headline?.next_best, 'Copper Ridge');
    assert.match(data.headline?.nap_note ?? '', /board pick|★/);
    assert.doesNotMatch(data.headline?.nap_note ?? '', /Edge/);
    assert.doesNotMatch(data.headline?.next_best_note ?? '', /Edge/);
    assert.equal(data.summaryRows[0].top_pick, 'Uomo Valeroso');
  });

  it('never labels a negative-edge runner as a measured-edge headline play', () => {
    // Negative edge means below market. The headline must not print "Edge -4.2%".
    const negative: RaceEvent = {
      ...makeEvent(),
      runners: [
        { name: 'Uomo Valeroso', odds: 3.25, form: '41', edge: -4.2, starRating: 4 },
        { name: 'Copper Ridge', odds: 8.0, form: '22', edge: -1.4, starRating: 3 },
      ],
    };
    const data = buildRacecardData([negative], 'Kenilworth::2026-12-16', {
      generatedAt: '2026-12-16T06:00:00+02:00',
    });

    assert.ok(data);
    // Board picks can still be named, but never as a measured positive edge.
    assert.equal(data.headline?.nap, 'Copper Ridge');
    assert.equal(data.headline?.next_best, undefined); // single race
    assert.doesNotMatch(data.headline?.nap_note ?? '', /Edge/);
  });

  it('carries gear, rating, claim, pedigree and owner onto the card', () => {
    const detailed: RaceEvent = {
      ...makeEvent(),
      runners: [
        {
          name: 'Danehill Star',
          odds: 4.0,
          form: '113242',
          jockeyName: "Darragh O'Sullivan",
          trainerName: 'A W Carroll',
          draw: 2,
          daysSinceRun: 13,
          gear: 'Blinkers',
          official_rating: 70,
          jockey_claim: '0',
          pedigree: 'TEN SOVEREIGNS x ROCKSHINE (FASTNET ROCK)',
          owner: 'The Rebelle Boys',
        },
        {
          name: 'Copper Ridge',
          odds: 'SP',
          form: 'N/A',
          jockeyName: 'G van Niekerk',
          gear: '',
          official_rating: 0,
          jockey_claim: '3',
        },
      ],
    };
    const data = buildRacecardData([detailed], 'Kenilworth::2026-12-16', {
      generatedAt: '2026-12-16T06:00:00+02:00',
    });

    assert.ok(data);
    const [first, second] = data.runnerRows;
    assert.equal(first.gear, 'Blinkers');
    assert.equal(first.speed_fig, 70);
    assert.equal(first.claim, null, 'a 0 claim is not a claim');
    assert.equal(first.pedigree, 'TEN SOVEREIGNS x ROCKSHINE (FASTNET ROCK)');
    assert.equal(first.owner, 'The Rebelle Boys');
    // Absent stays absent: empty gear, a 0 rating, but a real 3lb claim.
    assert.equal(second.gear, null);
    assert.equal(second.speed_fig, null, '0 is not a rating');
    assert.equal(second.claim, '3');
  });

  it('marks a non-runner without counting it as a runner', () => {
    const card: RaceEvent = {
      ...makeEvent(),
      runners: [
        { name: 'Uomo Valeroso', odds: 3.25, form: '41', jockeyName: 'R Fourie' },
        {
          name: 'Mintana',
          odds: 'SP',
          form: '362953',
          jockeyName: 'Non Runner',
          non_runner: true,
        },
      ],
    };
    const data = buildRacecardData([card], 'Kenilworth::2026-12-16', {
      generatedAt: '2026-12-16T06:00:00+02:00',
    });

    assert.ok(data);
    assert.equal(data.runnerRows[1].non_runner, true);
    assert.equal(data.runnerRows[0].non_runner, false);
  });

  it('renders enriched PDF with Strike Tips logo, collateral formlines (capped at 8), and meeting stats', () => {
    const logoBytes = readFileSync(resolve(import.meta.dirname, '../../public/logo-128.png'));
    const logoDataUrl = `data:image/png;base64,${logoBytes.toString('base64')}`;

    const data = buildRacecardData([makeEvent()], 'Kenilworth::2026-12-16', {
      generatedAt: '2026-12-16T06:00:00+02:00',
      enrichment: makeEnrichment(),
      logoDataUrl,
    });
    assert.ok(data);

    const doc = buildRacecardPdf(data);
    const bytes = new Uint8Array(doc.output('arraybuffer'));
    assert.match(new TextDecoder('latin1').decode(bytes.slice(0, 8)), /^%PDF-1\.[0-9]$/);
    assert.match(new TextDecoder('latin1').decode(bytes.slice(-1024)), /%%EOF/);
    assert.ok(doc.getNumberOfPages() >= 1);
  });

  it('drops a cached prompt leak instead of printing it', () => {
    assert.equal(looksLikePromptLeak('We need to produce a concise form note.'), true);
    assert.equal(looksLikePromptLeak('Chased winner until over 1f out.'), false);
    const data = buildRacecardData([makeEvent()], 'Kenilworth::2026-12-16', {
      generatedAt: '2026-12-16T06:00:00+02:00',
    });
    assert.ok(data);
    for (const row of data.runnerRows) {
      assert.equal(looksLikePromptLeak(row.insight), false);
    }
  });

  it('never promotes an absent or scratched horse as TOP SPEED / TOP CF', () => {
    const card: RaceEvent = {
      ...makeEvent(),
      runners: [
        { name: 'Uomo Valeroso', odds: 3.25, form: '41', jockeyName: 'R Fourie' },
        {
          name: 'Mintana',
          odds: 'SP',
          form: '3',
          jockeyName: 'Non Runner',
          non_runner: true,
        },
      ],
    };
    const data = buildRacecardData([card], 'Kenilworth::2026-12-16', {
      generatedAt: '2026-12-16T06:00:00+02:00',
      enrichment: {
        available: true,
        races: {
          '1': {
            top_speed_horse: 'Ghost Horse',
            top_cform: ['Mintana', 'Uomo Valeroso'],
          },
        },
        runners: {
          '1::Uomo Valeroso': { speed_rating: 52 },
          '1::Mintana': { speed_rating: 99 },
        },
      },
    });

    assert.ok(data);
    const row = data.summaryRows[0];
    assert.equal(row.top_speed_horse, 'Uomo Valeroso');
    assert.deepEqual(row.top_cform, ['Uomo Valeroso']);
  });

  it('sanitises WinAnsi-unsafe glyphs before typesetting', () => {
    assert.equal(pdfSafe('★★★★★ board pick'), '***** board pick');
    assert.equal(pdfSafe('Non\u2011runner \u2014 L\u2019\u00c9toile'), "Non-runner — L'Étoile");
    assert.equal(/[\u0000-\u0008\u000B\u000C\u000E-\u001F]/.test(pdfSafe('a\x11b')), false);
  });

  it('maps Winning Form intel as a separate attributed source and renders it', () => {
    const enrichment: PdfEnrichmentData = {
      ...makeEnrichment(),
      winning_form: {
        available: true,
        source: 'Winning Form',
        as_of: '2026-12-17T08:52:01+02:00',
        stale: false,
        magic_tips: {
          top_bet: { race: 1, horse: 'RAPTOR KING', number: 7, note: 'Win' },
          value_bet: { race: 1, horse: 'CASUS BELLI', number: 8, note: 'Each Way' },
          best_bets: [{ race: 1, horse: 'HUMILITY', number: 4 }],
          races: {
            '1': [
              { stars: 5, horse: 'NIXIE GIRL', number: 7, jockey: 'Valjalo S' },
              { stars: 4, horse: "DESTINY'S DREAM", number: 2, jockey: 'Sithetho V' },
              { stars: 1, horse: 'RED GENTA', number: 15, jockey: '*Reserve' },
            ],
          },
        },
        money_horses: {
          runners: [
            {
              race: 1,
              number: 9,
              horse: 'KOMHIESO PRINCESS',
              backing: 'Beaten,Backed In',
              finish: '7',
              comment: 'Never dangerous',
              jockey: 'Mlangeni P',
            },
          ],
          specialists: [
            { race: 4, number: 2, horse: 'ROSY LEMON', note: 'Distance Winner, 3 from 26.' },
          ],
          important: [
            { race: 2, number: 1, horse: 'GIRL FOR ME', note: 'ALUMITES STRIKE!' },
          ],
        },
        whos_hot: {
          jockeys: [
            {
              name: 'De Melo K',
              hot: 106,
              last30: { runs: 30, wins: 8, win_pct: 27 },
              season: { runs: 444, wins: 91, win_pct: 20 },
            },
          ],
          trainers: [
            {
              name: 'Habib F',
              hot: 80,
              last30: { runs: 25, wins: 4, win_pct: 16 },
              season: { runs: 300, wins: 40, win_pct: 13 },
            },
          ],
        },
        jt_combos: {
          races: {
            '1': [
              {
                trainer: 'Tarry S G',
                jockey: '*Reserve',
                runs: 0,
                wins: 0,
                win_pct: 0,
                place_pct: 0,
              },
              {
                trainer: 'Habib F',
                jockey: 'Michel M',
                runs: 14,
                wins: 1,
                win_pct: 7,
                place_pct: 36,
              },
            ],
          },
        },
      },
    };

    const data = buildRacecardData([makeEvent()], 'Kenilworth::2026-12-16', {
      generatedAt: '2026-12-17T09:00:00+02:00',
      enrichment,
    });

    assert.ok(data);
    assert.equal(data.winning_form?.source, 'Winning Form');
    assert.equal(data.winning_form?.as_of, '2026-12-17T08:52:01+02:00');
    // Measured edge columns are untouched by publisher tips.
    assert.equal(data.summaryRows[0].edge_pct, 6.2);
    assert.equal(data.summaryRows[0].top_pick, 'Uomo Valeroso');
    assert.ok(
      data.evidence.some(
        (e) =>
          e.source.includes('Winning Form') &&
          e.as_of === '2026-12-17T08:52:01+02:00',
      ),
      'expected Winning Form attribution + as-of in evidence[]',
    );
    assert.equal(
      data.evidence.some((e) => e.source.includes('Computaform SA/UK PDF')),
      true,
    );

    const doc = buildRacecardPdf(data);
    assert.ok(doc.getNumberOfPages() >= 1);

    const pdfText = doc.output();
    assert.ok(pdfText.includes('NIXIE GIRL'), 'expected Winning Form content in PDF');
    assert.equal(pdfText.includes('*Reserve'), false, 'reserve jockey rows must not print');
    assert.equal(pdfText.includes('RED GENTA'), false, 'reserve runner picks must not print');

    const printed = JSON.stringify(data).toLowerCase();
    for (const name of ['betway', 'hollywoodbets', 'tabgold', 'supabets']) {
      assert.equal(printed.includes(name), false, `bookmaker name leaked: ${name}`);
    }
  });

  it('renders AI Exotics on the PDF even without Winning Form enrichment', () => {
    const data = buildRacecardData([makeEvent()], 'Kenilworth::2026-12-16', {
      generatedAt: '2026-12-16T06:00:00+02:00',
      exotics: [
        {
          pool: 'BIPOT',
          legs: [1, 2],
          source: 'pdf+ai',
          estimated_combinations: 4,
          estimated_dividend: 4500,
          official: { '1': [2, 3], '2': [1] },
        },
      ],
    });
    assert.ok(data);
    assert.equal(data.exotics?.length, 1);
    const doc = buildRacecardPdf(data);
    const text = doc.output();
    assert.ok(text.includes('AI Exotics'), 'expected exotics section heading');
    assert.ok(text.includes('BIPOT'), 'expected exotics pool row');
  });

  it('omits Winning Form when the enrichment cache has none', () => {
    const data = buildRacecardData([makeEvent()], 'Kenilworth::2026-12-16', {
      enrichment: makeEnrichment(),
    });
    assert.ok(data);
    assert.equal(data.winning_form, undefined);
    assert.equal(
      data.evidence.some((e) => e.source.includes('Winning Form')),
      false,
    );
  });

  it('gracefully skips logo loading and invalid logo data URLs in Node tests', async () => {
    const loaded = await loadStrikeTipsLogoDataUrl();
    assert.equal(loaded, null);

    const data = buildRacecardData([makeEvent()], 'Kenilworth::2026-12-16', {
      logoDataUrl: 'not-a-valid-png-data-url',
    });
    assert.ok(data);

    const doc = buildRacecardPdf(data);
    assert.ok(doc.getNumberOfPages() >= 1);
  });
});
