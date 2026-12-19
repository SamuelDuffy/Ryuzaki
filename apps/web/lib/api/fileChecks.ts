// file-triage: content type vs claimed type, and known-file hash sets, for every exhibit and
// attachment of a case (GET /v1/cases/{id}/file-checks), plus the case's imported hash sets.
// Metadata only. The hashes are imported into the local case and never sent anywhere else.
import { useEffect, useState } from "react";
import { request } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type FileChecksResponse = S["FileChecksResponse"];
export type FileCheckItem = S["FileCheckItem"];
export type FileTypeCheck = S["FileTypeCheck"];
export type HashSetInfo = S["HashSetInfo"];
export type HashSetMatch = S["HashSetMatch"];
export type HashSetDisposition = HashSetInfo["disposition"];
export type FileCheckFilter = "type_mismatch" | "hash_flagged" | "hide_known_good";

/** The URL key `fc` (sorted, comma-separated) and the artifacts route's `file_check` values. */
export const FILE_CHECK_FILTERS: { key: FileCheckFilter; name: string }[] = [
  { key: "type_mismatch", name: "Type mismatch" },
  { key: "hash_flagged", name: "Flag-set match" },
  { key: "hide_known_good", name: "Hide known good" },
];
export const DISPOSITION_NAME: Record<HashSetDisposition, string> = { known_good: "Known good", flag: "Flag" };

const path = (caseId: string, rest: string) => `/v1/cases/${encodeURIComponent(caseId)}${rest}`;

export const fileChecksApi = {
  get(caseId: string): Promise<FileChecksResponse> {
    return request("GET", path(caseId, "/file-checks"));
  },
  importSet(caseId: string, file: File, meta: { name: string; version: string; disposition: HashSetDisposition }): Promise<HashSetInfo> {
    const form = new FormData();
    form.append("file", file);
    form.append("name", meta.name);
    form.append("version", meta.version);
    form.append("disposition", meta.disposition);
    return request("POST", path(caseId, "/hash-sets"), form);
  },
  removeSet(caseId: string, setId: string): Promise<void> {
    return request("DELETE", path(caseId, `/hash-sets/${encodeURIComponent(setId)}`));
  },
};

// One read per case, workspace epoch and hash-set change, shared by the sidebar, the table column
// and the detail pane.
let version = 0;
const listeners = new Set<() => void>();
const inflight = new Map<string, Promise<FileChecksResponse>>();

/** After an import or a removal: every user of `useFileChecks` reads again. */
export function hashSetsChanged() {
  version += 1;
  inflight.clear();
  listeners.forEach((f) => f());
}

/** Subscribe to imports and removals of hash sets (returns the unsubscribe). */
export function onHashSetsChanged(fn: () => void): () => void {
  listeners.add(fn);
  return () => void listeners.delete(fn);
}

export type FileChecksState = { kind: "loading" } | { kind: "ready"; data: FileChecksResponse } | { kind: "error" };

export function useFileChecks(caseId: string, epoch: number): FileChecksState {
  const [state, setState] = useState<FileChecksState>({ kind: "loading" });
  const [v, setV] = useState(version);
  useEffect(() => {
    const f = () => setV(version);
    listeners.add(f);
    return () => void listeners.delete(f);
  }, []);
  useEffect(() => {
    let live = true;
    const key = `${caseId}:${epoch}:${v}`;
    let p = inflight.get(key);
    if (!p) {
      p = fileChecksApi.get(caseId);
      inflight.set(key, p);
      p.catch(() => inflight.delete(key));
    }
    p.then((data) => live && setState({ kind: "ready", data })).catch(() => live && setState({ kind: "error" }));
    return () => {
      live = false;
    };
  }, [caseId, epoch, v]);
  return state;
}

/** The checks of one table row: its exhibit, and for a message its linked attachments. */
export type RowChecks = { exhibit: FileCheckItem | null; attachments: FileCheckItem[] };

export function rowIndex(items: FileCheckItem[]): (fileId: string, message?: { parse_revision: string; row_index: number } | null) => RowChecks {
  const exhibits = new Map<string, FileCheckItem>();
  const byParent = new Map<string, FileCheckItem[]>();
  for (const it of items) {
    if (it.target === "exhibit") exhibits.set(it.file_id, it);
    const p = it.attachment?.parent;
    if (p) {
      const k = `${p.file_id}.${p.parse_revision}.${p.row_index}`;
      byParent.set(k, [...(byParent.get(k) ?? []), it]);
    }
  }
  return (fileId, message) => ({
    exhibit: exhibits.get(fileId) ?? null,
    attachments: message ? (byParent.get(`${fileId}.${message.parse_revision}.${message.row_index}`) ?? []) : [],
  });
}

const flagged = (it: FileCheckItem) => it.hash_matches.some((m) => m.disposition === "flag");
const knownGood = (it: FileCheckItem) => it.hash_matches.some((m) => m.disposition === "known_good");
export const isMismatch = (it: FileCheckItem) => it.file_type.status === "mismatch";
export { flagged as isFlagged, knownGood as isKnownGood };

/** One line for a table cell: what is wrong (or notable) about this file, briefly. */
export function itemSummary(it: FileCheckItem): string[] {
  const out: string[] = [];
  const ft = it.file_type;
  if (ft.status === "mismatch") out.push(`claims ${ft.claims.find((c) => c.consistent === false)?.value ?? "another type"}, content ${ft.detected_label ?? "unknown"}`);
  for (const m of it.hash_matches) out.push(`${m.disposition === "flag" ? "flag set" : "known good"}: ${m.name} ${m.version}`);
  return out;
}

export const TYPE_STATUS: Record<FileTypeCheck["status"], string> = {
  consistent: "Consistent",
  mismatch: "Mismatch",
  undetermined: "Content not identified",
  no_claim: "No recognised claim",
  not_read: "Bytes not read",
};
