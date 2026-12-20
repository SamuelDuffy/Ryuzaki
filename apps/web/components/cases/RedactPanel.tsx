"use client";

// RP10: the "Redaction" section of the detail pane. "Redact" opens Redact mode (RedactEditor);
// a copy made there is listed with its leakage checks, which run at once. A failed check blocks
// approval. An approved copy can be exported; revoking deletes its file (the record stays in the
// case history). Copies are shown only through the audited routes and held in memory only.
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, errorText } from "@/lib/api/client";
import type { ArtifactRow } from "@/lib/api/artifacts";
import { CHECK_NAME, redactionApi, type LeakageCheck, type RedactedContent, type Redaction } from "@/lib/api/redaction";
import { RedactEditor, type RedactKind } from "./RedactEditor";
import a from "./artifacts.module.css";
import e from "./evidence.module.css";
import r from "./review.module.css";
import t from "./tools.module.css";
import x from "./redact.module.css";

type Shown = { id: string; content: RedactedContent | null; url: string | null };
type Run = (what: string, f: () => Promise<void>) => Promise<void>;

const STATUS: Record<string, string> = { pending: "Pending approval", approved: "Approved", revoked: "Revoked" };
const RESULT: Record<LeakageCheck["status"], string> = { pass: "Pass", fail: "Fail", not_applicable: "n/a" };
const CODE_TEXT: Record<string, string> = {
  leakage_check_failed: "A leakage check failed: the copy can’t be approved or exported.",
  view_changed: "The text changed since it was opened. Open it again.",
  revision_incompatible: "This exhibit changed since the list was read.",
  conflict: "A copy with these redactions already exists.",
  derivative_state: "This copy can’t do that in its current state.",
};

function failure(err: unknown, what: string): string {
  const known = err instanceof ApiError && err.code ? CODE_TEXT[err.code] : undefined;
  return known ?? errorText(err, what);
}

function save(name: string, blob: Blob) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

/** "0 of 1": how many redacted values (or pixels, words, chunks) were found of those checked. */
const found = (c: LeakageCheck) =>
  c.status === "not_applicable" ? "–" : `${c.n_found.toLocaleString("en-GB")} of ${c.n_checked.toLocaleString("en-GB")}`;

function Checks({ red }: { red: Redaction }) {
  const rep = red.report;
  const failed = rep.checks.filter((c) => c.status === "fail").length;
  return (
    <>
      <p className={x.verdict} data-testid="leakage-verdict" data-passed={rep.passed ? "true" : "false"}>
        {rep.passed ? "Leakage checks passed" : `Leakage checks failed (${failed} of ${rep.checks.length})`}
        <span className={e.sub}>
          {rep.n_values === 1 ? "1 redacted value" : `${rep.n_values} redacted values`} looked for · check revision {rep.check_revision} · report{" "}
          {rep.report_sha256.slice(0, 12)}
        </span>
      </p>
      <table className={`${x.checks} ${x.report}`} aria-label="Leakage checks">
        <colgroup>
          <col />
          <col className={x.cFound} />
          <col className={x.cResult} />
        </colgroup>
        <thead>
          <tr>
            <th scope="col">Check</th>
            <th scope="col">Found</th>
            <th scope="col">Result</th>
          </tr>
        </thead>
        <tbody>
          {rep.checks.map((c) => (
            <tr key={c.check_id} data-check={c.check_id} data-status={c.status}>
              <th scope="row">
                {CHECK_NAME[c.check_id] ?? c.check_id}
                <span className={e.sub}>{c.detail}</span>
              </th>
              <td>{found(c)}</td>
              <td className={x.result} title={c.status === "not_applicable" ? "Not applicable" : undefined}>
                {RESULT[c.status]}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </>
  );
}

function ShownCopy({ red, shown }: { red: Redaction; shown: Shown }) {
  let body;
  if (shown.url)
    body = (
      <figure className={a.figure}>
        {/* An object URL of the audited bytes: next/image can't take it. */}
        {/* eslint-disable-next-line @next/next/no-img-element */}
        <img src={shown.url} alt={red.alt_text} />
      </figure>
    );
  else if (shown.content?.text != null) body = <p>{shown.content.text}</p>;
  else
    body = (
      <table className={a.cells} aria-label="Redacted record">
        <tbody>
          {(shown.content?.cells ?? []).map((c, i) => (
            <tr key={`${i}:${c.column}`}>
              <th scope="row">{c.column}</th>
              <td>{c.value || "–"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    );
  return (
    <div className={e.text} data-testid="redacted-content">
      {body}
      <span className={e.sub}>The redacted copy. Recorded in the case history.</span>
    </div>
  );
}

function CopyDetail({
  caseId,
  red,
  busy,
  run,
  onChanged,
  keepUrl,
}: {
  caseId: string;
  red: Redaction;
  busy: boolean;
  run: Run;
  onChanged: (red?: Redaction) => Promise<void>;
  keepUrl: (b: Blob) => string;
}) {
  const [shown, setShown] = useState<Shown | null>(null);
  const d = red.derivative;
  const id = d.derivative_id;
  const live = d.status !== "revoked";
  const show = () =>
    run("The copy could not be shown.", async () => {
      if (red.target === "image") setShown({ id, content: null, url: keepUrl(await redactionApi.image(caseId, id)) });
      else setShown({ id, content: await redactionApi.content(caseId, id), url: null });
    });
  const revoke = () => {
    if (!window.confirm("Revoke this redacted copy? Its file is deleted; the record stays in the case history.")) return;
    void run("The copy could not be revoked.", async () => {
      await redactionApi.revoke(caseId, id);
      setShown(null);
      await onChanged();
    });
  };
  return (
    <div className={x.copy} data-testid="redaction-copy">
      <dl className={e.meta}>
        <dt>Copy</dt>
        <dd className={a.mono}>{id}</dd>
        <dt>Status</dt>
        <dd data-testid="redaction-status">{STATUS[d.status] ?? d.status}</dd>
        <dt>Original</dt>
        <dd className={a.mono}>
          {d.file_id} · {d.file_sha256.slice(0, 16)}
        </dd>
      </dl>
      <Checks red={red} />
      {!red.report.passed && d.status === "pending" && (
        <p className={r.warn} role="status">
          Approval is blocked until every check passes. Make a new copy that covers what was found.
        </p>
      )}
      <div className={r.inline}>
        <button type="button" className={r.btn} disabled={busy} onClick={() => void run("The checks could not be run.", async () => onChanged(await redactionApi.check(caseId, id)))}>
          Run checks again
        </button>
        {d.status === "pending" && (
          <button
            type="button"
            className={r.btn}
            disabled={busy || !red.report.passed}
            onClick={() =>
              void run("The copy could not be approved.", async () => {
                await redactionApi.approve(caseId, id);
                await onChanged();
              })
            }
          >
            Approve copy
          </button>
        )}
        {live && (
          <button type="button" className={r.btn} disabled={busy} onClick={revoke}>
            Revoke copy
          </button>
        )}
        {live && red.available && (
          <button type="button" className={r.btn} disabled={busy} onClick={() => void show()}>
            Show redacted copy
          </button>
        )}
        {d.status === "approved" && (
          <button
            type="button"
            className={r.btn}
            disabled={busy}
            onClick={() => void run("The copy could not be exported.", async () => save(`${d.file_id}-redacted-${id.slice(0, 12)}.json`, await redactionApi.exportPackage(caseId, id)))}
          >
            Export copy
          </button>
        )}
      </div>
      {shown && shown.id === id && live && <ShownCopy red={red} shown={shown} />}
    </div>
  );
}

function CopyList({ list, pick, onPick }: { list: Redaction[]; pick: string | null; onPick: (id: string) => void }) {
  if (!list.length) return null;
  return (
    <table className={x.checks} aria-label="Redacted copies of this item">
      <thead>
        <tr>
          <th scope="col">Copy</th>
          <th scope="col">Status</th>
          <th scope="col">Checks</th>
        </tr>
      </thead>
      <tbody>
        {list.map((d) => (
          <tr key={d.derivative.derivative_id} aria-selected={d.derivative.derivative_id === pick}>
            <th scope="row">
              <button type="button" className={r.btnQuiet} onClick={() => onPick(d.derivative.derivative_id)}>
                {d.derivative.derivative_id.slice(0, 8)}
              </button>
            </th>
            <td>{STATUS[d.derivative.status] ?? d.derivative.status}</td>
            <td>{d.report.passed ? "Passed" : "Failed"}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function redactKind(row: ArtifactRow): RedactKind | null {
  const loc = row.ref.locator;
  if (row.kind === "message" || row.kind === "record") return row.kind;
  if (row.kind === "image" && loc.kind === "image" && !loc.region) return "image";
  return null;
}

export function RedactPanel({ caseId, row }: { caseId: string; row: ArtifactRow }) {
  const kind = redactKind(row);
  const [list, setList] = useState<Redaction[]>([]);
  const [pick, setPick] = useState<string | null>(null);
  const [mode, setMode] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const live = useRef(true);
  const urls = useRef<string[]>([]);

  useEffect(() => {
    live.current = true;
    const held = urls.current;
    return () => {
      live.current = false;
      held.forEach((u) => URL.revokeObjectURL(u));
    };
  }, []);

  const keepUrl = (blob: Blob) => {
    const u = URL.createObjectURL(blob);
    urls.current.push(u);
    return u;
  };

  const refresh = useCallback(async () => {
    const got = await redactionApi.list(caseId, row.artifact_id);
    if (live.current) setList(got.redactions);
  }, [caseId, row.artifact_id]);

  const run: Run = async (what, f) => {
    setBusy(true);
    setError("");
    try {
      await f();
    } catch (err) {
      if (live.current) setError(failure(err, what));
    } finally {
      if (live.current) setBusy(false);
    }
  };

  useEffect(() => {
    if (kind) refresh().catch((err: unknown) => live.current && setError(failure(err, "The redacted copies could not be listed.")));
  }, [kind, refresh]);

  if (!kind) return null;
  const current = list.find((d) => d.derivative.derivative_id === pick) ?? null;
  const onChanged = async (red?: Redaction) => {
    if (red) setList((l) => l.map((d) => (d.derivative.derivative_id === red.derivative.derivative_id ? red : d)));
    else await refresh();
  };

  return (
    <section className={t.bare} aria-label="Redaction" data-testid="redact-panel">
      <div className={x.head}>
        <span className={r.live}>{list.length ? `${list.length} redacted ${list.length === 1 ? "copy" : "copies"}` : "No redacted copy yet."}</span>
        <button
          type="button"
          className={r.btn}
          aria-pressed={mode}
          onClick={() => {
            setMode((m) => !m);
            setError("");
          }}
        >
          Redact
        </button>
      </div>
      <CopyList list={list} pick={pick} onPick={setPick} />
      {mode && (
        <RedactEditor
          caseId={caseId}
          row={row}
          kind={kind}
          run={run}
          busy={busy}
          onMade={(red) => {
            setList((l) => [...l, red]);
            setPick(red.derivative.derivative_id);
            setMode(false);
          }}
        />
      )}
      {current && <CopyDetail key={current.derivative.derivative_id} caseId={caseId} red={current} busy={busy} run={run} onChanged={onChanged} keepUrl={keepUrl} />}
      {error && (
        <p className={r.warn} role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
