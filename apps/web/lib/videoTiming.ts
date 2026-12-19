// BT02 (experimental): words and exact arithmetic for the video timing map. Times stay exact
// rationals from the API ("n/d" seconds); decimals are written with BigInt, never a float.
import type { ArtifactRef } from "@/lib/api/artifacts";
import type {
  Correspondence,
  Disagreement,
  FrameMatch,
  StreamTiming,
} from "@/lib/api/videoTiming";

export const REASON: Record<string, string> = {
  not_video_track: "not a video track",
  timescale_zero: "no time base",
  stts_missing: "no sample times (stts)",
  no_samples: "no samples",
  sample_count_mismatch: "sample tables disagree on the count",
  ctts_count_mismatch: "composition offsets do not cover every sample",
  unsupported_box_version: "a table version this reader does not support",
  edit_rate_unsupported: "an edit with a rate other than 1",
  too_many_samples: "too many samples",
  track_tables_malformed: "track tables can’t be read",
  fragmented_unsupported: "fragmented MP4 (not supported)",
  ctts_missing: "composition offsets expected but missing",
  ctts_v0_offset_sign: "a composition offset whose sign is ambiguous",
  duplicate_pts: "two frames share a presentation time",
  edit_list_repeats_media: "the edit list shows the same media twice",
  edit_duration_zero: "an edit with no duration",
  edit_not_representable: "a time not exact in the time base",
  no_frame_presented: "no frame is presented",
  link_target_missing: "the declared original is not in the case",
  link_target_not_video: "the declared original is not read as video",
  link_target_unreadable: "the declared original can’t be read",
  link_to_self: "the exhibit is declared a transcode of itself",
  original_timing_unavailable: "the original’s timing map is unavailable",
  original_timing_ambiguous: "the original’s timing map is ambiguous",
  transcode_timing_unavailable: "this exhibit’s timing map is unavailable",
  transcode_timing_ambiguous: "this exhibit’s timing map is ambiguous",
  multiple_video_streams: "more than one video stream",
  no_video_stream: "no video stream",
};

export const DISAGREE: Record<Disagreement["kind"], string> = {
  time_base_differs: "Time base differs",
  frame_count_differs: "Frame count differs",
  start_differs: "Start time differs (s)",
  presented_duration_differs: "Presented duration differs (s)",
  time_offset_within_frame: "Frames that fall inside an original frame",
  duplicated_original: "Original frames matched more than once",
  dropped_original: "Original frames no transcode frame shows",
  unmatched_transcode: "Transcode frames outside the original",
  coded_bytes_differ: "Matched frames with different coded bytes",
};

export const MATCH: Record<FrameMatch["kind"], string> = {
  exact: "same instant",
  within_frame: "inside the frame",
  unmatched: "no original frame",
};

export const STATUS: Record<StreamTiming["status"], string> = {
  available: "Available",
  ambiguous: "Ambiguous",
  unavailable: "Unavailable",
};

const TRACK: Record<string, string> = { vide: "video", soun: "audio" };

export const reasonText = (rs: readonly string[]) =>
  rs.map((r) => REASON[r] ?? r.replaceAll("_", " ")).join("; ");
export const trackKind = (handler: string) => TRACK[handler] ?? handler;

export function frameRateText(s: StreamTiming): string {
  if (s.variable_frame_rate == null) return "–";
  return s.variable_frame_rate
    ? `variable (${s.frame_durations.length} distinct intervals)`
    : "constant";
}

export function orderText(s: StreamTiming): string {
  if (s.reordered == null) return "–";
  return s.reordered
    ? "display order differs from decode order"
    : "display order is decode order";
}

/** An exact rational ("n/d" or "n") in seconds, to 6 decimals, rounded half to even. */
export function decimal(exact: string | null | undefined): string {
  if (!exact) return "–";
  const [ns = "0", ds = "1"] = exact.split("/");
  let n = BigInt(ns);
  const d = BigInt(ds);
  const neg = n < 0n;
  if (neg) n = -n;
  const scaled = n * 1_000_000n;
  let q = scaled / d;
  const r = scaled % d;
  if (2n * r > d || (2n * r === d && q % 2n === 1n)) q += 1n;
  const s = `${q / 1_000_000n}.${(q % 1_000_000n).toString().padStart(6, "0")}`;
  return neg && q !== 0n ? `-${s}` : s;
}

/** A frame of one of this exhibit's streams as a ref (the exhibit's own revision). */
export function ownFrameRef(
  caseId: string,
  base: ArtifactRef,
  s: StreamTiming,
  pts: number,
): ArtifactRef {
  return {
    case_id: caseId,
    file_id: base.file_id,
    file_sha256: base.file_sha256,
    parse_revision: base.parse_revision,
    locator: {
      kind: "video_frame",
      stream_index: s.stream_index,
      pts,
      time_base_num: s.time_base_num ?? 1,
      time_base_den: s.time_base_den ?? 1,
    },
  };
}

/** The original frame a transcode frame matched, as a ref to the original exhibit. */
export function originalFrameRef(
  caseId: string,
  corr: Correspondence,
  mt: FrameMatch,
): ArtifactRef | null {
  const [num, den] = (corr.original_time_base ?? "").split("/").map(Number);
  if (
    !corr.original_file_sha256 ||
    !corr.original_parse_revision ||
    mt.original_pts == null ||
    !num ||
    !den
  )
    return null;
  return {
    case_id: caseId,
    file_id: corr.original_file_id,
    file_sha256: corr.original_file_sha256,
    parse_revision: corr.original_parse_revision,
    locator: {
      kind: "video_frame",
      stream_index: corr.original_stream_index ?? 0,
      pts: mt.original_pts,
      time_base_num: num,
      time_base_den: den,
    },
  };
}
