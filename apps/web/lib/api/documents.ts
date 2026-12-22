// FF04: document exhibits (PDF, DOCX, XLSX, PPTX). The structure is metadata only (units,
// processing status, issue codes, page OCR state). Text, page images, OCR words and the original
// file are fetched only when the examiner asks; the API records the viewing before it answers.
import { request } from "./client";
import type { ArtifactRef, ArtifactRow } from "./artifacts";
import type { components } from "./schema";

type S = components["schemas"];
export type DocumentStructure = S["DocumentStructure"];
export type DocumentUnitMeta = S["DocumentUnitMeta"];
export type DocumentView = S["DocumentView"];
export type DocumentOcrView = S["DocumentOcrView"];
export type DocumentUnitInfo = S["DocumentUnitInfo"];

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}${rest}`;

export const documentsApi = {
  structure(caseId: string, fileId: string): Promise<DocumentStructure> {
    return request("GET", path(caseId, `/documents/${encodeURIComponent(fileId)}/structure`));
  },
  /** One unit's original text layer. */
  view(caseId: string, ref: ArtifactRef): Promise<DocumentView> {
    return request("POST", path(caseId, "/documents/view"), { ref });
  },
  /** A page's OCR derivative words and polygons (a derivative, never the original). */
  ocr(caseId: string, ref: ArtifactRef): Promise<DocumentOcrView> {
    return request("POST", path(caseId, "/documents/ocr"), { ref });
  },
  /** The primary image a PDF page draws (the grid page OCR polygons lie on). */
  pageImage(caseId: string, ref: ArtifactRef): Promise<Blob> {
    return request("POST", path(caseId, "/documents/page-image"), { ref }, true);
  },
  /** The exhibit's original bytes, unchanged. */
  original(caseId: string, ref: ArtifactRef): Promise<Blob> {
    return request("POST", path(caseId, "/documents/original"), { ref }, true);
  },
};

const UNIT: Record<string, string> = { page: "page", slide: "slide", paragraph: "paragraph", cell: "cell", whole: "file" };

/** A document row's unit in words: "page 2", "slide 1", "paragraph 5", "sheet 1 B2", "file". */
export function unitText(d: Pick<DocumentUnitInfo, "unit" | "number" | "address">): string {
  if (d.unit === "cell") return `sheet ${d.number} ${d.address ?? ""}`.trim();
  if (d.unit === "whole" || d.number == null) return UNIT[d.unit] ?? d.unit;
  return `${UNIT[d.unit] ?? d.unit} ${d.number}`;
}

export const UNIT_STATUS: Record<string, string> = {
  text: "original text layer",
  image_only: "scanned: no text layer",
  empty: "nothing on it",
  failed: "processing failed",
  encrypted: "encrypted: not decrypted",
  unreadable: "could not be read",
};

export const ISSUE_SHORT: Record<string, string> = {
  font_not_embedded: "font not embedded",
  text_undecodable: "text undecodable",
  content_unreadable: "content unreadable",
  filter_unsupported: "filter unsupported",
  malformed_xml: "malformed XML",
  xml_doctype_refused: "DOCTYPE refused",
  part_missing: "part missing",
  encrypted: "encrypted",
  inline_image: "inline image",
  units_truncated: "units truncated",
  limit_exceeded: "size limit",
};

export const FORMAT_NAME: Record<string, string> = {
  pdf: "PDF",
  docx: "Word document (DOCX)",
  xlsx: "Workbook (XLSX)",
  pptx: "Slides (PPTX)",
  office_encrypted: "Encrypted Office file",
};

/** The notes of a document row: its status, then each issue. */
export function documentFlags(r: ArtifactRow): string[] {
  const d = r.document;
  if (!d) return [];
  return [UNIT_STATUS[d.status] ?? d.status, ...(d.issues ?? []).filter((i) => !(d.status === "encrypted" && i === "encrypted")).map((i) => ISSUE_SHORT[i] ?? i)];
}
