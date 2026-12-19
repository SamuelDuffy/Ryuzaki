"use client";

// RP06: the selected message's thread, inside the Evidence detail. Messages in evidence order
// with their parent and replies, missing and ambiguous parents marked, recipients an email
// states and the attachments the source serializes, each row with a source pivot. Every link is
// a native id inside the message's own exhibit; nothing is matched by name or time, and the
// thread never crosses an exhibit. Metadata only: the text still opens only through "Open
// message".
import { useEffect, useRef, useState } from "react";
import { ApiError, errorText } from "@/lib/api/client";
import { contextApi, type AttachmentEntry, type CaseThreadResponse, type MessageRef, type ThreadItem, type ThreadPayload } from "@/lib/api/context";
import { fmtDateTime } from "@/lib/caseScope";
import { refParam, type SelectedRef } from "@/lib/evidenceView";
import c from "./context.module.css";
import { useWorkspace } from "./workspace";

type Load = { kind: "loading" } | { kind: "ready"; data: CaseThreadResponse } | { kind: "failed"; message: string };

const BASIS: Record<string, string> = {
  email_thread: "Email thread",
  reply_links: "Reply chain",
  single_message: "No linked replies",
};
const CONTENT: Record<string, string> = {
  in_source: "in the exhibit",
  referenced: "file named by the export, not in the exhibit",
  not_included: "not included in the export",
};

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
function size(n: number | null | undefined): string | null {
  if (n == null) return null;
  return n < 1024 ? `${n} bytes` : `${(n / 1024).toFixed(1)} KiB`;
}
const asSelected = (r: MessageRef): SelectedRef => ({
  fileId: r.file_id,
  parseRevision: r.parse_revision,
  rowIndex: r.row_index,
});

function timeOf(t: ThreadItem["timestamp"], tz: string): string {
  if (!t.utc) return t.reason === "unreadable" ? "time unreadable" : "no time";
  return `${fmtDateTime(t.utc, tz)}${t.status === "assumed" ? " (assumed)" : ""}`;
}

function usePivot(focus: SelectedRef) {
  const { go, accounts, loc } = useWorkspace();
  return {
    select: (r: MessageRef) => go({ merge: { m: refParam(asSelected(r)), x: undefined } }),
    /** RP03's source pivot: narrow to the exhibit, keep dates, kinds and that exhibit's accounts. */
    source: (fileId: string, r?: MessageRef) => {
      const keep = (accounts?.list ?? []).filter((x) => x.fileId === fileId).map((x) => x.ref);
      go({
        scope: {
          fileIds: [fileId],
          accountRefs: loc.scope.accountRefs.filter((a) => keep.includes(a)),
        },
        merge: { m: refParam(r ? asSelected(r) : focus), x: undefined },
      });
    },
  };
}

function Parent({ item, onSelect }: { item: ThreadItem; onSelect: (r: MessageRef) => void }) {
  const r = item.reply;
  if (!r) return <span className={c.sub}>no reply id</span>;
  if (r.status === "resolved" && r.target)
    return (
      <button type="button" className={c.link} onClick={() => onSelect(r.target as MessageRef)} data-parent-row={r.target.row_index}>
        Row {r.target.row_index}
      </button>
    );
  if (r.status === "ambiguous")
    return (
      <span data-state="ambiguous-parent">
        <span className={c.flag}>Parent ambiguous</span>
        <span className={c.sub}>
          {r.n_candidates} messages hold id {r.native_target_id}; not linked
        </span>
      </span>
    );
  return (
    <span data-state="missing-parent">
      <span className={c.flag}>Parent missing</span>
      <span className={c.sub}>
        id {r.native_target_id} is not in {item.ref.file_id}
      </span>
    </span>
  );
}

function Recipients({ item }: { item: ThreadItem }) {
  if (!item.recipients?.length) return null;
  const by = (f: string) =>
    (item.recipients ?? []).filter((x) => x.fields.includes(f as "To")).map((x) => (x.display_name ? `${x.display_name} <${x.address}>` : x.address));
  const parts = ["To", "Cc", "Bcc"].map((f) => [f, by(f)] as const).filter(([, list]) => list.length);
  return (
    <span className={c.sub} data-testid="thread-recipients">
      {parts.map(([f, list]) => `${f}: ${list.join(", ")}`).join(" · ")}
      {item.n_unreadable_recipients > 0 && ` · ${plural(item.n_unreadable_recipients, "unreadable entry", "unreadable entries")}`}
    </span>
  );
}

function AttachmentRow({ a, onSource }: { a: AttachmentEntry; onSource: () => void }) {
  const facts = [a.media_type ?? "type not stated", size(a.n_bytes), CONTENT[a.content] ?? a.content].filter(Boolean).join(" · ");
  const why = {
    linked: `parent id ${a.parent_native_id}`,
    parent_ambiguous: `${a.n_candidates} messages hold parent id ${a.parent_native_id}; not linked`,
    parent_not_imported: `parent ${a.parent_native_id} is not an imported message`,
    parent_id_absent: "the parent record has no native id",
  }[a.link];
  return (
    <tr className={c.att} data-testid="thread-attachment" data-link={a.link}>
      <td>
        <span className={c.attName}>Attachment · {a.filename ?? "unnamed"}</span>
        <span className={c.sub}>{facts}</span>
        {a.sha256 && <span className={c.sub}>SHA-256 {a.sha256.slice(0, 16)}…</span>}
      </td>
      <td>
        <span className={a.link === "linked" ? c.sub : c.flag}>{a.link === "linked" ? "Linked by" : "Not linked"}</span>
        <span className={c.sub}>
          {why} · source item {a.source_item}
        </span>
      </td>
      <td>
        <button
          type="button"
          className={c.link}
          onClick={onSource}
          aria-label={a.parent ? `Show the parent of ${a.filename ?? "the attachment"} in source` : `Show the exhibit of ${a.filename ?? "the attachment"}`}
        >
          {a.parent ? "Source" : "Exhibit"}
        </button>
      </td>
    </tr>
  );
}

function MessageRow({ item, tz, onSelect, onSource }: { item: ThreadItem; tz: string; onSelect: (r: MessageRef) => void; onSource: () => void }) {
  return (
    <tr className={item.selected ? c.current : undefined} data-testid="thread-message" data-row={item.ref.row_index} aria-current={item.selected || undefined}>
      <td style={{ paddingLeft: `${Math.min(item.depth, 6) * 10}px` }}>
        <span className={c.who}>{item.account_label}</span>
        <span className={c.sub}>{timeOf(item.timestamp, tz)}</span>
        <span className={c.sub}>
          Row {item.ref.row_index}
          {item.native_message_id && ` · id ${item.native_message_id}`}
        </span>
        {item.native_id_status === "duplicate" && (
          <span className={c.flag} data-state="duplicate-id">
            Native id held by more than one message
          </span>
        )}
        <Recipients item={item} />
        {item.children.length > 0 && (
          <span className={c.sub}>
            Replies:{" "}
            {item.children.map((r, i) => (
              <span key={r.row_index}>
                {i > 0 && ", "}
                <button type="button" className={c.link} onClick={() => onSelect(r)} data-child-row={r.row_index}>
                  row {r.row_index}
                </button>
              </span>
            ))}
          </span>
        )}
      </td>
      <td>
        <Parent item={item} onSelect={onSelect} />
      </td>
      <td>
        <span className={c.actions}>
          {item.selected ? (
            <span className={c.sub}>Selected</span>
          ) : (
            <button type="button" className={c.link} onClick={() => onSelect(item.ref)} aria-label={`Select row ${item.ref.row_index}`}>
              Select
            </button>
          )}
          <button type="button" className={c.link} onClick={onSource} aria-label={`Show row ${item.ref.row_index} in source`}>
            Source
          </button>
        </span>
      </td>
    </tr>
  );
}

function ThreadTable({ p, fileId, tz, pivot }: { p: ThreadPayload; fileId: string; tz: string; pivot: ReturnType<typeof usePivot> }) {
  return (
    <>
      <table className={c.table} aria-label="Thread">
        <colgroup>
          <col className={c.colWho} />
          <col className={c.colParent} />
          <col className={c.colGo} />
        </colgroup>
        <thead>
          <tr>
            <th scope="col">Message</th>
            <th scope="col">Parent</th>
            <th scope="col">
              <span className={c.sub}>Go to</span>
            </th>
          </tr>
        </thead>
        <tbody>
          {p.items.flatMap((item) => [
            <MessageRow key={`m${item.ref.row_index}`} item={item} tz={tz} onSelect={pivot.select} onSource={() => pivot.source(item.ref.file_id, item.ref)} />,
            ...item.attachments.map((a) => <AttachmentRow key={a.attachment_id} a={a} onSource={() => pivot.source(a.file_id, a.parent ?? undefined)} />),
          ])}
          {p.unlinked_attachments.map((a) => (
            <AttachmentRow key={a.attachment_id} a={a} onSource={() => pivot.source(a.file_id)} />
          ))}
        </tbody>
      </table>
      {p.n_items > p.items.length && (
        <p className={c.note}>
          Showing {p.items.length} of {p.n_items} messages around the selected one.
        </p>
      )}
      <p className={c.note}>
        Linked only by native ids inside {fileId}; nothing is matched by name or time.
        {p.support.attachments === "unsupported_by_reader" && " This export format’s attachments are not read."}
        {p.unsupported_fields.length > 0 && ` Not read here: ${p.unsupported_fields.map((u) => `${u.name} (${u.n_records})`).join(", ")}.`}
      </p>
    </>
  );
}

export function ThreadSection({ caseId, message, tz }: { caseId: string; message: SelectedRef; tz: string }) {
  const { manifest, epoch } = useWorkspace();
  const pivot = usePivot(message);
  const [state, setState] = useState<Load>({ kind: "loading" });
  const seq = useRef(0);
  const snapshot = manifest?.snapshot;
  const src = snapshot?.sources.find((s) => s.file_id === message.fileId && s.parse_revision === message.parseRevision);
  const key = src && snapshot ? `${snapshot.snapshot_id}|${refParam(message)}` : null;

  useEffect(() => {
    if (!key || !src || !snapshot) return;
    const id = ++seq.current;
    setState({ kind: "loading" });
    const ref: MessageRef = {
      case_id: caseId,
      file_id: message.fileId,
      file_sha256: src.file_sha256,
      parse_revision: message.parseRevision,
      row_index: message.rowIndex,
    };
    contextApi
      .thread(caseId, ref, snapshot.snapshot_id)
      .then((data) => id === seq.current && setState({ kind: "ready", data }))
      .catch((err: unknown) => {
        if (id !== seq.current) return;
        const stale = err instanceof ApiError && err.code === "snapshot_changed";
        setState({
          kind: "failed",
          message: stale ? "The exhibits changed: reopen the evidence to read the thread." : errorText(err, "The thread could not be read."),
        });
      });
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the key names the ref and snapshot
  }, [key, caseId, epoch]);

  if (!key) return null;
  const p = state.kind === "ready" ? state.data.result.payload : null;
  return (
    <section className={c.thread} aria-labelledby="thread-h" data-testid="thread">
      <div className={c.head}>
        <h3 id="thread-h">Thread</h3>
        {p && (
          <span className={c.meta} data-testid="thread-meta">
            {BASIS[p.basis] ?? p.basis} · {plural(p.n_items, "message")} · {message.fileId} only
            {p.n_missing_parents > 0 && ` · ${plural(p.n_missing_parents, "missing parent")}`}
            {p.n_ambiguous_parents > 0 && ` · ${plural(p.n_ambiguous_parents, "ambiguous parent")}`}
          </span>
        )}
      </div>
      {state.kind === "loading" && <p className={c.state}>Reading the thread…</p>}
      {state.kind === "failed" && (
        <p className={c.state} role="alert">
          {state.message}
        </p>
      )}
      {p && <ThreadTable p={p} fileId={message.fileId} tz={tz} pivot={pivot} />}
    </section>
  );
}
