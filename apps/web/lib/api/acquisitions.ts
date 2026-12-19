// ER06: declared acquisition inputs per hypothesis matrix and their information-gain ranking.
// The ranking is computed by the API from the declared inputs alone (derived_measurement from
// declared probabilities, not evidence). Saves carry the revision edited (null for a new plan);
// a stale one is refused (409 acquisitions_conflict).
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type AcquisitionPlanIn = S["AcquisitionPlanIn"];
export type AcquisitionPlanOut = S["AcquisitionPlanOut"];
export type AcquisitionPlansResponse = S["AcquisitionPlansResponse"];
export type AcquisitionRanking = S["AcquisitionRanking"];
export type CandidateScore = S["CandidateScore"];

/** HypothesesPanel announces its changes so the Acquisitions panel reads the current questions. */
export const HYPOTHESES_CHANGED = "ryuzaki:hypotheses-changed";

const path = (caseId: string, rest = "") => `/v1/cases/${encodeURIComponent(caseId)}/acquisitions${rest}`;

export const acquisitionsApi = {
  list(caseId: string): Promise<AcquisitionPlansResponse> {
    return request("GET", path(caseId));
  },
  save(caseId: string, matrixId: string, baseRevision: number | null, inputs: AcquisitionPlanIn): Promise<AcquisitionPlanOut> {
    return request("PUT", path(caseId, `/${matrixId}`), { base_revision: baseRevision, inputs });
  },
  remove(caseId: string, matrixId: string, baseRevision: number): Promise<void> {
    return request("DELETE", path(caseId, `/${matrixId}?base_revision=${baseRevision}`));
  },
};
