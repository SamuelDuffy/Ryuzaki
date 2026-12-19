// The Evidence tab's selection: the case workspace's shared scope (lib/caseScope.ts) plus one
// message ref. The ref lives in the URL hash as `m=E2.<parse_revision>.7`: refs only, never a
// label or message text.
import type { MessageRef } from "./api/types";
import type { CaseParams, CaseScope } from "./caseScope";

/** A selected message without its case id or file hash (they come from the current snapshot). */
export type SelectedRef = { fileId: string; parseRevision: string; rowIndex: number };

export type EvidenceSelection = CaseScope & { message: SelectedRef | null };

export function parseRef(m: string | undefined): SelectedRef | null {
  const [fileId = "", parseRevision = "", row = ""] = (m ?? "").split(".");
  if (!/^E[1-9][0-9]{0,3}$/.test(fileId) || !/^[0-9a-f]{32}$/.test(parseRevision) || !/^\d{1,7}$/.test(row)) return null;
  return { fileId, parseRevision, rowIndex: Number(row) };
}

export const refParam = (m: SelectedRef | null) => (m ? `${m.fileId}.${m.parseRevision}.${m.rowIndex}` : undefined);

/** The `m` param of a full message ref (for "Open in Evidence" from any module). */
export const messageParam = (r: MessageRef): CaseParams => ({ m: `${r.file_id}.${r.parse_revision}.${r.row_index}` });

export const sameRef = (a: SelectedRef | null, r: MessageRef) =>
  !!a && a.fileId === r.file_id && a.parseRevision === r.parse_revision && a.rowIndex === r.row_index;

export const refKey = (r: MessageRef) => `${r.file_id}.${r.parse_revision}.${r.row_index}`;
