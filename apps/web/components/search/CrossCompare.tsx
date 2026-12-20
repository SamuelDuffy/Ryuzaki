"use client";

// Cross-compare inside a saved case: pick a questioned file and one account in it (or every
// account), pick a file to compare against, and every pair runs through the full comparison
// pipeline on the service (POST /v1/cases/{id}/cross-compare). One account gives a ranked list;
// every account gives a matrix. It is exploratory screening: any pair can go to the bench.
//
// The time estimate uses end-to-end timings measured on this computer (lib/crossCost.json, which
// names its artifacts/runs source); nothing else here is a number the service did not return.
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { ApiError, api } from "@/lib/api/client";
import type { CaseFileOut, CaseResponse, CaseSummary, CrossCompareRequest, CrossCompareResponse, CrossPair } from "@/lib/api/types";
import { SiteNav } from "@/components/site/SiteNav";
import s from "@/components/workspace/workspace.module.css";
import crossCost from "@/lib/crossCost.json";
import { Matrix, Ranked } from "./CrossResults";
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

/** `caseId`: the case shell's case (/case/<id>/cross-compare); otherwise the legacy ?case=. */
export function CrossCompare({ caseId: shellCase }: { caseId?: string } = {}) {
  const router = useRouter();
  const params = useSearchParams();
  const [cases, setCases] = useState<CaseSummary[] | null>(null);
  const urlCase = shellCase ?? params.get("case");
  const [caseId, setCaseId] = useState<string | null>(urlCase);
  // The case follows the URL (client and history navigation keep this component mounted); without
  // a case in the URL the current one, or the first case, stays.
  useEffect(() => {
    if (urlCase) setCaseId(urlCase);
  }, [urlCase]);
  const [kase, setKase] = useState<CaseResponse | null>(null);
  const [qFile, setQFile] = useState("");
  const [account, setAccount] = useState(""); // "" = every account
  const [kFile, setKFile] = useState("");
  const [profile, setProfile] = useState<{ id: string; mock: boolean } | null>(null);
  const [register, setRegister] = useState<Register | null>(null); // null = detect automatically
  const [plan, setPlan] = useState<CrossCompareResponse | null>(null);
  // A result keeps the case and files it was run on: the pickers may change afterwards.
  const [result, setResult] = useState<(CrossCompareResponse & { caseId: string; q: string; k: string }) | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Model discovery: null while asking, false when it failed (shown, with a retry).
  const [modelsOk, setModelsOk] = useState<boolean | null>(null);
  const planSeq = useRef(0);
  // The run a response may still land in: a new run or another case supersedes it.
  const runSeq = useRef(0);

  const loadModels = useCallback(() => {
    setModelsOk(null);
    api
      .listModels()
      .then((m) => {
        const real = m.models.find((p) => !p.is_mock);
        const pick = real ?? m.models[0];
        if (pick) setProfile({ id: pick.model_profile, mock: pick.is_mock });
        setModelsOk(!!pick);
      })
      .catch(() => setModelsOk(false));
  }, []);

  useEffect(() => {
    api
      .listCases()
      .then((cs) => {
        setCases(cs);
        setCaseId((cur) => cur ?? cs[0]?.case_id ?? null);
      })
      .catch(() => setError("Cross-compare needs the Ryuzaki service running on this computer."));
    loadModels();
  }, [loadModels]);

  useEffect(() => {
    if (!caseId) return;
    // Another case: the earlier case's result, and any run still pending for it, no longer apply.
    runSeq.current++;
    setRunning(false);
    setKase(null);
    setResult(null);
    let stop = false;
    api
      .getCase(caseId)
      .then((k) => {
        if (stop) return;
        setKase(k);
        const [a, b] = k.files;
        setQFile(a?.file_id ?? "");
        setKFile((b ?? a)?.file_id ?? "");
        setAccount(a?.preview.speakers[0]?.speaker ?? "");
      })
      .catch(() => !stop && setError("Could not open that case."));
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
            model_profile: profile.id,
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
      .catch((e) => seq === planSeq.current && setError(e instanceof ApiError ? e.message : "Could not count the job."));
  }, [body, caseId]);

  const run = async () => {
    if (!body || !caseId) return;
    const seq = ++runSeq.current;
    const ranIn = caseId;
    setRunning(true);
    setError(null);
    setResult(null);
    try {
      const r = await api.crossCompare(ranIn, { ...body, plan_only: false });
      if (seq === runSeq.current) setResult({ ...r, caseId: ranIn, q: body.questioned_file_id, k: body.candidates_file_id });
    } catch (e) {
      if (seq === runSeq.current) setError(e instanceof ApiError ? e.message : "The cross-compare failed.");
    } finally {
      if (seq === runSeq.current) setRunning(false);
    }
  };

  // T02: the bench gets an opaque reference to the screened pair and pins a specification from
  // what the service actually screened (files, mappings, genre, model). Without one (an older
  // service), the legacy preselection by exhibit and account. A link names the result's own case.
  const benchFor = (r: NonNullable<typeof result>) => (p: CrossPair) =>
    p.pair_ref
      ? `/?case=${r.caseId}&pair=${encodeURIComponent(p.pair_ref)}`
      : `/?case=${r.caseId}&q=${encodeURIComponent(`${r.q}:${p.questioned}`)}&k=${encodeURIComponent(`${r.k}:${p.candidate}`)}`;

  return (
    <div className={s.root}>
      <SiteNav />
      <main className={x.main}>
        <div className={x.head}>
          <div>
            <h1>Cross-compare</h1>
            <p className={x.sub}>Every account in one file against every account in another.</p>
          </div>
          {cases && cases.length > 0 && (
            <label className={x.casePick}>
              <span>Case</span>
              <select
                aria-label="Case"
                value={caseId ?? ""}
                onChange={(e) => {
                  setCaseId(e.target.value);
                  router.replace(shellCase ? `/case/${e.target.value}/cross-compare` : `/search?case=${e.target.value}`);
                }}
              >
                {cases.map((c) => (
                  <option key={c.case_id} value={c.case_id}>
                    {c.name}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>

        {error && <p className={x.err}>{error}</p>}
        {cases && cases.length === 0 && (
          <div className={x.panel}>
            <p className={x.none}>
              No saved cases yet. <Link href="/case">Make a case</Link> and add at least one file.
            </p>
          </div>
        )}

        {kase && (
          <section className={x.panel} aria-label="What to compare">
            <div className={x.steps}>
              <FileStep n={1} label="Questioned file" files={kase.files} value={qFile} onChange={(v) => {
                setQFile(v);
                setAccount(fileOf(v)?.preview.speakers[0]?.speaker ?? "");
              }} />
              <div className={x.step}>
                <span className={x.stepN}>2</span>
                <label>
                  <span>Account</span>
                  <select aria-label="Account" value={account} onChange={(e) => setAccount(e.target.value)}>
                    {(fileOf(qFile)?.preview.speakers ?? []).map((sp) => (
                      <option key={sp.speaker} value={sp.speaker}>
                        {sp.speaker} · {sp.n_messages} msgs
                      </option>
                    ))}
                    <option value="">Every account (all against all)</option>
                  </select>
                </label>
              </div>
              <FileStep n={3} label="Compare against" files={kase.files} value={kFile} onChange={setKFile} />
            </div>
            <label className={x.kind}>
              <span>Kind of writing</span>
              <select
                aria-label="Kind of writing"
                value={register ?? ""}
                onChange={(e) => setRegister(KINDS.find((k) => k.value === e.target.value)?.value ?? null)}
              >
                <option value="">Detect automatically</option>
                {KINDS.map((k) => (
                  <option key={k.value} value={k.value}>
                    {k.label}
                  </option>
                ))}
              </select>
              {!register && <em>Declaring it picks the right calibration; detection can be wrong on short chat.</em>}
            </label>
            <PlanLine plan={plan} running={running} onRun={() => void run()} modelsFailed={modelsOk === false} onRetry={loadModels} />
            {profile?.mock && <p className={x.mock}>Mock model only: no decisions, similarity for wiring checks.</p>}
          </section>
        )}

        {running && <div className={x.panel}><div className={x.progress} aria-label="Comparing" /></div>}

        {result && result.mode === "one_vs_all" && <Ranked result={result} bench={benchFor(result)} />}
        {result && result.mode === "all_vs_all" && <Matrix key={`${result.caseId}-${result.q}-${result.k}-${result.elapsed_ms}`} result={result} sameFile={result.q === result.k} bench={benchFor(result)} />}
        {result && (
          <p className={x.note}>
            Exploratory screening, not a finding. Each pair shows how strongly its writing favours the same writer or a
            different writer from its reference population; it is not an identification. Testing one account against
            many raises the chance that a different writer looks alike, so no pair here is a conclusion. Take a pair to
            the bench for a full comparison.
          </p>
        )}
      </main>
    </div>
  );
}

function FileStep(props: { n: number; label: string; files: CaseFileOut[]; value: string; onChange: (v: string) => void }) {
  return (
    <div className={x.step}>
      <span className={x.stepN}>{props.n}</span>
      <label>
        <span>{props.label}</span>
        <select aria-label={props.label} value={props.value} onChange={(e) => props.onChange(e.target.value)}>
          {props.files.map((f) => (
            <option key={f.file_id} value={f.file_id}>
              {f.file_id} · {FORMAT[f.preview.format] ?? f.preview.format} · {f.preview.speakers.length} accounts
            </option>
          ))}
        </select>
      </label>
      <span className={x.fileName}>{props.files.find((f) => f.file_id === props.value)?.filename}</span>
    </div>
  );
}


/** What the chosen run would do (counted, nothing run), and the Run button. Without a model
 *  (discovery failed) nothing can be counted: it says so, with a retry. */
function PlanLine({ plan, running, onRun, modelsFailed, onRetry }: {
  plan: CrossCompareResponse | null;
  running: boolean;
  onRun: () => void;
  modelsFailed: boolean;
  onRetry: () => void;
}) {
  if (modelsFailed)
    return (
      <div className={x.planRow}>
        <p className={x.plan} role="alert">
          <span className={x.err}>Could not load the comparison models. Is the Ryuzaki service running?</span>
        </p>
        <button type="button" className={x.run} onClick={onRetry}>
          Try again
        </button>
      </div>
    );
  if (!plan)
    return (
      <div className={x.planRow}>
        <p className={x.plan}>
          <span className={x.muted}>Counting…</span>
        </p>
        <button type="button" className={x.run} disabled>
          {running ? "Comparing…" : "Run"}
        </button>
      </div>
    );
  const estimate = plan.n_messages_to_read * crossCost.seconds_per_message_read + plan.n_pairs * crossCost.seconds_per_pair;
  const tooBig = plan.n_pairs > plan.max_pairs;
  const usable = (side: string) => plan.accounts.filter((a) => a.side === side && a.usable).length;
  const left = plan.accounts.filter((a) => !a.usable).length;
  return (
    <div className={x.planRow}>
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
      <button type="button" className={x.run} disabled={tooBig || running || plan.n_pairs === 0} onClick={onRun}>
        {running ? "Comparing…" : "Run"}
      </button>
    </div>
  );
}
