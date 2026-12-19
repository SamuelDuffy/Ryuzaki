// BT07 (experimental): the two-parser comparison of one SMS-backup XML exhibit. Metadata only:
// free text and identifiers arrive as a digest and a length, never as text.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type CaseParserCompare = S["CaseParserCompareResponse"];
export type ParserComparePayload = S["ParserComparePayload"];
export type ParserFinding = S["Finding"];
export type ParserSummary = S["ParserSummary"];
export type FieldView = S["FieldView"];
export type FindingKind = ParserFinding["kind"];

export const parserCompareApi = {
  run(caseId: string, fileId: string, snapshotId?: string): Promise<CaseParserCompare> {
    return request(
      "POST",
      `/v1/cases/${encodeURIComponent(caseId)}/exhibits/${encodeURIComponent(fileId)}/parser-compare`,
      snapshotId ? { snapshot_id: snapshotId } : {},
    );
  },
};
