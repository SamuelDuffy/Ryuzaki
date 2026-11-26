// DEMO FIXTURE data. Synthetic content only, written for this UI; no real messages.
// Nothing here is a model result. calibrated_score is always null. Counts in demo quality
// reports are counted from the synthetic text; every other number is a fixture value used
// only to exercise the UI layout and is labelled as such on screen.
import type { ComparisonReport, DemoExample, QualityReport } from "../api/types";

export const DEMO_MODEL_PROFILE = "demo-fixture";
export const DEMO_MODEL_VERSION = "demo-fixture-0";

export type DemoMessage = { speaker: string; content: string; timestamp: string | null };

function chatTxt(lines: [string, string, string][]): string {
  return lines.map(([ts, speaker, text]) => `[${ts}] ${speaker}: ${text}`).join("\n");
}

const PAIR_A = chatTxt([
  ["2026-01-05 09:00:00", "synthetic_a", "[synthetic] kettle's on, back in five"],
  ["2026-01-05 09:01:10", "synthetic_a", "[synthetic] did anyone water the imaginary plants"],
  ["2026-01-05 09:02:20", "synthetic_a", "[synthetic] ok ok, meeting moved to the made-up room"],
  ["2026-01-05 09:03:30", "synthetic_a", "[synthetic] lol that fictional bus was late again"],
  ["2026-01-05 09:04:40", "synthetic_a", "[synthetic] remind me to buy pretend oranges"],
  ["2026-01-05 09:05:50", "synthetic_a", "[synthetic] brb, sample line number six"],
]);

const PAIR_B = JSON.stringify(
  [
    { speaker: "synthetic_b", content: "[synthetic] heading to the placeholder shop", timestamp: "2026-01-06T10:00:00Z" },
    { speaker: "synthetic_other", content: "[synthetic] grab some example bread?", timestamp: "2026-01-06T10:00:30Z" },
    { speaker: "synthetic_b", content: "[synthetic] sure thing, sample reply here", timestamp: "2026-01-06T10:01:00Z" },
    { speaker: "synthetic_b", content: "[synthetic] the demo cafe is closed lol", timestamp: "2026-01-06T10:01:30Z" },
    { speaker: "synthetic_other", content: "[synthetic] classic fixture cafe", timestamp: "2026-01-06T10:02:00Z" },
    { speaker: "synthetic_b", content: "[synthetic] back soon, test line done", timestamp: "2026-01-06T10:02:30Z" },
  ],
  null,
  2,
);

export const DEMO_EXAMPLES: DemoExample[] = [
  {
    example_id: "synthetic-pair",
    title: "Synthetic pair: TXT vs multi-speaker JSON",
    description: "A single-speaker TXT chat and a two-speaker JSON chat, both synthetic.",
    run_category: "DEMO_FIXTURE",
    file_a: { filename: "demo_a.txt", media_type: "text/plain", content: PAIR_A },
    speaker_a: "synthetic_a",
    file_b: { filename: "demo_b.json", media_type: "application/json", content: PAIR_B },
    speaker_b: "synthetic_b",
    model_profile: DEMO_MODEL_PROFILE,
  },
  {
    example_id: "synthetic-too-short",
    title: "Synthetic pair: too little text (insufficient input)",
    description: "Both sides have only a line or two, so the result is INCONCLUSIVE.",
    run_category: "DEMO_FIXTURE",
    file_a: {
      filename: "short_a.txt",
      media_type: "text/plain",
      content: chatTxt([
        ["2026-01-05 09:00:00", "synthetic_a", "[synthetic] one short line"],
        ["2026-01-05 09:00:40", "synthetic_a", "[synthetic] and another"],
      ]),
    },
    speaker_a: "synthetic_a",
    file_b: {
      filename: "short_b.txt",
      media_type: "text/plain",
      content: chatTxt([["2026-01-06 10:00:00", "synthetic_b", "[synthetic] a single fixture line"]]),
    },
    speaker_b: "synthetic_b",
    model_profile: DEMO_MODEL_PROFILE,
  },
];

/** Fixture-only per-example settings. Not derived from any model. */
const FIXTURE_QUALITY: Record<string, { n_windows: number; sufficient: boolean; warnings: string[] }> = {
  "synthetic-pair": { n_windows: 1, sufficient: true, warnings: [] },
  "synthetic-too-short": {
    n_windows: 0,
    sufficient: false,
    warnings: ["very_few_messages", "too_few_windows"],
  },
};

const words = (t: string) => t.toLowerCase().split(/\s+/).filter(Boolean);

/**
 * Builds a fixture QualityReport. Message, token, unique-word and time-span figures are counted
 * from the synthetic text; windows/sufficiency/warnings are fixture values. n_conversations is
 * not computed in demo mode, so it stays null ("unavailable").
 */
export function demoQuality(exampleId: string, all: DemoMessage[], speaker: string): QualityReport {
  const q = FIXTURE_QUALITY[exampleId];
  const mine = all.filter((m) => m.speaker === speaker);
  const times = mine.flatMap((m) => (m.timestamp ? [Date.parse(m.timestamp)] : [])).filter(Number.isFinite);
  return {
    eligible_messages: mine.length,
    total_tokens: mine.reduce((n, m) => n + words(m.content).length, 0),
    n_windows: q.n_windows,
    languages: {},
    excluded_reason_counts: {},
    warnings: q.warnings,
    sufficient: q.sufficient,
    n_total_messages: mine.length,
    unique_words: new Set(mine.flatMap((m) => words(m.content))).size,
    n_conversations: null,
    time_span_seconds: times.length > 1 ? (Math.max(...times) - Math.min(...times)) / 1000 : null,
  };
}

const DEMO_LIMITATIONS = [
  "DEMO FIXTURE: this report was produced from bundled synthetic data, not by a model.",
  "No validated model or calibrated decision threshold exists yet; no score here is a result.",
  "Writing-style consistency is not identity: a match cannot establish who wrote either collection.",
  "Short, topic-skewed or edited text can make style comparisons unreliable.",
];

export function demoReport(exampleId: string, quality_a: QualityReport, quality_b: QualityReport): ComparisonReport {
  const sufficient = quality_a.sufficient && quality_b.sufficient;
  return {
    schema_version: "1.2",
    decision: "INCONCLUSIVE",
    abstention_reason: sufficient
      ? "DEMO FIXTURE: no validated scoring model or calibrated threshold is available, so no decision is made."
      : "Insufficient input: at least one side has too little eligible text (DEMO FIXTURE).",
    components: [
      {
        name: "char_ngram_tfidf (demo fixture)",
        version: DEMO_MODEL_VERSION,
        // Fixture value to exercise the score layout. NOT a measurement.
        raw_score: sufficient ? 0.5 : null,
        score_semantics: "uncalibrated_similarity",
        n_windows: Math.min(quality_a.n_windows, quality_b.n_windows),
        n_messages: null,
      },
      {
        name: "stylometry (demo fixture)",
        version: DEMO_MODEL_VERSION,
        raw_score: null,
        score_semantics: "uncalibrated_distance",
        n_windows: Math.min(quality_a.n_windows, quality_b.n_windows),
        n_messages: null,
      },
    ],
    calibrated_score: null,
    log10_likelihood_ratio: null,
    calibration_population: null,
    quality_a,
    quality_b,
    model_versions: { scorer: DEMO_MODEL_VERSION, example: exampleId },
    limitations: DEMO_LIMITATIONS,
  };
}
