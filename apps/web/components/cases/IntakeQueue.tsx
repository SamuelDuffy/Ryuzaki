"use client";

// RP02: the intake queue behind "+ Add exhibit". Each chosen file is one row: its type (from
// the magic bytes), digest prefix, state and reason, with Retry / Cancel where they apply. The
// queue lives on the server (it survives a reload or an API restart): a file the server still
// needs and this tab no longer holds asks to be chosen again, and only that file.
// FF05: a large file goes in chunks with its progress on the row; a cut-off upload is resumed
// from the server's durable offset, and an archive waits for the examiner's choice (it is kept
// whole: nothing is extracted).
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { api, errorText } from "@/lib/api/client";
import { intakeApi, type IntakeBatch, type IntakeItem, type IntakeRetry } from "@/lib/api/intake";
import { bytesText } from "@/lib/api/settings";
import type { FieldMapping, FileStructure, MappingSource } from "@/lib/api/types";
import { FieldMappingPanel } from "@/components/workspace/FieldMappingPanel";
import e from "./evidence.module.css";
import q from "./intake.module.css";

const WORKING = new Set(["receiving", "stored", "probing", "ready", "committing"]);
const PRE_COMMIT = new Set([
  "pending_upload",
  "receiving",
  "partial",
  "stored",
  "probing",
  "needs_mapping",
  "needs_declaration",
  "needs_label",
  "needs_confirmation",
  "ready",
  "failed",
  "duplicate",
]);
const FAIL: Record<string, string> = {
  too_large: "too large",
  digest_mismatch: "digest mismatch",
  unreadable: "unreadable",
  not_utf8: "not UTF-8",
  invalid_json: "invalid JSON",
  type_mismatch_refused: "type refused",
  label_unavailable: "no label free",
  case_full: "case full",
  disk_full: "disk full",
};
const STATE: Record<string, string> = {
  pending_upload: "waiting for the file",
  receiving: "receiving",
  stored: "received",
  probing: "reading",
  needs_mapping: "needs a field mapping",
  needs_declaration: "needs a declaration",
  needs_label: "label taken",
  needs_confirmation: "archive: choose how to add it",
  ready: "ready",
  committing: "adding",
  cancelled: "cancelled",
};
const DETECTED: Record<string, string> = { png: "PNG", jpeg: "JPEG", pdf: "PDF", text: "Text", binary: "Binary" };
const READER: Record<string, string> = { image_png: "Image (PNG)", device_log_csv: "Device log", mp4_timing: "Video (MP4)", mapped: "Records", email: "Email" };
const UNREAD_AFTER = new Set(["unreadable", "invalid_json", "not_utf8", "type_mismatch_refused"]);
const CLOSED_BATCH = new Set(["cancelled", "abandoned"]);

const key = (batchId: string, itemId: string) => `${batchId}/${itemId}`;

function typeOf(i: IntakeItem): string {
  const detected = i.detected_type ? DETECTED[i.detected_type] : null;
  if (i.reader === "unsupported") return detected ? `Unread (${detected})` : "Unread";
  if (i.reader) return READER[i.reader] ?? `Chat (${i.reader})`;
  return detected ?? "—";
}

function progressOf(i: IntakeItem): string | null {
  if (i.state === "receiving" && i.size > 0) return `receiving ${bytesText(i.received_bytes)} of ${bytesText(i.size)}`;
  if (i.state === "partial") return `paused at ${bytesText(i.received_bytes)} of ${bytesText(i.size)}`;
  return null;
}

export function stateOf(i: IntakeItem): string {
  const progress = progressOf(i);
  if (progress) return progress;
  if (i.state === "failed") return `failed: ${FAIL[i.failure_code ?? ""] ?? "error"}`;
  if (i.state === "duplicate") return `duplicate of ${i.duplicate_of ?? "another file"}`;
  if (i.state === "committed") return `added as ${i.file_id ?? "an exhibit"}`;
  return STATE[i.state] ?? i.state;
}

function reasonOf(i: IntakeItem): string {
  const out: string[] = [];
  const names = i.name_collision ?? [];
  if (names.length) out.push(`name collision with ${names.join(", ")}`);
  if (i.type_mismatch) out.push("name disagrees with content");
  if (i.reader === "unsupported" && (i.state === "committed" || i.state === "ready")) out.push(UNREAD[i.unread_reason ?? ""] ?? "kept unread");
  if (i.state === "needs_confirmation") out.push(nestedText(i));
  if (i.state === "failed" && i.failure_code === "disk_full") out.push("free disk space, then retry");
  return out.join("; ");
}

const UNREAD: Record<string, string> = {
  over_reader_limit: "kept whole and unread (larger than the readers take)",
  nested_not_extracted: "archive kept whole, not extracted",
};

/** What extracting an archive would involve, from its directory (nothing was extracted). */
export function nestedText(i: IntakeItem): string {
  const n = i.nested;
  const kind = (n?.container ?? i.container ?? "archive").toUpperCase();
  if (!n?.estimated) return `${kind} archive; its contents could not be listed`;
  const parts = [`${kind} archive, ${n.n_members ?? 0} members`];
  if (n.n_encrypted) parts.push(`${n.n_encrypted} encrypted`);
  if (n.n_nested_archives) parts.push(`${n.n_nested_archives} nested archives`);
  if (n.expanded_bytes != null) parts.push(`${bytesText(n.expanded_bytes)} if extracted`);
  return `${parts.join(", ")}; member extraction is not available`;
}

function added(batches: IntakeBatch[]): number {
  return batches.reduce((n, b) => n + b.items.filter((i) => i.state === "committed").length, 0);
}

function batchStatus(b: IntakeBatch): string {
  if (b.state === "cancelled") return "cancelled";
  if (b.state === "abandoned") return "abandoned after a day idle";
  return `${b.items.filter((i) => i.state === "committed").length} of ${b.items.length} added`;
}

/** What the row's buttons do (each reads the batch back from the server). */
type Handlers = {
  choose: (b: string, i: string, f: File | undefined) => void;
  resume: (b: string, i: string) => void;
  retry: (b: string, i: string, body?: IntakeRetry) => void;
  cancel: (b: string, i: string) => void;
  map: (b: string, i: string) => void;
};

function ItemActions({ b, i, held, declined, on }: { b: string; i: IntakeItem; held: boolean; declined: boolean; on: Handlers }) {
  const acts: ReactNode[] = [];
  const btn = (k: string, label: string, run: () => void) => (
    <button key={k} type="button" className={q.act} onClick={run}>
      {label}
    </button>
  );
  if ((i.state === "pending_upload" || i.state === "partial") && !held)
    acts.push(
      <label key="choose" className={q.act}>
        {i.state === "partial" ? "Choose file to resume" : "Choose file"}
        <input type="file" className={q.hidden} aria-label={`Choose ${i.client_name} again`} onChange={(x) => on.choose(b, i.item_id, x.target.files?.[0])} />
      </label>,
    );
  if (i.state === "partial" && held) acts.push(btn("resume", "Resume", () => on.resume(b, i.item_id)));
  if (i.state === "needs_confirmation") acts.push(btn("whole", "Keep whole, don't extract", () => on.retry(b, i.item_id, { nested_extraction: "keep_whole" })));
  if (i.state === "failed") acts.push(btn("retry", "Retry", () => on.retry(b, i.item_id)));
  if (i.state === "needs_mapping" && held && declined) acts.push(btn("map", "Map fields", () => on.map(b, i.item_id)));
  const unread = i.state === "needs_mapping" || i.state === "needs_declaration" || (i.state === "failed" && UNREAD_AFTER.has(i.failure_code ?? ""));
  if (unread) acts.push(btn("unread", "Add unread", () => on.retry(b, i.item_id, { reader: "unsupported" })));
  if (i.state === "needs_label") acts.push(btn("label", "Use next label", () => on.retry(b, i.item_id, { file_id: null })));
  if (i.state === "duplicate") acts.push(btn("sep", "Add as separate exhibit", () => on.retry(b, i.item_id, { add_separate: true })));
  if (PRE_COMMIT.has(i.state)) acts.push(btn("cancel", "Cancel", () => on.cancel(b, i.item_id)));
  return <span className={q.actions}>{acts}</span>;
}

function BatchTable({
  b,
  title,
  held,
  declined,
  on,
  onCancel,
  onClose,
}: {
  b: IntakeBatch;
  title: string;
  held: (k: string) => boolean;
  declined: Set<string>;
  on: Handlers;
  onCancel: () => void;
  onClose: () => void;
}) {
  const live = !CLOSED_BATCH.has(b.state);
  const open = live && b.items.some((i) => PRE_COMMIT.has(i.state));
  const hid = `intake-${b.batch_id}`;
  return (
    <div className={q.queue} data-testid="intake-queue" data-batch-state={b.state}>
      <div className={q.head}>
        <h3 className={q.title} id={hid}>
          {title}
        </h3>
        <p className={q.note}>{batchStatus(b)}</p>
        <span className={q.spacer} />
        <button type="button" className={q.act} onClick={open ? onCancel : onClose}>
          {open ? "Cancel the rest" : "Close"}
        </button>
      </div>
      <div className={q.wrap}>
        <table className={q.table} aria-labelledby={hid}>
          <thead>
            <tr>
              <th scope="col">File</th>
              <th scope="col">Type</th>
              <th scope="col">SHA-256</th>
              <th scope="col">State</th>
              <th scope="col">Reason</th>
              <th scope="col">
                <span className={q.sr}>Actions</span>
              </th>
            </tr>
          </thead>
          <tbody>
            {b.items.map((i) => {
              const k = key(b.batch_id, i.item_id);
              return (
                <tr key={i.item_id} data-item={i.item_id} data-state={i.state}>
                  <th scope="row">{i.client_name}</th>
                  <td>{typeOf(i)}</td>
                  <td className={q.digest} title={i.sha256 ?? undefined}>
                    {i.sha256 ? i.sha256.slice(0, 12) : "—"}
                  </td>
                  <td className={i.state === "failed" ? q.failed : undefined}>{stateOf(i)}</td>
                  <td className={q.muted}>{reasonOf(i)}</td>
                  <td>{live && <ItemActions b={b.batch_id} i={i} held={held(k)} declined={declined.has(k)} on={on} />}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}

type Mapping = { batchId: string; itemId: string; file: File; structure: FileStructure };

/** The server's batches for the case, polled while any item is moving; `onAdded` runs when a
 *  new exhibit was committed. */
function useBatches(caseId: string, onAdded: () => Promise<void>, sending: number) {
  const seen = useRef<number | null>(null);
  const [batches, setBatches] = useState<IntakeBatch[]>([]);
  const [error, setError] = useState("");

  const upsert = useCallback((b: IntakeBatch) => {
    setBatches((xs) => (xs.some((x) => x.batch_id === b.batch_id) ? xs.map((x) => (x.batch_id === b.batch_id ? b : x)) : [...xs, b]));
  }, []);

  const load = useCallback(async () => {
    try {
      // Tolerate a body without the list (mocked API in other specs): show nothing.
      const bs = (await intakeApi.list(caseId)).batches ?? [];
      setBatches(bs);
      const n = added(bs);
      if (seen.current !== null && n > seen.current) await onAdded();
      seen.current = n;
    } catch (err) {
      setError(errorText(err, "The intake queue could not be read. Is the Ryuzaki service running?"));
    }
  }, [caseId, onAdded]);

  useEffect(() => {
    void load();
  }, [load]);

  const active = sending > 0 || batches.some((b) => b.items.some((i) => WORKING.has(i.state)));
  useEffect(() => {
    if (!active) return;
    const t = setInterval(() => void load(), 700);
    return () => clearInterval(t);
  }, [active, load]);

  return { batches, upsert, load, error, setError };
}

/** A records file this tab still holds opens its field mapping (one at a time). An item whose
 *  mapping was sent is never offered again: until the retry lands, the batch as read still says
 *  `needs_mapping`, and reopening the panel then left it open over an exhibit already added. */
function useAutoMapping(batches: IntakeBatch[], files: Map<string, File>, declined: Set<string>, onError: (m: string) => void) {
  const [mapping, setMapping] = useState<Mapping | null>(null);
  const listing = useRef<string | null>(null);
  const sent = useRef(new Set<string>());
  useEffect(() => {
    if (mapping) return;
    for (const b of batches)
      for (const i of b.items) {
        const k = key(b.batch_id, i.item_id);
        const f = files.get(k);
        if (i.state !== "needs_mapping" || !f || declined.has(k) || sent.current.has(k)) continue;
        if (listing.current === k) return;
        listing.current = k;
        api
          .fileStructure(f)
          .then((structure) => {
            if (!sent.current.has(k)) setMapping({ batchId: b.batch_id, itemId: i.item_id, file: f, structure });
          })
          .catch((err: unknown) => onError(errorText(err, "The file's fields could not be listed.")))
          .finally(() => {
            listing.current = null;
          });
        return;
      }
  }, [batches, declined, files, mapping, onError]);
  /** The mapping for this item was sent: close the panel and never reopen it for that item. */
  const done = (batchId: string, itemId: string) => {
    sent.current.add(key(batchId, itemId));
    setMapping(null);
  };
  return { mapping, setMapping, done };
}

// FF05: the files this tab holds and the batches it opened outlive a remount of the queue (the
// case view reloads when an exhibit is added), so a long upload can still be resumed and its
// finished batch stays on screen. Page-lifetime only; keys are batch and item ids.
const HELD_FILES = { current: new Map<string, File>() };
const OPENED_BATCHES = { current: new Set<string>() };

/** The queue's state and actions; `view` is the queue itself (nothing when it is empty). */
export function useIntakeQueue(caseId: string, onAdded: () => Promise<void>) {
  const files = HELD_FILES;
  const opened = OPENED_BATCHES;
  const [sending, setSending] = useState(0);
  const [closed, setClosed] = useState<Set<string>>(() => new Set());
  const [declined, setDeclined] = useState<Set<string>>(() => new Set());
  const { batches, upsert, load, error, setError } = useBatches(caseId, onAdded, sending);
  const { mapping, setMapping, done } = useAutoMapping(batches, files.current, declined, setError);

  const latest = useRef<IntakeBatch[]>([]);
  latest.current = batches;

  /** Send what the server still needs of a file this tab holds (in chunks when large). */
  const send = useCallback(
    async (batchId: string, itemId: string, known?: IntakeBatch) => {
      const f = files.current.get(key(batchId, itemId));
      if (!f) return;
      setError("");
      setSending((n) => n + 1);
      try {
        const b = known ?? latest.current.find((x) => x.batch_id === batchId) ?? (await intakeApi.get(caseId, batchId));
        // Progress is shown at most once a second: each update re-renders the case view.
        let shown = 0;
        const progress = (x: IntakeBatch) => {
          if (Date.now() - shown < 1000) return;
          shown = Date.now();
          upsert(x);
        };
        upsert(await intakeApi.send(caseId, b, { itemId, file: f }, progress));
      } catch (err) {
        setError(errorText(err, "A file could not be sent. Its received part is kept: Resume sends the rest."));
      } finally {
        setSending((n) => n - 1);
      }
    },
    [caseId, setError, upsert],
  );

  const add = async (chosen: File[]) => {
    if (!chosen.length) return;
    setError("");
    setSending((n) => n + 1);
    try {
      const b = await intakeApi.open(caseId, chosen);
      opened.current.add(b.batch_id);
      b.items.forEach((it, k) => {
        const f = chosen[k];
        if (f) files.current.set(key(b.batch_id, it.item_id), f);
      });
      upsert(b);
      for (const it of b.items) if (it.state === "pending_upload") await send(b.batch_id, it.item_id, b);
    } catch (err) {
      setError(errorText(err, "The files could not be added. Is the Ryuzaki service running?"));
    } finally {
      setSending((n) => n - 1);
    }
    await load();
  };

  const act = async (run: () => Promise<IntakeBatch>) => {
    setError("");
    try {
      upsert(await run());
    } catch (err) {
      setError(errorText(err, "That did not work. Is the Ryuzaki service running?"));
    }
    await load();
  };

  const on: Handlers = {
    choose: (b, i, f) => {
      if (!f) return;
      files.current.set(key(b, i), f);
      void send(b, i).then(load);
    },
    resume: (b, i) => void send(b, i).then(load),
    retry: (b, i, body = {}) =>
      void act(async () => {
        const out = await intakeApi.retry(caseId, b, i, body);
        // A retry that needs the bytes again (e.g. after a full disk) sends them if held.
        const now = out.items.find((x) => x.item_id === i);
        if (now?.state !== "pending_upload" || !files.current.has(key(b, i))) return out;
        upsert(out);
        await send(b, i, out);
        return intakeApi.get(caseId, b);
      }),
    cancel: (b, i) => void act(() => intakeApi.cancelItem(caseId, b, i)),
    map: (b, i) =>
      setDeclined((s) => {
        const n = new Set(s);
        n.delete(key(b, i));
        return n;
      }),
  };

  const approve = (m: FieldMapping, source: MappingSource) => {
    if (!mapping) return;
    done(mapping.batchId, mapping.itemId);
    on.retry(mapping.batchId, mapping.itemId, { mapping: m, mapping_source: source });
  };
  const decline = () => {
    if (!mapping) return;
    setDeclined((s) => new Set(s).add(key(mapping.batchId, mapping.itemId)));
    setMapping(null);
  };

  const shown = batches.filter(
    (b) =>
      !closed.has(b.batch_id) &&
      (["open", "processing", "complete_with_errors"].includes(b.state) || opened.current.has(b.batch_id)) &&
      !(b.state === "complete" && b.items.every((i) => i.state === "committed")),
  );

  const view = (
    <>
      {error && (
        <p className={e.warn} role="alert">
          {error}
        </p>
      )}
      {mapping && (
        <div className={e.mapping}>
          <p className={e.hint}>
            <b>{mapping.file.name}</b> is a records file: choose its fields before it is added.{" "}
            <button type="button" className={e.clear} onClick={decline}>
              Cancel
            </button>
          </p>
          <FieldMappingPanel structure={mapping.structure} upload={mapping.file} onApprove={approve} />
        </div>
      )}
      {shown.map((b, n) => (
        <BatchTable
          key={b.batch_id}
          b={b}
          title={shown.length > 1 ? `Intake batch ${n + 1}` : "Intake queue"}
          held={(k) => files.current.has(k)}
          declined={declined}
          on={on}
          onCancel={() => {
            opened.current.add(b.batch_id);
            void act(() => intakeApi.cancel(caseId, b.batch_id));
          }}
          onClose={() => setClosed((s) => new Set(s).add(b.batch_id))}
        />
      ))}
    </>
  );
  return { add, busy: sending > 0, view };
}
