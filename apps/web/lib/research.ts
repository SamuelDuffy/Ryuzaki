// W3-E error explorer: read-only access to committed run artifacts (artifacts/runs/<run_id>/ and
// artifacts/analyses/<id>/) through the API's /v1/research routes, plus pure helpers that pick
// numbers out of those files. Nothing here invents a number: a value missing from a file is
// `null` and is shown as "unavailable".
import { apiBaseUrl } from "./api/client";
import type { components } from "./api/schema";

export type ResearchRun = components["schemas"]["ResearchRun"];
export type ResearchAnalysis = components["schemas"]["ResearchAnalysis"];
export type ResearchComparison = components["schemas"]["ResearchComparison"];
export type Compatibility = components["schemas"]["CompatibilityResponse"];
export type ScoreHistograms = components["schemas"]["ScoreHistogramsResponse"];
export type HistogramGroup = components["schemas"]["HistogramGroup"];

/** One paired result of artifacts/comparisons/<id>/comparison.json (A − B, author-grouped). */
export interface ComparisonResult {
  a?: string;
  b?: string;
  key?: string;
  verdict?: string;
  record: MetricRecord;
}
export interface ComparisonFile {
  comparison_id: string;
  spec: Record<string, unknown>;
  results: ComparisonResult[];
}

/** fusion.json: deployable decision counts per size on the evaluation half (W3-A). */
export interface FusionSize {
  n_authors?: number;
  n_pairs?: number;
  n_pos?: number;
  n_neg?: number;
  cllr?: number;
  cllr_min?: number;
  [k: string]: number | undefined;
}
export interface FusionFile {
  calibration?: { method?: string; population?: string; n_cal_authors?: number; n_same?: number; n_diff?: number };
  evaluation_half?: Record<string, FusionSize>;
  [k: string]: unknown;
}

/** One metric record of metrics.json (packages/eval runner, artifact_schema_version 1). */
export interface MetricRecord {
  metric_id: string;
  human_title: string;
  value: number | null;
  ci_lower: number | null;
  ci_upper: number | null;
  n_authors: number | null;
  n_pairs: number | null;
  numerator: number | null;
  denominator: number | null;
  result_status: string;
  score_semantics: string;
  slice: string;
  estimation_method: string | null;
  threshold_source: string | null;
  warnings: string[];
}

export interface MetricsFile {
  primary: { definition?: string; metric_id_prefix?: string; negatives?: string; note?: string };
  records: { comparator: string; key: string; record: MetricRecord }[];
}

export interface SliceRow {
  comparator: string;
  slice: string;
  n_authors: number | null;
  n_pairs: number | null;
  n_positive: number | null;
  n_negative: number | null;
  n_scored: number | null;
  n_unscored: number | null;
}

export interface SlicesFile {
  slices: SliceRow[];
}

export interface Curve {
  comparator: string;
  kind: string;
  slice: string;
  status: string;
  n_authors: number | null;
  n_pairs: number | null;
  x: number[];
  y: number[];
  warnings?: string[];
}

export interface CurvesFile {
  curves: Curve[];
}

export interface Summary {
  median: number | null;
  q75: number | null;
}
export type DescriptorSummary = Record<string, Summary | number | null> & {
  n_authors?: number | null;
  n_pairs?: number | null;
};

/** artifacts/analyses/w3e_failures-<register>-<hash>/report.json (scripts/w3e_failures.py). */
export interface FailureReport {
  register?: string;
  split?: string;
  profile?: string;
  reference_run?: string;
  decisions?: Record<string, Record<string, number>>;
  false_supports?: {
    by_condition?: Record<string, number>;
    by_stratum?: Record<string, number>;
    stratum_base?: Record<string, number>;
    errors?: DescriptorSummary;
    correct_negatives?: DescriptorSummary;
    distinct_author_pairs?: number;
    most_frequent_author_count?: number;
  };
  false_inconsistent?: {
    by_condition?: Record<string, number>;
    errors?: DescriptorSummary;
    correct_positives?: DescriptorSummary;
  };
  spearman_llr_vs_descriptor_negatives?: Record<string, number | null>;
}

export class ResearchError extends Error {}

async function getJson<T>(path: string): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${apiBaseUrl()}${path}`);
  } catch {
    throw new ResearchError(`Could not reach the API at ${apiBaseUrl()}.`);
  }
  if (!res.ok) throw new ResearchError(`The API answered ${res.status} for ${path}.`);
  return (await res.json()) as T;
}

export const research = {
  listRuns: () => getJson<{ root: string; runs: ResearchRun[] }>("/v1/research/runs"),
  listAnalyses: () => getJson<{ root: string; analyses: ResearchAnalysis[] }>("/v1/research/analyses"),
  runFile: <T>(runId: string, file: string) =>
    getJson<T>(`/v1/research/runs/${encodeURIComponent(runId)}/${encodeURIComponent(file)}`),
  listComparisons: () =>
    getJson<{ root: string; comparisons: ResearchComparison[] }>("/v1/research/comparisons"),
  comparisonFile: (id: string) =>
    getJson<ComparisonFile>(`/v1/research/comparisons/${encodeURIComponent(id)}/comparison.json`),
  compatibility: (a: string, b: string) =>
    getJson<Compatibility>(
      `/v1/research/compatibility?a=${encodeURIComponent(a)}&b=${encodeURIComponent(b)}`,
    ),
  histograms: (runId: string) =>
    getJson<ScoreHistograms>(`/v1/research/score-histograms/${encodeURIComponent(runId)}`),
  analysisFile: <T>(id: string, file: string) =>
    getJson<T>(`/v1/research/analyses/${encodeURIComponent(id)}/${encodeURIComponent(file)}`),
};

/** Repo-relative path of a committed file, shown next to every number taken from it. */
export const runPath = (runId: string, file: string) => `artifacts/runs/${runId}/${file}`;
export const analysisPath = (id: string, file: string) => `artifacts/analyses/${id}/${file}`;
export const comparisonPath = (id: string) => `artifacts/comparisons/${id}/comparison.json`;

/** "mps=10vs1|neg=negative_random" -> { mps: "10vs1", neg: "negative_random" }. */
export function parseSlice(slice: string): { mps: string; neg: string } {
  const parts = Object.fromEntries(slice.split("|").map((p) => p.split("=") as [string, string]));
  return { mps: parts.mps ?? "all", neg: parts.neg ?? "all" };
}

export const PRIMARY_DEFAULT = { prefix: "tpr_at_fpr_0p05", negatives: "negative_same_topic" };

/** The predeclared primary metric's slice for this run (from metrics.json `primary`, else CLAUDE.md). */
export function primarySpec(m: MetricsFile): { prefix: string; negatives: string; slice: string } {
  const prefix = m.primary.metric_id_prefix ?? PRIMARY_DEFAULT.prefix;
  const negatives = m.primary.negatives ?? PRIMARY_DEFAULT.negatives;
  return { prefix, negatives, slice: `mps=all|neg=${negatives}` };
}

export function comparators(m: MetricsFile): string[] {
  return [...new Set(m.records.map((r) => r.comparator))];
}

export function metricKeys(m: MetricsFile): string[] {
  return [...new Set(m.records.map((r) => r.key))];
}

/** Record index by comparator|key|slice; the index is the record's position in metrics.json. */
export function indexMetrics(m: MetricsFile): Map<string, { record: MetricRecord; index: number }> {
  const map = new Map<string, { record: MetricRecord; index: number }>();
  m.records.forEach((r, index) => map.set(`${r.comparator}|${r.key}|${r.record.slice}`, { record: r.record, index }));
  return map;
}

export function indexSlices(s: SlicesFile): Map<string, { row: SliceRow; index: number }> {
  const map = new Map<string, { row: SliceRow; index: number }>();
  s.slices.forEach((row, index) => map.set(`${row.comparator}|${row.slice}`, { row, index }));
  return map;
}

/** Row (messages per side) and column (negative stratum) labels in file order, "all" first. */
export function sliceAxes(m: MetricsFile): { mps: string[]; neg: string[] } {
  const mps: string[] = [];
  const neg: string[] = [];
  for (const r of m.records) {
    const s = parseSlice(r.record.slice);
    if (!mps.includes(s.mps)) mps.push(s.mps);
    if (!neg.includes(s.neg)) neg.push(s.neg);
  }
  const allFirst = (xs: string[]) => [...xs.filter((x) => x === "all"), ...xs.filter((x) => x !== "all")];
  const byNum = (a: string, b: string) => {
    const [ka = 0, qa = Infinity] = a.split("vs").map(Number);
    const [kb = 0, qb = Infinity] = b.split("vs").map(Number);
    return ka - kb || qa - qb;
  };
  const sized = mps.filter((x) => x !== "all").sort(byNum);
  return { mps: mps.includes("all") ? ["all", ...sized] : sized, neg: allFirst(neg) };
}

export function isAvailable(r: MetricRecord | undefined | null): r is MetricRecord & { value: number } {
  return !!r && r.result_status === "ok" && typeof r.value === "number" && Number.isFinite(r.value);
}

export function fmt(v: number | null | undefined, digits = 3): string {
  return typeof v === "number" && Number.isFinite(v) ? v.toFixed(digits) : "unavailable";
}

/** Integer counts as written in the file; null/missing -> "unavailable". */
export function count(v: number | null | undefined): string {
  return typeof v === "number" && Number.isFinite(v) ? String(Math.round(v)) : "unavailable";
}

export const STRATUM_LABELS: Record<string, string> = {
  all: "All negatives",
  negative_same_topic: "Same topic",
  negative_same_conversation: "Same conversation",
  negative_random: "Random",
  negative_length_matched: "Length-matched",
  positive_same_topic: "Same topic",
  positive_cross_topic: "Cross topic",
};

export function mpsLabel(mps: string): string {
  if (mps === "all") return "All sizes";
  const [k, q] = mps.split("vs");
  return q ? `${k} known × ${q} questioned` : `${k} per side`;
}

export const DESCRIPTOR_LABELS: Record<string, string> = {
  topic_jaccard: "Topic overlap (content-word Jaccard)",
  median_tokens_a: "Side A (known), median tokens per message",
  median_tokens_b: "Side B (questioned), median tokens per message",
  n_habits_unusually_different: "Readable habits unusually different",
  n_habits_shared_unusual: "Unusual readable habits shared",
  time_gap_days: "Days between the two samples",
  shared_line_share_b: "Share of side-B lines also on side A",
  link_share: "Share of messages with a link",
  quote_share: "Share of messages starting with '>'",
};

export function isSummary(v: unknown): v is Summary {
  return typeof v === "object" && v !== null && "median" in v;
}
