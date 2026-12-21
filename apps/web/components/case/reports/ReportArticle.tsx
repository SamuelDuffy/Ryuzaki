"use client";

// The examiner report as a document (FF12): the draft preview and a reopened retained report
// render through this one component, so what prints is what was previewed. One finding per
// section; its citations in a labelled table (record, reference, status, disposition, notes,
// what is included). Every reference links to the exact record in Evidence.
import type { ReactNode } from "react";
import type { ExaminerReportReopened } from "@/lib/api/examinerReport";
import { Timestamp } from "@/components/ui";
import { refHref, refId, refLabel } from "../findings/refs";
import u from "@/components/ui/ui.module.css";
import f from "../findings/findings.module.css";

export type ArticleRow = {
  key: string;
  record: string;
  label: string;
  href: string;
  id: string;
  status: ReactNode;
  disposition: string;
  notes: ReactNode;
  included: string;
};

export type ArticleFinding = {
  key: string;
  n: number;
  statement: string;
  rationale: string;
  uncertainty: string;
  openQuestions: string;
  fromLead: string | null;
  revision: number;
  savedAt: string;
  rows: ArticleRow[];
};

export const REVIEW_STATE: Record<string, string> = {
  reviewed: "Reviewed",
  needs_follow_up: "Needs follow-up",
  not_relevant: "Not relevant",
};

export function disposition(
  state: string | null | undefined,
  bookmarked: boolean,
  nTags: number,
): string {
  const parts = [state ? (REVIEW_STATE[state] ?? state) : "Not reviewed"];
  if (bookmarked) parts.push("bookmarked");
  if (nTags) parts.push(`${nTags} tag${nTags === 1 ? "" : "s"}`);
  return parts.join(", ");
}

export function ReportArticle({
  title,
  meta,
  note,
  findings,
  empty,
  label,
}: {
  title: string;
  meta: ReactNode;
  note: ReactNode;
  findings: ArticleFinding[];
  empty: string;
  label: string;
}) {
  return (
    <article className={f.doc} aria-label={label}>
      <header className={f.docHead}>
        <h3>{title}</h3>
        <p>{meta}</p>
        <div className={u.muted}>{note}</div>
      </header>
      {!findings.length && <p className={u.muted}>{empty}</p>}
      {findings.map((x) => (
        <section
          key={x.key}
          className={f.docFinding}
          aria-label={`Finding ${x.n}`}
        >
          <h4>Finding {x.n}</h4>
          <p className={f.prose}>{x.statement}</p>
          <p className={f.label}>Rationale</p>
          <p className={f.prose}>{x.rationale}</p>
          <p className={f.label}>Uncertainty</p>
          <p className={f.prose}>{x.uncertainty}</p>
          {x.openQuestions && (
            <>
              <p className={f.label}>Open questions</p>
              <p className={f.prose}>{x.openQuestions}</p>
            </>
          )}
          {x.fromLead && (
            <p className={u.muted}>
              Started from a promoted lead review; the statement is the
              examiner&apos;s own.
            </p>
          )}
          <table className={f.docTable}>
            <caption className={u.srOnly}>References of finding {x.n}</caption>
            <thead>
              <tr>
                <th scope="col">Record</th>
                <th scope="col">Reference</th>
                <th scope="col">Status</th>
                <th scope="col">Disposition</th>
                <th scope="col">Notes</th>
                <th scope="col">Included</th>
              </tr>
            </thead>
            <tbody>
              {x.rows.map((r) => (
                <tr key={r.key}>
                  <td>{r.record}</td>
                  <td>
                    <a
                      href={r.href}
                      className={u.link}
                      title="Open the exact record in Evidence"
                    >
                      {r.label}
                    </a>
                    <div className={`${u.mono} ${u.muted}`} title={r.id}>
                      {r.id.length > 22 ? `${r.id.slice(0, 20)}…` : r.id}
                    </div>
                  </td>
                  <td>{r.status}</td>
                  <td>{r.disposition}</td>
                  <td>{r.notes}</td>
                  <td>{r.included}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <p className={u.muted}>
            Revision {x.revision} · saved <Timestamp value={x.savedAt} />
          </p>
        </section>
      ))}
    </article>
  );
}

type Retained = NonNullable<ExaminerReportReopened["document"]>;
type RetainedRecord = Retained["records"][number];
type Now = ExaminerReportReopened["citations_now"][number] | undefined;

function retainedStatus(rec: RetainedRecord, now: Now): ReactNode {
  const atIssue =
    rec.status === "available" ? (
      "Resolved at issue"
    ) : (
      <span className={f.warnText}>{rec.detail}</span>
    );
  const expired =
    now && now.status !== "available" && rec.status === "available";
  return (
    <>
      {atIssue}
      {expired && <div className={f.warnText}>Now: {now.detail}</div>}
    </>
  );
}

function retainedNotes(rec: RetainedRecord): ReactNode {
  const ns = rec.review.notes ?? [];
  if (!ns.length) return "None";
  return (
    <>
      {ns.map((nt) => {
        if (nt.body == null)
          return (
            <span key={nt.note_id}>
              Not included ({nt.body_length} characters)
            </span>
          );
        return (
          <p key={nt.note_id} className={f.prose}>
            {nt.body}
          </p>
        );
      })}
    </>
  );
}

function retainedRow(rec: RetainedRecord, now: Now, base: string): ArticleRow {
  const inc = [
    rec.original.status === "included" ? "original" : "",
    ...rec.derivatives.map((d) =>
      d.kind === "redacted" ? "redacted copy" : d.kind,
    ),
  ].filter(Boolean);
  return {
    key: rec.artifact_id,
    record: `R${rec.index + 1}`,
    label: refLabel(rec.ref),
    href: refHref(base, rec.ref),
    id: refId(rec.ref),
    status: retainedStatus(rec, now),
    disposition: disposition(
      rec.review.state,
      rec.review.bookmarked,
      (rec.review.tags ?? []).length,
    ),
    notes: retainedNotes(rec),
    included: inc.length ? inc.join(", ") : "Reference only",
  };
}

/** A reopened retained report as article findings (exactly the issued document). */
export function retainedArticle(
  retained: ExaminerReportReopened,
  base: string,
): ArticleFinding[] {
  const doc = retained.document;
  if (!doc) return [];
  return doc.findings.map((x) => ({
    key: x.finding.finding_id,
    n: x.number,
    statement: x.finding.statement,
    rationale: x.finding.rationale,
    uncertainty: x.finding.uncertainty,
    openQuestions: x.finding.open_questions,
    fromLead: x.finding.from_lead_review ?? null,
    revision: x.revision,
    savedAt: x.saved_at,
    rows: x.record_indexes.flatMap((i) => {
      const rec = doc.records[i];
      return rec ? [retainedRow(rec, retained.citations_now[i], base)] : [];
    }),
  }));
}
