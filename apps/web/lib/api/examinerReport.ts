// FF12: the unified examiner report. Issuing builds one retained, verified ZIP (report.json,
// printable report.html, citations.json and the RP09 exhibit package of the cited records) and
// records it; the list is the immutable export record; reopening re-checks the kept bytes
// against the hash the case history recorded and resolves every citation again; a download is
// the exact retained bytes (recorded). The case's retention policy may ask for an
// acknowledgement first.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type ExaminerReportRequest = S["ExaminerReportRequest"];
export type ExaminerReportRecord = S["ExaminerReportRecord"];
export type ExaminerReportIssued = S["ExaminerReportIssued"];
export type ExaminerReportReopened = S["ExaminerReportReopened"];
export type ExaminerReportDocument = S["ExaminerReportDocument"];
export type ExaminerReportPlan = S["ExaminerReportPlan"];
export type ReportPlanRecord = S["ReportPlanRecord"];

const path = (caseId: string, rest = "") => `/v1/cases/${encodeURIComponent(caseId)}/examiner-reports${rest}`;
const ack = (yes: boolean) => (yes ? "retention_ack=true" : "");

export const examinerReportApi = {
  /** The cited records of the selected findings, resolved now, with what can be included. */
  plan(caseId: string, findingIds: string[]): Promise<ExaminerReportPlan> {
    return request("POST", path(caseId, "/plan"), { finding_ids: findingIds });
  },
  issue(caseId: string, body: ExaminerReportRequest, retentionAck = false): Promise<ExaminerReportIssued> {
    return request("POST", path(caseId, retentionAck ? `?${ack(true)}` : ""), body);
  },
  list(caseId: string): Promise<S["ExaminerReportList"]> {
    return request("GET", path(caseId));
  },
  reopen(caseId: string, reportId: string): Promise<ExaminerReportReopened> {
    return request("GET", path(caseId, `/${reportId}`));
  },
  /** The exact retained bytes: the ZIP, or the printable page inside it. */
  download(caseId: string, reportId: string, part: "zip" | "html" = "zip", retentionAck = false): Promise<Blob> {
    const q = [`part=${part}`, ack(retentionAck)].filter(Boolean).join("&");
    return request("GET", path(caseId, `/${reportId}/download?${q}`), undefined, true);
  },
};

/** SHA-256 of a blob, hex (the browser's own digest of what it saved). */
export async function blobSha256(blob: Blob): Promise<string> {
  const d = await crypto.subtle.digest("SHA-256", await blob.arrayBuffer());
  return [...new Uint8Array(d)].map((b) => b.toString(16).padStart(2, "0")).join("");
}
