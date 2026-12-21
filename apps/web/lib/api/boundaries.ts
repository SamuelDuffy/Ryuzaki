// Phase 06 (EXPERIMENTAL): the examiner's boundary review of one account's ordered messages,
// and Codex's Phase 06 research results for Settings > Methods and validation. Marks and groups
// are saved separately, each with the revision the examiner edited (409
// boundary_review_conflict when stale). No model output and no message text cross this API.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type BoundaryReviewResponse = S["BoundaryReviewResponse"];
export type BoundarySequence = S["BoundarySequence"];
export type SequenceUnit = S["SequenceUnit"];
export type SequenceSegment = S["SequenceSegment"];
export type MarkView = S["MarkView"];
export type GroupView = S["GroupView"];
export type BoundaryMarkIn = S["BoundaryMarkIn"];
export type StyleGroupIn = S["StyleGroupIn"];
export type BoundaryBasis = BoundaryMarkIn["basis"];
export type Phase06Research = S["Phase06Research"];
export type Phase06Slice = S["Phase06Slice"];
export type Phase06Metric = S["Phase06Metric"];

const path = (caseId: string, rest = "") => `/v1/cases/${encodeURIComponent(caseId)}/boundary-review${rest}`;

type Save = { accountRef: string; baseRevision: number; includeAssumed: boolean; snapshotId?: string };
const saveBody = (s: Save) => ({
  account_ref: s.accountRef,
  base_revision: s.baseRevision,
  include_assumed: s.includeAssumed,
  ...(s.snapshotId ? { snapshot_id: s.snapshotId } : {}),
});

export const boundariesApi = {
  get(caseId: string, q: { accountRef: string; includeAssumed: boolean; snapshotId?: string }): Promise<BoundaryReviewResponse> {
    const p = new URLSearchParams({ account_ref: q.accountRef });
    if (q.includeAssumed) p.set("include_assumed", "true");
    if (q.snapshotId) p.set("snapshot_id", q.snapshotId);
    return request("GET", path(caseId, `?${p}`));
  },
  saveMarks(caseId: string, s: Save, marks: BoundaryMarkIn[]): Promise<BoundaryReviewResponse> {
    return request("PUT", path(caseId, "/marks"), { ...saveBody(s), marks });
  },
  saveGroups(caseId: string, s: Save, groups: StyleGroupIn[]): Promise<BoundaryReviewResponse> {
    return request("PUT", path(caseId, "/groups"), { ...saveBody(s), groups });
  },
  research(): Promise<Phase06Research> {
    return request("GET", "/v1/research/phase06");
  },
};
