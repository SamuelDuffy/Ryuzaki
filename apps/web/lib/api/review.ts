// RP05: the examiner's review records (POST /review/bulk, notes, ops, history). Review never
// changes evidence: states, tags, bookmarks and notes live in the case's review database. Tag ids
// (never labels) go in URLs; note text is sent in JSON bodies only.
import { request } from "./client";
import type { ArtifactRef } from "./artifacts";
import type { components } from "./schema";

type S = components["schemas"];
export type ReviewAction = S["ReviewBulkRequest"]["action"];
export type ReviewState = NonNullable<S["ReviewItemState"]["state"]>;
export type ReviewStateFilter = "unreviewed" | ReviewState;
export type ReviewItemState = S["ReviewItemState"];
export type ReviewBulkRequest = S["ReviewBulkRequest"];
export type ReviewBulkResponse = S["ReviewBulkResponse"];
export type ReviewRangeScope = S["ReviewRangeScope"];
export type ReviewFacets = S["ReviewFacets"];
export type ReviewNote = S["ReviewNote"];
export type ReviewItemDetail = S["ReviewItemDetail"];
export type ReviewOp = S["ReviewOp"];
export type ReviewHistory = S["ReviewHistory"];
export type ReviewAnchor = S["ReviewAnchor"];
export type ReviewOpSummary = S["ReviewOpSummary"];
export type ReviewItemResult = S["ReviewItemResult"];
export type WorkspaceView = S["WorkspaceView"];
export type WorkspaceViewSummary = S["WorkspaceViewSummary"];
export type WorkspaceViewIn = S["WorkspaceViewIn"];

export const REVIEW_STATES: ReviewStateFilter[] = ["unreviewed", "reviewed", "needs_follow_up", "not_relevant"];
export const STATE_NAME: Record<ReviewStateFilter, string> = {
  unreviewed: "Unreviewed",
  reviewed: "Reviewed",
  needs_follow_up: "Follow-up",
  not_relevant: "Not relevant",
};

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}/review${rest}`;

export const reviewApi = {
  bulk(caseId: string, body: ReviewBulkRequest): Promise<ReviewBulkResponse> {
    return request("POST", path(caseId, "/bulk"), body);
  },
  item(caseId: string, artifactId: string): Promise<ReviewItemDetail> {
    return request("GET", path(caseId, `/items/${artifactId}`));
  },
  op(caseId: string, opId: string): Promise<ReviewOp> {
    return request("GET", path(caseId, `/ops/${opId}`));
  },
  /** FF10: the case's operations, newest first, with their scope and whether each reverses. */
  ops(caseId: string): Promise<{ ops: ReviewOpSummary[] }> {
    return request("GET", path(caseId, "/ops"));
  },
  /** FF10: put each item the operation changed back to its own earlier value. */
  reverse(caseId: string, opId: string): Promise<ReviewBulkResponse> {
    return request("POST", path(caseId, `/ops/${opId}/reverse`));
  },
  views(caseId: string): Promise<{ views: WorkspaceViewSummary[] }> {
    return request("GET", path(caseId, "/views"));
  },
  view(caseId: string, viewId: string): Promise<WorkspaceView> {
    return request("GET", path(caseId, `/views/${viewId}`));
  },
  saveView(caseId: string, body: WorkspaceViewIn): Promise<WorkspaceView> {
    return request("POST", path(caseId, "/views"), body);
  },
  updateView(caseId: string, viewId: string, body: WorkspaceViewIn, expectedRev: number): Promise<WorkspaceView> {
    return request("PUT", path(caseId, `/views/${viewId}`), { ...body, expected_rev: expectedRev });
  },
  moveView(caseId: string, viewId: string, ref: ArtifactRef): Promise<WorkspaceView> {
    return request("PUT", path(caseId, `/views/${viewId}/position`), { ref });
  },
  deleteView(caseId: string, viewId: string, expectedRev: number): Promise<void> {
    return request("DELETE", path(caseId, `/views/${viewId}?expected_rev=${expectedRev}`));
  },
  history(caseId: string, artifactId?: string): Promise<ReviewHistory> {
    return request("GET", path(caseId, `/history${artifactId ? `?artifact_id=${artifactId}` : ""}`));
  },
  addNote(caseId: string, anchor: ReviewAnchor, body: string): Promise<ReviewNote> {
    return request("POST", path(caseId, "/notes"), { anchor, body });
  },
  editNote(caseId: string, noteId: string, body: string, expectedRev: number): Promise<ReviewNote> {
    return request("PUT", path(caseId, `/notes/${noteId}`), { body, expected_rev: expectedRev });
  },
  deleteNote(caseId: string, noteId: string, expectedRev: number): Promise<void> {
    return request("DELETE", path(caseId, `/notes/${noteId}?expected_rev=${expectedRev}`));
  },
};

/** An item ref for a bulk request: the row's ref with the revision it was read at. */
export const reviewItem = (ref: ArtifactRef, rev: number) => ({ ref, expected_rev: rev });

/** Review records changed somewhere in this page (the toolbar, the detail pane): the table,
 *  the detail pane and the sidebar facets listen and update. */
const bus = typeof window === "undefined" ? null : new EventTarget();
export function announceReview(items: ReviewItemState[]) {
  bus?.dispatchEvent(new CustomEvent("review", { detail: items }));
}
export function onReview(fn: (items: ReviewItemState[]) => void): () => void {
  const h = (e: Event) => fn((e as CustomEvent<ReviewItemState[]>).detail);
  bus?.addEventListener("review", h);
  return () => bus?.removeEventListener("review", h);
}

/** A bulk result in plain words, for the toolbar's live region. */
export function bulkSummary(r: ReviewBulkResponse, what: string): string {
  const parts = [`${r.n_applied} of ${r.n_requested} ${what}`];
  if (r.n_conflict) parts.push(`${r.n_conflict} changed in another tab or window, not saved (shown as they are now)`);
  if (r.n_revision_incompatible) parts.push(`${r.n_revision_incompatible} from an exhibit that changed since the list was read`);
  if (r.n_not_found) parts.push(`${r.n_not_found} no longer in the case`);
  if (r.n_skipped) parts.push(`${r.n_skipped} left as they were (the operation had not changed them)`);
  return parts.join("; ") + ".";
}
