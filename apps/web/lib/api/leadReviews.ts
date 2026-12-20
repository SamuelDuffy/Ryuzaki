// AI-3: original-first verification of agent-drafted leads. The server withholds the agent's
// interpretation until every cited original was opened (audited views) in the current round;
// a decision needs the reveal, and only a verified lead can be promoted, by the reviewer.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type LeadReviewOut = S["LeadReviewOut"];
export type LeadReviewsResponse = S["LeadReviewsResponse"];
export type LeadOriginal = S["LeadOriginal"];
export type LeadDecision = S["LeadDecisionIn"]["decision"];
export type LeadReviewState = LeadReviewOut["state"];
export type CitationObservation = S["CitationObservation"];
export type TypedClaim = S["TypedClaim"];

const path = (caseId: string, rest = "") => `/v1/cases/${encodeURIComponent(caseId)}/lead-reviews${rest}`;

export const leadReviewsApi = {
  list(caseId: string): Promise<LeadReviewsResponse> {
    return request("GET", path(caseId));
  },
  /** @deprecated Posts the whole draft back from the browser. Use `queueById`. Kept for one release. */
  queue(caseId: string, draft: S["LeadReviewQueueIn"]["draft"]): Promise<LeadReviewOut> {
    return request("POST", path(caseId), { draft });
  },
  /** Queue a job's stored lead by id: the server copies the draft (201 new, 200 already queued;
   *  409 `lead_snapshot_stale` when the case changed since it was drafted). */
  queueById(caseId: string, jobId: string, leadId: string): Promise<LeadReviewOut> {
    return request(
      "POST",
      `/v1/cases/${encodeURIComponent(caseId)}/investigations/${encodeURIComponent(jobId)}/leads/${encodeURIComponent(leadId)}/review`,
    );
  },
  start(caseId: string, id: string, round: number): Promise<LeadReviewOut> {
    return request("POST", path(caseId, `/${id}/start`), { round });
  },
  reveal(caseId: string, id: string, round: number): Promise<LeadReviewOut> {
    return request("POST", path(caseId, `/${id}/reveal`), { round });
  },
  decide(caseId: string, id: string, body: { round: number; decision: LeadDecision; rationale: string }): Promise<LeadReviewOut> {
    return request("POST", path(caseId, `/${id}/decision`), body);
  },
  promote(caseId: string, id: string, round: number): Promise<LeadReviewOut> {
    return request("POST", path(caseId, `/${id}/promote`), { round });
  },
};
