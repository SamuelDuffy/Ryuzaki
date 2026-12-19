// Phase 08: conversation reconstruction (overlapping exports of one conversation reconciled into a
// partial chronology) and the examiner's join/split decisions. Metadata only: refs, native ids,
// codes and counts; never message text or account labels.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type CaseReconstruction = S["CaseReconstructionResponse"];
export type ReconstructionPayload = S["ReconstructionPayload"];
export type ReconstructedRecord = S["ReconstructedRecord"];
export type ReconstructionDecision = S["ReconstructionDecision"];
export type ReconstructionDecisionRequest = S["ReconstructionDecisionRequest"];
export type DecisionBasis = ReconstructionDecisionRequest["basis"];
export type PossibleDuplicate = S["PossibleDuplicate"];

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}/reconstruction${rest}`;

export const reconstructionApi = {
  get(caseId: string, q: { fileIds?: string[]; snapshotId?: string }): Promise<CaseReconstruction> {
    const p = new URLSearchParams();
    for (const f of q.fileIds ?? []) p.append("file_id", f);
    if (q.snapshotId) p.set("snapshot_id", q.snapshotId);
    const s = p.toString();
    return request("GET", path(caseId, s ? `?${s}` : ""));
  },
  decide(caseId: string, body: ReconstructionDecisionRequest): Promise<ReconstructionDecision> {
    return request("POST", path(caseId, "/decisions"), body);
  },
  withdraw(caseId: string, decisionId: string): Promise<void> {
    return request("DELETE", path(caseId, `/decisions/${encodeURIComponent(decisionId)}`));
  },
};
