"use client";

// Cross-compare inside a saved case: pick a questioned file and one account in it (or every
// account), pick a file to compare against, and every pair runs through the full comparison
// pipeline on the service (POST /v1/cases/{id}/cross-compare). One account gives a ranked list;
// every account gives a matrix. It is a lead list: the strongest pairs go to the bench.
//
// The time estimate uses end-to-end timings measured on this computer (lib/crossCost.json, which
// names its artifacts/runs source); nothing else here is a number the service did not return.
import { useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { clientFor } from "@/lib/mode";
import { ApiError } from "@/lib/api/client";
import type { CaseFileOut, CaseResponse, CaseSummary, CrossCompareRequest, CrossCompareResponse, CrossPair } from "@/lib/api/types";
import { SiteNav } from "@/components/site/SiteNav";
import { strength } from "@/components/workspace/WorkspaceReport";
import s from "@/components/workspace/workspace.module.css";
import crossCost from "@/lib/crossCost.json";
import x from "./crossCompare.module.css";

const VERDICT: Record<string, string> = { SUPPORTS: "Supports", INCONSISTENT: "Inconsistent", INCONCLUSIVE: "Inconclusive" };
const REASON: Record<string, string> = {
  insufficient_input: "too little text",
  insufficient_known_text: "too little known text",
  register_mismatch: "different kinds of writing",
  possible_ai_assisted_text: "possible AI text",
  no_calibration_population: "no calibration for this writing",
  no_validated_decision_policy: "mock model",
  no_score: "no score",
  evidence_between_thresholds: "between the thresholds",
};
const FORMAT: Record<string, string> = {
  whatsapp: "WhatsApp", discord: "Discord", telegram: "Telegram", email: "Email", txt: "Text chat", json: "JSON", mapped: "Records",
};

function about(sec: number): string {
  if (sec < 5) return "a few seconds";
  if (sec < 90) return `about ${Math.round(sec / 5) * 5} seconds`;
  if (sec < 5400) return `about ${Math.round(sec / 60)} minutes`;
  return `about ${(sec / 3600).toFixed(1)} hours`;
}
const KIND: Record<string, string> = {
  irc: "Group chat", sms: "Text messages", forum: "Forum posts", email: "Business email", email_technical: "Technical email",
};
/** A log10 likelihood ratio as "N : 1" plus the side it favours. */
function ratio(v: number) {
  const r = 10 ** Math.abs(v);
  const n = r >= 100 ? Math.round(r).toLocaleString("en-GB") : r.toFixed(1);
  return (
    <>
      {n} : 1<small>{v >= 0 ? "for the same writer" : "for different writers"}</small>
    </>
  );
}
const pairKey = (q: string, k: string) => `${q}\u0000${k}`;

export function CrossCompare() {
  const router = useRouter();
  const params = useSearchParams();
  const [cases, setCases] = useState<CaseSummary[] | null>(null);
  const [caseId, setCaseId] = useState<string | null>(params.get("case"));
  const [kase, setKase] = useState<CaseResponse | null>(null);
  const [qFile, setQFile] = useState("");
  const [account, setAccount] = useState(""); // "" = every account
  const [kFile, setKFile] = useState("");
  const [profile, setProfile] = useState<{ id: string; mock: boolean } | null>(null);
  const [register, setRegister] = useState(""); // "" = detect automatically
  const [plan, setPlan] = useState<CrossCompareResponse | null>(null);
  // A result keeps the files it was run on: the pickers may change afterwards.
  const [result, setResult] = useState<(CrossCompareResponse & { q: string; k: string }) | null>(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const planSeq = useRef(0);

  useEffect(() => {
    const api = clientFor("live");
    api
      .listCases()
      .then((cs) => {
        setCases(cs);
        setCaseId((cur) => cur ?? cs[0]?.case_id ?? null);
      })
      .catch(() => setError("Cross-compare needs the Ryuzaki service running on this computer."));
    api
      .listModels()
      .then((m) => {
        const real = m.models.find((p) => !p.is_mock);
        const pick = real ?? m.models[0];
        if (pick) setProfile({ id: pick.model_profile, mock: pick.is_mock });
      })
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    if (!caseId) return;
    setKase(null);
    setResult(null);
    clientFor("live")
      .getCase(caseId)
      .then((k) => {
        setKase(k);
        const [a, b] = k.files;
        setQFile(a?.file_id ?? "");
        setKFile((b ?? a)?.file_id ?? "");
        setAccount(a?.preview.speakers[0]?.speaker ?? "");
      })
      .catch(() => setError("Could not open that case."));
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
            ...(register ? { writing_register: register as CrossCompareRequest["writing_register"] } : {}),
          }
        : null,
    [kase, qFile, kFile, profile, account, register],
  );

  // Count the job whenever the choice changes (nothing runs).
  useEffect(() => {
    setPlan(null);
    if (!body || !caseId) return;
    const seq = ++planSeq.current;
    clientFor("live")
      .crossCompare(caseId, { ...body, plan_only: true })
      .then((p) => seq === planSeq.current && setPlan(p))
      .catch((e) => seq === planSeq.current && setError(e instanceof ApiError ? e.message : "Could not count the job."));
  }, [body, caseId]);

  const run = async () => {
    if (!body || !caseId) return;
    setRunning(true);
    setError(null);
    setResult(null);
    try {
      const r = await clientFor("live").crossCompare(caseId, { ...body, plan_only: false });
      setResult({ ...r, q: body.questioned_file_id, k: body.candidates_file_id });
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "The cross-compare failed.");
    } finally {
      setRunning(false);
    }
  };

  const estimate =
    plan ? plan.n_messages_to_read * crossCost.seconds_per_message_read + plan.n_pairs * crossCost.seconds_per_pair : null;
  const tooBig = plan ? plan.n_pairs > plan.max_pairs : false;
  const usableQ = plan?.accounts.filter((a) => a.side === "questioned" && a.usable).length ?? 0;
  const usableK = plan?.accounts.filter((a) => a.side === "candidate" && a.usable).length ?? 0;
  const left = plan?.accounts.filter((a) => !a.usable) ?? [];
  const bench = (p: CrossPair) =>
    `/?case=${caseId}&q=${encodeURIComponent(`${result?.q}:${p.questioned}`)}&k=${encodeURIComponent(`${result?.k}:${p.candidate}`)}`;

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
                  router.replace(`/search?case=${e.target.value}`);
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
              <select aria-label="Kind of writing" value={register} onChange={(e) => setRegister(e.target.value)}>
                <option value="">Detect automatically</option>
                {Object.entries(KIND).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
              {!register && <em>Declaring it picks the right calibration; detection can be wrong on short chat.</em>}
            </label>
            <div className={x.planRow}>
              {plan ? (
                <p className={x.plan}>
                  <b>{usableQ}</b> × <b>{usableK}</b> accounts
                  <span className={x.dot}>·</span>
                  <b>{plan.n_pairs.toLocaleString()}</b> {plan.n_pairs === 1 ? "pair" : "pairs"}
                  {estimate != null && !tooBig && (
                    <>
                      <span className={x.dot}>·</span>
                      {about(estimate)}
                    </>
                  )}
                  {left.length > 0 && <span className={x.muted}> ({left.length} left out: too few messages)</span>}
                  {tooBig && <span className={x.over}> More than {plan.max_pairs.toLocaleString()} pairs: pick one account.</span>}
                </p>
              ) : (
                <p className={x.plan}>
                  <span className={x.muted}>Counting…</span>
                </p>
              )}
              <button type="button" className={x.run} disabled={!plan || tooBig || running || plan.n_pairs === 0} onClick={run}>
                {running ? "Comparing…" : "Run"}
              </button>
            </div>
            {profile?.mock && <p className={x.mock}>Mock model only: no decisions, similarity for wiring checks.</p>}
          </section>
        )}

        {running && <div className={x.panel}><div className={x.progress} aria-label="Comparing" /></div>}

        {result && result.mode === "one_vs_all" && <Ranked result={result} bench={bench} />}
        {result && result.mode === "all_vs_all" && <Matrix key={`${result.q}-${result.k}-${result.elapsed_ms}`} result={result} sameFile={result.q === result.k} bench={bench} />}
        {result && (
          <p className={x.note}>
            A lead list, not a finding: testing one account against many raises the chance that some stranger looks alike.
            Take the strongest pairs to the bench.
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

function Summary({ r }: { r: CrossCompareResponse }) {
  const n = (d: string) => r.pairs.filter((p) => p.decision === d).length;
  return (
    <div className={x.summary}>
      <span>
        <b>{r.pairs.length.toLocaleString()}</b> pairs
      </span>
      <span className={x.cSUPPORTS}>
        <b>{n("SUPPORTS")}</b> supports
      </span>
      <span className={x.cINCONSISTENT}>
        <b>{n("INCONSISTENT")}</b> inconsistent
      </span>
      <span className={x.cINCONCLUSIVE}>
        <b>{n("INCONCLUSIVE")}</b> inconclusive
      </span>
      {r.elapsed_ms != null && <span className={x.muted}>{(r.elapsed_ms / 1000).toFixed(1)} s</span>}
    </div>
  );
}

function Chip({ p }: { p: CrossPair }) {
  return (
    <span className={`${x.chip} ${x[`v${p.decision}`]}`} title={p.abstention_reason ? REASON[p.abstention_reason] ?? p.abstention_reason : undefined}>
      {VERDICT[p.decision]}
      {p.log10_likelihood_ratio != null && p.decision !== "INCONCLUSIVE" && <em>{strength(p.log10_likelihood_ratio)}</em>}
    </span>
  );
}

/** Diverging bar for log10 LR, -4..+4; blue right = same writer more likely. */
function LrBar({ v }: { v: number | null }) {
  if (v == null) return <span className={x.lrNone}>no ratio</span>;
  const w = Math.min(4, Math.abs(v)) / 4;
  return (
    <span className={x.lr} title={`log10 likelihood ratio ${v.toFixed(2)}`}>
      <span className={x.lrMid} />
      <span className={v >= 0 ? x.lrPos : x.lrNeg} style={{ width: `${w * 50}%` }} />
    </span>
  );
}

function Ranked({ result, bench }: { result: CrossCompareResponse; bench: (p: CrossPair) => string }) {
  const [all, setAll] = useState(false);
  const rows = all ? result.pairs : result.pairs.slice(0, 12);
  const hasLr = result.pairs.some((p) => p.log10_likelihood_ratio != null);
  return (
    <section className={x.panel} aria-labelledby="rank-h">
      <div className={x.resHead}>
        <h2 id="rank-h">
          Closest to <span className={x.pillQ}>{result.pairs[0]?.questioned}</span>
        </h2>
        <Summary r={result} />
      </div>
      <ol className={x.list}>
        {rows.map((p, i) => (
          <li key={p.candidate}>
            <span className={x.rank}>{i + 1}</span>
            <span className={x.who}>
              <span className={x.pill}>{p.candidate}</span>
              <span className={x.muted}>{p.n_candidate} msgs</span>
            </span>
            <Chip p={p} />
            {hasLr ? <LrBar v={p.log10_likelihood_ratio} /> : <SimBar v={p.similarity} />}
            <Link className={x.go} href={bench(p)}>
              Bench
            </Link>
          </li>
        ))}
      </ol>
      {result.pairs.length > rows.length && (
        <button type="button" className={x.more} onClick={() => setAll(true)}>
          Show all {result.pairs.length}
        </button>
      )}
      {hasLr && (
        <p className={x.legend}>
          <span className={x.lrKey}>
            <i className={x.kNeg} /> different writers more likely
          </span>
          <span className={x.lrKey}>
            <i className={x.kPos} /> same writer more likely
          </span>
        </p>
      )}
    </section>
  );
}

function SimBar({ v }: { v: number | null }) {
  if (v == null) return <span className={x.lrNone}>no score</span>;
  return (
    <span className={x.sim} title="uncalibrated similarity, not a probability">
      <span style={{ width: `${Math.max(0, Math.min(1, v)) * 100}%` }} />
    </span>
  );
}

function Matrix({ result, sameFile, bench }: { result: CrossCompareResponse; sameFile: boolean; bench: (p: CrossPair) => string }) {
  const byKey = useMemo(() => new Map(result.pairs.map((p) => [pairKey(p.questioned, p.candidate), p])), [result]);
  const hasLr = result.pairs.some((p) => p.log10_likelihood_ratio != null);
  const [mode, setMode] = useState<"result" | "similarity">(hasLr ? "result" : "similarity");
  // Rows: questioned accounts, strongest first. Columns: candidates in file order.
  const best = useMemo(() => {
    const m = new Map<string, CrossPair>();
    for (const p of result.pairs) if (!m.has(p.questioned)) m.set(p.questioned, p); // pairs come best first
    return m;
  }, [result]);
  const rows = [...best.keys()];
  const usableCols = result.accounts.filter((a) => a.side === "candidate" && a.usable).map((a) => a.account);
  const cols = sameFile ? [...rows, ...usableCols.filter((c) => !rows.includes(c))] : usableCols;
  const sims = result.pairs.map((p) => p.similarity).filter((v): v is number => v != null);
  const [lo, hi] = sims.length ? [Math.min(...sims), Math.max(...sims)] : [0, 1];
  const [sel, setSel] = useState<CrossPair | null>(result.pairs[0] ?? null);
  const cell = Math.max(14, Math.min(44, Math.floor(620 / Math.max(cols.length, 1))));

  const fill = (p: CrossPair | undefined): { background: string } => {
    if (!p) return { background: "transparent" };
    if (mode === "similarity") {
      const t = p.similarity == null || hi === lo ? 0 : (p.similarity - lo) / (hi - lo);
      return { background: `rgba(19, 33, 58, ${0.06 + 0.88 * t})` };
    }
    const a = p.log10_likelihood_ratio == null ? 0 : Math.min(1, Math.abs(p.log10_likelihood_ratio) / 4);
    if (p.decision === "SUPPORTS") return { background: `rgba(28, 95, 166, ${0.35 + 0.65 * a})` };
    if (p.decision === "INCONSISTENT") return { background: `rgba(168, 74, 10, ${0.1 + 0.35 * a})` };
    return { background: "#e9ecf0" };
  };

  const rank = sel ? result.pairs.filter((p) => p.questioned === sel.questioned).findIndex((p) => p.candidate === sel.candidate) + 1 : 0;

  return (
    <section className={x.panel} aria-labelledby="mx-h">
      <div className={x.resHead}>
        <h2 id="mx-h">All against all</h2>
        <Summary r={result} />
      </div>
      <div className={x.mxTools}>
        <div className={x.toggle} role="group" aria-label="Colour cells by">
          <button type="button" aria-pressed={mode === "result"} disabled={!hasLr} onClick={() => setMode("result")}>
            Result
          </button>
          <button type="button" aria-pressed={mode === "similarity"} onClick={() => setMode("similarity")}>
            Similarity
          </button>
        </div>
        <span className={x.muted}>Rows: questioned accounts, strongest first. Ringed: each row’s top match.</span>
      </div>
      <div className={x.mxWrap}>
        <div className={x.mxScroll}>
          <table className={x.mx} style={{ ["--cell" as string]: `${cell}px` }}>
            <thead>
              <tr>
                <th className={x.corner} />
                {cols.map((c) => (
                  <th key={c} scope="col" className={x.colH}>
                    <span>{c}</span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r}>
                  <th scope="row" className={x.rowH}>
                    {r}
                  </th>
                  {cols.map((c) => {
                    const p = byKey.get(pairKey(r, c));
                    if (!p)
                      return <td key={c} className={sameFile && r === c ? x.self : x.empty} aria-label={sameFile && r === c ? "same account" : "not compared"} />;
                    const top = best.get(r)?.candidate === c;
                    const on = sel?.questioned === r && sel?.candidate === c;
                    return (
                      <td key={c}>
                        <button
                          type="button"
                          className={`${x.cellBtn} ${top ? x.top : ""} ${on ? x.on : ""}`}
                          style={fill(p)}
                          onClick={() => setSel(p)}
                          aria-label={`${r} against ${c}: ${VERDICT[p.decision]}`}
                          title={`${r} × ${c} · ${VERDICT[p.decision]}${p.similarity != null ? ` · similarity ${p.similarity.toFixed(2)}` : ""}`}
                        />
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <aside className={x.detail} aria-live="polite">
          {sel ? (
            <>
              <div className={x.pairNames}>
                <span className={x.pillQ}>{sel.questioned}</span>
                <span className={x.muted}>against</span>
                <span className={x.pill}>{sel.candidate}</span>
              </div>
              <Chip p={sel} />
              {sel.abstention_reason && <p className={x.muted}>Why: {REASON[sel.abstention_reason] ?? sel.abstention_reason}</p>}
              <dl className={x.facts}>
                <div>
                  <dt>Rank in its row</dt>
                  <dd>
                    {rank} of {cols.length - (sameFile ? 1 : 0)}
                  </dd>
                </div>
                <div>
                  <dt>Likelihood ratio</dt>
                  <dd>{sel.log10_likelihood_ratio == null ? "none" : ratio(sel.log10_likelihood_ratio)}</dd>
                </div>
                <div>
                  <dt>Similarity</dt>
                  <dd>{sel.similarity == null ? "none" : sel.similarity.toFixed(2)}</dd>
                </div>
                <div>
                  <dt>Messages</dt>
                  <dd>
                    {sel.n_questioned} / {sel.n_candidate}
                  </dd>
                </div>
              </dl>
              {sel.calibration_population && <p className={x.muted}>Calibrated on {sel.calibration_population}.</p>}
              <Link className={x.run} href={bench(sel)}>
                Open on the bench
              </Link>
            </>
          ) : (
            <p className={x.muted}>Pick a square.</p>
          )}
        </aside>
      </div>
      <div className={x.legend}>
        {mode === "result" ? (
          <>
            <span className={x.lrKey}><i style={{ background: "rgba(28,95,166,0.9)" }} /> supports (darker = stronger)</span>
            <span className={x.lrKey}><i style={{ background: "rgba(168,74,10,0.35)" }} /> inconsistent</span>
            <span className={x.lrKey}><i style={{ background: "#e9ecf0" }} /> inconclusive</span>
          </>
        ) : (
          <span className={x.lrKey}>
            <i className={x.simKey} /> uncalibrated similarity, {lo.toFixed(2)} to {hi.toFixed(2)} (not a probability)
          </span>
        )}
      </div>
      <Strongest pairs={result.pairs} bench={bench} onPick={setSel} />
    </section>
  );
}

function Strongest({ pairs, bench, onPick }: { pairs: CrossPair[]; bench: (p: CrossPair) => string; onPick: (p: CrossPair) => void }) {
  const top = pairs.filter((p) => p.decision === "SUPPORTS").slice(0, 6);
  const list = top.length ? top : pairs.slice(0, 5);
  return (
    <div className={x.strong}>
      <h3>{top.length ? "Pairs that support a common writer" : "Most alike pairs"}</h3>
      <ol className={x.list}>
        {list.map((p, i) => (
          <li key={pairKey(p.questioned, p.candidate)}>
            <span className={x.rank}>{i + 1}</span>
            <button type="button" className={x.pairBtn} onClick={() => onPick(p)}>
              <span className={x.pillQ}>{p.questioned}</span>
              <span className={x.muted}>×</span>
              <span className={x.pill}>{p.candidate}</span>
            </button>
            <Chip p={p} />
            {p.log10_likelihood_ratio != null ? <LrBar v={p.log10_likelihood_ratio} /> : <SimBar v={p.similarity} />}
            <Link className={x.go} href={bench(p)}>
              Bench
            </Link>
          </li>
        ))}
      </ol>
    </div>
  );
}
