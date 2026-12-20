// LE01 custody log, LE03 legal holds, purge and restore, LE04 jobs view. Role labels are
// recorded, not authenticated (single-user tool).
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type CustodyLog = S["CustodyLogOut"];
export type CustodyItemOut = S["CustodyItemOut"];
export type CustodyEvent = S["CustodyEvent"];
export type CustodyItemState = S["CustodyItemState"];
export type CustodyQueue = S["CustodyQueueResponse"];
export type CustodyQueueRow = S["CustodyQueueRow"];
export type CustodyRegister = S["CustodyRegister"];
export type CustodyTransfer = S["CustodyTransfer"];
export type CustodyReceipt = S["CustodyReceipt"];
export type CustodyCorrection = S["CustodyCorrection"];
export type CustodyReason = CustodyTransfer["reason"];
export type ItemCondition = CustodyTransfer["condition"];
export type CustodyItemKind = CustodyRegister["item_kind"];
export type CustodyRole = CustodyTransfer["actor_role"];
export type CustodyStatus = CustodyItemState["status"];
export type Lifecycle = S["LifecycleOut"];
export type LegalHold = S["LegalHold"];
export type HoldBasis = S["HoldPlace"]["basis"];
export type ReleaseReason = S["HoldRelease"]["release_reason"];
export type LifecycleRole = S["HoldPlace"]["actor_role"];
export type PurgeScope = S["PurgeScopeOut"];
export type PurgeReason = S["PurgeRequest"]["purge_reason"];
export type PurgedCase = S["PurgedCaseOut"];
export type HoldsQueue = S["HoldsQueueResponse"];
export type HoldsRow = S["HoldsQueueRow"];
export type Jobs = S["JobsResponse"];
export type JobRow = S["JobRow"];

const c = (caseId: string) => `/v1/cases/${encodeURIComponent(caseId)}`;
const item = (caseId: string, itemId: string) =>
  `${c(caseId)}/custody/items/${encodeURIComponent(itemId)}`;

export const custodyApi = {
  queue: (): Promise<CustodyQueue> => request("GET", "/v1/lab/custody"),
  log: (caseId: string, exhibit?: string): Promise<CustodyLog> =>
    request(
      "GET",
      `${c(caseId)}/custody${exhibit ? `?exhibit=${encodeURIComponent(exhibit)}` : ""}`,
    ),
  register: (caseId: string, body: CustodyRegister): Promise<CustodyLog> =>
    request("POST", `${c(caseId)}/custody/items`, body),
  transfer: (
    caseId: string,
    itemId: string,
    body: CustodyTransfer,
  ): Promise<CustodyLog> =>
    request("POST", `${item(caseId, itemId)}/transfers`, body),
  receive: (
    caseId: string,
    itemId: string,
    body: CustodyReceipt,
  ): Promise<CustodyLog> =>
    request("POST", `${item(caseId, itemId)}/receipts`, body),
  correct: (
    caseId: string,
    itemId: string,
    body: CustodyCorrection,
  ): Promise<CustodyLog> =>
    request("POST", `${item(caseId, itemId)}/corrections`, body),
};

export const lifecycleApi = {
  queue: (): Promise<HoldsQueue> => request("GET", "/v1/lab/holds"),
  holds: (caseId: string): Promise<Lifecycle> =>
    request("GET", `${c(caseId)}/holds`),
  place: (caseId: string, body: S["HoldPlace"]): Promise<Lifecycle> =>
    request("POST", `${c(caseId)}/holds`, body),
  release: (
    caseId: string,
    holdId: string,
    body: S["HoldRelease"],
  ): Promise<Lifecycle> =>
    request(
      "POST",
      `${c(caseId)}/holds/${encodeURIComponent(holdId)}/release`,
      body,
    ),
  scope: (caseId: string): Promise<PurgeScope> =>
    request("GET", `${c(caseId)}/purge-scope`),
  purge: (caseId: string, body: S["PurgeRequest"]): Promise<PurgedCase> =>
    request("POST", `${c(caseId)}/purge`, body),
  restore: (
    caseId: string,
    body: S["PurgedCaseAction"],
  ): Promise<S["RestoreOut"]> =>
    request(
      "POST",
      `/v1/lab/purged/${encodeURIComponent(caseId)}/restore`,
      body,
    ),
  destroy: (caseId: string, body: S["PurgedCaseAction"]): Promise<void> =>
    request(
      "POST",
      `/v1/lab/purged/${encodeURIComponent(caseId)}/destroy`,
      body,
    ),
};

export const jobsApi = {
  list: (): Promise<Jobs> => request("GET", "/v1/lab/jobs"),
};

export const STATUS_LABEL: Record<CustodyStatus, string> = {
  in_custody: "In custody",
  awaiting_receipt: "Awaiting receipt",
  returned: "Returned",
};
export const REASON_LABEL: Record<CustodyReason, string> = {
  intake: "Intake",
  examination: "Examination",
  storage: "Storage",
  return: "Return",
  court: "Court",
  other: "Other",
};
export const CONDITION_LABEL: Record<ItemCondition, string> = {
  sealed_intact: "Sealed, seal intact",
  seal_broken: "Seal broken",
  unsealed: "Unsealed",
  damaged: "Damaged",
  not_recorded: "Not recorded",
};
export const KIND_LABEL: Record<CustodyItemKind, string> = {
  device: "Device",
  storage_media: "Storage media",
  document: "Document",
  other: "Other",
};
export const EVENT_LABEL: Record<CustodyEvent["kind"], string> = {
  registered: "Registered",
  transferred: "Transferred",
  received: "Receipt",
  relinked: "Links changed",
  corrected: "Correction",
};
export const BASIS_LABEL: Record<HoldBasis, string> = {
  litigation: "Litigation",
  court_order: "Court order",
  investigation: "Investigation",
  regulatory: "Regulatory",
  other: "Other",
};
export const RELEASE_LABEL: Record<ReleaseReason, string> = {
  proceedings_concluded: "Proceedings concluded",
  order_lifted: "Order lifted",
  placed_in_error: "Placed in error",
  other: "Other",
};
export const PURGE_LABEL: Record<PurgeReason, string> = {
  retention_ended: "Retention period ended",
  request_withdrawn: "Request withdrawn",
  duplicate_case: "Duplicate case",
  created_in_error: "Created in error",
  other: "Other",
};
export const AREA_LABEL: Record<PurgeScope["areas"][number]["area"], string> = {
  originals: "Original exhibits",
  derivatives: "Derivatives and previews",
  indexes: "Search indexes",
  intake_staging: "Intake staging",
  lab_records: "Lab records (requests, custody, holds)",
  case_records: "Case records (metadata, review, notes)",
};

export function bytesText(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1048576).toFixed(1)} MB`;
}
