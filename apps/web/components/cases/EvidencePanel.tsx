"use client";

// The case's evidence, read from GET /v1/cases/{id}/evidence/events: metadata only (exhibit,
// account label, time and its basis, replies), dated messages in time order and undated ones
// apart. A message's text is fetched only when the examiner opens it, through the audited
// message-view route; it lives in this component's state and is dropped on the next selection.
// The selection is the workspace's shared scope (exhibits, accounts, days in the display zone)
// plus one message ref, kept in the URL hash by the Case View: never a label or any text.
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { ApiError, api, errorText } from "@/lib/api/client";
import type { EvidenceEvent, EvidenceEventsPage } from "@/lib/api/types";
import { fmtDay, fmtTime, scopeBounds, zoneName } from "@/lib/caseScope";
import { parseRef, refKey, refParam, sameRef, type EvidenceSelection, type SelectedRef } from "@/lib/evidenceView";
import s from "@/components/workspace/workspace.module.css";
import v from "./caseView.module.css";
import e from "./evidence.module.css";
import mo from "./modules.module.css";
import { EvidenceDetail, type Opened } from "./EvidenceDetail";
import { ExportSelected, type ExportChoice } from "./ExportSelected";
import { EXCLUDED, REPLY } from "./evidenceText";
import { useWorkspace } from "./workspace";

const PAGE = 50;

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
const keyOf = (r: SelectedRef) => `${r.fileId}.${r.parseRevision}.${r.rowIndex}`;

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
  tz,
  selected,
  tabbable,
  rowRef,
  onPick,
  onKey,
}: {
  ev: EvidenceEvent;
  tz: string;
  selected: boolean;
  tabbable: boolean;
  rowRef: (el: HTMLTableRowElement | null) => void;
  onPick: () => void;
  onKey: (k: KeyboardEvent<HTMLTableRowElement>) => void;
}) {
  const flags = [
    ev.timestamp.status === "assumed" ? "time assumed" : null,
    ev.timestamp.status === "unknown" ? NO_TIME[ev.timestamp.reason ?? ""] ?? "no time" : null,
    ev.reply ? REPLY[ev.reply.status] : null,
    ev.text.eligible ? null : `not scored: ${EXCLUDED[ev.text.exclusion_reason ?? ""] ?? ev.text.exclusion_reason ?? "excluded"}`,
  ].filter((x): x is string => !!x);
  return (
    <tr
      ref={rowRef}
      aria-selected={selected}
      tabIndex={tabbable ? 0 : -1}
      onClick={onPick}
      onKeyDown={onKey}
      data-ref={`${ev.ref.file_id}:${ev.ref.row_index}`}
    >
      <td className={mo.cTime}>{ev.timestamp.utc ? fmtTime(ev.timestamp.utc, tz) : "–"}</td>
      <td>
        <span className={v.ex}>{ev.ref.file_id}</span> <span className={mo.small}>{ev.ref.row_index}</span>
      </td>
      <td className={mo.cWho}>{ev.account_label}</td>
      <td className={mo.cConv} title={ev.native_conversation_id ?? undefined}>
        {ev.native_conversation_id ?? "–"}
      </td>
      <td className={mo.cNotes}>
        <span className={e.flags}>
          {flags.map((f) => (
            <span key={f} className={e.flag}>
              {f}
            </span>
          ))}
        </span>
      </td>
    </tr>
  );
}

function EvHead({ tz, undated = false }: { tz: string; undated?: boolean }) {
  return (
    <thead>
      <tr>
        <th scope="col">{undated ? "Time" : `Time (${zoneName(tz)})`}</th>
        <th scope="col">Exhibit · row</th>
        <th scope="col">Account</th>
        <th scope="col">Conversation</th>
        <th scope="col">Notes</th>
      </tr>
    </thead>
  );
}

/** Loads the dated and undated pages of a selection, pinned to the snapshot first read. */
function useEvidencePages(caseId: string, sel: EvidenceSelection, onSelect: (s: EvidenceSelection) => void, epoch: number) {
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
      api.evidenceEvents(caseId, { ...base, ...scopeBounds(sel), undated: "exclude" }),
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
  }, [caseId, fileKey, accountKey, sel.from, sel.to, sel.tz, reload, badDates]);

  // A case change elsewhere in the workspace (a new exhibit, "Read the current exhibits").
  const firstEpoch = useRef(epoch);
  useEffect(() => {
    if (epoch === firstEpoch.current) return;
    firstEpoch.current = epoch;
    snapshot.current = null;
    setState({ kind: "loading" });
    setReload((n) => n + 1);
  }, [epoch]);

  const more = async () => {
    if (state.kind !== "ready" || !state.data.next) return;
    const data = state.data;
    try {
      const p = await api.evidenceEvents(caseId, {
        fileIds: sel.fileIds,
        accountRefs: sel.accountRefs,
        ...scopeBounds(sel),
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

  return { state, note, setNote, more, reset };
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

export function EvidencePanel() {
  const { caseData, loc, go, epoch, refresh: refreshCase } = useWorkspace();
  const caseId = caseData.case_id;
  const sel = useMemo<EvidenceSelection>(() => ({ ...loc.scope, message: parseRef(loc.params.m) }), [loc]);
  const onSelect = useCallback(
    (next: EvidenceSelection) => {
      const { message, ...scope } = next;
      const moved = JSON.stringify(scope) !== JSON.stringify(loc.scope);
      if (moved) go({ scope, merge: { m: refParam(message) } });
      else go({ merge: { m: refParam(message) } });
    },
    [go, loc.scope],
  );
  const pages = useEvidencePages(caseId, sel, onSelect, epoch);
  const { state, setNote } = pages;
  const [opened, setOpened] = useState<Opened | null>(null);
  const rowRefs = useRef(new Map<string, HTMLTableRowElement>());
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

  const onRowKey = (k: KeyboardEvent<HTMLTableRowElement>, i: number) => {
    const to = { ArrowDown: i + 1, ArrowUp: i - 1, Home: 0, End: all.length - 1 }[k.key];
    const here = all[i];
    if (to !== undefined) {
      k.preventDefault();
      const target = all[Math.max(0, Math.min(all.length - 1, to))];
      if (target) choose(target, true);
    } else if (k.key === " " && here) {
      k.preventDefault();
      choose(here);
    } else if (k.key === "Enter" && here) {
      k.preventDefault();
      void open(choose(here));
    }
  };

  const refresh = async () => {
    setOpened(null);
    await refreshCase();
    pages.reset();
  };

  const unavailable = data?.sources.filter((s) => s.status === "unavailable") ?? [];
  const tabRow = Math.max(0, all.findIndex((x) => sameRef(sel.message, x.ref)));
  const row = (ev: EvidenceEvent, i: number) => (
    <EventRow
      key={refKey(ev.ref)}
      ev={ev}
      tz={sel.tz}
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
      const day = fmtDay(ev.timestamp.utc ?? 0, sel.tz);
      const last = g.at(-1);
      if (last?.day === day) last.items.push({ ev, i });
      else g.push({ day, items: [{ ev, i }] });
    });
    return g;
  }, [data, sel.tz]);

  const selected = sel.message ? (all.find((x) => sameRef(sel.message, x.ref)) ?? null) : null;

  // A message picked in another module (or restored from the URL) may lie past the first page:
  // read on, page by page, until its row is listed, then bring the row into the table's view.
  const paging = useRef(false);
  const want = sel.message ? keyOf(sel.message) : "";
  useEffect(() => {
    if (!data || !want || selected || !data.next || paging.current) return;
    if (!data.snapshot.sources.some((x) => sel.message && x.file_id === sel.message.fileId)) return;
    paging.current = true;
    void pages.more().finally(() => {
      paging.current = false;
    });
    // `pages.more` reads the current state; the data and the wanted row decide a new page.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, want, selected]);
  const shown = useRef("");
  useEffect(() => {
    if (!selected || shown.current === want) return;
    shown.current = want;
    const el = rowRefs.current.get(refKey(selected.ref));
    const box = el?.closest<HTMLElement>("[data-scroll]");
    if (!el || !box) return;
    const r = el.getBoundingClientRect();
    const b = box.getBoundingClientRect();
    const hidden = r.top < Math.max(b.top + 32, 0) || r.bottom > Math.min(b.bottom, window.innerHeight);
    if (hidden) el.scrollIntoView({ block: "center" });
  }, [selected, want]);

  return (
    <section className={`${v.panel} ${e.panel}`} aria-labelledby="ev-h">
      {/* The tab names the panel; the heading is kept for screen readers. */}
      <h2 id="ev-h" className={s.srOnly}>
        Evidence
      </h2>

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
            <div className={mo.evBody}>
              <div className={mo.evList}>
                <div className={mo.evHead}>
                  <h3 id="ev-dated">Messages in time order</h3>
                  <span className={mo.muted}>
                    {data.nDated} dated · {data.nUndated} undated (shown separately) · times in {zoneName(sel.tz)}
                  </span>
                </div>
                {data.dated.length > 0 ? (
                  <div className={mo.evScroll} data-scroll>
                    <table className={mo.evTable} aria-labelledby="ev-dated">
                      <EvHead tz={sel.tz} />
                      {groups.map((g) => (
                        <tbody key={g.day} aria-label={`Messages on ${g.day}`}>
                          <tr className={mo.dayRow}>
                            <th colSpan={5} scope="rowgroup">
                              {g.day}
                            </th>
                          </tr>
                          {g.items.map(({ ev, i }) => row(ev, i))}
                        </tbody>
                      ))}
                    </table>
                  </div>
                ) : (
                  <p className={mo.muted}>No dated messages in this selection.</p>
                )}
                {data.next && (
                  <button type="button" className={e.more} onClick={() => void pages.more()}>
                    Show more ({data.nDated - data.dated.length} left)
                  </button>
                )}
                {data.undated.length > 0 && (
                  <>
                    <div className={mo.undatedHead}>
                      <h3 className={mo.evHeadTitle} id="ev-undated">
                        Undated messages
                      </h3>
                      <span className={mo.muted}>
                        No usable time in the source, so they sit outside the time order and every date range. Exhibit and account filters
                        still apply.
                      </span>
                    </div>
                    <div className={mo.evScroll} data-scroll>
                      <table className={mo.evTable} aria-labelledby="ev-undated">
                        <EvHead tz={sel.tz} undated />
                        <tbody aria-label="Undated messages">{data.undated.map((ev, j) => row(ev, data.dated.length + j))}</tbody>
                      </table>
                    </div>
                    {data.nUndated > data.undated.length && (
                      <p className={e.utc}>{data.nUndated - data.undated.length} more undated not listed.</p>
                    )}
                  </>
                )}
              </div>
              <EvidenceDetail
                files={caseData.files}
                tz={sel.tz}
                message={sel.message}
                event={selected}
                opened={opened && sel.message && opened.key === keyOf(sel.message) ? opened : null}
                onOpen={() => sel.message && void open(sel.message)}
                onFindMatches={
                  sel.message
                    ? () => sel.message && go({ tab: "reuse", merge: { rr: "1", ra: `${sel.message.fileId}.${sel.message.rowIndex}`, rp: undefined } }, true)
                    : undefined
                }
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
