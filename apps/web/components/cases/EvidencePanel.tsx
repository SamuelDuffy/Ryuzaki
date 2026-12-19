"use client";

// The case's evidence, read from GET /v1/cases/{id}/evidence/events: metadata only (exhibit,
// account label, time and its basis, replies), dated messages in time order and undated ones
// apart. A message's text is fetched only when the examiner opens it, through the audited
// message-view route; it lives in this component's state and is dropped on the next selection.
// The selection (exhibits, accounts, UTC days, one message ref) is kept in the URL hash by the
// Case View, never a label or any text.
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { ApiError, api, errorText } from "@/lib/api/client";
import type { CaseResponse, EvidenceEvent, EvidenceEventsPage } from "@/lib/api/types";
import { dayBounds, refKey, sameRef, type EvidenceSelection, type SelectedRef } from "@/lib/evidenceView";
import s from "@/components/workspace/workspace.module.css";
import v from "./caseView.module.css";
import e from "./evidence.module.css";
import { useAddExhibit } from "./AddExhibit";
import { EvidenceDetail, type Opened } from "./EvidenceDetail";
import { EvidenceFilters, type Account } from "./EvidenceFilters";
import { ExportSelected, type ExportChoice } from "./ExportSelected";
import { EXCLUDED, REPLY, dayFmt, timeFmt } from "./evidenceText";

const PAGE = 50;
/** The account chooser reads at most this many pages of 200 events per exhibit selection. */
const ACCOUNT_PAGES = 5;

const SOURCE_PROBLEM: Record<string, string> = {
  source_missing: "is missing",
  source_inaccessible: "can’t be opened",
  source_changed: "changed on disk since it was added",
  source_unreadable: "can’t be read",
};

const NO_TIME: Record<string, string> = { unreadable: "time unreadable", absent: "no time" };

type Loaded = {
  snapshot: EvidenceEventsPage["snapshot"];
  sources: EvidenceEventsPage["sources"];
  dated: EvidenceEvent[];
  nDated: number;
  next: string | null;
  undated: EvidenceEvent[];
  nUndated: number;
  coverage: EvidenceEventsPage["coverage"];
};
type State =
  | { kind: "loading" }
  | { kind: "ready"; data: Loaded }
  | { kind: "stale" }
  | { kind: "expired" }
  | { kind: "unavailable"; message: string }
  | { kind: "error"; message: string };

const count = (d: EvidenceEventsPage["coverage"], name: string) => d.coverage.find((c) => c.name === name)?.count ?? 0;
const split = (k: string) => (k ? k.split(",") : []);
const keyOf = (m: SelectedRef) => `${m.fileId}.${m.parseRevision}.${m.rowIndex}`;

/** An events-route failure as a panel state. */
function failure(err: unknown): State {
  if (err instanceof ApiError) {
    if (err.code === "snapshot_changed") return { kind: "stale" };
    if (err.status === 404) return { kind: "expired" };
    if (err.code === "source_unavailable") return { kind: "unavailable", message: err.message };
  }
  return { kind: "error", message: errorText(err, "The evidence could not be read. Is the Ryuzaki service running?") };
}

/** A message-view failure in plain words. */
function viewFailure(err: unknown): string {
  if (!(err instanceof ApiError)) return errorText(err, "The message could not be opened.");
  if (err.code === "revision_incompatible") return "This exhibit changed since the list was read: the message can’t be opened.";
  if (err.code === "source_unavailable") return "This message’s exhibit can’t be read now.";
  if (err.code === "ref_not_found") return "No message has this reference.";
  return errorText(err, "The message could not be opened.");
}

/** What can be exported from the panel: the coverage result shown in the tiles (its exact scope
 *  and id, so a changed case reads unavailable rather than recomputed) and the selected message. */
function exportChoices(coverage: EvidenceEventsPage["coverage"], selected: EvidenceEvent | null): ExportChoice[] {
  const sc = coverage.scope;
  const out: ExportChoice[] = [
    {
      key: `coverage:${coverage.result_id}`,
      label: "Coverage of this selection",
      item: {
        kind: "coverage",
        scope: { file_ids: sc.file_ids, account_refs: sc.account_refs, start: sc.start, end: sc.end },
        undated: sc.undated,
        result_id: coverage.result_id,
      },
    },
  ];
  if (selected)
    out.push({
      key: `message:${refKey(selected.ref)}`,
      label: `Selected message, ${selected.ref.file_id} row ${selected.ref.row_index}`,
      item: { kind: "message", ref: selected.ref },
    });
  return out;
}

function EventRow({
  ev,
  selected,
  tabbable,
  rowRef,
  onPick,
  onKey,
}: {
  ev: EvidenceEvent;
  selected: boolean;
  tabbable: boolean;
  rowRef: (el: HTMLButtonElement | null) => void;
  onPick: () => void;
  onKey: (k: KeyboardEvent<HTMLButtonElement>) => void;
}) {
  const flags = [
    ev.timestamp.status === "assumed" ? "time assumed" : null,
    ev.timestamp.status === "unknown" ? NO_TIME[ev.timestamp.reason ?? ""] ?? "no time" : null,
    ev.reply ? REPLY[ev.reply.status] : null,
    ev.text.eligible ? null : `not scored: ${EXCLUDED[ev.text.exclusion_reason ?? ""] ?? ev.text.exclusion_reason ?? "excluded"}`,
  ].filter((x): x is string => !!x);
  return (
    <li>
      <button
        type="button"
        ref={rowRef}
        className={selected ? `${e.row} ${e.rowSel}` : e.row}
        aria-pressed={selected}
        tabIndex={tabbable ? 0 : -1}
        onClick={onPick}
        onKeyDown={onKey}
        data-ref={`${ev.ref.file_id}:${ev.ref.row_index}`}
      >
        <span className={e.time}>{ev.timestamp.utc ? timeFmt.format(new Date(ev.timestamp.utc)) : "–"}</span>
        <span className={v.ex}>{ev.ref.file_id}</span>
        <span className={e.who}>{ev.account_label}</span>
        <span className={e.flags}>
          {flags.map((f) => (
            <span key={f} className={e.flag}>
              {f}
            </span>
          ))}
        </span>
      </button>
    </li>
  );
}

/** Loads the dated and undated pages of a selection, pinned to the snapshot first read. */
function useEvidencePages(caseId: string, sel: EvidenceSelection, onSelect: (s: EvidenceSelection) => void) {
  const [state, setState] = useState<State>({ kind: "loading" });
  const [note, setNote] = useState("");
  const [reload, setReload] = useState(0);
  /** The snapshot this list was read from: every later request pins it (409 when it changed). */
  const snapshot = useRef<string | null>(null);
  const selRef = useRef(sel);
  selRef.current = sel;
  const badDates = !!(sel.from && sel.to && sel.from > sel.to);
  const fileKey = sel.fileIds.join(",");
  const accountKey = sel.accountRefs.join(",");

  useEffect(() => {
    if (badDates) return;
    const run = { live: true };
    setState((s) => (s.kind === "ready" ? s : { kind: "loading" }));
    const base = {
      fileIds: split(fileKey),
      accountRefs: split(accountKey),
      snapshotId: snapshot.current ?? undefined,
      limit: PAGE,
    };
    Promise.all([
      api.evidenceEvents(caseId, { ...base, ...dayBounds(sel.from, sel.to), undated: "exclude" }),
      api.evidenceEvents(caseId, { ...base, undated: "only" }),
    ])
      .then(([dated, undated]) => {
        if (!run.live) return;
        if (dated.snapshot.snapshot_id !== undated.snapshot.snapshot_id) return setState({ kind: "stale" });
        snapshot.current = dated.snapshot.snapshot_id;
        setState({
          kind: "ready",
          data: {
            snapshot: dated.snapshot,
            sources: dated.sources,
            dated: dated.events,
            nDated: dated.n_events_in_scope,
            next: dated.next_cursor ?? null,
            undated: undated.events,
            nUndated: undated.n_events_in_scope,
            coverage: dated.coverage,
          },
        });
      })
      .catch((err: unknown) => {
        if (!run.live) return;
        // A selection that no longer exists (from an older reload): drop it and read again.
        if (err instanceof ApiError && err.code === "unknown_account_ref") {
          setNote("A selected account is not in these exhibits any more: the account filter was cleared.");
          return onSelect({ ...selRef.current, accountRefs: [] });
        }
        if (err instanceof ApiError && err.code === "unknown_file") {
          setNote("A selected exhibit is not in the case any more: the exhibit filter was cleared.");
          return onSelect({ ...selRef.current, fileIds: [], accountRefs: [] });
        }
        setState(failure(err));
      });
    return () => {
      run.live = false;
    };
    // The selection's values, not its identity, decide a new read.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [caseId, fileKey, accountKey, sel.from, sel.to, reload, badDates]);

  const more = async () => {
    if (state.kind !== "ready" || !state.data.next) return;
    const data = state.data;
    try {
      const p = await api.evidenceEvents(caseId, {
        fileIds: sel.fileIds,
        accountRefs: sel.accountRefs,
        ...dayBounds(sel.from, sel.to),
        undated: "exclude",
        limit: PAGE,
        cursor: data.next ?? undefined,
        snapshotId: data.snapshot.snapshot_id,
      });
      setState({ kind: "ready", data: { ...data, dated: [...data.dated, ...p.events], next: p.next_cursor ?? null } });
    } catch (err) {
      setState(failure(err));
    }
  };

  /** Forget the pinned snapshot and read again (after a stale list or a new exhibit). */
  const reset = () => {
    snapshot.current = null;
    setState({ kind: "loading" });
    setReload((n) => n + 1);
  };

  return { state, note, setNote, badDates, more, reset, reload, snapshot };
}

/** The accounts of the selected exhibits, for the chooser (labels and refs only). */
function useAccounts(caseId: string, fileKey: string, reload: number, snapshot: { current: string | null }) {
  const [accounts, setAccounts] = useState<{ list: Account[]; capped: boolean } | null>(null);
  useEffect(() => {
    const run = { live: true };
    (async () => {
      const seen = new Map<string, Account>();
      let cursor: string | undefined;
      let pages = 0;
      do {
        const p = await api.evidenceEvents(caseId, {
          fileIds: split(fileKey),
          limit: 200,
          cursor,
          snapshotId: snapshot.current ?? undefined,
        });
        for (const ev of p.events)
          if (!seen.has(ev.account.account_ref))
            seen.set(ev.account.account_ref, { ref: ev.account.account_ref, label: ev.account_label, fileId: ev.ref.file_id });
        cursor = p.next_cursor ?? undefined;
        pages += 1;
      } while (cursor && pages < ACCOUNT_PAGES);
      if (run.live) setAccounts({ list: [...seen.values()], capped: !!cursor });
    })().catch(() => {
      if (run.live) setAccounts(null); // the main list reports the problem
    });
    return () => {
      run.live = false;
    };
  }, [caseId, fileKey, reload, snapshot]);
  return accounts;
}

function StateNote({ state, onRefresh }: { state: State; onRefresh: () => void }) {
  if (state.kind === "loading") return <p className={e.state}>Reading the exhibits…</p>;
  if (state.kind === "expired")
    return (
      <div className={e.state} data-state="expired">
        <b>This case is no longer available.</b>
        <span>It was deleted or its retention period ended.</span>
      </div>
    );
  if (state.kind === "stale")
    return (
      <div className={e.state} data-state="stale" role="alert">
        <b>The exhibits changed since this list was read.</b>
        <span>Nothing from the earlier list is mixed with the new one.</span>
        <button type="button" className={e.action} onClick={onRefresh}>
          Read the current exhibits
        </button>
      </div>
    );
  if (state.kind === "unavailable")
    return (
      <div className={e.state} data-state="unavailable" role="alert">
        <b>No selected exhibit can be read.</b>
        <span>{state.message}</span>
      </div>
    );
  if (state.kind === "error")
    return (
      <div className={e.state} data-state="error" role="alert">
        <b>The evidence could not be read.</b>
        <span>{state.message}</span>
        <button type="button" className={e.action} onClick={onRefresh}>
          Try again
        </button>
      </div>
    );
  return null;
}

export function EvidencePanel({
  caseData,
  sel,
  onSelect,
  onCaseChanged,
}: {
  caseData: CaseResponse;
  sel: EvidenceSelection;
  onSelect: (next: EvidenceSelection) => void;
  onCaseChanged: () => Promise<void>;
}) {
  const caseId = caseData.case_id;
  const pages = useEvidencePages(caseId, sel, onSelect);
  const { state, setNote } = pages;
  const accounts = useAccounts(caseId, sel.fileIds.join(","), pages.reload, pages.snapshot);
  const [opened, setOpened] = useState<Opened | null>(null);
  const rowRefs = useRef(new Map<string, HTMLButtonElement>());
  const data = state.kind === "ready" ? state.data : null;

  // A restored message ref whose exhibit revision is gone is dropped, with a note.
  useEffect(() => {
    const m = sel.message;
    if (!data || !m) return;
    if (!data.snapshot.sources.some((s) => s.file_id === m.fileId && s.parse_revision === m.parseRevision)) {
      setNote(`The selected message came from an earlier version of ${m.fileId}, so it can’t be opened now.`);
      onSelect({ ...sel, message: null });
    }
  }, [data, sel, onSelect, setNote]);

  const all = useMemo(() => (data ? [...data.dated, ...data.undated] : []), [data]);

  const open = useCallback(
    async (m: SelectedRef) => {
      const src = data?.snapshot.sources.find((s) => s.file_id === m.fileId && s.parse_revision === m.parseRevision);
      if (!src) return;
      const key = keyOf(m);
      setOpened({ key, status: "loading" });
      try {
        const view = await api.evidenceMessage(caseId, {
          case_id: caseId,
          file_id: m.fileId,
          file_sha256: src.file_sha256,
          parse_revision: m.parseRevision,
          row_index: m.rowIndex,
        });
        setOpened({ key, status: "shown", view });
      } catch (err) {
        setOpened({ key, status: "failed", message: viewFailure(err) });
      }
    },
    [caseId, data],
  );

  const choose = (ev: EvidenceEvent, focus = false): SelectedRef => {
    const m = { fileId: ev.ref.file_id, parseRevision: ev.ref.parse_revision, rowIndex: ev.ref.row_index };
    setOpened(null);
    onSelect({ ...sel, message: m });
    if (focus) rowRefs.current.get(refKey(ev.ref))?.focus();
    return m;
  };

  const onRowKey = (k: KeyboardEvent<HTMLButtonElement>, i: number) => {
    const to = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: all.length - 1 }[k.key];
    const here = all[i];
    if (to !== undefined) {
      k.preventDefault();
      const target = all[Math.max(0, Math.min(all.length - 1, to))];
      if (target) choose(target, true);
    } else if (k.key === "Enter" && here) {
      k.preventDefault();
      void open(choose(here));
    }
  };

  const refresh = async () => {
    setOpened(null);
    await onCaseChanged().catch(() => undefined);
    pages.reset();
  };

  const adder = useAddExhibit(caseId, refresh);
  const unavailable = data?.sources.filter((s) => s.status === "unavailable") ?? [];
  const tabRow = Math.max(0, all.findIndex((x) => sameRef(sel.message, x.ref)));
  const row = (ev: EvidenceEvent, i: number) => (
    <EventRow
      key={refKey(ev.ref)}
      ev={ev}
      selected={sameRef(sel.message, ev.ref)}
      tabbable={i === tabRow}
      rowRef={(el) => {
        if (el) rowRefs.current.set(refKey(ev.ref), el);
        else rowRefs.current.delete(refKey(ev.ref));
      }}
      onPick={() => choose(ev)}
      onKey={(k) => onRowKey(k, i)}
    />
  );

  /** Dated rows grouped under their UTC day. */
  const groups = useMemo(() => {
    const g: { day: string; items: { ev: EvidenceEvent; i: number }[] }[] = [];
    (data?.dated ?? []).forEach((ev, i) => {
      const day = dayFmt.format(new Date(ev.timestamp.utc ?? 0));
      const last = g.at(-1);
      if (last?.day === day) last.items.push({ ev, i });
      else g.push({ day, items: [{ ev, i }] });
    });
    return g;
  }, [data]);

  const selected = sel.message ? (all.find((x) => sameRef(sel.message, x.ref)) ?? null) : null;

  return (
    <section className={`${v.panel} ${e.panel}`} aria-labelledby="ev-h">
      {/* The tab names the panel; the heading is kept for screen readers. */}
      <h2 id="ev-h" className={s.srOnly}>
        Evidence
      </h2>

      <EvidenceFilters
        files={caseData.files}
        sel={sel}
        onSelect={onSelect}
        accounts={accounts}
        badDates={pages.badDates}
        add={adder.control}
      />
      {adder.panel}

      <p className={e.live} role="status" aria-live="polite">
        {pages.note}
      </p>

      <StateNote state={state} onRefresh={() => void refresh()} />

      {data && (
        <>
          <ol className={e.tiles} aria-label="Coverage of this selection">
            {(
              [
                [data.nDated, "Dated"],
                [data.nUndated, "Undated"],
                [count(data.coverage, "timestamp_assumed"), "Time assumed"],
                [count(data.coverage, "source_rows_not_imported"), "Rows not read"],
              ] as const
            ).map(([n, name]) => (
              <li key={name}>
                <b>{n}</b>
                <span>{name}</span>
              </li>
            ))}
          </ol>

          <ExportSelected
            caseId={caseId}
            snapshotId={data.snapshot.snapshot_id}
            choices={exportChoices(data.coverage, selected)}
            onDone={setNote}
          />

          {unavailable.length > 0 && (
            <p className={e.partial} data-state="partial" role="alert">
              {unavailable.map((s) => `${s.file_id} ${SOURCE_PROBLEM[s.reason ?? ""] ?? "can’t be read"}`).join("; ")}.
              Showing the other exhibits only.
            </p>
          )}

          {all.length ? (
            <div className={e.body}>
              <div className={e.list}>
                {groups.map((g) => (
                  <div key={g.day} className={e.group}>
                    <h3 className={e.day}>{g.day}</h3>
                    <ul aria-label={`Messages on ${g.day}`}>{g.items.map(({ ev, i }) => row(ev, i))}</ul>
                  </div>
                ))}
                {data.next && (
                  <button type="button" className={e.more} onClick={() => void pages.more()}>
                    Show more ({data.nDated - data.dated.length} left)
                  </button>
                )}
                {data.undated.length > 0 && (
                  <div className={`${e.group} ${e.undated}`}>
                    <h3 className={e.day} id="ev-undated">
                      Undated <span className={e.utc}>outside the time order</span>
                    </h3>
                    <ul aria-labelledby="ev-undated">{data.undated.map((ev, j) => row(ev, data.dated.length + j))}</ul>
                    {data.nUndated > data.undated.length && (
                      <p className={e.utc}>{data.nUndated - data.undated.length} more undated not listed.</p>
                    )}
                  </div>
                )}
              </div>
              <EvidenceDetail
                files={caseData.files}
                message={sel.message}
                event={selected}
                opened={opened && sel.message && opened.key === keyOf(sel.message) ? opened : null}
                onOpen={() => sel.message && void open(sel.message)}
              />
            </div>
          ) : (
            <p className={e.state} data-state="empty">
              {caseData.files.length ? "Nothing in this selection." : "No exhibits yet. Add one to list its messages."}
            </p>
          )}
        </>
      )}
    </section>
  );
}
