// ER07: review sessions (sequential disclosure). The API enforces the blinding: while a session
// is active every case route answers from the released material only. This module only calls it.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type ReviewSession = S["ReviewSessionView"];
export type ReviewSessions = S["ReviewSessionsResponse"];
export type ReleaseStage = S["ReleaseStage"];
export type ContextItem = NonNullable<ReleaseStage["context"]>[number];
export type ReviewDecision = S["ReviewDecision"];

/** Context items in the API's order, in plain words. */
export const CONTEXT_TEXT: Record<ContextItem, string> = {
  case_name: "Case name",
  case_description: "Case description",
  case_notes: "Case notes",
  exhibit_filenames: "Exhibit filenames",
  exhibit_tags: "Exhibit tags",
  account_links: "Linked accounts",
  known_questioned: "Known and questioned choice",
  prior_analyses: "Earlier comparisons and screens",
};
export const CONTEXT_ITEMS = Object.keys(CONTEXT_TEXT) as ContextItem[];

const path = (caseId: string, rest = "") => `/v1/cases/${encodeURIComponent(caseId)}/review-sessions${rest}`;

export const reviewApi = {
  list(caseId: string): Promise<ReviewSessions> {
    return request("GET", path(caseId));
  },
  start(caseId: string, stages: ReleaseStage[]): Promise<ReviewSession> {
    return request("POST", path(caseId), { stages });
  },
  decide(caseId: string, sessionId: string, stageIndex: number, statement: string): Promise<ReviewSession> {
    return request("POST", path(caseId, `/${sessionId}/decisions`), { stage_index: stageIndex, statement });
  },
  end(caseId: string, sessionId: string): Promise<ReviewSession> {
    return request("POST", path(caseId, `/${sessionId}/end`));
  },
};
