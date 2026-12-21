"use client";

// Findings > Leads, evidence-first review of case notes: under the selected job, "Evidence pass
// (frozen)" (what the first pass cited, searched and read, frozen with a digest before any note
// could be read) and "Reconciliation with notes" (the second pass, run only under an explicit
// authorization the examiner records: purpose, sources, exhibits). Each reconciliation row opens
// both sides in the inspector: the lead (its interpretation withheld, as everywhere outside the
// review pane) with the refs the comparison rests on, and the prior record with its refs and a
// link to the record in its own module. The API returns ids, refs, states and digests only:
// no note text and no lead prose reach this view.
import { useCallback, useEffect, useState } from "react";
import { errorText } from "@/lib/api/client";
import type { ArtifactRef } from "@/lib/api/artifacts";
import {
  investigationsApi,
  type InvestigationOut,
  type LeadSummary,
  type NoteSource,
  type NotesReview,
  type PriorRecordRef,
  type ReconciliationRow,
} from "@/lib/api/investigations";
import type { LeadReviewOut, LeadReviewState } from "@/lib/api/leadReviews";
import { useWorkspace } from "@/components/cases/workspace";
import {
  AvailabilityState,
  Button,
  DataTable,
  EvidenceRef,
  Facts,
  HelpTip,
  Inspector,
  InspectorSection,
  Timestamp,
  WithheldInterpretation,
  type Column,
} from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { refHref, refId, refLabel } from "./refs";
import f from "./findings.module.css";

const SOURCES: [NoteSource, string][] = [
  ["case_notes", "Case notes"],
  ["artifact_notes", "Notes on artifacts"],
  ["findings", "Findings"],
  ["hypotheses", "Hypothesis observations"],
];
const SOURCE_TEXT = Object.fromEntries(SOURCES) as Record<string, string>;

export const RECON_STATE: Record<string, string> = {
  already_recorded: "Already recorded",
  independently_supported: "Independently supported",
  contradicted: "Contradicted",
  not_addressed: "Not addressed",
};
const BASIS: Record<string, string> = {
  shared_citation: "The record cites an original the lead cites.",
  copies_counted_independent:
    "The record cites as separate support originals the evidence pass found to be one text.",
  cites_contrary_record:
    "Beside the lead's own originals, the record cites one the evidence pass holds as contrary.",
  other_matching_record:
    "The record cites an original that matches the lead's search but that the lead does not cite.",
  note_mentions_query: "The note contains every term of the lead's search.",
  no_prior_record: "No accessible record matches the lead. This does not show it was missed.",
  no_evidence_finding: "No frozen lead matches the record.",
};
const KIND: Record<string, string> = {
  case_notes: "Case notes",
  artifact_note: "Note on an artifact",
  finding: "Finding",
  hypothesis_observation: "Hypothesis observation",
};
const STATUS: Record<string, string> = {
  completed: "Completed",
  inconclusive: "Inconclusive",
  failed: "Failed",
};
const REASON: Record<string, string> = {
  snapshot_changed: "the case changed after the evidence pass was frozen",
  budget_exhausted: "a budget ran out",
  agent_unavailable: "the local model is not available",
};
const REVEALED = new Set<LeadReviewState>(["interpretation_shown", "verified", "promoted"]);

function recordId(p: PriorRecordRef): string {
  if (p.kind === "case_notes") return `notes rev ${p.revision}`;
  if (p.kind === "hypothesis_observation") {
    const [m, o] = p.record_id.split(":");
    return `${(m ?? "").slice(0, 8)} ${o ?? ""}`;
  }
  return p.record_id.slice(0, 8);
}

function AuthorizeForm({
  job,
  busy,
  onAuthorize,
}: {
  job: InvestigationOut;
  busy: boolean;
  onAuthorize: (sources: NoteSource[], exhibits: string[]) => void;
}) {
  const [picked, setPicked] = useState<Set<NoteSource>>(new Set());
  const [exhibits, setExhibits] = useState("");
  const ex = exhibits
    .split(/[\s,]+/)
    .map((x) => x.trim().toUpperCase())
    .filter(Boolean);
  const exOk = ex.every((x) => job.job.authorized_exhibits.includes(x));
  const toggle = (s: NoteSource) =>
    setPicked((p) => {
      const n = new Set(p);
      if (n.has(s)) n.delete(s);
      else n.add(s);
      return n;
    });
  return (
    <form
      className={`${f.form} ${f.pad}`}
      style={{ color: "inherit" }}
      aria-label="Authorize notes for reconciliation"
      onSubmit={(e) => {
        e.preventDefault();
        if (picked.size && exOk)
          onAuthorize(
            SOURCES.map(([s]) => s).filter((s) => picked.has(s)),
            ex,
          );
      }}
    >
      <p className={f.note}>
        Purpose: reconcile this job&apos;s frozen evidence pass with prior notes. The agent reads
        only what you authorize here, and never the text: it compares references and hashes.
      </p>
      <div>
        <p className={f.label}>Sources the second pass may read</p>
        <ul className={f.picks} aria-label="Sources the second pass may read">
          {SOURCES.map(([s, label]) => (
            <li key={s}>
              <label>
                <input type="checkbox" checked={picked.has(s)} onChange={() => toggle(s)} />
                <span>{label}</span>
              </label>
            </li>
          ))}
        </ul>
      </div>
      <label className={u.field}>
        <span>
          Exhibits (blank for the job&apos;s){" "}
          <span className={f.hint}>{job.job.authorized_exhibits.join(", ")}</span>
        </span>
        <input
          className={u.input}
          type="text"
          value={exhibits}
          onChange={(e) => setExhibits(e.target.value)}
          aria-invalid={!exOk || undefined}
        />
      </label>
      {!exOk && <p className={f.error}>Only the job&apos;s own exhibits can be authorized.</p>}
      <div className={f.actions}>
        <Button type="submit" variant="primary" disabled={busy || !picked.size || !exOk}>
          Authorize notes access
        </Button>
      </div>
    </form>
  );
}

export function NotesReconciliation({
  job,
  leads,
  reviews,
  onRowOpened,
  onOpenReview,
}: {
  job: InvestigationOut;
  leads: LeadSummary[] | null;
  reviews: LeadReviewOut[];
  /** A row was selected: the parent closes its own inspector. */
  onRowOpened: () => void;
  onOpenReview: (reviewId: string) => void;
}) {
  const w = useWorkspace();
  const caseId = w.caseData.case_id;
  const jobId = job.job.job_id;
  const base = `/case/${caseId}`;
  const [review, setReview] = useState<NotesReview | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const rowId = w.loc.params.nr ?? null;

  const load = useCallback(
    () =>
      investigationsApi
        .notesReview(caseId, jobId)
        .then(setReview)
        .catch((e: unknown) => setError(errorText(e, "The notes review could not be read."))),
    [caseId, jobId],
  );
  useEffect(() => {
    setReview(null);
    void load();
  }, [load, job.run?.status]);

  const act = async (fn: () => Promise<NotesReview>, fallback: string) => {
    setBusy(true);
    setError("");
    try {
      setReview(await fn());
    } catch (e) {
      setError(errorText(e, fallback));
    } finally {
      setBusy(false);
    }
  };

  if (!job.run) return null;
  const freeze = review?.freeze ?? null;
  const auth = review?.authorization ?? null;
  const recon = review?.reconciliation ?? null;
  const rows = recon?.rows ?? [];
  const active = rows.find((r) => r.row_id === rowId) ?? null;
  const select = (id: string | null) => {
    if (id) onRowOpened();
    w.go({ merge: { nr: id ?? "" } });
  };
  const counts = Object.fromEntries(Object.keys(RECON_STATE).map((k) => [k, 0]));
  for (const r of rows) counts[r.state] = (counts[r.state] ?? 0) + 1;

  const openRef = (r: ArtifactRef) => refHref(base, r);
  const priorHref = (p: PriorRecordRef): string | undefined => {
    if (p.kind === "finding") return `${base}#findings?fd=${p.record_id}`;
    if (p.kind === "hypothesis_observation") {
      const [m, o] = p.record_id.split(":");
      return `${base}#hypotheses?hq=${m}&he=${o}`;
    }
    if (p.kind === "artifact_note" && p.refs[0]) return openRef(p.refs[0]);
    if (p.kind === "case_notes") return `/workspace?case=${caseId}`;
    return undefined;
  };

  const cols: Column<ReconciliationRow>[] = [
    {
      id: "id",
      header: "Row",
      cell: (r) => <span className={u.mono}>{r.row_id}</span>,
      sortValue: (r) => Number(r.row_id.slice(1)),
      width: "64px",
    },
    {
      id: "state",
      header: "Comparison",
      cell: (r) => (
        <span className={r.state === "contradicted" ? f.warnText : undefined}>
          {RECON_STATE[r.state] ?? r.state}
        </span>
      ),
      sortValue: (r) => r.state,
      width: "22%",
    },
    {
      id: "lead",
      header: "Evidence side",
      cell: (r) =>
        r.lead_id ? (
          <>
            <span className={u.mono}>{r.lead_id}</span>
            <span className={u.muted}> · {r.evidence_refs.length} originals</span>
          </>
        ) : (
          <span className={u.muted}>No lead</span>
        ),
      width: "20%",
    },
    {
      id: "prior",
      header: "Prior record",
      cell: (r) =>
        r.prior ? (
          <>
            {KIND[r.prior.kind] ?? r.prior.kind}{" "}
            <span className={u.mono}>{recordId(r.prior)}</span>
          </>
        ) : (
          <span className={u.muted}>None in the authorized notes</span>
        ),
    },
    {
      id: "refs",
      header: "Prior refs",
      cell: (r) => r.prior_refs.length,
      align: "end",
      width: "88px",
    },
  ];

  const lead = active?.lead_id ? leads?.find((l) => l.lead_id === active.lead_id) : undefined;
  const leadReview = active?.lead_id
    ? reviews.find((r) => r.job_id === jobId && r.lead_id === active.lead_id)
    : undefined;

  return (
    <>
      <section aria-labelledby="evidence-pass-h" className={f.subsection} data-testid="evidence-pass">
        <h3 id="evidence-pass-h" className={f.subhead}>
          Evidence pass (frozen){" "}
          <HelpTip title="Evidence pass (frozen)">
            The first pass reads the authorized exhibits only; notes are unreachable from its tools.
            When it ends, its cited originals, search scope (by hash) and snapshot are frozen with a
            digest before any note can be read, so the reconciliation cannot change it.
          </HelpTip>
        </h3>
        {!review && !error && <p className={f.pad}>Reading the evidence pass…</p>}
        {review && !freeze && (
          <div className={f.pad}>
            <AvailabilityState kind="unavailable" title="Not frozen" inline>
              This job ran before evidence passes were frozen. Run a new job to reconcile it with notes.
            </AvailabilityState>
          </div>
        )}
        {freeze && (
          <div className={f.pad} style={{ color: "inherit" }}>
            <Facts
              items={[
                ["Frozen", <Timestamp key="t" value={freeze.frozen_at} />],
                ["Freeze digest", <span key="d" className={u.mono}>{freeze.freeze_digest}</span>],
                ["Snapshot", <span key="s" className={u.mono}>{freeze.snapshot_id.slice(0, 8)}</span>],
                ["Exhibits read", freeze.authorized_exhibits.join(", ")],
                ["Search scope", `${freeze.queries_sha256.length} search${freeze.queries_sha256.length === 1 ? "" : "es"}, recorded by hash`],
                ["Leads frozen", freeze.leads.length],
                ["Notes", "Unreachable during this pass"],
                [
                  "Intact",
                  review?.freeze_intact ? (
                    "The stored leads match the freeze"
                  ) : (
                    <span key="i" className={f.warnText}>The stored leads no longer match the freeze</span>
                  ),
                ],
              ]}
            />
          </div>
        )}
      </section>

      {freeze && (
        <section aria-labelledby="reconcile-h" className={f.subsection} data-testid="notes-reconciliation">
          <h3 id="reconcile-h" className={f.subhead}>
            Reconciliation with notes
            {recon && <span className={u.muted}> · {rows.length}</span>}{" "}
            <HelpTip title="Reconciliation with notes">
              A second pass, run only after the freeze and only on the notes you authorize, compares
              each frozen lead with the case&apos;s prior records by their references. Each row is a
              comparison for you to check, not a verdict: &quot;Not addressed&quot; only means the
              accessible notes lack a match.
            </HelpTip>
          </h3>
          {!auth && review?.freeze_intact && (
            <AuthorizeForm
              job={job}
              busy={busy}
              onAuthorize={(sources, exhibits) =>
                void act(
                  () =>
                    investigationsApi.authorizeNotes(caseId, jobId, {
                      purpose: "reconcile_with_notes",
                      sources,
                      exhibits,
                    }),
                  "The notes could not be authorized.",
                )
              }
            />
          )}
          {auth && (
            <div className={f.pad} style={{ color: "inherit", display: "grid", gap: 12 }}>
              <Facts
                items={[
                  ["Purpose", "Reconcile the frozen evidence pass with notes"],
                  ["Role", "Case examiner"],
                  ["Sources", auth.sources.map((s) => SOURCE_TEXT[s] ?? s).join(", ")],
                  ["Exhibits", auth.exhibits.join(", ")],
                  ["Authorized", <Timestamp key="a" value={auth.authorized_at} />],
                  ...(recon
                    ? ([
                        [
                          "Status",
                          `${STATUS[recon.status] ?? recon.status}${recon.reason ? ` (${REASON[recon.reason] ?? recon.reason})` : ""}`,
                        ],
                        ["Prior records compared", recon.n_prior_records],
                        [
                          "Comparisons",
                          Object.entries(RECON_STATE)
                            .map(([k, t]) => `${t} ${counts[k] ?? 0}`)
                            .join(" · "),
                        ],
                      ] as [string, React.ReactNode][])
                    : []),
                ]}
              />
              {!recon && (
                <div className={f.actions}>
                  <Button
                    variant="primary"
                    disabled={busy}
                    onClick={() =>
                      void act(
                        () => investigationsApi.reconcile(caseId, jobId),
                        "The reconciliation could not run.",
                      )
                    }
                  >
                    Reconcile with notes
                  </Button>
                  <span className={u.muted}>Runs once; the authorization is then fixed.</span>
                </div>
              )}
            </div>
          )}
          {recon && recon.status === "completed" && (
            <DataTable
              caption="Reconciliation with notes"
              hideCaption
              columns={cols}
              rows={rows}
              rowKey={(r) => r.row_id}
              rowLabel={(r) => `${r.row_id} ${RECON_STATE[r.state] ?? r.state}`}
              rowAttrs={(r) => ({ "data-row": r.row_id, "data-state": r.state })}
              activeKey={rowId}
              onActiveChange={(k) => select(k)}
              empty={<AvailabilityState kind="empty" title="Nothing to compare." inline />}
            />
          )}
          {error && (
            <p className={`${f.error} ${f.pad}`} role="alert">
              {error}
            </p>
          )}
        </section>
      )}

      {active && (
        <Inspector
          title={`Comparison ${active.row_id}`}
          subtitle="Reconciliation with notes"
          onClose={() => select(null)}
        >
          <InspectorSection title="Comparison">
            <Facts
              items={[
                ["State", RECON_STATE[active.state] ?? active.state],
                ["Why", BASIS[active.basis] ?? active.basis],
              ]}
            />
          </InspectorSection>
          <InspectorSection title="Evidence pass">
            {active.lead_id ? (
              <div style={{ display: "grid", gap: 8 }}>
                <WithheldInterpretation
                  revealed={!!leadReview && REVEALED.has(leadReview.state) && !!leadReview.interpretation}
                  id={active.lead_id}
                  status={lead?.status === "unresolved" ? "Unresolved, not verified" : "Draft, not verified"}
                  citedOriginals={lead?.n_cited ?? active.evidence_refs.length}
                  openedOriginals={leadReview?.n_opened}
                  action={
                    leadReview
                      ? { label: "Review originals", onClick: () => onOpenReview(leadReview.review_id) }
                      : undefined
                  }
                >
                  {() => <p className={f.prose}>{leadReview?.interpretation?.scoped_claim}</p>}
                </WithheldInterpretation>
                <ul className={f.refList} aria-label="Evidence side references">
                  {active.evidence_refs.map((r) => (
                    <li key={refId(r)}>
                      <EvidenceRef value={refId(r)} label={refLabel(r)} openHref={openRef(r)} compact />
                    </li>
                  ))}
                </ul>
              </div>
            ) : (
              <p className={f.note}>No frozen lead matches this record.</p>
            )}
          </InspectorSection>
          <InspectorSection title="Prior record">
            {active.prior ? (
              <div style={{ display: "grid", gap: 8 }}>
                <Facts
                  items={[
                    ["Kind", KIND[active.prior.kind] ?? active.prior.kind],
                    ["Record", <span key="r" className={u.mono}>{recordId(active.prior)}</span>],
                    ["Revision read", active.prior.revision],
                  ]}
                />
                {priorHref(active.prior) && (
                  <div className={f.actions}>
                    <a className={u.link} href={priorHref(active.prior)}>
                      Open the record
                    </a>
                  </div>
                )}
                {active.prior_refs.length > 0 && (
                  <ul className={f.refList} aria-label="Prior record references">
                    {active.prior_refs.map((r) => (
                      <li key={refId(r)}>
                        <EvidenceRef value={refId(r)} label={refLabel(r)} openHref={openRef(r)} compact />
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ) : (
              <p className={f.note}>No accessible record matches this lead.</p>
            )}
          </InspectorSection>
        </Inspector>
      )}
    </>
  );
}
