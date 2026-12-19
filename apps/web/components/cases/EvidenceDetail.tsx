"use client";

// The selected message: its metadata, then its text only after "Open message" (audited by the
// API before it answers). The text is held by the panel's state for this selection only.
import type { ReactNode } from "react";
import type { CaseFileOut, EvidenceEvent, EvidenceMessageView } from "@/lib/api/types";
import type { SelectedRef } from "@/lib/evidenceView";
import v from "./caseView.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import { EXCLUDED, REPLY, timeBasis, timeText } from "./evidenceText";
import { MarkedText, type TextMark } from "./MarkedText";

export type Opened =
  | { key: string; status: "loading" }
  | { key: string; status: "shown"; view: EvidenceMessageView }
  | { key: string; status: "failed"; message: string };

function replyText(ev: EvidenceEvent): string {
  const r = ev.reply;
  if (!r) return "";
  return r.status === "resolved" && r.target ? `to row ${r.target.row_index} in ${r.target.file_id}` : (REPLY[r.status] ?? r.status);
}

function EventMeta({ ev, tz }: { ev: EvidenceEvent; tz: string }) {
  return (
    <>
      <dt>Account</dt>
      <dd>{ev.account_label}</dd>
      <dt>Time</dt>
      <dd>
        {timeText(ev, tz)}
        <span className={e.sub}>{timeBasis(ev)}</span>
      </dd>
      {ev.native_conversation_id && (
        <>
          <dt>Conversation</dt>
          <dd>{ev.native_conversation_id}</dd>
        </>
      )}
      {ev.reply && (
        <>
          <dt>Reply</dt>
          <dd>{replyText(ev)}</dd>
        </>
      )}
      <dt>Scoring</dt>
      <dd>
        {ev.text.eligible
          ? "eligible"
          : `excluded (${EXCLUDED[ev.text.exclusion_reason ?? ""] ?? ev.text.exclusion_reason ?? "reason not recorded"})`}
      </dd>
    </>
  );
}

export function EvidenceDetail({
  files,
  tz,
  message,
  event,
  opened,
  onOpen,
  footer,
  onFindMatches,
  marks,
}: {
  files: CaseFileOut[];
  tz: string;
  message: SelectedRef | null;
  event: EvidenceEvent | null;
  opened: Opened | null;
  onOpen: () => void;
  /** Below the message (RP03: the source pivot). */
  footer?: ReactNode;
  /** "Find matches for this message": the Reuse search anchored on it (refs only). */
  onFindMatches?: () => void;
  /** Optional 11: mention spans to highlight in the opened text (UTF-16, this view only). */
  marks?: TextMark[];
}) {
  if (!message)
    return (
      <aside className={e.detail} aria-label="Selected message" data-testid="evidence-detail">
        <p className={e.hint}>Choose a message. Arrow keys move, Enter opens it.</p>
      </aside>
    );
  const ev = event ?? (opened?.status === "shown" ? opened.view.event : null);
  return (
    <aside className={e.detail} aria-label="Selected message" data-testid="evidence-detail">
      <dl className={e.meta}>
        <dt>Exhibit</dt>
        <dd>
          <span className={v.ex}>{message.fileId}</span> {files.find((f) => f.file_id === message.fileId)?.filename}
        </dd>
        {ev && <EventMeta ev={ev} tz={tz} />}
        <dt>Row</dt>
        <dd>{message.rowIndex}</dd>
      </dl>
      {opened?.status === "shown" ? (
        <div className={e.text} data-testid="evidence-text">
          <p>{marks?.length ? <MarkedText text={opened.view.text} marks={marks} /> : opened.view.text}</p>
          <span className={e.sub}>
            As parsed{opened.view.truncated ? ", cut to 4,000 characters" : ""}. Recorded in the case history.
          </span>
        </div>
      ) : (
        <div className={e.openRow}>
          <button type="button" className={e.action} onClick={onOpen} disabled={opened?.status === "loading"}>
            {opened?.status === "loading" ? "Opening…" : "Open message"}
          </button>
          <span className={e.sub}>Opening is recorded in the case history.</span>
        </div>
      )}
      {opened?.status === "failed" && (
        <p className={e.warn} role="alert">
          {opened.message}
        </p>
      )}
      {onFindMatches && (
        <div className={e.openRow}>
          <button type="button" className={m.link} onClick={onFindMatches}>
            Find matches for this message
          </button>
          <span className={e.sub}>Reuse search for this message across the scope. Algorithmic candidate.</span>
        </div>
      )}
      {footer}
    </aside>
  );
}
