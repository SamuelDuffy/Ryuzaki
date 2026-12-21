// Wave 7 gap 4 (experimental, extends BT02): container, track and codec structure of one MP4
// video exhibit, and timestamp discontinuity observations at exact frame, PTS and byte
// positions. No frame decoded; no edit or authenticity verdict.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type CaseVideoStructure = S["CaseVideoStructureResponse"];
export type VideoStructurePayload = S["VideoStructurePayload"];
export type TrackStructure = S["TrackStructure"];
export type StructureWarning = S["StructureWarning"];
export type DiscontinuityCandidate = S["DiscontinuityCandidate"];
export type FramePosition = S["FramePosition"];
export type BoxFact = S["BoxFact"];

export const videoStructureApi = {
  run(caseId: string, fileId: string): Promise<CaseVideoStructure> {
    return request("POST", `/v1/cases/${encodeURIComponent(caseId)}/exhibits/${encodeURIComponent(fileId)}/video-structure`, {});
  },
};
