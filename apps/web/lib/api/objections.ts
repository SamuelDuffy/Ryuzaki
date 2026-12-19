// ER02: the virtual opposing expert. Objections are proposed by fixed rules over what the case
// records (no model); the examiner accepts, edits or dismisses each with a reason. A decision
// carries the revision decided on; a stale one is refused (409 objections_conflict).
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type Objection = S["Objection"];
export type ObjectionOut = S["ObjectionOut"];
export type ObjectionsResponse = S["ObjectionsResponse"];
export type ObjectionReviewIn = S["ObjectionReviewIn"];
export type ObjectionDecisionIn = S["ObjectionDecisionIn"];

const path = (caseId: string, rest = "") => `/v1/cases/${encodeURIComponent(caseId)}/objections${rest}`;

export const objectionsApi = {
  list(caseId: string): Promise<ObjectionsResponse> {
    return request("GET", path(caseId));
  },
  review(caseId: string, body: ObjectionReviewIn): Promise<ObjectionsResponse> {
    return request("POST", path(caseId, "/review"), body);
  },
  decide(caseId: string, objectionId: string, body: ObjectionDecisionIn): Promise<ObjectionOut> {
    return request("PUT", path(caseId, `/${objectionId}`), body);
  },
};
