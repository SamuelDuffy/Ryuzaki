"use client";

// Findings > Leads: AI-1 investigation jobs and AI-3 original-first review of the leads they
// draft, in the design system. Originals first (brief item 12): outside the review pane a lead
// is its id, its status and the count of cited originals (WithheldInterpretation); the agent's
// prose is never rendered there, and never reaches the browser outside the review: a job's
// leads are read as summaries (GET .../investigations/{job}/lead-summaries: ids, status, cited
// count, review state) and "Send to review" queues the stored draft by id (POST
// .../investigations/{job}/leads/{lead}/review). The review pane (`ld`) is the only place the
// interpretation appears, and only after the server's reveal.
import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { errorText } from "@/lib/api/client";
import type { ArtifactRef } from "@/lib/api/artifacts";
import { expectKeys } from "@/lib/api/shape";
import {
  investigationsApi,
  type AgentKind,
  type InvestigationOut,
  type LeadSummary,
  type ModelAgentAvailability,
} from "@/lib/api/investigations";
import {
  leadReviewsApi,
  type LeadDecision,
  type LeadOriginal,
  type LeadReviewOut,
  type LeadReviewState,
} from "@/lib/api/leadReviews";
import { claimText, observedText } from "./leadText";
import { NotesReconciliation } from "./NotesReconciliation";
import { useWorkspace } from "@/components/cases/workspace";
import {
  AvailabilityState,
  Button,
  DataTable,
  ExperimentalNotice,
  Facts,
  HelpTip,
  Inspector,
  InspectorSection,
  Panel,
  Timestamp,
  WithheldInterpretation,
  useShortcuts,
  type Column,
} from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { refLabel, refParams, REF_STATUS } from "./refs";
import f from "./findings.module.css";

const GATE =
  "Drafted by a read-only agent: a lead is verified only by your review of the originals.";
export const NOT_VERIFIED = "Draft, not verified";

export const REVIEW_STATE: Record<LeadReviewState, string> = {
  not_started: "Not started",
  reopened: "Reopened",
  opening_originals: "Opening originals",
  interpretation_shown: "Reading interpretation",
  verified: "Verified",
  rejected: "Rejected",
  unresolved: "Unresolved",
  promoted: "Promoted to finding",
};
/** States in which the server has shown this round's interpretation. */
const REVEALED = new Set<LeadReviewState>([
  "interpretation_shown",
  "verified",
  "promoted",
]);
const JOB_STATUS: Record<string, string> = {
  created: "Not run",
  completed: "Completed",
  inconclusive: "Inconclusive",
  budget_exhausted: "Budget spent",
  failed: "Failed",
};
const JOB_REASON: Record<string, string> = {
  no_queries: "no search terms in the objective",
  no_hits: "no search hits",
  insufficient_support: "no lead with enough independent support",
  budget_exhausted: "a budget ran out",
  snapshot_changed: "the case changed since the job was pinned",
  agent_unavailable: "the local model is not available",
};
const AGENT: Record<string, string> = {
  deterministic_baseline: "Search and rules baseline",
  local_model: "Local model",
};
const ROLE: Record<string, string> = {
  observed_fact: "Observed fact",
  supporting: "Supporting",
  contrary: "Contrary",
};
const DECISION: Record<LeadDecision, string> = {
  verified: "Verified",
  rejected: "Rejected",
  unresolved: "Unresolved",
};
const REOPEN: Record<string, string> = {
  snapshot_changed: "the case's exhibits changed",
  cited_artifact_changed: "a cited original changed",
  draft_changed: "the draft changed",
};

const draftStatus = (l: LeadSummary) =>
  l.status === "draft" ? NOT_VERIFIED : "Unresolved, not verified";
function openedText(opened: boolean, started: boolean) {
  if (opened) return "Opened";
  return started ? "Not yet" : "Not started";
}

const reviewOf = (
  reviews: LeadReviewOut[],
  l: { job_id: string; lead_id: string },
) => reviews.find((r) => r.job_id === l.job_id && r.lead_id === l.lead_id);

// ---------------------------------------------------------------------------------------------

/** The local model's availability as the service's Settings report it. */
function ModelAvailability({ model }: { model: ModelAgentAvailability | null }) {
  if (!model) return <span className={f.hint}>Reading Settings…</span>;
  if (!model.enabled)
    return (
      <span className={f.hint}>
        Not configured.{" "}
        <Link href="/settings/models" className={u.link}>
          Models and tools
        </Link>
      </span>
    );
  return (
    <span className={f.hint}>
      Available: revision{" "}
      <span className={u.mono}>{(model.model_revision ?? "").slice(0, 12)}</span>, prompt{" "}
      <span className={u.mono}>{model.manifest?.prompt_sha256.slice(0, 8)}</span>
    </span>
  );
}

function NewJob({
  busy,
  model,
  onCreate,
  onCancel,
}: {
  busy: boolean;
  model: ModelAgentAvailability | null;
  onCreate: (q: string, qs: string[], ex: string[], agent: AgentKind) => void;
  onCancel: () => void;
}) {
  const [agent, setAgent] = useState<AgentKind>("deterministic_baseline");
  const [question, setQuestion] = useState("");
  const [queries, setQueries] = useState("");
  const [exhibits, setExhibits] = useState("");
  const qs = queries
    .split("\n")
    .map((x) => x.trim())
    .filter(Boolean);
  const ex = exhibits
    .split(/[\s,]+/)
    .map((x) => x.trim().toUpperCase())
    .filter(Boolean);
  const exOk = ex.every((x) => /^E[1-9][0-9]{0,3}$/.test(x));
  const modelOk = agent !== "local_model" || !!model?.enabled;
  const ok = question.trim().length > 0 && qs.length <= 8 && exOk && modelOk;
  return (
    <form
      className={f.form}
      aria-label="New investigation job"
      onSubmit={(e) => {
        e.preventDefault();
        if (ok) onCreate(question.trim(), qs, ex, agent);
      }}
    >
      <fieldset className={f.agentChoice}>
        <legend>Agent</legend>
        <label>
          <input
            type="radio"
            name="investigation-agent"
            checked={agent === "deterministic_baseline"}
            onChange={() => setAgent("deterministic_baseline")}
          />
          {AGENT.deterministic_baseline}
          <span className={f.hint}>No model</span>
        </label>
        <label>
          <input
            type="radio"
            name="investigation-agent"
            checked={agent === "local_model"}
            disabled={!model?.enabled}
            onChange={() => setAgent("local_model")}
          />
          {AGENT.local_model}
          <ModelAvailability model={model} />
        </label>
      </fieldset>
      <label className={u.field}>
        Question
        <input
          className={u.input}
          type="text"
          maxLength={300}
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          autoFocus
        />
      </label>
      <div className={f.row2}>
        <label className={u.field}>
          <span>
            Search queries (one per line, optional){" "}
            <span className={f.hint}>at most 8</span>
          </span>
          <textarea
            className={u.input}
            rows={3}
            value={queries}
            onChange={(e) => setQueries(e.target.value)}
          />
        </label>
        <label className={u.field}>
          <span>
            Exhibits (blank for all) <span className={f.hint}>E1, E2 …</span>
          </span>
          <input
            className={u.input}
            type="text"
            placeholder="E1, E2"
            value={exhibits}
            onChange={(e) => setExhibits(e.target.value)}
            aria-invalid={!exOk || undefined}
          />
        </label>
      </div>
      {!exOk && <p className={f.error}>Exhibits are written E1, E2 …</p>}
      {qs.length > 8 && <p className={f.error}>At most 8 search queries.</p>}
      <div className={f.actions}>
        <Button type="submit" variant="primary" disabled={!ok || busy}>
          Create and run
        </Button>
        <Button variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

// ---------------------------------------------------------------------------------------------

function Originals({
  r,
  started,
  onOpen,
}: {
  r: LeadReviewOut;
  started: boolean;
  onOpen: (ref: ArtifactRef) => void;
}) {
  const roles = new Map<string, string[]>();
  const observed = new Map<string, string>();
  for (const c of r.interpretation?.citations ?? []) {
    roles.set(c.artifact_id, [
      ...(roles.get(c.artifact_id) ?? []),
      ROLE[c.role] ?? c.role,
    ]);
    if (c.observed) observed.set(c.artifact_id, observedText(c.observed));
  }
  const shown = !!r.interpretation;
  const typed = r.interpretation?.claim != null;
  const cols: Column<LeadOriginal>[] = [
    {
      id: "ref",
      header: "Original",
      cell: (o) =>
        o.status === "ok" ? (
          <button
            type="button"
            className={u.link}
            title="Open the original in Evidence (an audited view)"
            onClick={() => onOpen(o.ref)}
          >
            {refLabel(o.ref)}
          </button>
        ) : (
          <span className={u.mono}>{refLabel(o.ref)}</span>
        ),
      width: "30%",
    },
    {
      id: "status",
      header: "Status",
      cell: (o) => (
        <span className={o.status === "ok" ? undefined : f.warnText}>
          {REF_STATUS[o.status] ?? o.status}
        </span>
      ),
      nowrap: true,
    },
    {
      id: "opened",
      header: "Opened in this round",
      cell: (o) => openedText(o.opened, started),
      nowrap: true,
    },
    {
      id: "role",
      header: "Role",
      cell: (o) =>
        shown ? (
          (roles.get(o.artifact_id) ?? []).join(", ")
        ) : (
          <span className={u.muted}>Hidden</span>
        ),
    },
  ];
  if (!shown || typed)
    cols.push({
      id: "obs",
      header: "Agent observed",
      cell: (o) =>
        shown ? (
          (observed.get(o.artifact_id) ?? "–")
        ) : (
          <span className={u.muted}>Hidden</span>
        ),
    });
  return (
    <DataTable
      caption="Cited originals"
      hideCaption
      columns={cols}
      rows={r.originals}
      rowKey={(o) => o.artifact_id}
      rowAttrs={(o) => ({
        "data-artifact": o.artifact_id,
        "data-opened": String(o.opened),
      })}
      maxHeight="320px"
    />
  );
}

function DecisionForm({
  unavailable,
  busy,
  onSave,
}: {
  unavailable: boolean;
  busy: boolean;
  onSave: (d: LeadDecision, why: string) => Promise<boolean>;
}) {
  const [decision, setDecision] = useState<LeadDecision | "">("");
  const [rationale, setRationale] = useState("");
  return (
    <form
      className={f.form}
      aria-label="Decision"
      onSubmit={(e) => {
        e.preventDefault();
        if (decision && rationale.trim())
          void onSave(decision, rationale.trim()).then((ok) => {
            if (ok) {
              setDecision("");
              setRationale("");
            }
          });
      }}
    >
      <div className={f.row2}>
        <label className={u.field}>
          Decision
          <select
            className={u.input}
            value={decision}
            onChange={(e) => setDecision(e.target.value as LeadDecision | "")}
          >
            <option value="">Choose</option>
            {!unavailable && <option value="verified">Verified</option>}
            <option value="rejected">Rejected</option>
            <option value="unresolved">Unresolved</option>
          </select>
        </label>
      </div>
      <label className={u.field}>
        Rationale
        <textarea
          className={u.input}
          value={rationale}
          rows={3}
          maxLength={2000}
          onChange={(e) => setRationale(e.target.value)}
        />
      </label>
      <div className={f.actions}>
        <Button
          type="submit"
          variant="primary"
          disabled={busy || !decision || !rationale.trim()}
        >
          Save decision
        </Button>
      </div>
    </form>
  );
}

function History({ r }: { r: LeadReviewOut }) {
  type Row = { t: string; round: number; what: string; why: string };
  const rows: Row[] = [
    ...r.decisions.map((d) => ({
      t: d.decided_at,
      round: d.round,
      what: DECISION[d.decision],
      why: d.rationale,
    })),
    ...r.invalidations.map((i) => ({
      t: i.at,
      round: i.round,
      what: `Reopened: ${REOPEN[i.reason] ?? i.reason}`,
      why: "",
    })),
    ...(r.promoted_at
      ? [
          {
            t: r.promoted_at,
            round: r.round,
            what: "Promoted to finding",
            why: "",
          },
        ]
      : []),
  ].sort((a, b) => a.t.localeCompare(b.t));
  if (!rows.length) return null;
  const cols: Column<Row>[] = [
    {
      id: "round",
      header: "Round",
      cell: (x) => x.round,
      align: "end",
      width: "72px",
    },
    {
      id: "when",
      header: "When",
      cell: (x) => <Timestamp value={x.t} />,
      nowrap: true,
      width: "190px",
    },
    { id: "what", header: "Event", cell: (x) => x.what, width: "26%" },
    {
      id: "why",
      header: "Rationale",
      cell: (x) => <span className={f.prose}>{x.why}</span>,
    },
  ];
  return (
    <>
      <p className={f.label}>Review history</p>
      <DataTable
        caption="Review history"
        hideCaption
        columns={cols}
        rows={rows}
        rowKey={(x) => `${x.t}.${x.what}`}
      />
    </>
  );
}

function ReviewPane({
  r,
  onSaved,
  onOpen,
  onFinding,
}: {
  r: LeadReviewOut;
  onSaved: (x: LeadReviewOut) => void;
  onOpen: (ref: ArtifactRef) => void;
  onFinding: () => void;
}) {
  const w = useWorkspace();
  const caseId = w.caseData.case_id;
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const interp = r.interpretation;
  const started = r.state !== "not_started" && r.state !== "reopened";
  const unavailable = r.originals.some((o) => o.status !== "ok");
  const allOpened = r.n_opened === r.originals.length;
  const last = r.invalidations.at(-1);
  const id = r.review_id;
  const act = async (fn: () => Promise<LeadReviewOut>, fallback: string) => {
    setBusy(true);
    setError("");
    try {
      onSaved(await fn());
      return true;
    } catch (e) {
      setError(errorText(e, fallback));
      return false;
    } finally {
      setBusy(false);
    }
  };
  return (
    <Panel
      title={`Review of ${r.lead_id}`}
      aria-label={`Review of ${r.lead_id}`}
      data-lead={r.lead_id}
      data-state={r.state}
      meta={
        <>
          Round {r.round} · {REVIEW_STATE[r.state]}
          {last &&
            ` · reopened because ${REOPEN[last.reason] ?? "the case changed"}`}
        </>
      }
      help={
        <HelpTip title="Original-first review">
          Begin the review, open each cited original in Evidence (the audited
          viewer), then show the agent&apos;s interpretation. The server counts
          the recorded views and refuses the reveal before that. A decision
          needs a rationale; only a verified lead can be promoted, and a changed
          exhibit or draft reopens the review in a new round.
        </HelpTip>
      }
    >
      <div className={f.steps}>
        <p className={f.note}>
          <span className={u.muted}>Question:</span> {r.question}
        </p>
        {!started && (
          <div className={f.stepRow}>
            <Button
              variant="primary"
              disabled={busy}
              onClick={() =>
                void act(
                  () => leadReviewsApi.start(caseId, id, r.round),
                  "The review could not be started.",
                )
              }
            >
              Begin review
            </Button>
            <span className={u.muted}>
              Then open each cited original. The agent&apos;s reading stays
              hidden until you have.
            </span>
          </div>
        )}
        <Originals r={r} started={started} onOpen={onOpen} />
        {started && !interp && !unavailable && (
          <div className={f.stepRow}>
            <Button
              variant="primary"
              disabled={busy || !allOpened}
              onClick={() =>
                void act(
                  () => leadReviewsApi.reveal(caseId, id, r.round),
                  "The interpretation could not be shown.",
                )
              }
            >
              Show interpretation
            </Button>
            <span className={u.muted} role="status">
              {r.n_opened} of {r.originals.length} originals opened.
              {!allOpened && " Open each one in Evidence, then return here."}
            </span>
          </div>
        )}
        {unavailable && !interp && (
          <AvailabilityState
            kind="unavailable"
            title="A cited original can't be opened now"
            inline
          >
            This lead can be rejected or marked unresolved, not verified.
          </AvailabilityState>
        )}
        {interp && (
          <section aria-label="Agent interpretation">
            <p className={f.label}>
              Agent interpretation (draft, not verified)
            </p>
            <Facts
              items={[
                ...(interp.claim
                  ? ([["Claim type", claimText(interp.claim)]] as [
                      string,
                      string,
                    ][])
                  : []),
                ["Claim", interp.scoped_claim],
                ["Uncertainty", interp.uncertainty],
                ["Alternative", interp.alternative_explanation],
                ["Discriminator", interp.discriminator],
                [
                  "Drafted as",
                  interp.draft_status === "unresolved"
                    ? "Unresolved by the agent"
                    : "Draft lead",
                ],
              ]}
            />
          </section>
        )}
        {r.state !== "promoted" && (interp !== null || unavailable) && (
          <DecisionForm
            unavailable={unavailable}
            busy={busy}
            onSave={(decision, rationale) =>
              act(
                () =>
                  leadReviewsApi.decide(caseId, id, {
                    round: r.round,
                    decision,
                    rationale,
                  }),
                "The decision could not be saved.",
              )
            }
          />
        )}
        {r.state === "verified" &&
          (confirm ? (
            <div className={f.stepRow}>
              <span>Promote {r.lead_id} to a reviewed finding?</span>
              <Button
                variant="primary"
                disabled={busy}
                onClick={() =>
                  void act(
                    () => leadReviewsApi.promote(caseId, id, r.round),
                    "The lead could not be promoted.",
                  ).then(() => setConfirm(false))
                }
              >
                Promote
              </Button>
              <Button variant="ghost" onClick={() => setConfirm(false)}>
                Cancel
              </Button>
            </div>
          ) : (
            <div className={f.stepRow}>
              <Button onClick={() => setConfirm(true)}>
                Promote to finding
              </Button>
            </div>
          ))}
        {r.state === "promoted" && (
          <div className={f.stepRow}>
            <Button variant="primary" icon="findings" onClick={onFinding}>
              Write the finding
            </Button>
            <span className={u.muted}>
              Opens a finding draft with this lead&apos;s cited originals; the
              statement is yours.
            </span>
          </div>
        )}
        {error && (
          <p className={f.error} role="alert">
            {error}
          </p>
        )}
        <History r={r} />
      </div>
    </Panel>
  );
}

// ---------------------------------------------------------------------------------------------

export default function LeadsView() {
  const w = useWorkspace();
  const caseId = w.caseData.case_id;
  const jobId = w.loc.params.lj ?? null;
  const reviewId = w.loc.params.ld ?? null;
  const [jobs, setJobs] = useState<InvestigationOut[] | null>(null);
  const [reviews, setReviews] = useState<LeadReviewOut[] | null>(null);
  const [leads, setLeads] = useState<{ job: string; list: LeadSummary[] } | null>(
    null,
  );
  const [activeLead, setActiveLead] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);
  const [model, setModel] = useState<ModelAgentAvailability | null>(null);

  const loadJobs = useCallback(
    () =>
      investigationsApi
        .list(caseId)
        .then((r) => {
          setJobs(expectKeys(r, "jobs").jobs);
          setModel(r.model_agent ?? { enabled: r.model_agent_enabled });
        })
        .catch((e: unknown) =>
          setError(errorText(e, "The investigation jobs could not be read.")),
        ),
    [caseId],
  );
  const loadReviews = useCallback(
    () =>
      leadReviewsApi
        .list(caseId)
        .then((r) => setReviews(expectKeys(r, "reviews").reviews))
        .catch((e: unknown) =>
          setError(errorText(e, "The drafted leads could not be read.")),
        ),
    [caseId],
  );
  useEffect(() => {
    void loadJobs();
    void loadReviews();
  }, [loadJobs, loadReviews, w.epoch]);

  // The selected job's leads as summaries: no interpretation reaches the browser here.
  useEffect(() => {
    if (!jobId) return setLeads(null);
    let live = true;
    investigationsApi
      .leadSummaries(caseId, jobId)
      .then(
        (r) =>
          live && setLeads({ job: jobId, list: expectKeys(r, "leads").leads }),
      )
      .catch(
        (e: unknown) =>
          live && setError(errorText(e, "The leads could not be read.")),
      );
    return () => {
      live = false;
    };
  }, [caseId, jobId]);

  // A review selected before the list has it (sent to review just now, or a bookmark).
  const known =
    !reviewId || !reviews || reviews.some((r) => r.review_id === reviewId);
  useEffect(() => {
    if (!known) void loadReviews();
  }, [known, loadReviews]);

  const showJob = (id: string) => {
    setActiveLead(null);
    w.go({ merge: { lj: id, nr: "" } });
  };
  // One inspector at a time: a lead, or a row of the job's reconciliation with notes.
  const pickLead = (k: string | null) => {
    setActiveLead(k);
    if (k && w.loc.params.nr) w.go({ merge: { nr: "" } });
  };
  const openReview = (id: string) => {
    w.go({ merge: { ld: id } });
    requestAnimationFrame(() =>
      document.getElementById("drafted-h")?.scrollIntoView({ block: "start" }),
    );
  };

  const run = async (fn: () => Promise<void>, fallback: string) => {
    setBusy(true);
    setError("");
    try {
      await fn();
    } catch (e) {
      setError(errorText(e, fallback));
      await loadJobs();
    } finally {
      setBusy(false);
    }
  };
  const create = (
    question: string,
    queries: string[],
    exhibits: string[],
    agent: AgentKind,
  ) =>
    run(async () => {
      const out = await investigationsApi.create(caseId, {
        question,
        queries,
        exhibits,
        agent_kind: agent,
      });
      setAdding(false);
      await investigationsApi.run(caseId, out.job.job_id);
      await loadJobs();
      showJob(out.job.job_id);
    }, "The investigation job could not be created.");
  const runJob = (id: string) =>
    run(async () => {
      await investigationsApi.run(caseId, id);
      await loadJobs();
      showJob(id);
    }, "The investigation run failed.");
  const send = (l: LeadSummary) =>
    run(async () => {
      const r = await leadReviewsApi.queueById(caseId, l.job_id, l.lead_id);
      setReviews((xs) => [
        ...(xs ?? []).filter((x) => x.review_id !== r.review_id),
        r,
      ]);
      openReview(r.review_id);
    }, "The lead could not be sent to review.");

  const openOriginal = (ref: ArtifactRef) =>
    w.go(
      {
        tab: "evidence",
        scope: { fileIds: [ref.file_id] },
        merge: refParams(ref),
      },
      true,
    );
  const saved = (x: LeadReviewOut) =>
    setReviews((d) =>
      (d ?? []).map((y) => (y.review_id === x.review_id ? x : y)),
    );

  const shownJobs = useMemo(() => [...(jobs ?? [])].reverse(), [jobs]);
  const job = shownJobs.find((j) => j.job.job_id === jobId) ?? null;
  const list = reviews ?? [];
  const selected = list.find((r) => r.review_id === reviewId) ?? null;
  const jobLeads = leads && leads.job === jobId ? leads.list : null;
  const lead = jobLeads?.find((l) => l.lead_id === activeLead) ?? null;
  const leadReview = lead ? reviewOf(list, lead) : undefined;

  const shortcuts = useMemo(
    () => [
      {
        keys: "n",
        label: "New investigation job",
        group: "Leads",
        run: () => setAdding(true),
      },
    ],
    [],
  );
  useShortcuts(shortcuts);

  const jobCols: Column<InvestigationOut>[] = [
    {
      id: "created",
      header: "Created",
      cell: (j) => <Timestamp value={j.job.created_at} />,
      sortValue: (j) => j.job.created_at,
      nowrap: true,
      width: "170px",
    },
    { id: "q", header: "Question", cell: (j) => j.job.objective.question },
    {
      id: "agent",
      header: "Agent",
      cell: (j) =>
        `${AGENT[j.job.agent.kind] ?? j.job.agent.kind} ${j.job.agent.version}`,
      width: "16%",
    },
    {
      id: "ex",
      header: "Exhibits",
      cell: (j) => j.job.authorized_exhibits.join(", "),
      width: "12%",
    },
    {
      id: "status",
      header: "Status",
      cell: (j) => (
        <>
          {JOB_STATUS[j.run?.status ?? "created"]}
          {j.run?.inconclusive_reason && (
            <span className={u.muted}>
              {" "}
              (
              {JOB_REASON[j.run.inconclusive_reason] ??
                j.run.inconclusive_reason}
              )
            </span>
          )}
          {!j.current && (
            <span className={f.warnText}> · case changed since</span>
          )}
        </>
      ),
      width: "14%",
    },
    {
      id: "calls",
      header: "Tool calls",
      cell: (j) =>
        j.run
          ? `${j.run.spend.n_tool_calls} of ${j.job.budget.max_tool_calls}`
          : "–",
      align: "end",
      width: "86px",
    },
    {
      id: "read",
      header: "Records read",
      cell: (j) =>
        j.run ? j.run.spend.n_records_returned.toLocaleString("en-GB") : "–",
      align: "end",
      width: "96px",
    },
    {
      id: "n",
      header: "Leads",
      cell: (j) => (j.run ? j.run.n_leads : "–"),
      align: "end",
      width: "64px",
    },
    {
      id: "open",
      header: "Action",
      cell: (j) =>
        j.run ? (
          <button
            type="button"
            className={u.link}
            aria-pressed={jobId === j.job.job_id}
            onClick={() => showJob(j.job.job_id)}
          >
            Show leads
          </button>
        ) : (
          <button
            type="button"
            className={u.link}
            disabled={busy}
            onClick={() => void runJob(j.job.job_id)}
          >
            Run
          </button>
        ),
      width: "96px",
    },
  ];

  const leadCols: Column<LeadSummary>[] = [
    {
      id: "id",
      header: "Lead",
      cell: (l) => <span className={u.mono}>{l.lead_id}</span>,
      sortValue: (l) => l.lead_id,
      width: "72px",
    },
    {
      id: "status",
      header: "Status",
      cell: (l) =>
        l.status === "draft" ? NOT_VERIFIED : "Unresolved, not verified",
      width: "22%",
    },
    {
      id: "n",
      header: "Cited originals",
      cell: (l) => l.n_cited,
      align: "end",
      width: "120px",
    },
    {
      id: "review",
      header: "Review",
      cell: (l) => {
        const r = reviewOf(list, l);
        if (r)
          return (
            <span className={f.stepRow}>
              {REVIEW_STATE[r.state]}
              <button
                type="button"
                className={u.link}
                onClick={() => openReview(r.review_id)}
              >
                Open review
              </button>
            </span>
          );
        if (job && !job.current)
          return <span className={u.muted}>Case changed: run again</span>;
        return (
          <button
            type="button"
            className={u.link}
            disabled={busy}
            onClick={() => void send(l)}
          >
            Send to review
          </button>
        );
      },
    },
  ];

  const draftedCols: Column<LeadReviewOut>[] = [
    {
      id: "id",
      header: "Lead",
      cell: (r) => (
        <button
          type="button"
          className={u.link}
          aria-pressed={r.review_id === reviewId}
          onClick={() => openReview(r.review_id)}
        >
          {r.lead_id}
        </button>
      ),
      sortValue: (r) => r.lead_id,
      width: "72px",
    },
    { id: "q", header: "Question", cell: (r) => r.question },
    {
      id: "opened",
      header: "Originals opened",
      cell: (r) => `${r.n_opened} of ${r.originals.length}`,
      align: "end",
      width: "132px",
    },
    {
      id: "round",
      header: "Round",
      cell: (r) => r.round,
      align: "end",
      width: "64px",
    },
    {
      id: "state",
      header: "State",
      cell: (r) => REVIEW_STATE[r.state],
      sortValue: (r) => r.state,
      width: "18%",
    },
    {
      id: "queued",
      header: "Queued",
      cell: (r) => <Timestamp value={r.queued_at} />,
      sortValue: (r) => r.queued_at,
      nowrap: true,
      width: "170px",
    },
  ];

  return (
    <div className={`${f.container} ${f.stack}`}>
      {error && (
        <AvailabilityState kind="error" title="Leads could not be updated">
          {error}
        </AvailabilityState>
      )}
      <Panel
        title="Investigation"
        titleId="investigation-h"
        data-testid="investigation"
        meta={
          jobs ? `${jobs.length} job${jobs.length === 1 ? "" : "s"}` : undefined
        }
        help={
          <HelpTip title="Investigation jobs">
            An agent searches the exhibits you authorize, through the same
            read-only views as this workspace, and drafts leads with cited
            originals. Each job is pinned to the case as it is now and has fixed
            limits. A lead is a draft: its reading is shown only in its review,
            after you open each original.
          </HelpTip>
        }
        actions={
          <Button
            small
            icon={adding ? "close" : "plus"}
            onClick={() => setAdding((x) => !x)}
            aria-expanded={adding}
          >
            {adding ? "Cancel" : "New job"}
          </Button>
        }
        flush
      >
        <div
          className={f.pad}
          style={{ display: "grid", gap: 12, color: "inherit" }}
        >
          <ExperimentalNotice gate={GATE} />
          {adding && (
            <NewJob
              busy={busy}
              model={model}
              onCreate={(q, qs, ex, a) => void create(q, qs, ex, a)}
              onCancel={() => setAdding(false)}
            />
          )}
        </div>
        {jobs && (
          <DataTable
            caption="Investigation jobs"
            hideCaption
            columns={jobCols}
            rows={shownJobs}
            rowKey={(j) => j.job.job_id}
            rowAttrs={(j) => ({ "data-job": j.job.job_id })}
            activeKey={jobId}
            onActiveChange={(k) =>
              k &&
              k !== jobId &&
              shownJobs.find((j) => j.job.job_id === k)?.run &&
              showJob(k)
            }
            empty={
              <AvailabilityState
                kind="empty"
                title="No investigation jobs yet."
                inline
              />
            }
          />
        )}
        {job && (
          <section aria-labelledby="job-leads-h" className={f.subsection}>
            <h3 id="job-leads-h" className={f.subhead}>
              Leads of job {job.job.job_id.slice(0, 8)}
              {jobLeads && (
                <span className={u.muted}> · {jobLeads.length}</span>
              )}
            </h3>
            {!jobLeads && <p className={f.pad}>Reading the leads…</p>}
            {jobLeads && !jobLeads.length && (
              <p className={f.pad}>
                No leads:{" "}
                {JOB_REASON[job.run?.inconclusive_reason ?? ""] ??
                  "nothing was drafted"}
                .
              </p>
            )}
            {jobLeads && jobLeads.length > 0 && (
              <DataTable
                caption={`Leads of job ${job.job.job_id.slice(0, 8)}`}
                hideCaption
                columns={leadCols}
                rows={jobLeads}
                rowKey={(l) => l.lead_id}
                rowLabel={(l) =>
                  `${l.lead_id} ${l.status === "draft" ? NOT_VERIFIED : "Unresolved, not verified"}`
                }
                rowAttrs={(l) => ({ "data-lead": l.lead_id })}
                activeKey={activeLead}
                onActiveChange={(k) => pickLead(k)}
              />
            )}
          </section>
        )}
        {job && job.run && (
          <NotesReconciliation
            key={job.job.job_id}
            job={job}
            leads={jobLeads}
            reviews={list}
            onRowOpened={() => setActiveLead(null)}
            onOpenReview={openReview}
          />
        )}
      </Panel>

      <Panel
        title="Drafted leads"
        titleId="drafted-h"
        meta={reviews ? `${reviews.length}` : undefined}
        help={
          <HelpTip title="Drafted leads">
            Leads sent to review. Open each cited original before the
            agent&apos;s reading is shown. A lead becomes a finding only when
            you verify it, promote it and write the finding yourself.
          </HelpTip>
        }
        flush
      >
        {reviews && (
          <DataTable
            caption="Drafted leads"
            hideCaption
            columns={draftedCols}
            rows={list}
            rowKey={(r) => r.review_id}
            rowAttrs={(r) => ({
              "data-lead": r.lead_id,
              "data-state": r.state,
            })}
            activeKey={reviewId}
            onActiveChange={(k) => k && k !== reviewId && openReview(k)}
            empty={
              <AvailabilityState
                kind="empty"
                title="No drafted leads in this case."
                inline
              />
            }
          />
        )}
      </Panel>

      {selected && (
        <ReviewPane
          key={`${selected.review_id}-${selected.round}`}
          r={selected}
          onSaved={saved}
          onOpen={openOriginal}
          onFinding={() =>
            w.go({ tab: "findings", params: { ld: selected.review_id } }, true)
          }
        />
      )}

      {lead && (
        <Inspector
          title={`Lead ${lead.lead_id}`}
          subtitle="Investigation lead"
          onClose={() => setActiveLead(null)}
        >
          <InspectorSection title="Lead">
            <WithheldInterpretation
              revealed={
                !!leadReview &&
                REVEALED.has(leadReview.state) &&
                !!leadReview.interpretation
              }
              id={lead.lead_id}
              status={
                leadReview ? REVIEW_STATE[leadReview.state] : draftStatus(lead)
              }
              citedOriginals={lead.n_cited}
              openedOriginals={leadReview?.n_opened}
              action={
                leadReview
                  ? {
                      label: "Review originals",
                      onClick: () => openReview(leadReview.review_id),
                    }
                  : undefined
              }
            >
              {() => (
                <p className={f.prose}>
                  {leadReview?.interpretation?.scoped_claim}
                </p>
              )}
            </WithheldInterpretation>
          </InspectorSection>
          <InspectorSection title="Job">
            <Facts
              items={[
                [
                  "Job",
                  <span key="j" className={u.mono}>
                    {lead.job_id.slice(0, 8)}
                  </span>,
                ],
                [
                  "Drafted on",
                  <span key="s" className={u.mono}>
                    snapshot {(job?.job.snapshot_id ?? "").slice(0, 8)}
                  </span>,
                ],
                ["Cited originals", lead.n_cited],
                [
                  "Review",
                  leadReview ? REVIEW_STATE[leadReview.state] : "Not sent",
                ],
              ]}
            />
          </InspectorSection>
        </Inspector>
      )}
    </div>
  );
}
