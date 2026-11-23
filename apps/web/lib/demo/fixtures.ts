// DEMO FIXTURE data. Synthetic content only, written for this UI; no real messages.
// Nothing here is a model result. calibrated_score is always null, and every
// number below is a fixture value used only to exercise the UI layout.
import type { ComparisonReport, DemoExample, QualityReport } from "../api/types";

export const DEMO_MODEL_VERSIONS = { scorer: "demo-fixture-0" } as const;

export const DEMO_EXAMPLES: DemoExample[] = [
  {
    example_id: "synthetic-pair",
    title: "Synthetic pair: TXT vs multi-speaker JSON",
    format_a: "txt",
    content_a: [
      "[synthetic] kettle's on, back in five",
      "[synthetic] did anyone water the imaginary plants",
      "[synthetic] ok ok, meeting moved to the made-up room",
      "[synthetic] lol that fictional bus was late again",
      "[synthetic] remind me to buy pretend oranges",
      "[synthetic] brb, sample line number six",
    ].join("\n"),
    format_b: "json",
    content_b: JSON.stringify(
      [
        { speaker: "synthetic_b", content: "[synthetic] heading to the placeholder shop" },
        { speaker: "synthetic_other", content: "[synthetic] grab some example bread?" },
        { speaker: "synthetic_b", content: "[synthetic] sure thing, sample reply here" },
        { speaker: "synthetic_b", content: "[synthetic] the demo cafe is closed lol" },
        { speaker: "synthetic_other", content: "[synthetic] classic fixture cafe" },
        { speaker: "synthetic_b", content: "[synthetic] back soon, test line done" },
      ],
      null,
      2,
    ),
  },
  {
    example_id: "synthetic-too-short",
    title: "Synthetic pair: too little text (insufficient input)",
    format_a: "txt",
    content_a: "[synthetic] one short line\n[synthetic] and another",
    format_b: "txt",
    content_b: "[synthetic] a single fixture line",
  },
];

/** Fixture-only per-example settings. Not derived from any model. */
const FIXTURE_QUALITY: Record<string, { n_windows: number; sufficient: boolean; warnings: string[] }> = {
  "synthetic-pair": { n_windows: 1, sufficient: true, warnings: [] },
  "synthetic-too-short": {
    n_windows: 0,
    sufficient: false,
    warnings: ["DEMO FIXTURE warning: too few eligible messages for a comparison window."],
  },
};

/** Builds a fixture QualityReport; message/token counts are counted from the synthetic text. */
export function demoQuality(exampleId: string, texts: string[]): QualityReport {
  const q = FIXTURE_QUALITY[exampleId];
  return {
    eligible_messages: texts.length,
    total_tokens: texts.reduce((n, t) => n + t.split(/\s+/).filter(Boolean).length, 0),
    n_windows: q.n_windows,
    languages: {},
    excluded_reason_counts: {},
    warnings: q.warnings,
    sufficient: q.sufficient,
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
    schema_version: "1",
    decision: "INCONCLUSIVE",
    abstention_reason: sufficient
      ? "DEMO FIXTURE: no validated scoring model or calibrated threshold is available, so no decision is made."
      : "Insufficient input: at least one side has too little eligible text (DEMO FIXTURE).",
    components: [
      {
        name: "char_ngram_tfidf (demo fixture)",
        version: "demo-fixture-0",
        // Fixture value to exercise the score layout. NOT a measurement.
        raw_score: sufficient ? 0.5 : null,
        score_semantics: "uncalibrated_similarity",
        n_windows: Math.min(quality_a.n_windows, quality_b.n_windows),
      },
      {
        name: "stylometry (demo fixture)",
        version: "demo-fixture-0",
        raw_score: null,
        score_semantics: "uncalibrated_distance",
        n_windows: Math.min(quality_a.n_windows, quality_b.n_windows),
      },
    ],
    calibrated_score: null,
    calibration_population: null,
    quality_a,
    quality_b,
    model_versions: { ...DEMO_MODEL_VERSIONS, example: exampleId },
    limitations: DEMO_LIMITATIONS,
  };
}
