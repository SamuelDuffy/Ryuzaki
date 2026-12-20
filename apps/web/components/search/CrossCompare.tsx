"use client";

// Analysis > Authorship > Cross-compare (EXPERIMENTAL, exploratory screening): pick a questioned
// file and one account in it (or every account) and a file to compare against; every pair runs
// through the full comparison pipeline on the service (POST /v1/cases/{id}/cross-compare). One
// account gives tables per reference population; every account gives a matrix. Setup, the run's
// scope, inputs, status, model availability and gate come first; a pair opens in the inspector
// and goes to Compare as a draft (`?pair=`, T02: the service pins a specification from what it
// screened, with the screening provenance) for the examiner to confirm.
//
// The time estimate uses end-to-end timings measured on this computer (lib/crossCost.json, which
// names its artifacts/runs source); nothing else here is a number the service did not return.
import { useEffect, useMemo, useRef, useState } from "react";
import { ApiError, api } from "@/lib/api/client";
import type { CaseFileOut, CaseResponse, CrossCompareRequest, CrossCompareResponse, CrossPair } from "@/lib/api/types";
import crossCost from "@/lib/crossCost.json";
import { AvailabilityState, Button, ExperimentalNotice, HelpTip, Inspector, Panel, StatusLabel, ViewHeader, ButtonLink } from "@/components/ui";
import { Control, RunFacts, analysisModule, kit as k, modelGate, useComparisonModel, type RunStatus } from "@/components/case/analysis/kit";
import { Matrix, PairDetail, Ranked, pairId } from "./CrossResults";
import x from "./crossCompare.module.css";

const FORMAT: Record<string, string> = {
  whatsapp: "WhatsApp", discord: "Discord", telegram: "Telegram", email: "Email", txt: "Text chat", json: "JSON", mapped: "Records",
};

function about(sec: number): string {
  if (sec < 5) return "a few seconds";
  if (sec < 90) return `about ${Math.round(sec / 5) * 5} seconds`;
  if (sec < 5400) return `about ${Math.round(sec / 60)} minutes`;
  return `about ${(sec / 3600).toFixed(1)} hours`;
}
type Register = NonNullable<CrossCompareRequest["writing_register"]>;
const KINDS: { value: Register; label: string }[] = [
  { value: "irc", label: "Group chat" },
  { value: "sms", label: "Text messages" },
  { value: "forum", label: "Forum posts" },
  { value: "email", label: "Business email" },
  { value: "email_technical", label: "Technical email" },
];
type Result = CrossCompareResponse & { caseId: string; q: string; k: string };

/** `caseId`: the case shell's case (/case/<id>/cross-compare). */
export function CrossCompare({ caseId }: { caseId?: string }) {
  const def = analysisModule("cross-compare");
  const [kase, setKase] = useState<CaseResponse | null>(null);
  const [qFile, setQFile] = useState("");
  const [account, setAccount] = useState(""); // "" = every account
  const [kFile, setKFile] = useState("");
  const [register, setRegister] = useState<Register | null>(null); // null = detect automatically
  const [plan, setPlan] = useState<CrossCompareResponse | null>(null);
  // A result keeps the case and files it was run on: the pickers may change afterwards.
  const [result, setResult] = useState<Result | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [sel, setSel] = useState<CrossPair | null>(null);
  const [model, retryModel] = useComparisonModel();
  const gate = modelGate(model);
  const profile = model.state === "ready" ? model.model : null;
  const planSeq = useRef(0);
  // The run a response may still land in: a new run or another case supersedes it.
  const runSeq = useRef(0);

  useEffect(() => {
    if (!caseId) return;
    runSeq.current++;
    setRunning(false);
    setKase(null);
    setResult(null);
    setSel(null);
    let stop = false;
    api
      .getCase(caseId)
      .then((c) => {
        if (stop) return;
        setKase(c);
        const [a, b] = c.files;
        setQFile(a?.file_id ?? "");
        setKFile((b ?? a)?.file_id ?? "");
        setAccount(a?.preview.speakers[0]?.speaker ?? "");
      })
      .catch(() => !stop && setError("Could not open that case. Cross-compare needs the Ryuzaki service running on this computer."));
    return () => {
      stop = true;
    };
  }, [caseId]);

  const fileOf = (id: string) => kase?.files.find((f) => f.file_id === id);
  const body = useMemo(
    () =>
      kase && qFile && kFile && profile
        ? {
            questioned_file_id: qFile,
            candidates_file_id: kFile,
            model_profile: profile.model_profile,
            ...(account ? { account } : {}),
            ...(register ? { writing_register: register } : {}),
          }
        : null,
    [kase, qFile, kFile, profile, account, register],
  );

  // Count the job whenever the choice changes (nothing runs).
  useEffect(() => {
    setPlan(null);
    if (!body || !caseId) return;
    const seq = ++planSeq.current;
    api
      .crossCompare(caseId, { ...body, plan_only: true })
      .then((p) => seq === planSeq.current && setPlan(p))
      .catch((e: unknown) => seq === planSeq.current && setError(e instanceof ApiError ? e.message : "Could not count the job."));
  }, [body, caseId]);

  const run = async () => {
    if (!body || !caseId) return;
    const seq = ++runSeq.current;
    const ranIn = caseId;
    setRunning(true);
    setError(null);
    setResult(null);
    setSel(null);
    try {
      const r = await api.crossCompare(ranIn, { ...body, plan_only: false });
      if (seq === runSeq.current) setResult({ ...r, caseId: ranIn, q: body.questioned_file_id, k: body.candidates_file_id });
    } catch (e) {
      if (seq === runSeq.current) setError(e instanceof ApiError ? e.message : "The cross-compare failed.");
    } finally {
      if (seq === runSeq.current) setRunning(false);
    }
  };

  // T02: Compare gets an opaque reference to the screened pair and pins a specification from what
  // the service actually screened. Without one (an older service), the legacy preselection by
  // exhibit and account. A link names the result's own case.
  const benchFor = (r: Result) => (p: CrossPair) =>
    p.pair_ref
      ? `/case/${r.caseId}/compare?pair=${encodeURIComponent(p.pair_ref)}`
      : `/case/${r.caseId}/compare?q=${encodeURIComponent(`${r.q}:${p.questioned}`)}&k=${encodeURIComponent(`${r.k}:${p.candidate}`)}`;

  const tooBig = !!plan && plan.n_pairs > plan.max_pairs;
  const usable = (side: string) => plan?.accounts.filter((a) => a.side === side && a.usable).length ?? 0;
  let status: RunStatus = { text: "Not run", tone: "muted" };
  if (running) status = { text: "Comparing…", tone: "muted" };
  else if (error) status = { text: "Failed", tone: "danger", note: error };
  else if (result) status = { text: `${result.pairs.length} pairs screened`, tone: "ok", note: "Exploratory, not a finding" };
  else if (tooBig) status = { text: "Too many pairs", tone: "danger" };
  else if (gate && model.state !== "loading") status = { text: "Unavailable", tone: "danger", note: gate };

  return (
    <div className={k.view}>
      <ViewHeader
        title="Cross-compare"
        description="Every account in one file against every account in another: exploratory screening, never a finding."
        status={<StatusLabel status="experimental" />}
        actions={caseId ? <ButtonLink href={`/case/${caseId}/compare`} small icon="compare">Compare</ButtonLink> : undefined}
      />
      {error && !result && <AvailabilityState kind="error" inline title={error} />}
      {kase && kase.files.length === 0 && <AvailabilityState kind="empty" title="No message exhibits in this case yet. Add one in Evidence to screen it." />}

      {kase && kase.files.length > 0 && (
        <Panel
          title="Setup"
          titleId="cx-setup-h"
          aria-label="What to compare"
          help={
            <HelpTip title="Cross-compare">
              Runs every questioned account against every account of the other file through the full comparison pipeline. Testing one account
              against many raises the chance that a different writer looks alike, so no pair here is a conclusion: take a pair to Compare as a draft.
            </HelpTip>
          }
        >
          <div className={k.setup}>
            <div className={k.controls}>
              <FileStep label="Questioned file" files={kase.files} value={qFile} onChange={(v) => {
                setQFile(v);
                setAccount(fileOf(v)?.preview.speakers[0]?.speaker ?? "");
              }} />
              <Control label="Account">
                <select className={k.select} aria-label="Account" value={account} onChange={(e) => setAccount(e.target.value)}>
                  {(fileOf(qFile)?.preview.speakers ?? []).map((sp) => (
                    <option key={sp.speaker} value={sp.speaker}>
                      {sp.speaker} · {sp.n_messages} msgs
                    </option>
                  ))}
                  <option value="">Every account (all against all)</option>
                </select>
              </Control>
              <FileStep label="Compare against" files={kase.files} value={kFile} onChange={setKFile} />
              <Control label="Kind of writing">
                <select
                  className={k.select}
                  aria-label="Kind of writing"
                  value={register ?? ""}
                  onChange={(e) => setRegister(KINDS.find((kk) => kk.value === e.target.value)?.value ?? null)}
                >
                  <option value="">Detect automatically</option>
                  {KINDS.map((kk) => (
                    <option key={kk.value} value={kk.value}>
                      {kk.label}
                    </option>
                  ))}
                </select>
              </Control>
            </div>
            {!register && <p className={k.sub}>Declaring the kind of writing picks the right calibration; detection can be wrong on short chat.</p>}
            <RunFacts
              def={def}
              scope={
                <>
                  Whole files
                  <small>Every usable account; the case filters are not applied</small>
                </>
              }
              inputs={
                plan ? (
                  <>
                    {usable("questioned")} × {usable("candidate")} accounts
                    <small>
                      {qFile} against {kFile}
                    </small>
                  </>
                ) : (
                  <span className={k.muted}>Counting…</span>
                )
              }
              run={status}
              model={model}
              onModelRetry={retryModel}
            />
            <PlanLine plan={plan} running={running} onRun={() => void run()} modelsFailed={model.state === "failed"} onRetry={retryModel} gate={model.state === "none" ? gate : null} />
            {profile?.is_mock && <p className={k.sub}>Mock model only: no decisions, similarity for wiring checks.</p>}
          </div>
        </Panel>
      )}

      <ExperimentalNotice gate={def.status.gate ?? ""}>
        Exploratory screening, not a finding. Each pair shows how strongly its writing favours the same writer or a different writer from its reference
        population; it is not an identification.
      </ExperimentalNotice>

      {running && (
        <Panel>
          <div className={x.progress} aria-label="Comparing" role="progressbar" />
        </Panel>
      )}

      {result && result.mode === "one_vs_all" && <Ranked result={result} bench={benchFor(result)} selected={sel} onSelect={setSel} />}
      {result && result.mode === "all_vs_all" && (
        <Matrix key={`${result.caseId}-${result.q}-${result.k}-${result.elapsed_ms}`} result={result} sameFile={result.q === result.k} bench={benchFor(result)} selected={sel} onSelect={setSel} />
      )}
      {result && (
        <p className={k.sub}>
          Exploratory screening, not a finding. Testing one account against many raises the chance that a different writer looks alike, so no pair here is a
          conclusion. Take a pair to Compare for a full comparison.
        </p>
      )}

      {result && sel && (
        <Inspector key={pairId(sel)} title={`${sel.questioned} against ${sel.candidate}`} subtitle="Cross-compare · exploratory" onClose={() => setSel(null)}>
          <PairDetail sel={sel} bench={benchFor(result)} />
        </Inspector>
      )}
    </div>
  );
}

function FileStep(props: { label: string; files: CaseFileOut[]; value: string; onChange: (v: string) => void }) {
  return (
    <Control label={props.label}>
      <select className={k.select} aria-label={props.label} value={props.value} onChange={(e) => props.onChange(e.target.value)} title={props.files.find((f) => f.file_id === props.value)?.filename}>
        {props.files.map((f) => (
          <option key={f.file_id} value={f.file_id}>
            {f.file_id} · {FORMAT[f.preview.format] ?? f.preview.format} · {f.preview.speakers.length} accounts
          </option>
        ))}
      </select>
    </Control>
  );
}

/** What the chosen run would do (counted, nothing run), and the Run button. Without a model
 *  (discovery failed, or none installed) nothing can be counted or run: it says so. */
function PlanLine({ plan, running, onRun, modelsFailed, onRetry, gate }: {
  plan: CrossCompareResponse | null;
  running: boolean;
  onRun: () => void;
  modelsFailed: boolean;
  onRetry: () => void;
  gate: string | null;
}) {
  if (modelsFailed)
    return (
      <div className={k.runRow}>
        <p className={x.plan} role="alert">
          <span className={x.err}>Could not load the comparison models. Is the Ryuzaki service running?</span>
        </p>
        <Button onClick={onRetry}>Try again</Button>
      </div>
    );
  if (gate)
    return (
      <div className={k.runRow}>
        <Button variant="primary" disabled>
          Run
        </Button>
        <span className={x.err}>{gate}</span>
      </div>
    );
  if (!plan)
    return (
      <div className={k.runRow}>
        <Button variant="primary" disabled>
          {running ? "Comparing…" : "Run"}
        </Button>
        <p className={x.plan}>
          <span className={x.muted}>Counting…</span>
        </p>
      </div>
    );
  const estimate = plan.n_messages_to_read * crossCost.seconds_per_message_read + plan.n_pairs * crossCost.seconds_per_pair;
  const tooBig = plan.n_pairs > plan.max_pairs;
  const usable = (side: string) => plan.accounts.filter((a) => a.side === side && a.usable).length;
  const left = plan.accounts.filter((a) => !a.usable).length;
  return (
    <div className={k.runRow}>
      <Button variant="primary" icon="matrix" disabled={tooBig || running || plan.n_pairs === 0} onClick={onRun}>
        {running ? "Comparing…" : "Run"}
      </Button>
      <p className={x.plan}>
        <b>{usable("questioned")}</b> × <b>{usable("candidate")}</b> accounts
        <span className={x.dot}>·</span>
        <b>{plan.n_pairs.toLocaleString()}</b> {plan.n_pairs === 1 ? "pair" : "pairs"}
        {!tooBig && (
          <>
            <span className={x.dot}>·</span>
            {about(estimate)}
          </>
        )}
        {left > 0 && <span className={x.muted}> ({left} left out: too few messages)</span>}
        {tooBig && <span className={x.over}> More than {plan.max_pairs.toLocaleString()} pairs: pick one account.</span>}
      </p>
    </div>
  );
}
