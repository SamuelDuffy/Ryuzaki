// Wave 7 gap 4: plain words for the video structure review's fixed codes. Observations only:
// nothing here names an edit, tampering or authenticity.
import type { DiscontinuityCandidate, FramePosition } from "@/lib/api/videoStructure";

export const FAILURE: Record<string, string> = {
  track_tables_malformed: "its tables can’t be read",
  unsupported_box_version: "a table version this reader does not support",
  too_many_samples: "too many samples",
  sample_tables_missing: "no sample size, chunk or offset table",
  chunk_table_short: "the chunk tables place fewer samples than the size table lists",
  sample_outside_file: "a coded sample lies outside the file",
  sample_description_index_invalid: "a sample names a description that does not exist",
  sample_description_missing: "no sample description",
};

export const WARNING: Record<string, string> = {
  codec_config_missing: "Codec configuration box missing",
  codec_config_malformed: "Codec configuration box malformed",
  codec_not_inspected: "Codec not inspected by this reader",
  multiple_sample_descriptions: "More than one sample description",
  nal_length_mismatch: "NAL length prefixes do not add up to the sample size",
  sync_flag_disagrees: "Sync-sample flag disagrees with the NAL unit type",
  zero_size_sample: "Zero-size sample",
  samples_overlap: "Samples share bytes",
  sample_outside_mdat: "Sample outside the media data box",
  decode_delta_zero: "Two samples share a decode time",
};

export const LEVEL: Record<string, string> = { failure: "Failure", warning: "Warning", note: "Note" };

export const KIND: Record<DiscontinuityCandidate["kind"], string> = {
  long_interval: "Long interval",
  empty_edit: "Empty edit",
  edit_boundary: "Edit boundary",
  sample_description_change: "Sample description change",
};

export const KIND_HELP: Record<DiscontinuityCandidate["kind"], string> = {
  long_interval: "A frame is shown more than twice as long as the stream’s most common interval.",
  empty_edit: "The edit list delays presentation with an edit that shows no media.",
  edit_boundary: "Two media edits meet, and the media time jumps between them.",
  sample_description_change: "Consecutive samples (in decode order) use different sample descriptions.",
};

export const EXPLANATION: Record<string, string> = {
  frames_not_captured: "The device did not capture frames (load, low light, storage stall).",
  variable_rate_encoding: "The encoder lowered the frame rate, for example on a still scene.",
  recording_paused: "Recording was paused and resumed within one file.",
  frames_removed_after_recording: "Frames were removed after recording.",
  start_aligned_by_muxer: "A muxer delayed this track to line it up with another track.",
  segment_removed_after_recording: "A segment was removed and replaced by an empty edit.",
  trimmed_by_editing_tool: "An editing or sharing tool trimmed the media.",
  segments_joined_by_device: "The device joined recorded segments into one file.",
  encoder_priming_adjustment: "The muxer adjusted for encoder priming or delay.",
  encoder_reconfigured: "The encoder changed settings mid-recording (resolution, profile).",
  recordings_concatenated: "Separate recordings were joined into one file.",
  description_rewritten_by_remux: "A remux tool wrote a new description for the same stream.",
};

export const WITHHELD: Record<string, string> = {
  not_video_track: "not a video track",
  track_failed: "the track’s tables can’t be followed",
  timing_map_unavailable: "its timing map is unavailable",
  timing_map_ambiguous: "its timing map is ambiguous",
};

export const failureText = (rs: readonly string[]) => rs.map((r) => FAILURE[r] ?? r.replaceAll("_", " ")).join("; ");

export function frameText(f: FramePosition | null | undefined): string {
  if (!f) return "–";
  return `${f.display_index ?? "not shown"} (decode ${f.decode_index})`;
}

/** The `vf` URL key handed to the Timeline: stream, PTS and time-base denominator. */
export function frameParam(c: DiscontinuityCandidate): string | null {
  const f = c.after ?? c.before;
  if (!f || f.pts == null || !c.time_base_den || c.time_base_num !== 1) return null;
  return `${c.stream_index}.${f.pts}.${c.time_base_den}`;
}
