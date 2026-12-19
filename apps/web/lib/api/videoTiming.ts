// BT02 (experimental): the timing map of one MP4 video exhibit, read from its container tables
// (no frame decoded), and the frame correspondence with its examiner-declared original.
import { request } from "./client";
import type { components } from "./schema";
import type { ArtifactRef } from "./artifacts";

type S = components["schemas"];
export type CaseVideoTiming = S["CaseVideoTimingResponse"];
export type VideoTimingPayload = S["VideoTimingPayload"];
export type StreamTiming = S["StreamTiming"];
export type TimingFrame = S["TimingFrame"];
export type TimingGap = S["TimingGap"];
export type Correspondence = S["Correspondence"];
export type FrameMatch = S["FrameMatch"];
export type Disagreement = S["Disagreement"];
export type ResolveResponse = S["ArtifactResolveResponse"];

const path = (caseId: string, rest: string) =>
  `/v1/cases/${encodeURIComponent(caseId)}${rest}`;

export const videoTimingApi = {
  run(caseId: string, fileId: string): Promise<CaseVideoTiming> {
    return request(
      "POST",
      path(caseId, `/exhibits/${encodeURIComponent(fileId)}/video-timing`),
      {},
    );
  },
  /** Metadata only: checks the frame locator against the exhibit's current revision. */
  resolve(caseId: string, ref: ArtifactRef): Promise<ResolveResponse> {
    return request("POST", path(caseId, "/artifacts/resolve"), { ref });
  },
};
