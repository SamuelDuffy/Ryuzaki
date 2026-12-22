// M1: the import check (metadata only) and the original source jump (audited: the API records
// the view before it returns the stored lines). Contract: ryuzaki_core.schemas.import_check.
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type CaseImportCheck = S["CaseImportCheck"];
export type ExhibitImportCheck = S["ExhibitImportCheck"];
export type ImportIssue = S["ImportIssue"];
export type PendingIntakeItem = S["PendingIntakeItem"];
export type ImportSourceView = S["ImportSourceView"];
export type ImportSourceRequest = S["ImportSourceRequest"];

const base = (caseId: string) => `/v1/cases/${encodeURIComponent(caseId)}/import-check`;

export const importCheckApi = {
  check(caseId: string): Promise<CaseImportCheck> {
    return request("GET", base(caseId));
  },
  source(caseId: string, body: ImportSourceRequest): Promise<ImportSourceView> {
    return request("POST", `${base(caseId)}/source`, body);
  },
};
