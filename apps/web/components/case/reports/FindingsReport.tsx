"use client";

// Reports > Findings report: choose the findings, preview exactly what the report holds and
// what it leaves out (references and their status, your notes and redacted copies on the cited
// records, the originals), print it (print/PDF: only the document prints), or download the
// structured report (canonical JSON from the API, recorded in the case history). The case's
// retention policy may need an acknowledgement first; that acknowledgement is then the primary
// action. Every citation links back to the exact record in Evidence.
import { useEffect, useMemo, useState } from "react";
import { errorText, retentionWarns } from "@/lib/api/client";
import { findingsApi, type CaseFindingOut } from "@/lib/api/findings";
import { reviewApi } from "@/lib/api/review";
import { redactionApi } from "@/lib/api/redaction";
import { useWorkspace } from "@/components/cases/workspace";
import { useCaseShell } from "@/components/shell/caseShellContext";
import {
  AvailabilityState,
  Button,
  HelpTip,
  Panel,
  Timestamp,
} from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import {
  refHref,
  refId,
  refLabel,
  REF_STATUS,
  saveBlob,
} from "../findings/refs";
import f from "../findings/findings.module.css";

type Extra = {
  notes: { id: string; body: string; stale: boolean }[];
  redacted: number;
};

function NotesCell({ ex, show }: { ex: Extra | undefined; show: boolean }) {
  if (!ex) return <>–</>;
  if (!show || !ex.notes.length) return <>{ex.notes.length} not included</>;
  return (
    <>
      {ex.notes.map((nt) => (
        <p key={nt.id} className={f.prose}>
          {nt.body}
        </p>
      ))}
    </>
  );
}

export function FindingsReport() {
  const w = useWorkspace();
  const { review, base } = useCaseShell();
  const caseId = w.caseData.case_id;
  const [list, setList] = useState<CaseFindingOut[] | null>(null);
  const [error, setError] = useState("");
  const [picked, setPicked] = useState<Set<string> | null>(null);
  const [extra, setExtra] = useState<Map<string, Extra>>(new Map());
  const [noteText, setNoteText] = useState(false);
  const [busy, setBusy] = useState(false);
  const [needsAck, setNeedsAck] = useState<string | null>(null);
  const [done, setDone] = useState("");

  useEffect(() => {
    if (review.active) return;
    let live = true;
    findingsApi
      .list(caseId)
      .then((r) => {
        if (!live) return;
        setList(r.findings);
        setPicked(
          (p) => p ?? new Set(r.findings.map((x) => x.finding.finding_id)),
        );
      })
      .catch(
        (e: unknown) =>
          live && setError(errorText(e, "The findings could not be read.")),
      );
    return () => {
      live = false;
    };
  }, [caseId, w.epoch, review.active]);

  const chosen = useMemo(
    () => (list ?? []).filter((x) => picked?.has(x.finding.finding_id)),
    [list, picked],
  );
  const cited = useMemo(
    () => [
      ...new Set(chosen.flatMap((x) => x.sources.map((s) => s.artifact_id))),
    ],
    [chosen],
  );

  // Notes and redacted copies on the cited records (read, never copied into the download).
  useEffect(() => {
    let live = true;
    const missing = cited.filter((a) => !extra.has(a));
    if (!missing.length) return;
    void Promise.all(
      missing.map(async (a): Promise<[string, Extra]> => {
        const [item, red] = await Promise.all([
          reviewApi.item(caseId, a).catch(() => null),
          redactionApi.list(caseId, a).catch(() => null),
        ]);
        return [
          a,
          {
            notes: (item?.notes ?? []).map((n) => ({
              id: n.note_id,
              body: n.body,
              stale: n.stale,
            })),
            redacted: (red?.redactions ?? []).filter(
              (r) => r.derivative.status === "approved",
            ).length,
          },
        ];
      }),
    ).then((pairs) => {
      if (live) setExtra((m) => new Map([...m, ...pairs]));
    });
    return () => {
      live = false;
    };
  }, [cited, caseId, extra]);

  if (review.active)
    return (
      <Panel title="Findings report" titleId="findings-report-h">
        <AvailabilityState
          kind="unavailable"
          title="Withheld during the review session"
          inline
        />
      </Panel>
    );

  const download = async (ack = false) => {
    setBusy(true);
    setError("");
    setDone("");
    try {
      const blob = await findingsApi.report(
        caseId,
        chosen.map((x) => x.finding.finding_id),
        ack,
      );
      const sha = (JSON.parse(await blob.text()) as { document_sha256: string })
        .document_sha256;
      saveBlob(
        `ryuzaki-findings-${caseId.slice(0, 8)}-${sha.slice(0, 12)}.json`,
        blob,
      );
      setNeedsAck(null);
      setDone(
        `Downloaded ${chosen.length} finding${chosen.length === 1 ? "" : "s"} (document ${sha.slice(0, 12)}). Recorded in the case history.`,
      );
    } catch (e) {
      if (retentionWarns(e))
        setNeedsAck(
          errorText(
            e,
            "The case's retention policy asks you to acknowledge a warning first.",
          ),
        );
      else setError(errorText(e, "The report could not be made."));
    } finally {
      setBusy(false);
    }
  };

  const nNotes = cited.reduce(
    (n, a) => n + (extra.get(a)?.notes.length ?? 0),
    0,
  );
  const nRedacted = cited.reduce(
    (n, a) => n + (extra.get(a)?.redacted ?? 0),
    0,
  );
  const nStale = chosen.reduce(
    (n, x) => n + x.sources.filter((s) => s.status !== "ok").length,
    0,
  );
  const toggle = (id: string) =>
    setPicked((p) => {
      const next = new Set(p ?? []);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <div className={f.split}>
      <Panel
        title="Findings report"
        titleId="findings-report-h"
        className={f.noPrint}
        help={
          <HelpTip title="Findings report">
            Your findings with the references that support them. Print it for a
            human-readable copy, or download the structured report: canonical
            JSON with a SHA-256, recorded in the case history. Neither copies
            message text, notes, originals or redacted copies; evidence goes out
            only through the exhibit package.
          </HelpTip>
        }
      >
        {error && (
          <p className={f.error} role="alert">
            {error}
          </p>
        )}
        {!list && <p className={u.muted}>Reading the findings…</p>}
        {list && !list.length && (
          <AvailabilityState
            kind="empty"
            title="No finding to report"
            inline
            action={{
              label: "Record a finding",
              onClick: () => w.go({ tab: "findings", params: {} }, true),
            }}
          >
            The report lists findings you record in Findings.
          </AvailabilityState>
        )}
        {list && list.length > 0 && (
          <div className={f.steps}>
            <div>
              <p className={f.label}>Findings in the report</p>
              <ul className={f.picks} aria-label="Findings in the report">
                {list.map((x, i) => (
                  <li key={x.finding.finding_id}>
                    <label>
                      <input
                        type="checkbox"
                        checked={!!picked?.has(x.finding.finding_id)}
                        onChange={() => toggle(x.finding.finding_id)}
                      />
                      <span>
                        {i + 1}. {x.finding.statement}
                      </span>
                    </label>
                  </li>
                ))}
              </ul>
            </div>
            <div>
              <p className={f.label}>What the report includes</p>
              <ul className={f.refList} aria-label="What the report includes">
                <li>
                  <span>
                    Findings: statement, rationale, uncertainty, open questions
                  </span>
                  <span className={u.num}>{chosen.length}</span>
                </li>
                <li>
                  <span>Source references (ids, each with its status now)</span>
                  <span className={u.num}>
                    {cited.length}
                    {nStale > 0 && (
                      <span className={f.warnText}>
                        {" "}
                        · {nStale} not resolving
                      </span>
                    )}
                  </span>
                </li>
              </ul>
              <p className={f.label}>What it leaves out</p>
              <ul className={f.refList} aria-label="What the report leaves out">
                <li>
                  <span>Your review notes on the cited records</span>
                  <span className={u.num}>{nNotes}</span>
                </li>
                <li>
                  <span>Approved redacted copies of cited records</span>
                  <span className={u.num}>{nRedacted}</span>
                </li>
                <li>
                  <span>Originals and message text of the cited records</span>
                  <span className={u.num}>{cited.length}</span>
                </li>
              </ul>
              <label
                className={f.stepRow}
                style={{ marginTop: 8, fontSize: "var(--fs-sm)" }}
              >
                <input
                  type="checkbox"
                  checked={noteText}
                  onChange={(e) => setNoteText(e.target.checked)}
                />
                Show note text in the preview and print (not in the download)
              </label>
            </div>
            {needsAck && (
              <div className={f.ack} role="alert">
                <p>{needsAck}</p>
                <div className={f.actions}>
                  <Button
                    variant="primary"
                    disabled={busy}
                    onClick={() => void download(true)}
                  >
                    Acknowledge and download (recorded)
                  </Button>
                  <Button variant="ghost" onClick={() => setNeedsAck(null)}>
                    Cancel
                  </Button>
                </div>
              </div>
            )}
            <div className={f.actions}>
              <Button
                icon="reports"
                disabled={!chosen.length}
                onClick={() => window.print()}
              >
                Print or save as PDF
              </Button>
              {!needsAck && (
                <Button
                  variant="primary"
                  icon="arrow-down"
                  disabled={busy || !chosen.length}
                  onClick={() => void download()}
                >
                  {busy ? "Preparing…" : "Download structured report"}
                </Button>
              )}
              <Button
                small
                variant="ghost"
                icon="evidence"
                onClick={() => w.go({ tab: "evidence", params: {} }, true)}
              >
                Build an exhibit package
              </Button>
            </div>
            {done && (
              <p className={f.note} role="status">
                {done}
              </p>
            )}
          </div>
        )}
      </Panel>

      <Panel
        title="Report preview"
        titleId="report-preview-h"
        className={f.printable}
        flush
        data-testid="report-preview"
      >
        <article className={f.doc} aria-label="Findings report preview">
          <header className={f.docHead}>
            <h3>{w.caseData.name}: findings</h3>
            <p>
              Case {caseId.slice(0, 8)} · {chosen.length} finding
              {chosen.length === 1 ? "" : "s"} · prepared{" "}
              <Timestamp value={new Date()} style="date" />
            </p>
            <p className={u.muted}>
              Investigator findings with their source references. Originals,
              message text, notes and redacted copies are not included.
            </p>
          </header>
          {!chosen.length && <p className={u.muted}>No finding selected.</p>}
          {chosen.map((x) => {
            const n = (list ?? []).indexOf(x) + 1;
            return (
              <section
                key={x.finding.finding_id}
                className={f.docFinding}
                aria-label={`Finding ${n}`}
              >
                <h4>Finding {n}</h4>
                <p className={f.prose}>{x.finding.statement}</p>
                <p className={f.label}>Rationale</p>
                <p className={f.prose}>{x.finding.rationale}</p>
                <p className={f.label}>Uncertainty</p>
                <p className={f.prose}>{x.finding.uncertainty}</p>
                {x.finding.open_questions && (
                  <>
                    <p className={f.label}>Open questions</p>
                    <p className={f.prose}>{x.finding.open_questions}</p>
                  </>
                )}
                <table className={f.docTable}>
                  <caption className={u.srOnly}>
                    References of finding {n}
                  </caption>
                  <thead>
                    <tr>
                      <th scope="col">Reference</th>
                      <th scope="col">Record</th>
                      <th scope="col">Status</th>
                      <th scope="col">Notes</th>
                    </tr>
                  </thead>
                  <tbody>
                    {x.finding.refs.map((r, i) => {
                      const s = x.sources[i];
                      const ex = s ? extra.get(s.artifact_id) : undefined;
                      return (
                        <tr key={refId(r)}>
                          <td>
                            <a
                              href={refHref(base, r)}
                              className={u.link}
                              title="Open the exact record in Evidence"
                            >
                              {refLabel(r)}
                            </a>
                          </td>
                          <td className={u.mono}>{refId(r)}</td>
                          <td>{REF_STATUS[s?.status ?? "ok"] ?? s?.status}</td>
                          <td>
                            <NotesCell ex={ex} show={noteText} />
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
                <p className={u.muted}>
                  Revision {x.revision} · saved <Timestamp value={x.saved_at} />
                </p>
              </section>
            );
          })}
        </article>
      </Panel>
    </div>
  );
}
