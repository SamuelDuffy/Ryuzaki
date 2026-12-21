// FF11: verified portable case backups (made per case, kept in the case) and restore from one
// into this store (received, checked, then restored all or nothing).
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type CaseBackups = S["CaseBackupsOut"];
export type BackupRecord = S["BackupRecordOut"];
export type BackupCreated = S["CaseBackupCreated"];
export type BackupRequest = S["CaseBackupRequest"];
export type BackupReason = BackupRequest["reason"];
export type BackupRole = BackupRequest["actor_role"];
export type BackupCheck = S["BackupCheck"];
export type BackupUpload = S["BackupUploadOut"];
export type BackupRestore = S["BackupRestoreOut"];
export type BackupsQueue = S["BackupsQueueResponse"];
export type BackupsRow = S["BackupsQueueRow"];
export type PriorTrail = S["PriorTrailOut"];
export type RefusalCode = NonNullable<BackupCheck["code"]>;

const c = (caseId: string) => `/v1/cases/${encodeURIComponent(caseId)}/backups`;

export const backupApi = {
  queue: (): Promise<BackupsQueue> => request("GET", "/v1/lab/backups"),
  get: (caseId: string): Promise<CaseBackups> => request("GET", c(caseId)),
  create: (caseId: string, body: BackupRequest): Promise<BackupCreated> => request("POST", c(caseId), body),
  download: (caseId: string, backupId: string): Promise<Blob> =>
    request("GET", `${c(caseId)}/${encodeURIComponent(backupId)}/content`, undefined, true),
  upload(file: File): Promise<BackupUpload> {
    const form = new FormData();
    form.append("file", file);
    return request("POST", "/v1/lab/backups/uploads", form);
  },
  discard: (uploadId: string): Promise<void> => request("DELETE", `/v1/lab/backups/uploads/${encodeURIComponent(uploadId)}`),
  restore: (uploadId: string, body: S["BackupRestoreRequest"]): Promise<BackupRestore> =>
    request("POST", `/v1/lab/backups/uploads/${encodeURIComponent(uploadId)}/restore`, body),
};

export const REASON_LABEL: Record<BackupReason, string> = {
  routine: "Routine backup",
  before_transfer: "Before transfer to another machine",
  before_migration: "Before a storage migration",
  court_disclosure: "Court disclosure",
  other: "Other",
};

export const REFUSAL_LABEL: Record<RefusalCode, string> = {
  altered: "Altered",
  incomplete: "Incomplete",
  moved_prefix: "Moved or renamed contents",
  duplicate_id: "Duplicate id",
  unsupported_version: "Unsupported version",
  out_of_policy: "Outside this store's policy",
  not_recorded: "Not the recorded manifest",
};

export const CHECK_LABEL: Record<string, string> = {
  paths: "Archive and paths",
  checksums: "SHA256SUMS",
  manifest: "Manifest",
  version: "Backup version",
  files: "Case files",
  identity: "Case and exhibit ids",
  trail: "Audit entries",
  recorded: "Recorded manifest hash",
  prerequisites: "Prerequisites",
  policy: "This store's policy",
  case_id: "Case id in this store",
  staged: "Files written",
  evidence_refs: "Evidence references",
  records: "Findings, review and notes",
  chains: "Custody and lifecycle logs",
  audit_continuity: "Audit continuity",
};
