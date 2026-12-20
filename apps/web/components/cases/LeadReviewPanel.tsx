"use client";

// AI-3: original-first verification of agent-drafted leads, in the Overview tab. One drafted lead
// per row; the selected lead (the `ld` key) opens its review below the table. The reviewer begins
// the review, opens each cited original in the Evidence tab's existing detail ("Open message",
// "Show cells", "Show image": the audited views), and only then can show the agent's
// interpretation: the server counts the recorded views and refuses the reveal before that. Until
// then the originals are listed in exhibit order without their roles. A decision (verified,
// rejected or unresolved) needs a rationale; only a verified lead can be promoted, and only by
// the reviewer. A changed snapshot, cited exhibit or draft reopens the review in a new round.
import { useCallback, useEffect, useState } from "react";
import { errorText } from "@/lib/api/client";
import type { ArtifactRef } from "@/lib/api/artifacts";
import { artifactParam } from "@/lib/api/artifacts";
import {
  leadReviewsApi,
  type CitationObservation,
  type LeadDecision,
  type LeadOriginal,
  type LeadReviewOut,
  type LeadReviewsResponse,
  type LeadReviewState,
  type TypedClaim,
} from "@/lib/api/leadReviews";
import { expectKeys } from "@/lib/api/shape";
import type { MessageRef } from "@/lib/api/types";
import type { CaseLocation } from "@/lib/caseScope";
import { messageParam } from "@/lib/evidenceView";
import e from "./evidence.module.css";
import h from "./hypotheses.module.css";
import m from "./modules.module.css";
import v from "./caseView.module.css";
import { refLabel } from "./HypothesesPanel";
import type { Workspace } from "./workspace";

export const STATE: Record<LeadReviewState, string> = {
  not_started: "Not started",
  reopened: "Reopened",
  opening_originals: "Opening originals",
  interpretation_shown: "Reading interpretation",
  verified: "Verified",
  rejected: "Rejected",
  unresolved: "Unresolved",
  promoted: "Promoted to finding",
};
const ROLE: Record<string, string> = { observed_fact: "Observed fact", supporting: "Supporting", contrary: "Contrary" };
const DECISION: Record<LeadDecision, string> = { verified: "Verified", rejected: "Rejected", unresolved: "Unresolved" };
const REF_STATUS: Record<string, string> = {
  ok: "Resolves",
  source_deleted: "Exhibit deleted",
  revision_incompatible: "Exhibit changed",
  source_unavailable: "Exhibit unreadable",
  locator_unsupported: "Not readable here",
  locator_out_of_range: "No longer found",
  ref_other_case: "Another case",
};
const REASON: Record<string, string> = {
  snapshot_changed: "the case's exhibits changed",
  cited_artifact_changed: "a cited original changed",
  draft_changed: "the draft changed",
};

const CLAIM: Record<TypedClaim["kind"], string> = {
  term_match: "Term match",
  same_account_activity: "Same account activity",
  copied_exhibit: "Copied exhibit",
  timing: "Timing",
  contact_between: "Contact between",
  handle_role: "Handle role",
  same_person: "Same person",
};
const FIELD: Record<CitationObservation["field"], string> = {
  account: "Account",
  native_id: "Native id",
  time_utc: "Time (UTC)",
  text: "Text",
  handle_listed: "Listed handle",
};

function subject(x: TypedClaim["subjects"][number]): string {
  if (x.type === "exhibit") return x.file_id;
  if (x.type === "account") return x.label;
  if (x.type === "query") return `query ${x.index}`;
  if (x.type === "value") return `value ${x.sha256.slice(0, 8)}`;
  return "any";
}

/** v2 drafts: the observed detail, never text (a text observation is a hash and a span). */
export function observedText(o: CitationObservation): string {
  if (o.span) return `${FIELD[o.field]}: characters ${o.span.start}–${o.span.end} of text ${o.span.view_sha256.slice(0, 8)}`;
  return `${FIELD[o.field]}: ${o.value ?? ""}`;
}

export function claimText(c: TypedClaim): string {
  return `${CLAIM[c.kind]} (${c.subjects.map(subject).join(", ")})`;
}

const when = (t: string) => new Date(t).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

function openIn(go: Workspace["go"], ref: ArtifactRef) {
  const l = ref.locator;
  const merge =
    l.kind === "message"
      ? messageParam({ case_id: ref.case_id, file_id: ref.file_id, file_sha256: ref.file_sha256, parse_revision: ref.parse_revision, row_index: l.row_index } as MessageRef)
      : { x: artifactParam(ref) };
  // Scoped to the exhibit so the cited row is listed and its detail (the audited viewer) shows.
  go({ tab: "evidence", scope: { fileIds: [ref.file_id] }, merge }, true);
}

function openedText(o: LeadOriginal, started: boolean): string {
  if (o.opened) return "Opened";
  return started ? "Not yet" : "–";
}

function Originals({ r, started, go }: { r: LeadReviewOut; started: boolean; go: Workspace["go"] }) {
  const roles = new Map<string, string[]>();
  const observed = new Map<string, string>();
  for (const c of r.interpretation?.citations ?? []) {
    roles.set(c.artifact_id, [...(roles.get(c.artifact_id) ?? []), ROLE[c.role] ?? c.role]);
    if (c.observed) observed.set(c.artifact_id, observedText(c.observed));
  }
  const typed = r.interpretation?.claim != null;
  return (
    <div className={m.tableWrap}>
      <table className={m.table} aria-label="Cited originals">
        <thead>
          <tr>
            <th scope="col">Original</th>
            <th scope="col">Status</th>
            <th scope="col">Opened in this round</th>
            <th scope="col">Role</th>
            {(typed || !r.interpretation) && <th scope="col">Agent observed</th>}
          </tr>
        </thead>
        <tbody>
          {r.originals.map((o) => (
            <tr key={o.artifact_id} data-artifact={o.artifact_id} data-opened={o.opened}>
              <td>
                {o.status === "ok" ? (
                  <button type="button" className={m.link} onClick={() => openIn(go, o.ref)}>
                    {refLabel(o.ref)}
                  </button>
                ) : (
                  refLabel(o.ref)
                )}
              </td>
              <td className={o.status === "ok" ? undefined : m.warnNote}>{REF_STATUS[o.status] ?? o.status}</td>
              <td>{openedText(o, started)}</td>
              <td>{r.interpretation ? (roles.get(o.artifact_id) ?? []).join(", ") : <span className={m.small}>Hidden</span>}</td>
              {!r.interpretation && (
                <td>
                  <span className={m.small}>Hidden</span>
                </td>
              )}
              {typed && <td>{observed.get(o.artifact_id) ?? "–"}</td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Interpretation({ r }: { r: LeadReviewOut }) {
  const interp = r.interpretation;
  if (!interp) return null;
  return (
    <dl className={e.meta} aria-label="Agent interpretation">
      {interp.claim && (
        <>
          <dt>Claim type</dt>
          <dd>{claimText(interp.claim)}</dd>
        </>
      )}
      <dt>Claim</dt>
      <dd>{interp.scoped_claim}</dd>
      <dt>Uncertainty</dt>
      <dd>{interp.uncertainty}</dd>
      <dt>Alternative</dt>
      <dd>{interp.alternative_explanation}</dd>
      <dt>Discriminator</dt>
      <dd>{interp.discriminator}</dd>
      <dt>Drafted as</dt>
      <dd>{interp.draft_status === "unresolved" ? "Unresolved by the agent" : "Draft lead"}</dd>
    </dl>
  );
}

function DecisionForm({ unavailable, busy, onSave }: { unavailable: boolean; busy: boolean; onSave: (d: LeadDecision, why: string) => Promise<boolean> }) {
  const [decision, setDecision] = useState<LeadDecision | "">("");
  const [rationale, setRationale] = useState("");
  const save = async () => {
    if (!decision || !rationale.trim()) return;
    if (await onSave(decision, rationale.trim())) {
      setDecision("");
      setRationale("");
    }
  };
  return (
    <form
      className={h.link}
      aria-label="Decision"
      onSubmit={(x) => {
        x.preventDefault();
        void save();
      }}
    >
      <label className={m.field}>
        Decision
        <select value={decision} onChange={(x) => setDecision(x.target.value as LeadDecision | "")}>
          <option value="">Choose</option>
          {!unavailable && <option value="verified">Verified</option>}
          <option value="rejected">Rejected</option>
          <option value="unresolved">Unresolved</option>
        </select>
      </label>
      <label className={m.field}>
        Rationale
        <textarea className={h.input} value={rationale} rows={3} maxLength={2000} onChange={(x) => setRationale(x.target.value)} />
      </label>
      <span className={m.headTools}>
        <button type="submit" className={e.action} disabled={busy || !decision || !rationale.trim()}>
          Save decision
        </button>
      </span>
    </form>
  );
}

function Promote({ lead, busy, onPromote }: { lead: string; busy: boolean; onPromote: () => Promise<boolean> }) {
  const [confirm, setConfirm] = useState(false);
  if (!confirm)
    return (
      <p>
        <button type="button" className={e.action} onClick={() => setConfirm(true)}>
          Promote to finding
        </button>
      </p>
    );
  return (
    <p>
      <span className={m.small}>Promote {lead} to a reviewed finding? </span>
      <button type="button" className={e.action} disabled={busy} onClick={() => void onPromote().then(() => setConfirm(false))}>
        Promote
      </button>{" "}
      <button type="button" className={e.clear} onClick={() => setConfirm(false)}>
        Cancel
      </button>
    </p>
  );
}

function History({ r }: { r: LeadReviewOut }) {
  if (!r.decisions.length && !r.invalidations.length) return null;
  const rows = [
    ...r.decisions.map((d) => ({ t: d.decided_at, round: d.round, what: DECISION[d.decision], why: d.rationale })),
    ...r.invalidations.map((i) => ({ t: i.at, round: i.round, what: `Reopened: ${REASON[i.reason] ?? i.reason}`, why: "" })),
    ...(r.promoted_at ? [{ t: r.promoted_at, round: r.round, what: "Promoted to finding", why: "" }] : []),
  ].sort((a, b) => a.t.localeCompare(b.t));
  return (
    <div className={m.tableWrap}>
      <table className={m.table} aria-label="Review history">
        <thead>
          <tr>
            <th scope="col">Round</th>
            <th scope="col">When</th>
            <th scope="col">Event</th>
            <th scope="col">Rationale</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((x, i) => (
            <tr key={i}>
              <td>{x.round}</td>
              <td>{when(x.t)}</td>
              <td>{x.what}</td>
              <td className={h.text}>{x.why}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Review({ r, caseId, go, onSaved }: { r: LeadReviewOut; caseId: string; go: Workspace["go"]; onSaved: (x: LeadReviewOut) => void }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const interp = r.interpretation;
  const started = r.state !== "not_started" && r.state !== "reopened";
  const unavailable = r.originals.some((o) => o.status !== "ok");
  const allOpened = r.n_opened === r.originals.length;
  const last = r.invalidations.at(-1);

  const act = async (f: () => Promise<LeadReviewOut>, fallback: string) => {
    setBusy(true);
    setError("");
    try {
      onSaved(await f());
      return true;
    } catch (err) {
      setError(errorText(err, fallback));
      return false;
    } finally {
      setBusy(false);
    }
  };
  const id = r.review_id;

  return (
    <section className={h.matrix} aria-label={`Review of ${r.lead_id}`} data-lead={r.lead_id} data-state={r.state}>
      <h3 className={h.qTitle}>
        {r.lead_id} · {r.question}
      </h3>
      <p className={m.small}>
        Round {r.round} · {STATE[r.state]}
        {last && ` · reopened because ${REASON[last.reason] ?? "the case changed"}`}
      </p>
      {!started && (
        <p>
          <button type="button" className={e.action} disabled={busy} onClick={() => void act(() => leadReviewsApi.start(caseId, id, r.round), "The review could not be started.")}>
            Begin review
          </button>{" "}
          <span className={m.small}>Then open each cited original. The agent&apos;s reading stays hidden until you have.</span>
        </p>
      )}
      <Originals r={r} started={started} go={go} />
      {started && !interp && !unavailable && (
        <p>
          <button
            type="button"
            className={e.action}
            disabled={busy || !allOpened}
            onClick={() => void act(() => leadReviewsApi.reveal(caseId, id, r.round), "The interpretation could not be shown.")}
          >
            Show interpretation
          </button>{" "}
          <span className={m.small} role="status">
            {r.n_opened} of {r.originals.length} originals opened.
            {!allOpened && " Open each one in Evidence, then return here."}
          </span>
        </p>
      )}
      {unavailable && !interp && <p className={m.warnNote}>A cited original can&apos;t be opened now. This lead can be rejected or marked unresolved, not verified.</p>}
      <Interpretation r={r} />
      {r.state !== "promoted" && (interp !== null || unavailable) && (
        <DecisionForm
          unavailable={unavailable}
          busy={busy}
          onSave={(decision, rationale) => act(() => leadReviewsApi.decide(caseId, id, { round: r.round, decision, rationale }), "The decision could not be saved.")}
        />
      )}
      {r.state === "verified" && <Promote lead={r.lead_id} busy={busy} onPromote={() => act(() => leadReviewsApi.promote(caseId, id, r.round), "The lead could not be promoted.")} />}
      {error && (
        <p className={e.warn} role="alert">
          {error}
        </p>
      )}
      <History r={r} />
    </section>
  );
}

export function LeadReviewPanel({ caseId, loc, go }: { caseId: string; loc: CaseLocation; go: Workspace["go"] }) {
  const [data, setData] = useState<LeadReviewsResponse | null>(null);
  const [error, setError] = useState("");

  const load = useCallback(
    () =>
      leadReviewsApi
        .list(caseId)
        .then((x) => setData(expectKeys(x, "reviews")))
        .catch((err: unknown) => setError(errorText(err, "The drafted leads could not be read."))),
    [caseId],
  );
  useEffect(() => {
    void load();
  }, [load]);

  // A lead sent to review from the Investigation section is selected before this list has it.
  const want = loc.params.ld;
  const known = data?.reviews.some((x) => x.review_id === want) ?? true;
  useEffect(() => {
    if (want && !known) void load();
  }, [want, known, load]);

  const saved = (x: LeadReviewOut) => setData((d) => d && { ...d, reviews: d.reviews.map((y) => (y.review_id === x.review_id ? x : y)) });
  const list = data?.reviews ?? [];
  const selected = list.find((x) => x.review_id === loc.params.ld) ?? null;
  return (
    <section className={v.panel} aria-labelledby="leads-h">
      <div className={v.panelHead}>
        <h2 id="leads-h">Drafted leads</h2>
      </div>
      <p className={v.panelNote}>
        Leads proposed by the investigation agent. Open each cited original before the agent&apos;s reading is shown. A lead becomes a
        finding only when you verify it and promote it.
      </p>
      {error && (
        <p className={e.warn} role="alert">
          {error}
        </p>
      )}
      {data && !list.length && <p className={v.none}>No drafted leads in this case.</p>}
      {list.length > 0 && (
        <div className={m.tableWrap}>
          <table className={m.table} aria-label="Drafted leads">
            <colgroup>
              {[8, 50, 14, 8, 20].map((w, i) => (
                <col key={i} style={{ width: `${w}%` }} />
              ))}
            </colgroup>
            <thead>
              <tr>
                <th scope="col">Lead</th>
                <th scope="col">Question</th>
                <th scope="col">Originals opened</th>
                <th scope="col">Round</th>
                <th scope="col">State</th>
              </tr>
            </thead>
            <tbody>
              {list.map((r) => (
                <tr key={r.review_id} data-lead={r.lead_id} data-state={r.state}>
                  <td>
                    <button
                      type="button"
                      className={m.link}
                      aria-pressed={r.review_id === selected?.review_id}
                      onClick={() => go({ merge: { ld: r.review_id } })}
                    >
                      {r.lead_id}
                    </button>
                  </td>
                  <td className={h.text}>{r.question}</td>
                  <td>
                    {r.n_opened} of {r.originals.length}
                  </td>
                  <td>{r.round}</td>
                  <td>{STATE[r.state]}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {selected && <Review key={`${selected.review_id}-${selected.round}`} r={selected} caseId={caseId} go={go} onSaved={saved} />}
    </section>
  );
}
