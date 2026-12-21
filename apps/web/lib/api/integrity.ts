// FF13 integrity: case and deployment log verification. A report is canonical JSON with its own
// report_sha256; a saved report given back as `anchor` shows whether entries were removed since.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type IntegrityReport = S["IntegrityReport"];
export type LogCheck = S["LogCheck"];
export type AnchorCheck = S["AnchorCheck"];
export type Originals = S["Originals"];

const base = (caseId?: string) => (caseId ? `/v1/cases/${encodeURIComponent(caseId)}/integrity` : "/v1/integrity");

export const integrityApi = {
  /** Read only: nothing is recorded. */
  read: (caseId?: string): Promise<IntegrityReport> => request("GET", base(caseId)),
  /** Compared with a saved report (optional); recorded as integrity_checked. */
  check: (caseId: string | undefined, anchor: unknown | null): Promise<IntegrityReport> => request("POST", `${base(caseId)}/check`, { anchor }),
  /** The portable package (ZIP: report.json, the logs as stored, VERIFY.txt); recorded. */
  package: (caseId: string | undefined, anchor: unknown | null): Promise<Blob> => request("POST", `${base(caseId)}/package`, { anchor }, true),
};
