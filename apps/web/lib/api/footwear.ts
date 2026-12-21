// BT06 (experimental): footwear impression review. Examiner declarations (questioned or reference,
// lineage, scale, coverage, impression region), deterministic quality measures, a comparison's
// point-pair alignment and corresponding regions, and the gallery-completeness note. Nothing
// here retrieves, ranks or proposes a reference.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type CaseFootwear = S["CaseFootwearResponse"];
export type FootwearPayload = S["FootwearPayload"];
export type FootwearImageDeclaration = S["FootwearImageDeclaration"];
export type FootwearImageState = S["FootwearImageState"];
export type FootwearComparison = S["FootwearComparison"];
export type FootwearComparisonState = S["FootwearComparisonState"];
export type Alignment = S["Alignment"];
export type QualityRecord = S["QualityRecord"];
export type GalleryNoteDeclaration = S["GalleryNoteDeclaration"];
export type Rect = S["Rect"];
export type ImpressionMethod = FootwearImageDeclaration["impression_method"];
export type CaptureMethod = FootwearImageDeclaration["capture"];

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}/footwear${rest}`;

export const footwearApi = {
  get(caseId: string): Promise<CaseFootwear> {
    return request("GET", path(caseId, ""));
  },
  declare(caseId: string, body: FootwearImageDeclaration): Promise<{ image: FootwearImageState }> {
    return request("PUT", path(caseId, `/images/${encodeURIComponent(body.image.file_id)}`), body);
  },
  withdraw(caseId: string, fileId: string): Promise<void> {
    return request("DELETE", path(caseId, `/images/${encodeURIComponent(fileId)}`));
  },
  saveComparison(caseId: string, comparison: FootwearComparison): Promise<{ comparison: FootwearComparisonState }> {
    return request("PUT", path(caseId, "/comparisons"), { comparison });
  },
  removeComparison(caseId: string, id: string): Promise<void> {
    return request("DELETE", path(caseId, `/comparisons/${encodeURIComponent(id)}`));
  },
  gallery(caseId: string, body: GalleryNoteDeclaration): Promise<unknown> {
    return request("PUT", path(caseId, "/gallery"), body);
  },
};
