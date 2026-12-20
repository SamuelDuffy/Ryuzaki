"use client";

// Settings > Methods and validation > Evidence-channel fusion (Phase 07, research only). Codex's
// exploratory Wiki Talk ablation as its aggregate results.json states it: lexical only against
// lexical + temporal + reply, the paired Cllr change and its interval, coverage and both
// false-decision rates per arm, sample sizes as blocks and accounts, the controls, and the
// HANDOFF release gate with each check decided from the file (or left open). Every number comes
// from the file through GET /v1/research/fusion-benchmark; without the file the page says so.
// Nothing here reaches a case: no fused score, LR or threshold is ever offered there.
import { useEffect, useState } from "react";
import { errorText } from "@/lib/api/client";
import { evidenceChannelsApi, type FusionArm, type FusionBenchmark as Bench } from "@/lib/api/evidenceChannels";
import { ExperimentalNotice } from "@/components/ui";
import s from "./fusion.module.css";

const GATE_LINE = "Release gate not met: fused scores, likelihood ratios and thresholds stay out of every case.";
const PARTITION: Record<string, string> = { train: "Train", calibration: "Calibration", evaluation: "Evaluation" };
const MET_TEXT: Record<string, string> = { true: "Met", false: "Not met", null: "Not decided" };
const ROLE: Record<FusionArm["role"], string> = { baseline: "Baseline", candidate: "Candidate", ablation: "Ablation", control: "Control" };

/** A value as the file gives it, shown to `d` places; the exact value is in the title. */
function Val({ v, d = 5, pct, signed }: { v: number | null | undefined; d?: number; pct?: boolean; signed?: boolean }) {
  if (v == null) return <span className={s.na}>not in file</span>;
  const shown = pct ? `${(v * 100).toFixed(2)}%` : `${signed && v > 0 ? "+" : ""}${v.toFixed(d)}`;
  return (
    <span title={String(v)} data-raw={String(v)}>
      {shown}
    </span>
  );
}

function Interval({ ci }: { ci: number[] | null | undefined }) {
  if (!ci) return <span className={s.na}>not in file</span>;
  return (
    <span className={s.ci}>
      [<Val v={ci[0]} signed />, <Val v={ci[1]} signed />]
    </span>
  );
}

function ArmTable({ arms, caption, testId }: { arms: FusionArm[]; caption: string; testId: string }) {
  return (
    <div className="table-wrap">
      <table data-testid={testId}>
        <caption>{caption}</caption>
        <thead>
          <tr>
            <th scope="col">Arm</th>
            <th scope="col">Channels</th>
            <th scope="col" className={s.num}>Cllr</th>
            <th scope="col" className={s.num}>Paired change in Cllr</th>
            <th scope="col" className={s.num}>95% interval</th>
            <th scope="col" className={s.num}>AUROC</th>
            <th scope="col" className={s.num}>Coverage</th>
            <th scope="col" className={s.num}>False SUPPORTS</th>
            <th scope="col" className={s.num}>False INCONSISTENT</th>
          </tr>
        </thead>
        <tbody>
          {arms.map((a) => (
            <tr key={a.arm_id} data-arm={a.arm_id} data-in-file={String(a.in_file)}>
              <th scope="row">
                {a.label}
                <span className={s.sub}>
                  {ROLE[a.role]}. {a.note}
                  {!a.in_file && " Not reported in the file."}
                </span>
              </th>
              <td>{a.channels.join(", ")}</td>
              <td className={s.num} data-col="cllr">
                <Val v={a.cllr} />
              </td>
              <td className={s.num} data-col="delta">
                {a.role === "baseline" ? <span className={s.na}>reference</span> : <Val v={a.delta_cllr} signed />}
              </td>
              <td className={s.num} data-col="interval">
                {a.role === "baseline" ? <span className={s.na}>–</span> : <Interval ci={a.delta_cllr_interval} />}
              </td>
              <td className={s.num} data-col="auc">
                <Val v={a.auc} d={4} />
              </td>
              <td className={s.num} data-col="coverage">
                <Val v={a.coverage} pct />
              </td>
              <td className={s.num} data-col="false_supports">
                <Val v={a.false_supports} pct />
              </td>
              <td className={s.num} data-col="false_inconsistent">
                <Val v={a.false_inconsistent} pct />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function FusionBenchmark() {
  const [b, setB] = useState<Bench | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    let live = true;
    evidenceChannelsApi
      .benchmark()
      .then((x) => live && setB(x))
      .catch((x: unknown) => live && setErr(errorText(x, "The fusion benchmark could not be read.")));
    return () => {
      live = false;
    };
  }, []);

  const arms = b?.arms ?? [];
  const base = arms.find((a) => a.arm_id === b?.primary_baseline);
  const cand = arms.find((a) => a.arm_id === b?.primary_candidate);
  const others = arms.filter((a) => a !== base && a !== cand);
  const evalPart = b?.partitions.find((p) => p.name === "evaluation");

  return (
    <div data-testid="fusion-benchmark">
      <h1>Evidence-channel fusion</h1>
      <ExperimentalNotice gate={GATE_LINE} data-testid="fusion-gate-notice" />
      <p className="hint">
        Phase 07 research: does adding timing and reply structure to a fixed lexical comparison help? Aggregate results of Codex’s exploratory
        same-thread Wiki Talk ablation, read from the file below. Observed account labels, not verified writers. For method review only; nothing
        here enters a case.
      </p>
      {err && (
        <p role="alert" className="error">
          {err}
        </p>
      )}
      {!b && !err && <p role="status">Reading the results file…</p>}
      {b?.status === "unavailable" && (
        <section className="card" data-testid="fusion-unavailable" role="status">
          <h2>Unavailable</h2>
          <p>{b.reason}</p>
          <p className="hint">
            Expected at <code>{b.source_file}</code> (or the path in <code>RYUZAKI_FUSION_RESULTS</code>). No number is shown without it.
          </p>
        </section>
      )}

      {b?.status === "ok" && (
        <>
          <p className="hint" data-testid="fusion-source">
            Source <code>{b.source_file}</code> · SHA-256 <code>{b.source_sha256}</code> · study status <code>{b.study_status ?? "not stated"}</code>
          </p>

          <section aria-labelledby="fz-primary">
            <h2 id="fz-primary">Primary contrast</h2>
            {cand && (
              <p data-testid="fusion-delta">
                Adding temporal and reply features changed Cllr by <Val v={cand.delta_cllr} signed /> (paired 95% interval <Interval ci={cand.delta_cllr_interval} />
                ). A negative change would be an improvement; an interval that crosses 0 does not support one.
              </p>
            )}
            <ArmTable arms={[base, cand].filter((a): a is FusionArm => !!a)} caption="Lexical only against lexical + temporal + reply, on the same evaluation blocks" testId="fusion-primary" />
          </section>

          <section aria-labelledby="fz-gate" data-testid="fusion-gate">
            <h2 id="fz-gate">Release gate (HANDOFF, Phase 07)</h2>
            <p>
              <strong data-testid="fusion-gate-status">{b.gate.met ? "Met" : "Not met"}</strong>. {b.gate.text}
            </p>
            <div className="table-wrap">
              <table>
                <caption>Each check, decided from the file or left open</caption>
                <thead>
                  <tr>
                    <th scope="col">Requirement</th>
                    <th scope="col">From the file</th>
                    <th scope="col">Basis</th>
                  </tr>
                </thead>
                <tbody>
                  {b.gate.checks.map((c) => (
                    <tr key={c.check_id} data-check={c.check_id} data-met={String(c.met)}>
                      <th scope="row">{c.requirement}</th>
                      <td>{MET_TEXT[String(c.met)]}</td>
                      <td>{c.basis}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section aria-labelledby="fz-n">
            <h2 id="fz-n">Sample sizes</h2>
            <p className="hint">
              Counted as blocks and distinct accounts. A block is one known window with one same-account and one different-account questioned window
              in the same thread; accounts are observed labels, not verified writers. Independence is by retained block.
            </p>
            <div className="table-wrap">
              <table data-testid="fusion-partitions">
                <caption>Partitions</caption>
                <thead>
                  <tr>
                    <th scope="col">Partition</th>
                    <th scope="col" className={s.num}>Blocks</th>
                    <th scope="col" className={s.num}>Distinct accounts</th>
                  </tr>
                </thead>
                <tbody>
                  {b.partitions.map((p) => (
                    <tr key={p.name} data-partition={p.name}>
                      <th scope="row">{PARTITION[p.name]}</th>
                      <td className={s.num}>{p.blocks ?? <span className={s.na}>not in file</span>}</td>
                      <td className={s.num}>{p.distinct_accounts ?? <span className={s.na}>not in file</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <dl className={s.facts}>
              <dt>Matched blocks</dt>
              <dd>{b.matched_blocks ?? "not in file"}</dd>
              <dt>Eligible threads</dt>
              <dd>{b.eligible_threads ?? "not in file"}</dd>
              <dt>Archive rows read</dt>
              <dd>{b.archive_rows ?? "not in file"}</dd>
              <dt>Archive SHA-256</dt>
              <dd>
                <code>{b.archive_sha256 ?? "not in file"}</code>
              </dd>
            </dl>
          </section>

          <section aria-labelledby="fz-avail">
            <h2 id="fz-avail">Channel availability</h2>
            <p data-testid="fusion-availability">
              {b.channel_availability ?? "Unavailable: the results file reports no per-channel availability counts. Each arm’s channels are listed in the tables."}
            </p>
          </section>

          <section aria-labelledby="fz-controls">
            <h2 id="fz-controls">Ablations and controls</h2>
            <p className="hint">
              Single-channel ablations and shortcut controls: metadata without text, reply availability alone, and metadata permuted within blocks.
              A control well above chance would point to a shortcut. Arms the file does not report are listed as such.
            </p>
            <ArmTable arms={others} caption="Ablations and controls, on the same evaluation blocks" testId="fusion-controls" />
          </section>

          <section aria-labelledby="fz-cohort">
            <h2 id="fz-cohort">Compared cohorts</h2>
            <p data-testid="fusion-cohort">
              Every arm is scored on the same evaluation partition
              {evalPart?.blocks != null && evalPart.distinct_accounts != null ? ` (${evalPart.blocks} blocks, ${evalPart.distinct_accounts} distinct accounts)` : ""}, with
              fusion fitted on the train partition and calibration on the calibration partition. Paired changes are against lexical only on those same
              blocks. Coverage, false SUPPORTS and false INCONSISTENT are at an illustrative calibration coverage target, not a release operating
              point. Protocol: <code>experiments/forensic_research/fusion_wiki/PROTOCOL.md</code>.
            </p>
          </section>
        </>
      )}
    </div>
  );
}
