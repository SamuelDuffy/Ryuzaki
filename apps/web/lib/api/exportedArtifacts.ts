// Gap 6 (experimental): read-only parsing of an exported plist, registry hive or $MFT exhibit.
// The parse lists structure, offsets, typed non-text values and time bases; text and data values
// are withheld. The byte view (audited by the API before it returns) shows the stored bytes and
// the chosen entry's decoded value.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type CaseExportedArtifact = S["CaseExportedArtifactResponse"];
export type ExportedArtifactPayload = S["ExportedArtifactPayload"];
export type ParsedEntry = S["ParsedEntry"];
export type ParseIssue = S["ParseIssue"];
export type ArtifactTimeField = S["TimeField"];
export type ArtifactRawField = S["RawField"];
export type ExportedArtifactBytes = S["ExportedArtifactBytes"];

export type BytesWant = { entry: number } | { error: number } | { offset: number };

const base = (caseId: string, fileId: string) =>
  `/v1/cases/${encodeURIComponent(caseId)}/exhibits/${encodeURIComponent(fileId)}`;

export const exportedArtifactsApi = {
  parse(caseId: string, fileId: string): Promise<CaseExportedArtifact> {
    return request("POST", `${base(caseId, fileId)}/artifact-parse`, {});
  },
  bytes(caseId: string, fileId: string, want: BytesWant): Promise<ExportedArtifactBytes> {
    return request("POST", `${base(caseId, fileId)}/artifact-bytes`, want);
  },
};
