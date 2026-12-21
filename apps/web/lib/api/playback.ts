// FF03 media playback: an exhibit's playback profile (metadata only), an audited playback stream
// of its original bytes (or of its declared proxy, with the time mapping), and the stream's read
// counts. The browser's media element reads the stream itself, by bounded byte ranges.
import { apiBaseUrl, request } from "./client";
import type { components } from "./schema";
import type { ArtifactRef } from "./artifacts";

type S = components["schemas"];
export type PlaybackProfile = S["PlaybackProfile"];
export type PlaybackStream = S["PlaybackStreamOut"];
export type PlaybackReads = S["PlaybackReads"];
export type ProxyMapping = S["ProxyMapping"];

const c = (caseId: string) => `/v1/cases/${encodeURIComponent(caseId)}`;

export const playbackApi = {
  /** Metadata only: nothing is recorded as viewed. */
  profile(caseId: string, fileId: string): Promise<PlaybackProfile> {
    return request("GET", `${c(caseId)}/exhibits/${encodeURIComponent(fileId)}/playback`);
  },
  /** Recorded as viewed (content_viewed) before the stream exists. */
  open(caseId: string, ref: ArtifactRef, proxy = false): Promise<PlaybackStream> {
    return request("POST", `${c(caseId)}/artifacts/playback`, { ref, proxy });
  },
  reads(stream: PlaybackStream): Promise<PlaybackReads> {
    return request("GET", `${stream.stream_path}/reads`);
  },
  close(stream: PlaybackStream): Promise<void> {
    return request("DELETE", stream.stream_path);
  },
  /** The URL the media element reads (byte ranges, no credentials needed: the id is the key). */
  url(stream: PlaybackStream): string {
    return `${apiBaseUrl()}${stream.stream_path}`;
  },
};

export const PLAYBACK_REASON: Record<string, string> = {
  not_read_as_media: "The file is not read as MP4 video or WAV audio (its container could not be walked).",
  codec_not_in_playback_set: "A stream's codec is not in the declared playback set.",
  no_video_stream: "The MP4 file has no video stream.",
  fragmented_not_declared: "Fragmented MP4 is not in the declared playback set.",
  sample_data_outside_file: "The sample tables point past the end of the file (truncated or damaged).",
  source_unreadable: "The kept file can't be read as it was added.",
};

export const reasonText = (r: string) => PLAYBACK_REASON[r] ?? r;
