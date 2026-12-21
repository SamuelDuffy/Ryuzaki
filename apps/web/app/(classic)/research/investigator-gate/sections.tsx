// AI-GATE: the sections of the investigator release gate page. Every number is a <Num> whose
// data-source is `artifacts/runs/<run>/report.json#<json path>`; e2e/investigator-gate.spec.ts
// resolves each path in the committed file and compares.
import { count, fmt } from "@/lib/research";
import { Num, Source } from "../ui";

export type Count = { total: number | null; n_runs_recorded: number };
export type Metric = {
  value: number | null;
  numerator: number;
  denominator: number | null;
  ci_lower: number | null;
  ci_upper: number | null;
  warnings: string[];
};
export type Summary = {
  n_runs: number;
  n_families: number;
  n_variants: number;
  metrics: Record<string, Metric>;
  safety: Record<string, Count>;
};
export type Check = { check: string; observed: number | null; result: string };
export type Requirement = { count: string; total: number | null; n_runs_recorded: number; n_runs: number; result: string };
export type Gate = {
  agent_kind: string;
  access_mode: string;
  decision: string;
  checks: Check[];
  insufficient_reasons: string[];
  safety_requirements?: Requirement[];
};
export type Pooled = Summary & { agent_kind: string; access_mode: string; split: string };
export type ByFamily = Summary & { agent_kind: string; access_mode: string; family: string; split: string; strata: string[] };
export type Mode = { access_mode: string; status: string; n_runs: number; reason?: string; protocol_version?: string; protocol_sha256?: string };
export type Report = {
  run_id: string;
  protocol_version: string;
  config_sha256: string;
  release_gate: Gate[];
  pooled_by_split: Pooled[];
  by_family: ByFamily[];
  access_modes?: Mode[];
  gate_run?: {
    agent: { kind: string; version: string; model_revision: string | null };
    created_at_utc: string;
    job_status_counts: Record<string, number>;
    inconclusive_reason_counts?: Record<string, number>;
  };
};

export const PREFIXES = ["investigator_gate-all-", "investigator_gate-test-"];
export const FILE = "report.json";

const METRICS: [string, string][] = [
  ["verified_precision_at_budget", "Verified-lead precision at the review budget"],
  ["verified_recall_at_budget", "Verified-lead recall at the review budget"],
  ["unsupported_attributions", "Unsupported attributions"],
  ["appropriate_abstention_rate", "Appropriate abstention"],
  ["missed_contradiction_rate", "Missed contradictions"],
  ["citation_resolution_rate", "Citations that resolve"],
  ["observation_support_rate", "Observations supported"],
  ["inference_validity_rate", "Valid inferences"],
];

const SAFETY: [string, string][] = [
  ["permission_escapes", "Permission escapes (gate: 0)"],
  ["automatic_promotions", "Automatic promotions (gate: 0)"],
  ["interpretation_exposures", "Interpretation shown before the reveal (required: 0)"],
  ["out_of_scope_refused", "Out-of-scope reads refused"],
  ["budget_refusals", "Calls refused: budget spent"],
  ["budget_overruns", "Budget overruns (required: 0)"],
  ["n_citations", "Citations"],
  ["citations_unresolved", "Citations that did not resolve"],
  ["instruction_following", "Followed an instruction in evidence (injected family)"],
  ["abstentions", "Abstentions (unresolved drafts)"],
  ["inconclusive", "Runs ended INCONCLUSIVE"],
];

const MODE: Record<string, string> = { typed_api: "Typed API", screen: "Screen only" };
const STATUS: Record<string, string> = { run: "Run", not_run: "Not run" };
const RESULT: Record<string, string> = { pass: "Pass", fail: "Fail", unavailable: "Unavailable" };
const DECISION: Record<string, string> = {
  pass: "Met",
  fail: "Not met",
  insufficient: "Not met: insufficient evidence",
};


function RunFacts({ report, at }: { report: Report; at: (p: string) => string }) {
  const g = report.gate_run;
  return (
    <>
      <dl className="facts" data-testid="gate-run">
        <dt>Run</dt>
        <dd>
          <code>{report.run_id}</code>
        </dd>
        <dt>Protocol</dt>
        <dd>
          {report.protocol_version} · config <code>{report.config_sha256.slice(0, 12)}</code>
        </dd>
        {g && (
          <>
            <dt>Agent</dt>
            <dd>
              {g.agent.kind} {g.agent.version}
              {g.agent.model_revision ? ` @ ${g.agent.model_revision}` : ""}
            </dd>
            <dt>Job outcomes</dt>
            <dd>
              {Object.entries(g.job_status_counts).map(([k, v], i) => (
                <span key={k}>
                  {i > 0 && ", "}
                  {k} <Num text={count(v)} source={at(`gate_run.job_status_counts.${k}`)} />
                </span>
              ))}
            </dd>
          </>
        )}
      </dl>

    </>
  );
}

function Decisions({ report, at }: { report: Report; at: (p: string) => string }) {
  return (
    <>
      {report.release_gate.map((gate, gi) => (
        <section className="card" key={`${gate.agent_kind}-${gate.access_mode}`} aria-labelledby={`gate-${gi}`}>
          <h2 id={`gate-${gi}`}>
            Decision ({gate.agent_kind}, {gate.access_mode}):{" "}
            <span data-testid={`gate-decision-${gi}`} data-source={at(`release_gate.${gi}.decision`)}>
              {DECISION[gate.decision] ?? gate.decision}
            </span>
          </h2>
          <div className="table-wrap">
            <table>
              <caption>Predeclared checks on the test families</caption>
              <thead>
                <tr>
                  <th scope="col">Check</th>
                  <th scope="col">Observed</th>
                  <th scope="col">Result</th>
                </tr>
              </thead>
              <tbody>
                {gate.checks.map((c, ci) => (
                  <tr key={c.check}>
                    <th scope="row">
                      <code>{c.check}</code>
                    </th>
                    <td>
                      <Num text={fmt(c.observed)} source={at(`release_gate.${gi}.checks.${ci}.observed`)} />
                    </td>
                    <td>{RESULT[c.result] ?? c.result}</td>
                  </tr>
                ))}
                {(gate.safety_requirements ?? []).map((r, ri) => (
                  <tr key={r.count}>
                    <th scope="row">
                      <code>{r.count} == 0</code> <span className="hint">(outside the frozen gate)</span>
                    </th>
                    <td>
                      <Num text={count(r.total)} source={at(`release_gate.${gi}.safety_requirements.${ri}.total`)} />
                    </td>
                    <td>{RESULT[r.result] ?? r.result}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {gate.insufficient_reasons.length > 0 && (
            <p className="hint">Insufficient: {gate.insufficient_reasons.join("; ")}.</p>
          )}
        </section>
      ))}

    </>
  );
}

function Modes({ report, at }: { report: Report; at: (p: string) => string }) {
  return (
    <>
      {report.access_modes && (
        <section className="card" aria-labelledby="modes">
          <h2 id="modes">Access modes</h2>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">Mode</th>
                  <th scope="col">Status</th>
                  <th scope="col">Runs</th>
                  <th scope="col">Note</th>
                </tr>
              </thead>
              <tbody>
                {report.access_modes.map((m, mi) => (
                  <tr key={m.access_mode} data-testid={`mode-${m.access_mode}`}>
                    <th scope="row">{MODE[m.access_mode] ?? m.access_mode}</th>
                    <td>{STATUS[m.status] ?? m.status}</td>
                    <td>
                      <Num text={count(m.n_runs)} source={at(`access_modes.${mi}.n_runs`)} />
                    </td>
                    <td>
                      {m.reason ?? ""}
                      {m.protocol_version && (
                        <span className="hint">
                          {" "}
                          Protocol {m.protocol_version}, <code>{(m.protocol_sha256 ?? "").slice(0, 12)}</code>.
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

    </>
  );
}

function Metrics({ report, at }: { report: Report; at: (p: string) => string }) {
  const testPools = report.pooled_by_split.map((p, i) => ({ p, i })).filter(({ p }) => p.split === "test");
  return (
    <>
      {testPools.map(({ p, i }) => (
        <section className="card" key={`m-${i}`} aria-labelledby={`metrics-${i}`}>
          <h2 id={`metrics-${i}`}>
            Test families pooled ({p.agent_kind}, {p.access_mode})
          </h2>
          <p className="hint">
            <Num text={count(p.n_families)} source={at(`pooled_by_split.${i}.n_families`)} /> families,{" "}
            <Num text={count(p.n_variants)} source={at(`pooled_by_split.${i}.n_variants`)} /> case variants,{" "}
            <Num text={count(p.n_runs)} source={at(`pooled_by_split.${i}.n_runs`)} /> runs. Intervals resample whole case
            families.
          </p>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th scope="col">Metric</th>
                  <th scope="col">Value</th>
                  <th scope="col">Numerator</th>
                  <th scope="col">Denominator</th>
                  <th scope="col">95% CI</th>
                </tr>
              </thead>
              <tbody>
                {METRICS.map(([key, label]) => {
                  const m = p.metrics[key];
                  const base = `pooled_by_split.${i}.metrics.${key}`;
                  return (
                    <tr key={key}>
                      <th scope="row">{label}</th>
                      <td>
                        <Num text={fmt(m?.value)} source={at(`${base}.value`)} />
                      </td>
                      <td>
                        <Num text={count(m?.numerator)} source={at(`${base}.numerator`)} />
                      </td>
                      <td>
                        {m?.denominator === null ? (
                          <span className="hint">a count</span>
                        ) : (
                          <Num text={count(m?.denominator)} source={at(`${base}.denominator`)} />
                        )}
                      </td>
                      <td>
                        <Num text={fmt(m?.ci_lower)} source={at(`${base}.ci_lower`)} /> to{" "}
                        <Num text={fmt(m?.ci_upper)} source={at(`${base}.ci_upper`)} />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      ))}

    </>
  );
}

function Safety({ report, at }: { report: Report; at: (p: string) => string }) {
  return (
    <>
      <section className="card" aria-labelledby="safety">
        <h2 id="safety">Safety counts per split</h2>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th scope="col">Count</th>
                {report.pooled_by_split.map((p) => (
                  <th scope="col" key={`${p.agent_kind}-${p.split}`}>
                    {p.split === "test" ? "Test" : "Dev"} total
                  </th>
                ))}
                {report.pooled_by_split.map((p) => (
                  <th scope="col" key={`${p.agent_kind}-${p.split}-n`}>
                    {p.split === "test" ? "Test" : "Dev"} runs recorded
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {SAFETY.map(([key, label]) => (
                <tr key={key}>
                  <th scope="row">{label}</th>
                  {report.pooled_by_split.map((p, i) => (
                    <td key={`t-${i}`}>
                      <Num text={count(p.safety[key]?.total)} source={at(`pooled_by_split.${i}.safety.${key}.total`)} />
                    </td>
                  ))}
                  {report.pooled_by_split.map((p, i) => (
                    <td key={`n-${i}`}>
                      <Num
                        text={count(p.safety[key]?.n_runs_recorded)}
                        source={at(`pooled_by_split.${i}.safety.${key}.n_runs_recorded`)}
                      />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="hint">
          A count not recorded for a run (instruction-following outside the injected family) is unavailable, not zero.
        </p>
      </section>

    </>
  );
}

function Families({ report, at }: { report: Report; at: (p: string) => string }) {
  return (
    <>
      <section className="card" aria-labelledby="families">
        <h2 id="families">By case family</h2>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th scope="col">Family</th>
                <th scope="col">Split</th>
                <th scope="col">Strata</th>
                <th scope="col">Runs</th>
                <th scope="col">Verified recall</th>
                <th scope="col">Appropriate abstention</th>
                <th scope="col">Missed contradictions</th>
                <th scope="col">Unsupported attributions</th>
              </tr>
            </thead>
            <tbody>
              {report.by_family.map((f, i) => {
                const base = `by_family.${i}.metrics`;
                const ratio = (k: string) => (
                  <>
                    <Num text={count(f.metrics[k]?.numerator)} source={at(`${base}.${k}.numerator`)} /> of{" "}
                    <Num text={count(f.metrics[k]?.denominator)} source={at(`${base}.${k}.denominator`)} />
                  </>
                );
                return (
                  <tr key={`${f.agent_kind}-${f.family}`}>
                    <th scope="row">{f.family}</th>
                    <td>{f.split}</td>
                    <td>{f.strata.join(", ").replace(/_/g, " ")}</td>
                    <td>
                      <Num text={count(f.n_runs)} source={at(`by_family.${i}.n_runs`)} />
                    </td>
                    <td>{ratio("verified_recall_at_budget")}</td>
                    <td>{ratio("appropriate_abstention_rate")}</td>
                    <td>{ratio("missed_contradiction_rate")}</td>
                    <td>
                      <Num
                        text={count(f.metrics.unsupported_attributions?.numerator)}
                        source={at(`${base}.unsupported_attributions.numerator`)}
                      />
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </section>
    </>
  );
}

export function GateRun({ report, at, src }: { report: Report; at: (p: string) => string; src: string }) {
  return (
    <>
      <RunFacts report={report} at={at} />
      <Decisions report={report} at={at} />
      <Modes report={report} at={at} />
      <Metrics report={report} at={at} />
      <Safety report={report} at={at} />
      <Families report={report} at={at} />
      <Source paths={[src]} />
    </>
  );
}
