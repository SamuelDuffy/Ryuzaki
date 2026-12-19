"use client";

// The evidence selection, always visible: exhibits, UTC days and accounts. Each choice is a
// toggle button (Tab / Space / Enter); "All" clears that filter.
import type { ReactNode } from "react";
import type { CaseFileOut } from "@/lib/api/types";
import type { EvidenceSelection } from "@/lib/evidenceView";
import v from "./caseView.module.css";
import e from "./evidence.module.css";

export type Account = { ref: string; label: string; fileId: string };

const toggle = (xs: string[], x: string) => (xs.includes(x) ? xs.filter((y) => y !== x) : [...xs, x].sort());

export function EvidenceFilters({
  files,
  sel,
  onSelect,
  accounts,
  badDates,
  add,
}: {
  files: CaseFileOut[];
  sel: EvidenceSelection;
  onSelect: (next: EvidenceSelection) => void;
  accounts: { list: Account[]; capped: boolean } | null;
  badDates: boolean;
  /** The "Add exhibit" control, at the end of the exhibits row. */
  add: ReactNode;
}) {
  return (
    <div className={e.filters}>
      <div className={e.filterRow} role="group" aria-label="Exhibits">
        <span className={e.filterName}>Exhibits</span>
        <button
          type="button"
          className={e.chip}
          aria-pressed={!sel.fileIds.length}
          onClick={() => onSelect({ ...sel, fileIds: [], accountRefs: [] })}
        >
          All
        </button>
        {files.map((f) => (
          <button
            key={f.file_id}
            type="button"
            className={e.chip}
            aria-pressed={sel.fileIds.includes(f.file_id)}
            title={f.filename}
            onClick={() => onSelect({ ...sel, fileIds: toggle(sel.fileIds, f.file_id), accountRefs: [] })}
          >
            <span className={v.ex}>{f.file_id}</span>
            <span className={e.chipText}>{f.filename}</span>
          </button>
        ))}
        {add}
      </div>
      <div className={e.filterRow} role="group" aria-label="Dates (UTC)">
        <span className={e.filterName}>Dates</span>
        <label className={e.date}>
          <span>From</span>
          <input type="date" value={sel.from} onChange={(x) => onSelect({ ...sel, from: x.target.value })} />
        </label>
        <label className={e.date}>
          <span>To</span>
          <input type="date" value={sel.to} onChange={(x) => onSelect({ ...sel, to: x.target.value })} />
        </label>
        <span className={e.utc}>UTC</span>
        {(sel.from || sel.to) && (
          <button type="button" className={e.clear} onClick={() => onSelect({ ...sel, from: "", to: "" })}>
            Clear dates
          </button>
        )}
        {badDates && (
          <span className={e.warn} role="alert">
            The start is after the end.
          </span>
        )}
      </div>
      <div className={e.filterRow} role="group" aria-label="Accounts">
        <span className={e.filterName}>Accounts</span>
        <button
          type="button"
          className={e.chip}
          aria-pressed={!sel.accountRefs.length}
          onClick={() => onSelect({ ...sel, accountRefs: [] })}
        >
          All
        </button>
        {(accounts?.list ?? []).map((a) => (
          <button
            key={a.ref}
            type="button"
            className={e.chip}
            aria-pressed={sel.accountRefs.includes(a.ref)}
            aria-label={`${a.label} in ${a.fileId}`}
            onClick={() => onSelect({ ...sel, accountRefs: toggle(sel.accountRefs, a.ref) })}
          >
            <span className={e.chipText}>{a.label}</span>
            <span className={e.chipEx}>{a.fileId}</span>
          </button>
        ))}
        {accounts?.capped && <span className={e.utc}>from the first 1,000 messages</span>}
      </div>
    </div>
  );
}
