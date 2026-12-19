"use client";

// Pieces every case-workspace module shares: the load states in plain words, the honesty notes
// (time policy, partial sources) and the paged source-records table whose rows open the message
// in the Evidence tab (the audited message view). No message text is shown here.
import { useEffect, useState, type ReactNode } from "react";
import { errorText } from "@/lib/api/client";
import type { EvidenceEvent, EvidenceSourceStatus } from "@/lib/api/types";
import { fmtDateTime, zoneName } from "@/lib/caseScope";
import { messageParam, refKey } from "@/lib/evidenceView";
import v from "./caseView.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import { EXCLUDED, REPLY } from "./evidenceText";
import { useWorkspace, type Load } from "./workspace";

const SOURCE_PROBLEM: Record<string, string> = {
  source_missing: "is missing",
  source_inaccessible: "can’t be opened",
  source_changed: "changed on disk since it was added",
  source_unreadable: "can’t be read",
};

/** Loading, stale (409), expired, unavailable and error states of a module load. */
export function LoadNote<T>({ state, what, onRetry, slow }: { state: Load<T>; what: string; onRetry: () => void; slow?: string }) {
  const { refresh } = useWorkspace();
  if (state.kind === "loading" && !state.prev) return <Progress slow={slow} />;
  if (state.kind === "loading") return <Progress slow={slow} updating />;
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
        <b>The exhibits changed since this {what} was read.</b>
        <span>Nothing from the earlier reading is mixed with the new one.</span>
        <button type="button" className={e.action} onClick={() => void refresh()}>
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
        <b>The {what} could not be read.</b>
        <span>{state.message}</span>
        <button type="button" className={e.action} onClick={onRetry}>
          Try again
        </button>
      </div>
    );
  return null;
}

/** A request in progress, with the seconds it has taken once it is slow (a first read of large
 *  exhibits, or a reuse search, can take several seconds). `updating`: earlier results stay. */
function Progress({ slow, updating = false }: { slow?: string; updating?: boolean }) {
  const [secs, setSecs] = useState(0);
  useEffect(() => {
    const t0 = Date.now();
    const id = window.setInterval(() => setSecs(Math.floor((Date.now() - t0) / 1000)), 1000);
    return () => window.clearInterval(id);
  }, []);
  const late = secs >= 2 ? ` ${secs} s${slow ? ` · ${slow}` : ""}` : "";
  if (updating)
    return (
      <p className={m.muted} data-state="updating" role="status">
        Updating…{late}
      </p>
    );
  return (
    <p className={e.state} data-state="loading" role="status">
      Reading the exhibits…{late}
    </p>
  );
}

/** Exhibits a result could not read: the rest is shown. */
export function PartialNote({ sources }: { sources: EvidenceSourceStatus[] | undefined }) {
  const bad = (sources ?? []).filter((s) => s.status === "unavailable");
  if (!bad.length) return null;
  return (
    <p className={e.partial} data-state="partial" role="alert">
      {bad.map((s) => `${s.file_id} ${SOURCE_PROBLEM[s.reason ?? ""] ?? "can’t be read"}`).join("; ")}. Showing the other
      exhibits only.
    </p>
  );
}

const NO_TIME: Record<string, string> = { unreadable: "time unreadable", absent: "no time" };

const POLICY: Record<string, string> = {
  explicit_only: "Explicit times only",
  explicit_and_assumed: "Explicit + assumed times",
};
/** The active time policy, as the result states it. */
export function PolicyTag({ label }: { label: string | undefined }) {
  return (
    <span className={m.tag} data-testid="policy">
      {POLICY[label ?? ""] ?? "Time policy not stated"}
    </span>
  );
}

/** A module's heading row: title, short meta, actions. */
export function ModuleHead({ id, title, meta, children }: { id: string; title: string; meta?: ReactNode; children?: ReactNode }) {
  return (
    <div className={m.head}>
      <h2 id={id}>{title}</h2>
      {meta && <span className={m.headMeta}>{meta}</span>}
      {children && <span className={m.headTools}>{children}</span>}
    </div>
  );
}

export type RecordRow = { ev: EvidenceEvent; role?: string; note?: string };
export type RecordsPage = { rows: RecordRow[]; total: number; next: string | null };

const flagsOf = (ev: EvidenceEvent) =>
  [
    ev.timestamp.status === "assumed" ? "time assumed" : null,
    ev.timestamp.status === "unknown" ? NO_TIME[ev.timestamp.reason ?? ""] ?? "no time" : null,
    ev.reply ? REPLY[ev.reply.status] : null,
    ev.text.eligible ? null : `not scored: ${EXCLUDED[ev.text.exclusion_reason ?? ""] ?? ev.text.exclusion_reason ?? "excluded"}`,
  ].filter((x): x is string => !!x);

/** The source records behind a count, a page at a time. `load(cursor)` reads one page; `stateKey`
 *  names the selection, so a new selection drops the rows of the old one (and any late page). */
export function RecordsTable({
  label,
  stateKey,
  load,
  caption,
  empty = "No records in this selection.",
}: {
  label: string;
  stateKey: string | null;
  load: (cursor: string | null) => Promise<RecordsPage>;
  caption?: ReactNode;
  empty?: string;
}) {
  const { loc, go } = useWorkspace();
  const tz = loc.scope.tz;
  const [page, setPage] = useState<{ key: string; data: RecordsPage } | null>(null);
  const [state, setState] = useState<{ key: string; kind: "loading" | "error"; message?: string } | null>(null);
  const [again, setAgain] = useState(0);

  useEffect(() => {
    if (!stateKey) return;
    let live = true;
    setState({ key: stateKey, kind: "loading" });
    load(null)
      .then((data) => {
        if (!live) return;
        setPage({ key: stateKey, data });
        setState(null);
      })
      .catch((err: unknown) => {
        if (live) setState({ key: stateKey, kind: "error", message: errorText(err, "The records could not be read.") });
      });
    return () => {
      live = false;
    };
    // `load` follows the key; a new key is a new selection.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stateKey, again]);

  const more = async () => {
    if (!page?.data.next) return;
    const key = page.key;
    try {
      const p = await load(page.data.next);
      setPage((cur) => (cur && cur.key === key ? { key, data: { ...p, rows: [...cur.data.rows, ...p.rows] } } : cur));
    } catch (err) {
      setState({ key, kind: "error", message: errorText(err, "The records could not be read.") });
    }
  };

  if (!stateKey) return null;
  const data = page && page.key === stateKey ? page.data : null;
  const st = state && state.key === stateKey ? state : null;
  return (
    <div className={m.records} data-testid="records">
      {caption && <div className={m.recCaption}>{caption}</div>}
      {st?.kind === "error" && (
        <div className={e.state} data-state="error" role="alert">
          <b>The records could not be read.</b>
          <span>{st.message}</span>
          <button type="button" className={e.action} onClick={() => setAgain((n) => n + 1)}>
            Try again
          </button>
        </div>
      )}
      {!data && st?.kind === "loading" && <p className={m.muted}>Reading the records…</p>}
      {data && (
        <>
          <p className={m.muted} data-testid="records-count" aria-live="polite">
            {data.total} record{data.total === 1 ? "" : "s"}
            {st?.kind === "loading" ? " · updating…" : ""}
          </p>
          {data.rows.length ? (
            <div className={`${m.evScroll} ${m.recScroll}`}>
              <table className={m.evTable} aria-label={label}>
                <thead>
                  <tr>
                    <th scope="col">Time ({zoneName(tz)})</th>
                    <th scope="col">Exhibit · row</th>
                    <th scope="col">Account</th>
                    <th scope="col">Notes</th>
                    <th scope="col">
                      <span className={m.srOnly}>Open</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {data.rows.map(({ ev, role, note }) => (
                    <tr key={`${role ?? ""}:${refKey(ev.ref)}`} data-record={`${ev.ref.file_id}:${ev.ref.row_index}`}>
                      <td className={m.cTime}>{ev.timestamp.utc ? fmtDateTime(ev.timestamp.utc, tz) : "–"}</td>
                      <td>
                        <span className={v.ex}>{ev.ref.file_id}</span> <span className={m.small}>{ev.ref.row_index}</span>
                      </td>
                      <td className={m.cWho}>{ev.account_label}</td>
                      <td className={m.cNotes}>
                        <span className={e.flags}>
                          {[role, note, ...flagsOf(ev).filter((f) => !(role && f === "reply"))]
                            .filter((x): x is string => !!x)
                            .map((f) => (
                              <span key={f} className={e.flag}>
                                {f}
                              </span>
                            ))}
                        </span>
                      </td>
                      <td className={m.right}>
                        <button
                          type="button"
                          className={m.link}
                          aria-label={`Open ${ev.ref.file_id} row ${ev.ref.row_index} in Evidence`}
                          onClick={() => go({ tab: "evidence", merge: messageParam(ev.ref) }, true)}
                        >
                          Open
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className={m.muted} data-state="empty">
              {empty}
            </p>
          )}
          {data.next && (
            <button type="button" className={e.more} onClick={() => void more()}>
              Show more ({data.total - data.rows.length} left)
            </button>
          )}
        </>
      )}
    </div>
  );
}
