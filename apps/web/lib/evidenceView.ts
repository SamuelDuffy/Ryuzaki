// The Case View's evidence selection, kept in the URL hash so it survives a reload:
//   #evidence?f=E1,E2&a=<account_ref>,...&from=2026-03-01&to=2026-03-02&m=E2.<parse_revision>.7
// Only exhibit ids, opaque account refs, UTC dates and a message ref go here: never a label or
// message text. Anything that doesn't match its pattern is dropped.
import type { MessageRef } from "./api/types";

export const EVIDENCE_TAB = "evidence";

/** A selected message without its case id or file hash (they come from the current snapshot). */
export type SelectedRef = { fileId: string; parseRevision: string; rowIndex: number };

export type EvidenceSelection = {
  fileIds: string[];
  accountRefs: string[];
  /** UTC calendar days, inclusive: "YYYY-MM-DD". */
  from: string;
  to: string;
  message: SelectedRef | null;
};

export const EMPTY_SELECTION: EvidenceSelection = { fileIds: [], accountRefs: [], from: "", to: "", message: null };

const FILE_ID = /^E[1-9][0-9]{0,3}$/;
const DIGEST = /^[0-9a-f]{32}$/;
const DAY = /^\d{4}-\d{2}-\d{2}$/;

const list = (v: string | null, ok: RegExp) =>
  [...new Set((v ?? "").split(",").filter((x) => ok.test(x)))].sort();

/** The tab and the selection in a location hash ("#evidence?..."); other hashes are the overview. */
export function parseHash(hash: string): { tab: "overview" | "evidence"; sel: EvidenceSelection } {
  const h = hash.replace(/^#/, "");
  const [tab = "", query = ""] = h.split("?", 2);
  if (tab !== EVIDENCE_TAB) return { tab: "overview", sel: EMPTY_SELECTION };
  const q = new URLSearchParams(query);
  const day = (k: string) => (DAY.test(q.get(k) ?? "") ? (q.get(k) as string) : "");
  const [mf = "", mr = "", mi = ""] = (q.get("m") ?? "").split(".");
  const message =
    FILE_ID.test(mf) && DIGEST.test(mr) && /^\d{1,7}$/.test(mi)
      ? { fileId: mf, parseRevision: mr, rowIndex: Number(mi) }
      : null;
  return {
    tab: "evidence",
    sel: {
      fileIds: list(q.get("f"), FILE_ID),
      accountRefs: list(q.get("a"), DIGEST),
      from: day("from"),
      to: day("to"),
      message,
    },
  };
}

export function selectionHash(sel: EvidenceSelection): string {
  const parts: string[] = [];
  if (sel.fileIds.length) parts.push(`f=${sel.fileIds.join(",")}`);
  if (sel.accountRefs.length) parts.push(`a=${sel.accountRefs.join(",")}`);
  if (sel.from) parts.push(`from=${sel.from}`);
  if (sel.to) parts.push(`to=${sel.to}`);
  if (sel.message) parts.push(`m=${sel.message.fileId}.${sel.message.parseRevision}.${sel.message.rowIndex}`);
  return `#${EVIDENCE_TAB}${parts.length ? `?${parts.join("&")}` : ""}`;
}

/** Inclusive UTC days as the API's half-open bounds. */
export function dayBounds(from: string, to: string): { start?: string; end?: string } {
  const out: { start?: string; end?: string } = {};
  if (from) out.start = `${from}T00:00:00Z`;
  if (to) {
    const d = new Date(`${to}T00:00:00Z`);
    d.setUTCDate(d.getUTCDate() + 1);
    out.end = d.toISOString().replace(".000Z", "Z");
  }
  return out;
}

export const sameRef = (a: SelectedRef | null, r: MessageRef) =>
  !!a && a.fileId === r.file_id && a.parseRevision === r.parse_revision && a.rowIndex === r.row_index;

export const refKey = (r: MessageRef) => `${r.file_id}.${r.parse_revision}.${r.row_index}`;
