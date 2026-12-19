// Optional 11: case-local entity mentions. Answers hold ids, spans (code points and UTF-16) and
// review history, never a mention's value: the detail pane reads values from the audited
// message view it already holds. Links are the examiner's assertions, one mention at a time.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type MessageRef = S["MessageRef"];
export type MentionOut = S["MentionOut"];
export type MentionType = MentionOut["type"];
export type MentionAction = S["MentionReviewRequest"]["action"];
export type EntityOut = S["EntityOut"];
export type EntityKind = EntityOut["kind"];
export type EntitiesOverview = S["EntitiesOverview"];

export const MENTION_TYPES: MentionType[] = ["email", "handle", "name", "other"];
export const TYPE_NAME: Record<MentionType, string> = {
  email: "Email address",
  handle: "Handle",
  name: "Name",
  other: "Other",
};
export const STATUS_NAME: Record<MentionOut["status"], string> = {
  candidate: "Candidate",
  confirmed: "Confirmed",
  dismissed: "Dismissed",
};

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}${rest}`;

export type ReviewBody = {
  action: MentionAction;
  ref: MessageRef;
  mention_id?: string;
  expected_rev?: number;
  type?: MentionType;
  span?: { view_sha256: string; start_utf16: number; end_utf16: number };
  entity_id?: string;
};

export const entitiesApi = {
  /** One opened message's mentions (bound to the view the caller holds). */
  message(caseId: string, ref: MessageRef, viewSha256: string): Promise<S["MessageMentions"]> {
    return request("POST", path(caseId, "/entities/mentions"), { ref, view_sha256: viewSha256 });
  },
  review(caseId: string, body: ReviewBody): Promise<MentionOut> {
    return request("POST", path(caseId, "/entities/mentions/review"), body);
  },
  overview(caseId: string): Promise<EntitiesOverview> {
    return request("GET", path(caseId, "/entities"));
  },
  create(caseId: string, label: string, kind: EntityKind): Promise<EntityOut> {
    return request("POST", path(caseId, "/entities"), { label, kind });
  },
  /** Refs, spans and provenance; values only for listed mentions with includeValues. */
  exportDoc(caseId: string, body: { include_values?: boolean; include_labels?: boolean; mention_ids?: string[] }): Promise<object> {
    return request("POST", path(caseId, "/entities/export"), body);
  },
};

// A small in-page event keeps the detail pane, the sidebar and the table in step.
const bus = typeof window !== "undefined" ? new EventTarget() : null;
export function announceEntities(): void {
  bus?.dispatchEvent(new Event("entities"));
}
export function onEntities(fn: () => void): () => void {
  bus?.addEventListener("entities", fn);
  return () => bus?.removeEventListener("entities", fn);
}

/** The URL key `mn`: a type, an entity (`e.<id>`) or a string group (`g.<id>`). */
export const MENTION_FILTER = /^(email|handle|name|other|e\.[0-9a-f]{32}|g\.[0-9a-f]{32})$/;
