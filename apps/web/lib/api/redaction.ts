// RP10: redacted copies and their leakage checks. Listing and checking return instructions
// (offsets, column names, polygons), status and the report: never content. The copy itself
// comes from the audited content and image routes; the export is an approved copy as one
// canonical JSON package. Approval and revocation are the derivative store's routes (RP04).
import { request } from "./client";
import type { ArtifactRef, Polygon } from "./artifacts";
import type { components } from "./schema";

type S = components["schemas"];
export type Redaction = S["Redaction"];
export type LeakageCheck = S["LeakageCheck"];
export type RedactedContent = S["RedactedContent"];
export type TextSpan = S["TextSpan"];

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}${rest}`;
const one = (caseId: string, id: string, rest: string) => path(caseId, `/redactions/${encodeURIComponent(id)}${rest}`);

export const redactionApi = {
  list(caseId: string, artifactId: string): Promise<{ redactions: Redaction[] }> {
    return request("GET", path(caseId, `/redactions?artifact_id=${encodeURIComponent(artifactId)}`));
  },
  create(caseId: string, body: { ref: ArtifactRef; spans?: TextSpan[]; fields?: string[]; regions?: Polygon[] }): Promise<Redaction> {
    return request("POST", path(caseId, "/redactions"), body);
  },
  check(caseId: string, id: string): Promise<Redaction> {
    return request("POST", one(caseId, id, "/check"));
  },
  /** A text or record copy, recorded as viewed before it is returned. */
  content(caseId: string, id: string): Promise<RedactedContent> {
    return request("POST", one(caseId, id, "/content"));
  },
  /** An image copy's PNG, recorded as viewed before it is returned. */
  image(caseId: string, id: string): Promise<Blob> {
    return request("POST", one(caseId, id, "/image"), undefined, true);
  },
  /** An approved copy's export package (checked again, recorded in the case history). */
  exportPackage(caseId: string, id: string): Promise<Blob> {
    return request("POST", one(caseId, id, "/export"), undefined, true);
  },
  approve(caseId: string, id: string): Promise<S["DerivativeRecord"]> {
    return request("POST", path(caseId, `/artifacts/derivatives/${encodeURIComponent(id)}/approve`));
  },
  revoke(caseId: string, id: string): Promise<S["DerivativeRecord"]> {
    return request("POST", path(caseId, `/artifacts/derivatives/${encodeURIComponent(id)}/revoke`));
  },
};

/** Plain words for a check id (the report's own `target` says what was looked at). */
export const CHECK_NAME: Record<string, string> = {
  source_readable: "Original readable",
  derivative_kept: "Copy kept",
  derivative_matches: "Copy matches instructions",
  content: "Copy text",
  bytes: "Stored file",
  metadata: "Metadata",
  alt_text: "Alt text",
  file_names: "File names",
  search_words: "Search index (words)",
  search_substring: "Search index (substrings)",
  case_index: "Case search index",
  export_package: "Export package",
  png_chunks: "Image metadata chunks",
  pixels: "Region pixels",
  ocr_words: "OCR words in regions",
};
