// RP03: the artifact table (GET /v1/cases/{id}/artifacts), the case manifest, and the audited
// artifact content (image bytes, record cells). Rows are metadata only; content is fetched only
// when the examiner asks, and the API records the viewing before it answers.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type ArtifactRef = S["ArtifactRef"];
export type ArtifactKind = S["ManifestExhibit"]["artifact_kind"];
export type ArtifactRow = S["ArtifactRow"];
export type ArtifactsPage = S["ArtifactsPage"];
export type ArtifactFacets = S["ArtifactFacets"];
export type ArtifactSourceStatus = S["ArtifactSourceStatus"];
export type ArtifactView = S["ArtifactView"];
export type ArtifactRecordView = S["ArtifactRecordView"];
/** manifest-v1 plus every exhibit's file name (`exhibit_files`, exhibit-files-v1). */
export type CaseManifest = S["NamedCaseManifest"];
export type ManifestExhibit = S["ManifestExhibit"];
export type Polygon = S["Polygon"];
export type FieldName = NonNullable<ArtifactRow["missing"]>[number];

export const ARTIFACT_KINDS: ArtifactKind[] = ["message", "record", "image", "document", "video", "audio", "unsupported"];

export type ArtifactQuery = {
  fileIds?: string[];
  accountRefs?: string[];
  start?: string;
  end?: string;
  undated?: "include" | "exclude" | "only";
  kinds?: ArtifactKind[];
  has?: FieldName[];
  lacks?: FieldName[];
  /** RP05 review filters (URL keys rv, bm, tg). */
  reviewStates?: string[];
  bookmarked?: boolean;
  tagId?: string;
  limit?: number;
  cursor?: string;
  snapshotId?: string;
  /** Only the hits of this search run (RP04). */
  searchId?: string;
  /** Optional 11: rows with a mention of a type, entity or string group (URL key mn). */
  mention?: string;
  /** file-triage filters (URL key fc). */
  fileChecks?: string[];
  /** Only these artifacts, by their `x` URL form (up to 20): the inspector's one-row read. */
  items?: string[];
};

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}${rest}`;

export const artifactsApi = {
  page(caseId: string, q: ArtifactQuery): Promise<ArtifactsPage> {
    const p = new URLSearchParams();
    for (const f of q.fileIds ?? []) p.append("file_id", f);
    for (const a of q.accountRefs ?? []) p.append("account_ref", a);
    for (const k of q.kinds ?? []) p.append("kind", k);
    for (const h of q.has ?? []) p.append("has", h);
    for (const l of q.lacks ?? []) p.append("lacks", l);
    for (const r of q.reviewStates ?? []) p.append("review_state", r);
    if (q.bookmarked) p.set("bookmarked", "true");
    if (q.tagId) p.set("tag_id", q.tagId);
    if (q.start) p.set("start", q.start);
    if (q.end) p.set("end", q.end);
    if (q.undated) p.set("undated", q.undated);
    if (q.limit) p.set("limit", String(q.limit));
    if (q.cursor) p.set("cursor", q.cursor);
    if (q.snapshotId) p.set("snapshot_id", q.snapshotId);
    if (q.searchId) p.set("search_id", q.searchId);
    if (q.mention) p.set("mention", q.mention);
    for (const f of q.fileChecks ?? []) p.append("file_check", f);
    for (const k of q.items ?? []) p.append("item", k);
    const qs = p.toString();
    return request("GET", path(caseId, `/artifacts${qs ? `?${qs}` : ""}`));
  },
  manifest(caseId: string): Promise<CaseManifest> {
    return request("GET", path(caseId, "/manifest"));
  },
  /** The image's original bytes (PNG/JPEG), recorded as viewed before they are returned. */
  content(caseId: string, ref: ArtifactRef): Promise<Blob> {
    return request("POST", path(caseId, "/artifacts/content"), { ref }, true);
  },
  /** A record's cells or a message's text, recorded as viewed before they are returned. */
  view(caseId: string, ref: ArtifactRef): Promise<ArtifactView> {
    return request("POST", path(caseId, "/artifacts/view"), { ref });
  },
};

/** The URL form of a row's locator (`m7`, `r12`, `i`, `w`), as ArtifactRef.locator_key(). */
export function locatorKey(ref: ArtifactRef): string {
  const l = ref.locator;
  switch (l.kind) {
    case "message":
      return `m${l.row_index}`;
    case "record":
      return `r${l.record_index}`;
    case "page":
      return `p${l.page_index}`;
    case "image":
      return "i";
    case "video_frame":
      return `v${l.stream_index}.${l.pts}`;
    case "audio_range":
      return `a${l.stream_index}.${l.sample_start}-${l.sample_end}`;
    case "whole":
      return "w";
  }
}

/** The `x` URL value of a row: exhibit, parse revision and locator key. */
export const artifactParam = (ref: ArtifactRef) => `${ref.file_id}.${ref.parse_revision}.${locatorKey(ref)}`;
