"use client";

// Reports > Examiner report (FF12): choose the findings; their cited records are resolved now
// through the shared citation resolver and listed once, with their review disposition and what
// can be included (the original, an image preview, an approved redacted copy: each an explicit
// tick, none by default). Note text is included only with its own tick. The preview is the
// report document; "Print or save as PDF" prints only that document. "Issue report" keeps one
// verified, immutable ZIP (structured report, printable page, citations and the RP09 exhibit
// package of the cited records) recorded in the case history, then saves it byte for byte. A
// citation that no longer resolves blocks issuing until the examiner chooses to list it with its
// reason. The case's retention policy may need an acknowledgement first; that acknowledgement is
// then the primary action. When an issued report is reopened, the preview shows that retained
// version instead of the draft.
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { errorText, retentionWarns } from "@/lib/api/client";
import { findingsApi, type CaseFindingOut } from "@/lib/api/findings";
import {
  examinerReportApi,
  type ExaminerReportPlan,
  type ExaminerReportRecord,
  type ExaminerReportReopened,
  type ReportPlanRecord,
} from "@/lib/api/examinerReport";
import { reviewApi } from "@/lib/api/review";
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
import {
  disposition,
  ReportArticle,
  retainedArticle,
  type ArticleFinding,
} from "./ReportArticle";
import r from "./reports.module.css";

type Note = { id: string; body: string; stale: boolean };

const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? "" : "s"}`;

function size(n: number | null | undefined): string {
  if (n == null) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

function toggled(s: Set<string>, id: string): Set<string> {
  const next = new Set(s);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  return next;
}

function draftStatus(
  rec: ReportPlanRecord | undefined,
  status: string | undefined,
): ReactNode {
  if (!rec) return REF_STATUS[status ?? "ok"] ?? status;
  if (rec.citation.status === "available") return "Resolves";
  return (
    <span className={f.warnText}>
      {rec.citation.detail ?? rec.citation.reason}
    </span>
  );
}

function draftNotes(shown: Note[], n: number): ReactNode {
  if (shown.length)
    return (
      <>
        {shown.map((nt) => (
          <p key={nt.id} className={f.prose}>
            {nt.body}
          </p>
        ))}
      </>
    );
  return n ? `${n} not included` : "None";
}

export function FindingsReport({
  retained,
  onIssued,
  onCloseRetained,
}: {
  /** A reopened issued report: the preview shows it instead of the draft. */
  retained: ExaminerReportReopened | null;
  onIssued: (rec: ExaminerReportRecord) => void;
  onCloseRetained: () => void;
}) {
  const w = useWorkspace();
  const { review, base } = useCaseShell();
  const caseId = w.caseData.case_id;
  const [list, setList] = useState<CaseFindingOut[] | null>(null);
  const [error, setError] = useState("");
  const [picked, setPicked] = useState<Set<string> | null>(null);
  const [plan, setPlan] = useState<ExaminerReportPlan | null>(null);
  const [notes, setNotes] = useState<Map<string, Note[]>>(new Map());
  const [noteText, setNoteText] = useState(false);
  const [originals, setOriginals] = useState<Set<string>>(new Set());
  const [previews, setPreviews] = useState<Set<string>>(new Set());
  const [redacted, setRedacted] = useState<Set<string>>(new Set());
  const [acceptUnavailable, setAcceptUnavailable] = useState(false);
  const [busy, setBusy] = useState(false);
  const [needsAck, setNeedsAck] = useState<{
    text: string;
    issue: boolean;
  } | null>(null);
  const [done, setDone] = useState("");

  useEffect(() => {
    if (review.active) return;
    let live = true;
    findingsApi
      .list(caseId)
      .then((res) => {
        if (!live) return;
        setList(res.findings);
        setPicked(
          (p) => p ?? new Set(res.findings.map((x) => x.finding.finding_id)),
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
  const chosenKey = chosen
    .map((x) => `${x.finding.finding_id}.${x.revision}`)
    .join(",");

  // The cited records, resolved now (metadata only; nothing is recorded).
  useEffect(() => {
    if (review.active || !chosen.length) {
      setPlan(null);
      return;
    }
    let live = true;
    examinerReportApi
      .plan(
        caseId,
        chosen.map((x) => x.finding.finding_id),
      )
      .then((p) => live && setPlan(p))
      .catch(
        (e: unknown) =>
          live &&
          setError(errorText(e, "The cited records could not be resolved.")),
      );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [caseId, chosenKey, review.active, w.epoch]);

  const records = useMemo(() => plan?.records ?? [], [plan]);
  const byId = useMemo(
    () => new Map(records.map((x) => [x.plan.artifact_id, x])),
    [records],
  );
  const index = useMemo(
    () => new Map(records.map((x, i) => [x.plan.artifact_id, i])),
    [records],
  );

  // Note text on the cited records, read only when the examiner ticks it.
  useEffect(() => {
    if (!noteText) return;
    const missing = records.filter(
      (x) => x.plan.n_notes > 0 && !notes.has(x.plan.artifact_id),
    );
    if (!missing.length) return;
    let live = true;
    void Promise.all(
      missing.map(async (x): Promise<[string, Note[]]> => {
        const item = await reviewApi
          .item(caseId, x.plan.artifact_id)
          .catch(() => null);
        return [
          x.plan.artifact_id,
          (item?.notes ?? []).map((n) => ({
            id: n.note_id,
            body: n.body,
            stale: n.stale,
          })),
        ];
      }),
    ).then((pairs) => {
      if (live) setNotes((m) => new Map([...m, ...pairs]));
    });
    return () => {
      live = false;
    };
  }, [noteText, records, caseId, notes]);

  if (review.active)
    return (
      <Panel title="Examiner report" titleId="findings-report-h">
        <AvailabilityState
          kind="unavailable"
          title="Withheld during the review session"
          inline
        />
      </Panel>
    );

  const avail = (x: ReportPlanRecord) => x.citation.status === "available";
  const ticked = (x: ReportPlanRecord) =>
    originals.has(x.plan.artifact_id) && avail(x);
  const nUnavailable = plan?.n_unavailable ?? 0;
  const nNotes = records.reduce((n, x) => n + x.plan.n_notes, 0);
  const nOriginals = records.filter(ticked).length;
  const nPreviews = records.filter((x) =>
    previews.has(x.plan.artifact_id),
  ).length;
  const textOriginals = records.filter(
    (x) => ticked(x) && x.plan.original_has_message_text,
  ).length;
  const blocked = nUnavailable > 0 && !acceptUnavailable;

  const issue = async (ack = false) => {
    setBusy(true);
    setError("");
    setDone("");
    try {
      const out = await examinerReportApi.issue(
        caseId,
        {
          finding_ids: chosen.map((x) => x.finding.finding_id),
          include_note_text: noteText,
          include_originals: records
            .filter(ticked)
            .map((x) => x.plan.artifact_id),
          include_previews: records
            .filter((x) => previews.has(x.plan.artifact_id))
            .map((x) => x.plan.artifact_id),
          include_redacted: [...redacted],
          accept_unavailable: acceptUnavailable,
        },
        ack,
      );
      const rec = out.record;
      const blob = await examinerReportApi.download(
        caseId,
        rec.report_id,
        "zip",
        ack,
      );
      saveBlob(rec.file_name, blob);
      setNeedsAck(null);
      const passed = out.checks.filter((c) => c.ok).length;
      setDone(
        `Issued report ${rec.report_id.slice(0, 8)} (SHA-256 ${rec.package_sha256.slice(0, 12)}): ${passed} of ${out.checks.length} offline checks passed, retained and recorded in the case history.`,
      );
      onIssued(rec);
    } catch (e) {
      if (retentionWarns(e))
        setNeedsAck({
          text: errorText(
            e,
            "The case's retention policy asks you to acknowledge a warning first.",
          ),
          issue: true,
        });
      else setError(errorText(e, "The report could not be issued."));
    } finally {
      setBusy(false);
    }
  };

  const downloadJson = async (ack = false) => {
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
        `Downloaded ${plural(chosen.length, "finding")} (document ${sha.slice(0, 12)}). Recorded in the case history.`,
      );
    } catch (e) {
      if (retentionWarns(e))
        setNeedsAck({
          text: errorText(
            e,
            "The case's retention policy asks you to acknowledge a warning first.",
          ),
          issue: false,
        });
      else setError(errorText(e, "The report could not be made."));
    } finally {
      setBusy(false);
    }
  };

  const toggle = (id: string) => setPicked((p) => toggled(p ?? new Set(), id));

  // The draft as a document.
  const draftRow = (
    ref: CaseFindingOut["finding"]["refs"][number],
    s: CaseFindingOut["sources"][number] | undefined,
  ) => {
    const aid = s?.artifact_id ?? refId(ref);
    const rec = byId.get(aid);
    const inc = [
      rec && ticked(rec) ? "original" : "",
      previews.has(aid) ? "preview" : "",
    ].filter(Boolean);
    const pos = index.get(aid);
    return {
      key: refId(ref),
      record: pos === undefined ? "" : `R${pos + 1}`,
      label: refLabel(ref),
      href: refHref(base, ref),
      id: refId(ref),
      status: draftStatus(rec, s?.status),
      disposition: rec
        ? disposition(
            rec.plan.review_state,
            rec.plan.bookmarked,
            rec.plan.n_tags,
          )
        : "",
      notes: draftNotes(
        noteText ? (notes.get(aid) ?? []) : [],
        rec?.plan.n_notes ?? 0,
      ),
      included: inc.length ? inc.join(", ") : "Reference only",
    };
  };
  const draft: ArticleFinding[] = chosen.map((x) => ({
    key: x.finding.finding_id,
    n: (list ?? []).indexOf(x) + 1,
    statement: x.finding.statement,
    rationale: x.finding.rationale,
    uncertainty: x.finding.uncertainty,
    openQuestions: x.finding.open_questions,
    fromLead: x.finding.from_lead_review ?? null,
    revision: x.revision,
    savedAt: x.saved_at,
    rows: x.finding.refs.map((ref, i) => draftRow(ref, x.sources[i])),
  }));

  const doc = retained?.document ?? null;
  const retainedFindings = retained ? retainedArticle(retained, base) : [];

  return (
    <div className={f.split}>
      <Panel
        title="Examiner report"
        titleId="findings-report-h"
        className={f.noPrint}
        help={
          <HelpTip title="Examiner report">
            Your findings with the records they cite, each resolved now and
            listed once with its review disposition. Tick what the report
            carries: originals, previews, approved redacted copies and note text
            are never included by default, and message text is never copied.
            Issuing keeps one verified ZIP (a structured report, this printable
            page, the citations and an offline exhibit package) and records its
            SHA-256 in the case history; reopen or download that exact version
            from Issued reports.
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
          <div className={`${f.steps} ${r.fitAll}`}>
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
              <p className={f.label}>Cited records</p>
              {!plan && chosen.length > 0 && (
                <p className={u.muted}>Resolving the cited records…</p>
              )}
              {plan && (
                <div className={r.scroll}>
                  <table className={r.table} aria-label="Cited records">
                    <thead>
                      <tr>
                        <th scope="col">Record</th>
                        <th scope="col">Reference</th>
                        <th scope="col">Status now</th>
                        <th scope="col">Disposition</th>
                        <th scope="col">Include</th>
                      </tr>
                    </thead>
                    <tbody>
                      {records.map((x, i) => {
                        const p = x.plan;
                        const label = `R${i + 1} (${p.ref.file_id})`;
                        return (
                          <tr key={p.artifact_id} data-record={p.ref.file_id}>
                            <td>
                              R{i + 1}
                              <div className={u.muted}>
                                {x.cited_by.map((n) => `F${n}`).join(", ")}
                              </div>
                            </td>
                            <td>
                              <a href={refHref(base, p.ref)} className={u.link}>
                                {refLabel(p.ref)}
                              </a>
                              <div className={u.muted}>
                                {p.kind ?? "unknown type"}
                              </div>
                            </td>
                            <td>
                              {avail(x) ? (
                                "Resolves"
                              ) : (
                                <span className={f.warnText}>
                                  {x.citation.detail ?? x.citation.reason}
                                </span>
                              )}
                            </td>
                            <td>
                              {disposition(
                                p.review_state,
                                p.bookmarked,
                                p.n_tags,
                              )}
                              {p.n_notes > 0 && (
                                <div className={u.muted}>
                                  {plural(p.n_notes, "note")}
                                </div>
                              )}
                            </td>
                            <td>
                              <div className={r.ticks}>
                                <label>
                                  <input
                                    type="checkbox"
                                    disabled={!avail(x)}
                                    checked={ticked(x)}
                                    aria-label={`Include the original of ${label}`}
                                    onChange={() =>
                                      setOriginals((s) =>
                                        toggled(s, p.artifact_id),
                                      )
                                    }
                                  />
                                  Original {size(p.original_bytes)}
                                  {p.original_has_message_text && (
                                    <span className={f.warnText}>
                                      {" "}
                                      · holds message text
                                    </span>
                                  )}
                                </label>
                                {p.preview_possible && (
                                  <label>
                                    <input
                                      type="checkbox"
                                      checked={previews.has(p.artifact_id)}
                                      aria-label={`Include the preview of ${label}`}
                                      onChange={() =>
                                        setPreviews((s) =>
                                          toggled(s, p.artifact_id),
                                        )
                                      }
                                    />
                                    Preview (derivative)
                                  </label>
                                )}
                                {p.redacted_copies?.map((c) => (
                                  <label key={c.derivative_id}>
                                    <input
                                      type="checkbox"
                                      checked={redacted.has(c.derivative_id)}
                                      aria-label={`Include the redacted copy of ${label}`}
                                      onChange={() =>
                                        setRedacted((s) =>
                                          toggled(s, c.derivative_id),
                                        )
                                      }
                                    />
                                    Redacted copy (not the original)
                                  </label>
                                ))}
                              </div>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
              <label className={`${f.stepRow} ${r.opt}`}>
                <input
                  type="checkbox"
                  checked={noteText}
                  onChange={(e) => setNoteText(e.target.checked)}
                />
                Include note text ({plural(nNotes, "note")}) in the preview,
                print and issued report
              </label>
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
                  <span>
                    Source references with status and review disposition
                  </span>
                  <span className={u.num}>
                    {records.length}
                    {nUnavailable > 0 && (
                      <span className={f.warnText}>
                        {" "}
                        · {nUnavailable} not resolving
                      </span>
                    )}
                  </span>
                </li>
                <li>
                  <span>Original exhibits (ticked)</span>
                  <span className={u.num}>{nOriginals}</span>
                </li>
                <li>
                  <span>
                    Derivatives: previews and redacted copies (ticked)
                  </span>
                  <span className={u.num}>{nPreviews + redacted.size}</span>
                </li>
                <li>
                  <span>Note text</span>
                  <span className={u.num}>{noteText ? nNotes : 0}</span>
                </li>
                <li>
                  <span>Method versions and the offline exhibit package</span>
                  <span className={u.num}>1</span>
                </li>
              </ul>
              <p className={f.label}>What it leaves out</p>
              <ul className={f.refList} aria-label="What the report leaves out">
                <li>
                  <span>Your review notes on the cited records</span>
                  <span className={u.num}>{noteText ? 0 : nNotes}</span>
                </li>
                <li>
                  <span>Originals and message text of the cited records</span>
                  <span className={u.num}>{records.length - nOriginals}</span>
                </li>
                <li>
                  <span>Account and conversation names</span>
                  <span className={u.num}>{records.length}</span>
                </li>
              </ul>
            </div>

            {textOriginals > 0 && (
              <p className={f.warnText} role="note">
                {plural(textOriginals, "ticked original")} hold
                {textOriginals === 1 ? "s" : ""} message text: the package will
                carry it.
              </p>
            )}
            {nUnavailable > 0 && (
              <div className={f.ack} role="alert">
                <p>
                  {plural(nUnavailable, "cited record")} no longer resolve
                  {nUnavailable === 1 ? "s" : ""} in the case. Edit the
                  findings, or issue the report with{" "}
                  {nUnavailable === 1 ? "it" : "them"} listed with the reason.
                </p>
                <label className={f.stepRow}>
                  <input
                    type="checkbox"
                    checked={acceptUnavailable}
                    onChange={(e) => setAcceptUnavailable(e.target.checked)}
                  />
                  List the unresolved citations in the report
                </label>
              </div>
            )}
            {needsAck && (
              <div className={f.ack} role="alert">
                <p>{needsAck.text}</p>
                <div className={f.actions}>
                  <Button
                    variant="primary"
                    disabled={busy}
                    onClick={() =>
                      void (needsAck.issue ? issue(true) : downloadJson(true))
                    }
                  >
                    {needsAck.issue
                      ? "Acknowledge and issue (recorded)"
                      : "Acknowledge and download (recorded)"}
                  </Button>
                  <Button variant="ghost" onClick={() => setNeedsAck(null)}>
                    Cancel
                  </Button>
                </div>
              </div>
            )}
            <div className={f.actions}>
              {!needsAck && (
                <Button
                  variant="primary"
                  icon="arrow-down"
                  disabled={busy || !chosen.length || !plan || blocked}
                  onClick={() => void issue()}
                >
                  {busy ? "Issuing…" : "Issue report"}
                </Button>
              )}
              <Button
                icon="reports"
                disabled={!chosen.length || !!retained}
                onClick={() => window.print()}
              >
                Print or save as PDF
              </Button>
              <Button
                small
                variant="ghost"
                disabled={busy || !chosen.length}
                onClick={() => void downloadJson()}
              >
                Download structured report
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

      {retained ? (
        <Panel
          title="Issued report (retained version)"
          titleId="report-preview-h"
          className={f.printable}
          flush
          data-testid="retained-report"
          actions={
            <div className={`${f.actions} ${f.noPrint}`}>
              <Button
                small
                icon="reports"
                disabled={!doc}
                onClick={() => window.print()}
              >
                Print
              </Button>
              <Button small variant="ghost" onClick={onCloseRetained}>
                Back to the draft
              </Button>
            </div>
          }
        >
          {doc ? (
            <ReportArticle
              label="Issued report"
              title={`${doc.case_name}: examiner report`}
              meta={
                <>
                  Report {doc.report_id.slice(0, 8)} ·{" "}
                  {plural(doc.findings.length, "finding")} ·{" "}
                  {plural(doc.records.length, "cited record")} · issued{" "}
                  <Timestamp value={doc.issued_at} />
                </>
              }
              note={
                <>
                  Retained version, byte for byte as issued (SHA-256{" "}
                  {retained.record.package_sha256.slice(0, 12)}).
                  {doc.n_unavailable > 0 &&
                    ` ${plural(doc.n_unavailable, "citation")} did not resolve at issue.`}
                  {retained.n_expired > 0 && (
                    <span className={f.warnText}>
                      {" "}
                      {plural(retained.n_expired, "citation")} no longer resolve
                      {retained.n_expired === 1 ? "s" : ""} in the case now.
                    </span>
                  )}
                </>
              }
              findings={retainedFindings}
              empty="No finding."
            />
          ) : (
            <div className={f.pad}>
              <AvailabilityState
                kind="unavailable"
                title="The retained report can't be shown"
                inline
              >
                {retained.integrity.detail}
              </AvailabilityState>
            </div>
          )}
        </Panel>
      ) : (
        <Panel
          title="Report preview"
          titleId="report-preview-h"
          className={f.printable}
          flush
          data-testid="report-preview"
        >
          <ReportArticle
            label="Findings report preview"
            title={`${w.caseData.name}: examiner report`}
            meta={
              <>
                Case {caseId.slice(0, 8)} · {plural(chosen.length, "finding")} ·{" "}
                {plural(records.length, "cited record")} · prepared{" "}
                <Timestamp value={new Date()} style="date" />
              </>
            }
            note={
              <>
                Investigator findings with their cited records. Included:{" "}
                {[
                  nOriginals ? plural(nOriginals, "original") : "",
                  nPreviews ? plural(nPreviews, "preview") : "",
                  redacted.size ? plural(redacted.size, "redacted copy") : "",
                  noteText ? "note text" : "",
                ]
                  .filter(Boolean)
                  .join(", ") || "references only"}
                . Message text is never copied.
              </>
            }
            findings={draft}
            empty="No finding selected."
          />
        </Panel>
      )}
    </div>
  );
}
