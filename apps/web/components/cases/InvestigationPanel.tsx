"use client";

// AI-1: the Investigation section of the Overview tab. An investigation job is pinned to the
// case snapshot and an exhibit set; its agent (the deterministic search-and-rules baseline, or a
// local model when one is configured) reads the case only through read-only tools and writes
// lead drafts. Jobs, then the selected job's leads, one per row. Every lead is labelled
// "Draft, not verified": opening the originals is the reviewer's step, never the agent's.
// "Send to review" queues a lead into lead review (AI-3, the Drafted leads section below); the
// server refuses a lead drafted on an earlier snapshot. The row then shows the review's state.
import { expectKeys } from "@/lib/api/shape";
import { useCallback, useEffect, useState } from "react";
import { errorText } from "@/lib/api/client";
import { artifactParam, type ArtifactRef } from "@/lib/api/artifacts";
import type { MessageRef } from "@/lib/api/types";
import { investigationsApi, type InvestigationOut, type LeadDraft } from "@/lib/api/investigations";
import { leadReviewsApi, type LeadReviewOut } from "@/lib/api/leadReviews";
import { messageParam } from "@/lib/evidenceView";
import { refLabel } from "./HypothesesPanel";
import { STATE as REVIEW_STATE } from "./LeadReviewPanel";
import type { Workspace } from "./workspace";
import e from "./evidence.module.css";
import h from "./hypotheses.module.css";
import m from "./modules.module.css";
import v from "./caseView.module.css";

type Go = Workspace["go"];

export const NOT_VERIFIED = "Draft, not verified";

const STATUS: Record<string, string> = {
  created: "Not run",
  completed: "Completed",
  inconclusive: "Inconclusive",
  budget_exhausted: "Budget spent",
  failed: "Failed",
};

const REASON: Record<string, string> = {
  no_queries: "no search terms in the objective",
  no_hits: "no search hits",
  insufficient_support: "no lead with two distinct matching texts",
  budget_exhausted: "a budget ran out",
  snapshot_changed: "the case changed since the job was pinned",
  agent_unavailable: "the local model is not available",
};

const AGENT: Record<string, string> = {
  deterministic_baseline: "Search and rules baseline",
  local_model: "Local model",
};

function openRef(r: ArtifactRef, go: Go) {
  const l = r.locator;
  const merge =
    l.kind === "message"
      ? messageParam({ case_id: r.case_id, file_id: r.file_id, file_sha256: r.file_sha256, parse_revision: r.parse_revision, row_index: l.row_index } as MessageRef)
      : { x: artifactParam(r) };
  go({ tab: "evidence", merge }, true);
}

function Refs({ refs, label, go }: { refs: ArtifactRef[]; label: string; go: Go }) {
  if (!refs.length) return <p className={m.small}>None.</p>;
  return (
    <ul className={h.sources} aria-label={label}>
      {refs.map((r, i) => (
        <li key={i}>
          <button type="button" className={m.link} onClick={() => openRef(r, go)}>
            {refLabel(r)}
          </button>
        </li>
      ))}
    </ul>
  );
}

function openReview(go: Go, reviewId: string) {
  go({ merge: { ld: reviewId } });
  requestAnimationFrame(() => document.getElementById("leads-h")?.scrollIntoView({ block: "start" }));
}

function ReviewCell({
  job,
  lead,
  review,
  busy,
  onSend,
  go,
}: {
  job: InvestigationOut;
  lead: LeadDraft;
  review: LeadReviewOut | undefined;
  busy: boolean;
  onSend: (l: LeadDraft) => void;
  go: Go;
}) {
  if (review)
    return (
      <>
        {REVIEW_STATE[review.state]}{" "}
        <button type="button" className={m.link} onClick={() => openReview(go, review.review_id)}>
          Open review
        </button>
      </>
    );
  if (!job.current) return <span className={m.small}>Case changed: run again</span>;
  return (
    <button type="button" className={m.link} disabled={busy} onClick={() => onSend(lead)}>
      Send to review
    </button>
  );
}

function Leads({
  job,
  leads,
  reviews,
  busy,
  onSend,
  go,
}: {
  job: InvestigationOut;
  leads: LeadDraft[];
  reviews: LeadReviewOut[];
  busy: boolean;
  onSend: (l: LeadDraft) => void;
  go: Go;
}) {
  const id = job.job.job_id.slice(0, 8);
  if (!leads.length)
    return <p className={v.none}>No leads: {REASON[job.run?.inconclusive_reason ?? ""] ?? "nothing was drafted"}.</p>;
  return (
    <>
      <div className={m.tableWrap}>
        <table className={m.table} aria-label={`Leads of job ${id}`}>
          <thead>
            <tr>
              <th scope="col">Lead</th>
              <th scope="col">Status</th>
              <th scope="col">Scoped claim</th>
              <th scope="col" className={m.num}>Supporting</th>
              <th scope="col" className={m.num}>Contrary</th>
              <th scope="col">Review</th>
            </tr>
          </thead>
          <tbody>
            {leads.map((l) => (
              <tr key={l.lead_id} data-lead={l.lead_id}>
                <th scope="row">{l.lead_id}</th>
                <td>{l.status === "draft" ? NOT_VERIFIED : "Unresolved, not verified"}</td>
                <td>{l.scoped_claim}</td>
                <td className={m.num}>{l.supporting_refs.length}</td>
                <td className={m.num}>{l.contrary_refs.length}</td>
                <td>
                  <ReviewCell
                    job={job}
                    lead={l}
                    review={reviews.find((r) => r.job_id === l.job_id && r.lead_id === l.lead_id)}
                    busy={busy}
                    onSend={onSend}
                    go={go}
                  />
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {leads.map((l) => (
        <details key={l.lead_id} className={m.fold}>
          <summary>
            {l.lead_id} details · {NOT_VERIFIED}
          </summary>
          <dl className={h.text}>
            <dt>Question</dt>
            <dd>{l.question}</dd>
            <dt>Uncertainty</dt>
            <dd>{l.uncertainty}</dd>
            <dt>Alternative explanation</dt>
            <dd>{l.alternative_explanation}</dd>
            <dt>What would tell them apart</dt>
            <dd>{l.discriminator}</dd>
            <dt>Supporting ({l.supporting_refs.length})</dt>
            <dd>
              <Refs refs={l.supporting_refs} label={`${l.lead_id} supporting`} go={go} />
            </dd>
            <dt>Contrary ({l.contrary_refs.length})</dt>
            <dd>
              <Refs refs={l.contrary_refs} label={`${l.lead_id} contrary`} go={go} />
            </dd>
          </dl>
        </details>
      ))}
    </>
  );
}

function NewJob({ busy, onCreate }: { busy: boolean; onCreate: (question: string, queries: string[], exhibits: string[]) => void }) {
  const [question, setQuestion] = useState("");
  const [queries, setQueries] = useState("");
  const [exhibits, setExhibits] = useState("");
  const qs = queries.split("\n").map((x) => x.trim()).filter(Boolean);
  const ex = exhibits.split(/[\s,]+/).map((x) => x.trim().toUpperCase()).filter(Boolean);
  const exOk = ex.every((x) => /^E[1-9][0-9]{0,3}$/.test(x));
  const ok = question.trim().length > 0 && qs.length <= 8 && exOk;
  return (
    <form
      className={m.form}
      aria-label="New investigation job"
      onSubmit={(ev) => {
        ev.preventDefault();
        if (ok) onCreate(question.trim(), qs, ex);
      }}
    >
      <label className={m.field}>
        Question
        <input className={m.search} maxLength={300} value={question} onChange={(x) => setQuestion(x.target.value)} />
      </label>
      <label className={m.field}>
        Search queries (one per line, optional)
        <textarea rows={2} value={queries} onChange={(x) => setQueries(x.target.value)} />
      </label>
      <label className={m.field}>
        Exhibits (blank for all)
        <input className={m.short} placeholder="E1, E2" value={exhibits} onChange={(x) => setExhibits(x.target.value)} />
      </label>
      {!exOk && <p className={e.warn}>Exhibits are written E1, E2 …</p>}
      <button type="submit" className={e.action} disabled={!ok || busy}>
        Create and run
      </button>
    </form>
  );
}

export function InvestigationPanel({ caseId, go }: { caseId: string; go: Go }) {
  const [jobs, setJobs] = useState<InvestigationOut[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [leads, setLeads] = useState<LeadDraft[] | null>(null);
  const [reviews, setReviews] = useState<LeadReviewOut[]>([]);

  const loadReviews = useCallback(
    () =>
      leadReviewsApi
        .list(caseId)
        .then((r) => setReviews(expectKeys(r, "reviews").reviews))
        .catch((x: unknown) => setError(errorText(x, "The lead reviews could not be read."))),
    [caseId],
  );

  const load = useCallback(
    () =>
      investigationsApi
        .list(caseId)
        .then((r) => setJobs(expectKeys(r, "jobs").jobs))
        .catch((x: unknown) => setError(errorText(x, "The investigation jobs could not be read."))),
    [caseId],
  );
  useEffect(() => {
    void load();
  }, [load]);

  const show = useCallback(
    (jobId: string) => {
      setOpen(jobId);
      setLeads(null);
      void loadReviews();
      investigationsApi
        .leads(caseId, jobId)
        .then((r) => setLeads(expectKeys(r, "leads").leads))
        .catch((x: unknown) => setError(errorText(x, "The leads could not be read.")));
    },
    [caseId, loadReviews],
  );

  const send = async (lead: LeadDraft) => {
    setBusy(true);
    setError(null);
    try {
      const r = await leadReviewsApi.queue(caseId, lead);
      setReviews((xs) => [...xs.filter((x) => x.review_id !== r.review_id), r]);
      openReview(go, r.review_id);
    } catch (x) {
      setError(errorText(x, "The lead could not be sent to review."));
      await load();
    } finally {
      setBusy(false);
    }
  };

  const runJob = async (jobId: string) => {
    setBusy(true);
    setError(null);
    try {
      await investigationsApi.run(caseId, jobId);
      await load();
      show(jobId);
    } catch (x) {
      setError(errorText(x, "The investigation run failed."));
    } finally {
      setBusy(false);
    }
  };

  const create = async (question: string, queries: string[], exhibits: string[]) => {
    setBusy(true);
    setError(null);
    try {
      const out = await investigationsApi.create(caseId, { question, queries, exhibits, agent_kind: "deterministic_baseline" });
      setAdding(false);
      await investigationsApi.run(caseId, out.job.job_id);
      await load();
      show(out.job.job_id);
    } catch (x) {
      setError(errorText(x, "The investigation job could not be created."));
      await load();
    } finally {
      setBusy(false);
    }
  };

  const shown = [...(jobs ?? [])].reverse();
  const selected = shown.find((j) => j.job.job_id === open);
  return (
    <section className={v.panel} aria-labelledby="investigation-h" data-testid="investigation">
      <div className={v.panelHead}>
        <h2 id="investigation-h">
          Investigation <span className={m.experimental}>Experimental</span>
        </h2>
        <button type="button" className={e.clear} onClick={() => setAdding((x) => !x)} aria-expanded={adding}>
          {adding ? "Cancel" : "New job"}
        </button>
      </div>
      <p className={v.panelNote}>
        An agent searches the exhibits you authorize, through the same read-only views as this workspace, and drafts leads with
        supporting and contrary evidence. Each job is pinned to the case as it is now and has fixed limits. Leads are drafts, not
        verified: open each original before relying on one.
      </p>
      {adding && <NewJob busy={busy} onCreate={(q, qs, ex) => void create(q, qs, ex)} />}
      {error && (
        <p className={e.warn} role="alert">
          {error}
        </p>
      )}
      {jobs && !jobs.length && <p className={v.none}>No investigation jobs yet.</p>}
      {shown.length > 0 && (
        <div className={m.tableWrap}>
          <table className={m.table} aria-label="Investigation jobs">
            <thead>
              <tr>
                <th scope="col">Created (UTC)</th>
                <th scope="col">Question</th>
                <th scope="col">Agent</th>
                <th scope="col">Exhibits</th>
                <th scope="col">Status</th>
                <th scope="col" className={m.num}>Tool calls</th>
                <th scope="col" className={m.num}>Records read</th>
                <th scope="col" className={m.num}>Leads</th>
                <th scope="col">Open</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((j) => {
                const r = j.run;
                const when = new Date(j.job.created_at).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short", timeZone: "UTC" });
                return (
                  <tr key={j.job.job_id} data-job={j.job.job_id}>
                    <th scope="row">{when}</th>
                    <td>{j.job.objective.question}</td>
                    <td>
                      {AGENT[j.job.agent.kind] ?? j.job.agent.kind}
                      <span className={m.small}> {j.job.agent.version}</span>
                    </td>
                    <td>{j.job.authorized_exhibits.join(", ")}</td>
                    <td>
                      {STATUS[r?.status ?? "created"]}
                      {r?.inconclusive_reason && <span className={m.small}> ({REASON[r.inconclusive_reason] ?? r.inconclusive_reason})</span>}
                      {!j.current && <span className={m.warnNote}> case changed since</span>}
                    </td>
                    <td className={m.num}>{r ? `${r.spend.n_tool_calls} of ${j.job.budget.max_tool_calls}` : "—"}</td>
                    <td className={m.num}>{r ? r.spend.n_records_returned.toLocaleString("en-GB") : "—"}</td>
                    <td className={m.num}>{r ? r.n_leads : "—"}</td>
                    <td>
                      {r ? (
                        <button type="button" className={m.link} aria-pressed={open === j.job.job_id} onClick={() => show(j.job.job_id)}>
                          Show leads
                        </button>
                      ) : (
                        <button type="button" className={m.link} disabled={busy} onClick={() => void runJob(j.job.job_id)}>
                          Run
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {selected && leads && <Leads job={selected} leads={leads} reviews={reviews} busy={busy} onSend={(l) => void send(l)} go={go} />}
    </section>
  );
}
