// BT03 audio review (examiner tooling only): format facts and a deterministic waveform overview
// of a WAV exhibit, the examiner's possible-discontinuity marks and recording conditions. The
// original bytes play through the audited artifact content route. Nothing here detects anything.
import { request } from "./client";
import type { components } from "./schema";
import type { ArtifactRef } from "./artifacts";

type S = components["schemas"];
export type CaseAudioOverview = S["CaseAudioOverviewResponse"];
export type AudioFormat = S["AudioFormat"];
export type AudioOverview = S["AudioOverview"];
export type AudioRecords = S["AudioRecords"];
export type AudioMarkOut = S["AudioMarkOut"];
export type RecordingConditions = S["RecordingConditions"];
export type RecordingConditionsIn = S["RecordingConditionsIn"];
export type DiscontinuityReason = S["AudioMarkIn"]["reason"];
export type ResolveResponse = S["ArtifactResolveResponse"];

export const REASONS: [DiscontinuityReason, string][] = [
  ["pause", "Pause"],
  ["dropout", "Dropout"],
  ["possible_splice", "Possible splice"],
  ["codec_artifact", "Codec artifact"],
  ["other", "Other"],
];
export const reasonText = (r: string) => REASONS.find(([k]) => k === r)?.[1] ?? r;

const path = (caseId: string, fileId: string, rest: string) =>
  `/v1/cases/${encodeURIComponent(caseId)}/exhibits/${encodeURIComponent(fileId)}${rest}`;

export const audioApi = {
  /** Recorded as viewed (the overview is reduced from the original samples). */
  overview(caseId: string, fileId: string, q: { start?: number; end?: number; buckets: number; snapshotId?: string }): Promise<CaseAudioOverview> {
    return request("POST", path(caseId, fileId, "/audio-overview"), {
      sample_start: q.start,
      sample_end: q.end,
      buckets: q.buckets,
      snapshot_id: q.snapshotId,
    });
  },
  /** Format facts only (metadata: nothing is recorded as viewed). */
  format(caseId: string, fileId: string): Promise<CaseAudioOverview> {
    return request("POST", path(caseId, fileId, "/audio-overview"), { include_overview: false });
  },
  records(caseId: string, fileId: string): Promise<AudioRecords> {
    return request("GET", path(caseId, fileId, "/audio-records"));
  },
  mark(caseId: string, fileId: string, ref: ArtifactRef, reason: DiscontinuityReason): Promise<AudioMarkOut> {
    return request("POST", path(caseId, fileId, "/audio-marks"), { ref, reason });
  },
  unmark(caseId: string, fileId: string, markId: string): Promise<void> {
    return request("DELETE", path(caseId, fileId, `/audio-marks/${markId}`));
  },
  conditions(caseId: string, fileId: string, conditions: RecordingConditionsIn, baseRevision: number | null): Promise<RecordingConditions> {
    return request("PUT", path(caseId, fileId, "/audio-conditions"), { conditions, base_revision: baseRevision });
  },
  /** Metadata only: checks a range against the exhibit's current revision; gives its item id. */
  resolve(caseId: string, ref: ArtifactRef): Promise<ResolveResponse> {
    return request("POST", `/v1/cases/${encodeURIComponent(caseId)}/artifacts/resolve`, { ref });
  },
};

/** An audio range ref of the same exhibit revision. */
export function rangeRef(whole: ArtifactRef, start: number, end: number, rate: number): ArtifactRef {
  return { ...whole, locator: { kind: "audio_range", stream_index: 0, sample_start: start, sample_end: end, sample_rate: rate } };
}

/** Exact seconds of a sample index, 6 decimals, rounded half to even (BigInt, no float). */
export function sampleSeconds(sample: number, rate: number): string {
  const n = BigInt(sample) * 1_000_000n;
  const d = BigInt(rate);
  let q = n / d;
  const r = n % d;
  if (r * 2n > d || (r * 2n === d && q % 2n === 1n)) q += 1n;
  const s = q.toString().padStart(7, "0");
  return `${s.slice(0, -6)}.${s.slice(-6)}`;
}

/** `a0.4000-4400` -> the range, or null. */
export function parseRangeKey(key: string): { start: number; end: number } | null {
  const m = /^a0\.(\d{1,12})-(\d{1,12})$/.exec(key);
  if (!m) return null;
  const start = Number(m[1]);
  const end = Number(m[2]);
  return end > start ? { start, end } : null;
}
