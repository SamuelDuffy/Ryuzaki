"use client";

// LOWLEVEL (experimental): "Inspect" in the detail of a SQLite database exhibit. The API parses
// the kept bytes with a versioned page parser (no SQL from the file is run, the SQLite library
// never opens it) and lists the schema, every row with its page, cell offset and file offset,
// the frames of the exhibit the examiner names as its WAL, unallocated space inside pages and
// freelist pages. Statuses are only what the format proves: unallocated space is "unallocated,
// status unknown" and freelist pages are "possible remnants". "Hex" opens one page's bytes (the
// API records the viewing first) with the chosen cell highlighted.
import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, errorText } from "@/lib/api/client";
import type { ArtifactSourceStatus } from "@/lib/api/artifacts";
import {
  sqliteInspectApi,
  type CaseSqliteInspect,
  type PageWant,
  type SqliteCellLocation,
  type SqliteFrame,
  type SqliteInspectPayload,
  type SqliteRow,
} from "@/lib/api/sqliteInspect";
import a from "./artifacts.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import c from "./parserCompare.module.css";
import { PageBytes, ROLE, type Open } from "./SqlitePageBytes";
import s from "./sqliteInspect.module.css";
import { ExperimentalNotice } from "@/components/ui/States";
import t from "./tools.module.css";

/** Filenames the Inspect section is offered for; the API checks the SQLite header itself. */
export const SQLITE_NAME = /\.(db|db3|sqlite|sqlite3|sqlitedb)$/i;
const FIRST_ROWS = 200;

const ROW_STATE: Record<SqliteRow["state"], string> = {
  allocated: "Allocated",
  changed_in_wal: "Changed in the WAL (committed)",
  added_in_wal: "Added in the WAL (committed)",
  absent_after_commit: "Absent after a WAL commit",
};
const FRAME_STATE: Record<SqliteFrame["state"], string> = {
  committed: "Committed, not checkpointed",
  after_last_commit: "After the last commit (not read by SQLite)",
  salt_mismatch: "Other salts (earlier WAL generation)",
  checksum_invalid: "Checksum fails",
  after_invalid: "After an invalid frame (not read by SQLite)",
};
const COMPARE: Record<SqliteFrame["compare"], string> = {
  differs: "differs from the main file",
  same: "same as the main file",
  beyond_db: "page beyond the main file",
};
const REASON: Record<string, string> = {
  pages_unreadable: "some pages could not be read",
  freelist_damaged: "the freelist chain is damaged",
  wal_unusable: "the named WAL could not be used",
  list_truncated: "a list was cut at its limit",
};
const UNUSABLE: Record<string, string> = {
  not_a_wal: "it is not a SQLite WAL",
  wal_header_unreadable: "its header is not readable",
  wal_header_checksum_invalid: "its header checksum fails",
  wal_page_size_mismatch: "its page size differs from the database's",
};

type State =
  | { status: "idle" }
  | { status: "loading" }
  | { status: "shown"; data: CaseSqliteInspect; wal: string | null }
  | { status: "failed"; message: string };

function buttonLabel(status: State["status"], done: boolean): string {
  if (status === "loading") return "Inspecting…";
  return done ? "Inspect again" : "Inspect";
}

function failure(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === "not_sqlite") return "This file does not start with the SQLite header, so it is not inspected.";
    if (err.code === "source_unavailable") return "An exhibit can’t be read as it was added.";
    if (err.code === "snapshot_changed") return "The case changed since this was opened: select the exhibit again.";
    if (err.code === "wal_is_database") return "Name another exhibit as the WAL.";
    if (err.code === "unreadable_header") return "The database header is not readable.";
  }
  return errorText(err, "The database could not be inspected.");
}

function where(l: SqliteCellLocation): string {
  if (l.source === "wal") return `WAL frame ${l.frame}, page ${l.page} · cell ${l.cell_offset} · WAL byte ${l.file_offset}`;
  return `DB page ${l.page} · cell ${l.cell_offset} · byte ${l.file_offset}`;
}

function wantOf(l: SqliteCellLocation): PageWant {
  return l.source === "wal" && l.frame != null ? { source: "wal", frame: l.frame } : { source: "db", page: l.page };
}

function HexButton({ label, onOpen }: { label: string; onOpen: () => void }) {
  return (
    <button type="button" className={a.pivot} onClick={onOpen} aria-label={label}>
      Hex
    </button>
  );
}

function Rows({ payload, onOpen }: { payload: SqliteInspectPayload; onOpen: (o: Open) => void }) {
  const [table, setTable] = useState("");
  const [state, setState] = useState("");
  const [all, setAll] = useState(false);
  const tables = useMemo(() => [...new Set(payload.rows.map((r) => r.table))], [payload]);
  const states = useMemo(() => [...new Set(payload.rows.map((r) => r.state))], [payload]);
  const rows = payload.rows.filter((r) => (!table || r.table === table) && (!state || r.state === state));
  const shown = all ? rows : rows.slice(0, FIRST_ROWS);
  if (payload.n_rows === 0) return <p className={m.muted}>No rows in any rowid table.</p>;
  return (
    <>
      <div className={m.head}>
        <h4 className={c.sub}>
          Rows ({rows.length}
          {rows.length !== payload.n_rows ? ` of ${payload.n_rows}` : ""})
        </h4>
        <div className={m.headTools}>
          <label className={m.small}>
            Table{" "}
            <select value={table} onChange={(ev) => setTable(ev.target.value)} aria-label="Row table">
              <option value="">All tables</option>
              {tables.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
          </label>
          <label className={m.small}>
            State{" "}
            <select value={state} onChange={(ev) => setState(ev.target.value)} aria-label="Row state">
              <option value="">All states</option>
              {states.map((t) => (
                <option key={t} value={t}>
                  {ROW_STATE[t]}
                </option>
              ))}
            </select>
          </label>
        </div>
      </div>
      <div className={m.tableWrap}>
        <table className={m.table} aria-label="Rows with byte offsets" data-testid="sqlite-rows">
          <thead>
            <tr>
              <th scope="col">Row</th>
              <th scope="col">Where</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((r) => {
              const at = r.current ?? r.main;
              if (!at) return null;
              return (
                <tr key={`${r.table}:${r.rowid}`} data-table={r.table} data-rowid={r.rowid} data-state={r.state}>
                  <td>
                    {r.table} rowid {r.rowid}
                    <span className={e.sub}>
                      {ROW_STATE[r.state]}
                      {r.proved_by_frame != null ? `, frame ${r.proved_by_frame}` : ""}
                    </span>
                    <span className={e.sub}>
                      {r.payload_bytes} bytes · {r.storage.join(", ")}
                      {r.overflow_pages.length ? ` · overflow ${r.overflow_pages.join(", ")}` : ""}
                    </span>
                    <span className={e.sub}>#{r.payload_digest}</span>
                  </td>
                  <td>
                    {r.current && <span className={e.sub} data-field="current">Now: {where(r.current)}</span>}
                    {r.main && (r.state !== "allocated" || r.main.source !== r.current?.source) && (
                      <span className={e.sub} data-field="main">
                        Main file: {where(r.main)}
                      </span>
                    )}
                    <HexButton
                      label={`Hex of ${r.table} rowid ${r.rowid}`}
                      onOpen={() =>
                        onOpen({
                          want: wantOf(at),
                          highlight: { offset: at.cell_offset, length: null, label: `Cell of rowid ${r.rowid}` },
                          title: `${r.table} rowid ${r.rowid} · ${at.source === "wal" ? `WAL frame ${at.frame}` : `DB page ${at.page}`}`,
                        })
                      }
                    />
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {rows.length > FIRST_ROWS && (
        <button type="button" className={a.pivot} onClick={() => setAll(!all)}>
          {all ? `Show the first ${FIRST_ROWS}` : `Show all ${rows.length}`}
        </button>
      )}
      {payload.rows_truncated && <p className={m.small}>Listing the first {payload.rows.length} of {payload.n_rows} rows.</p>}
    </>
  );
}

function Frames({ payload, onOpen }: { payload: SqliteInspectPayload; onOpen: (o: Open) => void }) {
  const wal = payload.wal;
  if (!wal) return null;
  if (!wal.usable)
    return (
      <p className={m.warnNote} data-testid="sqlite-wal-unusable">
        The WAL {wal.file_id} is not used: {UNUSABLE[wal.unusable_reason ?? ""] ?? "it could not be read"}.
      </p>
    );
  return (
    <>
      <h4 className={c.sub}>WAL frames ({wal.n_frames})</h4>
      <p className={m.small}>
        {wal.file_id} · salts {wal.header?.salt1}, {wal.header?.salt2} · checkpoint sequence {wal.header?.checkpoint_seq}
      </p>
      <div className={m.tableWrap}>
        <table className={m.table} aria-label="WAL frames" data-testid="sqlite-frames">
          <thead>
            <tr>
              <th scope="col">Frame</th>
              <th scope="col">State</th>
            </tr>
          </thead>
          <tbody>
            {wal.frames.map((f) => (
              <tr key={f.frame} data-frame={f.frame} data-state={f.state}>
                <td>
                  {f.frame}
                  <span className={e.sub}>
                    page {f.page}
                    {f.owner ? ` (${f.owner})` : ""}
                  </span>
                  <span className={e.sub}>WAL byte {f.frame_offset}</span>
                  <span className={e.sub}>
                    salts {f.salt1}, {f.salt2}
                  </span>
                </td>
                <td>
                  {FRAME_STATE[f.state]}
                  <span className={e.sub}>
                    {f.commit_size ? `commit, ${f.commit_size} pages` : "not a commit"}
                    {f.current ? " · read now" : ""}
                  </span>
                  <span className={e.sub}>{COMPARE[f.compare]}</span>
                  {f.page >= 1 && (
                    <HexButton
                      label={`Hex of WAL frame ${f.frame}`}
                      onOpen={() => onOpen({ want: { source: "wal", frame: f.frame }, highlight: null, title: `WAL frame ${f.frame} · page ${f.page}` })}
                    />
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function Unallocated({ payload, onOpen }: { payload: SqliteInspectPayload; onOpen: (o: Open) => void }) {
  return (
    <>
      <h4 className={c.sub}>Unallocated space in pages ({payload.n_free_space})</h4>
      {payload.n_free_space === 0 ? (
        <p className={m.muted}>No freeblocks and no non-zero gaps.</p>
      ) : (
        <div className={m.tableWrap}>
          <table className={m.table} aria-label="Unallocated space" data-testid="sqlite-free">
            <thead>
              <tr>
                <th scope="col">Where</th>
                <th scope="col">Status</th>
              </tr>
            </thead>
            <tbody>
              {payload.free_space.map((f) => (
                <tr key={`${f.source}:${f.frame ?? ""}:${f.page}:${f.offset}`} data-kind={f.kind} data-page={f.page} data-offset={f.offset}>
                  <td>
                    {f.source === "wal" ? `WAL frame ${f.frame}, page ${f.page}` : `DB page ${f.page}`}
                    <span className={e.sub}>
                      {f.kind === "freeblock" ? "Freeblock" : "Gap before the cell content"}, {f.size} bytes at {f.offset}
                    </span>
                    <span className={e.sub}>
                      {f.source === "wal" ? "WAL" : "file"} byte {f.file_offset} · {f.nonzero_bytes} non-zero
                    </span>
                  </td>
                  <td>
                    Unallocated, status unknown{" "}
                    <HexButton
                      label={`Hex of unallocated space at page ${f.page} offset ${f.offset}`}
                      onOpen={() =>
                        onOpen({
                          want: f.source === "wal" && f.frame != null ? { source: "wal", frame: f.frame } : { source: "db", page: f.page },
                          highlight: { offset: f.offset, length: f.size, label: f.kind === "freeblock" ? "Freeblock" : "Gap" },
                          title: `Unallocated space · ${f.source === "wal" ? `WAL frame ${f.frame}` : `DB page ${f.page}`}`,
                        })
                      }
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <h4 className={c.sub}>Freelist pages ({payload.n_freelist})</h4>
      {payload.n_freelist === 0 ? (
        <p className={m.muted}>The freelist is empty.</p>
      ) : (
        <div className={m.tableWrap}>
          <table className={m.table} aria-label="Freelist pages" data-testid="sqlite-freelist">
            <thead>
              <tr>
                <th scope="col">Page</th>
                <th scope="col">Status</th>
              </tr>
            </thead>
            <tbody>
              {payload.freelist.map((f) => (
                <tr key={f.page} data-page={f.page} data-kind={f.kind}>
                  <td>
                    {f.page}
                    <span className={e.sub}>
                      {f.kind === "trunk" ? "trunk" : "leaf"} · file byte {f.file_offset}
                    </span>
                    <span className={e.sub}>{f.nonzero_bytes} non-zero bytes</span>
                  </td>
                  <td>
                    Possible remnants{" "}
                    <HexButton
                      label={`Hex of freelist page ${f.page}`}
                      onOpen={() => onOpen({ want: { source: "db", page: f.page }, highlight: null, title: `Freelist page ${f.page}` })}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function Schema({ payload }: { payload: SqliteInspectPayload }) {
  return (
    <>
      <h4 className={c.sub}>Schema ({payload.tables.length})</h4>
      <div className={m.tableWrap}>
        <table className={m.table} aria-label="Tables and schema" data-testid="sqlite-tables">
          <thead>
            <tr>
              <th scope="col">Name</th>
              <th scope="col">Rows</th>
            </tr>
          </thead>
          <tbody>
            {payload.tables.map((t) => (
              <tr key={t.name} data-name={t.name}>
                <td>
                  {t.name} <span className={m.small}>{t.type}</span>
                  {t.sql && <span className={s.sql}>{t.sql}</span>}
                  {!t.in_current && <span className={e.sub}>Not in the committed WAL state</span>}
                  {!t.in_main && <span className={e.sub}>Only in the WAL</span>}
                  <span className={e.sub}>root page {t.root_page ?? "–"}</span>
                </td>
                <td>
                  {t.without_rowid ? "not listed (WITHOUT ROWID)" : t.n_rows_current ?? "–"}
                  {t.n_rows_main != null && t.n_rows_main !== t.n_rows_current && (
                    <span className={e.sub}>main file: {t.n_rows_main}</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function Pages({ payload, onOpen }: { payload: SqliteInspectPayload; onOpen: (o: Open) => void }) {
  const [all, setAll] = useState(false);
  const shown = all ? payload.pages : payload.pages.slice(0, 50);
  return (
    <>
      <h4 className={c.sub}>Pages ({payload.n_pages})</h4>
      <div className={m.tableWrap}>
        <table className={m.table} aria-label="Pages" data-testid="sqlite-pages">
          <thead>
            <tr>
              <th scope="col">Page</th>
              <th scope="col">Role</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((p) => (
              <tr key={p.page} data-page={p.page} data-role={p.role}>
                <td>
                  {p.page}
                  <span className={e.sub}>byte {p.file_offset}</span>
                </td>
                <td>
                  {ROLE[p.role] ?? p.role}
                  {p.owner && <span className={e.sub}>{p.owner}</span>}
                  {p.wal_frames.length > 0 && <span className={e.sub}>WAL frames {p.wal_frames.join(", ")}</span>}
                  <HexButton label={`Hex of page ${p.page}`} onOpen={() => onOpen({ want: { source: "db", page: p.page }, highlight: null, title: `DB page ${p.page}` })} />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {payload.pages.length > 50 && (
        <button type="button" className={a.pivot} onClick={() => setAll(!all)}>
          {all ? "Show the first 50" : `Show all ${payload.pages.length}`}
        </button>
      )}
    </>
  );
}

export function SqliteInspect({
  caseId,
  fileId,
  filename,
  sources,
}: {
  caseId: string;
  fileId: string;
  filename: string;
  sources: ArtifactSourceStatus[];
}) {
  const others = sources.filter((x) => x.file_id !== fileId && x.kind !== "message");
  const guess = others.find((x) => x.filename === `${filename}-wal`)?.file_id ?? "";
  const [wal, setWal] = useState(guess);
  const [state, setState] = useState<State>({ status: "idle" });
  const [open, setOpen] = useState<Open | null>(null);
  const live = useRef(true);
  useEffect(() => {
    live.current = true;
    return () => {
      live.current = false;
    };
  }, []);

  const run = async () => {
    setState({ status: "loading" });
    setOpen(null);
    const named = wal || null;
    try {
      const data = await sqliteInspectApi.run(caseId, fileId, named);
      if (live.current) setState({ status: "shown", data, wal: named });
    } catch (err) {
      if (live.current) setState({ status: "failed", message: failure(err) });
    }
  };

  const shown = state.status === "shown" ? state : null;
  const payload = shown?.data.result.payload ?? null;
  const result = shown?.data.result;
  const walUsed = shown?.wal ?? null;
  return (
    <section className={t.tool} aria-label="Inspect" data-testid="sqlite-inspect">
      <h4 className={t.title}>SQLite pages</h4>
      <ExperimentalNotice gate="Page-level reading without a validation population: carved rows and freed space are leads to verify against the original, never recovered facts." />
      <p className={m.small}>
        Reads this SQLite database’s pages directly. No SQL from the file is run and the exhibit is not changed. Name its WAL to
        compare uncheckpointed frames.
      </p>
      <div className={s.controls}>
        <label className={m.small}>
          WAL file{" "}
          <select value={wal} onChange={(ev) => setWal(ev.target.value)} aria-label="WAL file">
            <option value="">None</option>
            {others.map((x) => (
              <option key={x.file_id} value={x.file_id}>
                {x.file_id} {x.filename}
              </option>
            ))}
          </select>
        </label>
        <button type="button" className={e.action} onClick={() => void run()} disabled={state.status === "loading"}>
          {buttonLabel(state.status, payload != null)}
        </button>
      </div>
      {state.status === "failed" && (
        <p className={e.warn} role="alert">
          {state.message}
        </p>
      )}
      {payload && result && (
        <>
          <p className={m.warnNote} data-testid="sqlite-notice">
            {payload.notice}
          </p>
          {result.status !== "ready" && (
            <p className={m.warnNote} data-testid="sqlite-partial">
              Partial: {result.reasons.map((r) => REASON[r] ?? r.replaceAll("_", " ")).join("; ")}.
            </p>
          )}
          <dl className={e.meta}>
            <dt>Parser</dt>
            <dd>
              {payload.parser} {payload.parser_version}
            </dd>
            <dt>Bytes read</dt>
            <dd>
              {payload.n_bytes.toLocaleString("en-GB")} <span className={a.mono}>SHA-256 {payload.file_sha256}</span>
            </dd>
            <dt>Pages</dt>
            <dd data-field="pages">
              {payload.header.page_count_file} × {payload.header.page_size} bytes · {payload.header.text_encoding}
              {payload.header.wal_mode ? " · WAL mode" : ""}
            </dd>
            <dt>Freelist</dt>
            <dd>
              {payload.header.freelist_count} pages (trunk {payload.header.freelist_trunk || "none"})
            </dd>
            {payload.wal && (
              <>
                <dt>WAL</dt>
                <dd className={a.mono}>
                  {payload.wal.file_id} · {payload.wal.n_bytes.toLocaleString("en-GB")} bytes · SHA-256 {payload.wal.file_sha256}
                </dd>
              </>
            )}
          </dl>
          <Schema payload={payload} />
          <Rows key={result.result_id} payload={payload} onOpen={setOpen} />
          <Frames payload={payload} onOpen={setOpen} />
          <Unallocated payload={payload} onOpen={setOpen} />
          <Pages payload={payload} onOpen={setOpen} />
          {open && <PageBytes caseId={caseId} fileId={fileId} wal={walUsed} open={open} onClose={() => setOpen(null)} />}
        </>
      )}
    </section>
  );
}
