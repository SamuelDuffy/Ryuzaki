"use client";

// Analysis > Style change (Phase 04): EXPERIMENTAL, exploratory, claim off. Setup: one account, a
// scan range and where its earlier reference interval ends, run on the pinned selection (URL
// keys sa, ss, sr, se). The run's scope, inputs, status and gate sit with the setup. The outcome
// or the specific abstention comes first in the results, then the counts and the ordered windows
// (reference shaded, candidate region dashed); a window opens in the inspector with its first and
// last source rows, which open in Evidence. Nothing here is a conclusion, and none of it enters a
// comparison verdict or report.
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { api } from "@/lib/api/client";
import type { CaseStyleChangeResponse, MessageRef, StyleChangeWindow } from "@/lib/api/types";
import { isoZ, offsetAt, wallToUtc, zoneName } from "@/lib/caseScope";
import { messageParam } from "@/lib/evidenceView";
import { moduleById } from "@/lib/modules/registry";
import { shown, useLoad, useWorkspace } from "@/components/cases/workspace";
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
  type Column,
} from "@/components/ui";
import { Counts, LoadState, PartialSources, RunFacts, kit as k, policyText, type RunStatus } from "../analysis/kit";
import s from "./style.module.css";

const OUTCOME: Record<string, string> = {
  possible_style_change: "Possible style change (exploratory)",
  no_supported_change: "No supported change in this range",
  abstain: "No result: the scan abstained",
};
const ABSTAIN: Record<string, string> = {
  insufficient_reference: "Not enough usable reference windows before the reference end.",
  insufficient_scan: "Not enough usable windows in the scan range.",
  gap_across_candidate: "A long gap in the records lies across the candidate boundary.",
  unresolved_chronology: "Records with the same time sit across the candidate boundary, so their order is unknown.",
  unsupported_length_band: "Message lengths fall outside the calibrated bands.",
  ambiguous_peaks: "More than one region scores near the peak.",
  null_not_calibrated: "No calibrated null population exists for this method yet, so no score can be judged.",
  source_unavailable: "The exhibit can’t be read.",
};
const EXCLUSION: Record<string, string> = {
  system: "system notice",
  bot: "bot",
  quote: "quote only",
  forward: "forwarded",
  empty: "empty",
  media: "media placeholder",
  repeated: "repeated text",
  undated: "no usable time",
  assumed_time: "assumed time (policy)",
};
const INELIGIBLE: Record<string, string> = { sparse_window: "sparse window", coverage: "coverage", gap: "long gap" };

type Payload = CaseStyleChangeResponse["result"]["payload"];
type Boundary = Payload["boundaries"][number];
type Confound = Payload["confounds"][number];

/** "YYYY-MM-DDTHH:MM" in the display zone for an ISO instant. */
const toWall = (iso: string | undefined, tz: string) => (iso ? new Date(Date.parse(iso) + offsetAt(tz, Date.parse(iso))).toISOString().slice(0, 16) : "");

export default function StyleView() {
  const def = moduleById("style")!;
  const w = useWorkspace();
  const { caseData, loc, go, accounts } = w;
  const tz = loc.scope.tz;
  const pr = loc.params;
  const [form, setForm] = useState({ account: "", start: "", ref: "", end: "" });
  const [problem, setProblem] = useState("");

  // The form follows the pinned selection in the URL (reload, Back) or the shared scope.
  useEffect(() => {
    setForm({
      account: pr.sa ?? (loc.scope.accountRefs.length === 1 ? (loc.scope.accountRefs[0] as string) : ""),
      start: toWall(pr.ss, tz) || (loc.scope.from ? `${loc.scope.from}T00:00` : ""),
      ref: toWall(pr.sr, tz),
      end: toWall(pr.se, tz) || (loc.scope.to ? `${loc.scope.to}T23:59` : ""),
    });
  }, [pr.sa, pr.ss, pr.sr, pr.se, tz, loc.scope.accountRefs, loc.scope.from, loc.scope.to]);

  const pinned = pr.sa && pr.ss && pr.sr && pr.se ? { accountRef: pr.sa, start: pr.ss, referenceEnd: pr.sr, end: pr.se } : null;
  const key = pinned ? JSON.stringify([caseData.case_id, pinned, loc.scope.assumed]) : null;
  const [state, retry] = useLoad<CaseStyleChangeResponse>(
    key,
    () =>
      api.styleChange(caseData.case_id, {
        ...(pinned ?? { accountRef: "", start: "", referenceEnd: "", end: "" }),
        includeAssumed: loc.scope.assumed,
        snapshotId: w.pin.current ?? undefined,
      }),
    "The style-change scan could not be run.",
  );
  const data = shown(state);
  const p = data?.result.payload;
  const account = (ref: string) => accounts?.list.find((a) => a.ref === ref);

  const run = (x: FormEvent) => {
    x.preventDefault();
    if (!form.account) return setProblem("Choose one account.");
    if (!form.start || !form.ref || !form.end) return setProblem("Enter the scan start, the reference end and the scan end.");
    const [a, r, z] = [form.start, form.ref, form.end].map((v) => wallToUtc(v, tz)) as [number, number, number];
    if (!(a < r && r < z)) return setProblem("The scan start must be before the reference end, and the reference end before the scan end.");
    setProblem("");
    go({ merge: { sa: form.account, ss: isoZ(a), sr: isoZ(r), se: isoZ(z), sw: undefined } });
  };

  const openRef = (r: MessageRef) => go({ tab: "evidence", merge: messageParam(r) }, true);
  const selWin = pr.sw !== undefined && p ? (p.windows.find((x) => x.index === Number(pr.sw)) ?? null) : null;
  const region = p?.localization;
  const inRegion = (i: number) => !!region && i >= region.range_first && i <= region.range_last;
  const excluded = useMemo(() => (p?.counts.n_excluded ?? []).filter(([, n]) => (n as number) > 0), [p]);

  if (!caseData.files.length)
    return (
      <div className={k.view} data-testid="style-change">
        <AvailabilityState kind="empty" title="No exhibits yet. Add one to scan an account." data-state="empty" />
      </div>
    );

  let status: RunStatus = { text: "Not run", tone: "muted", note: "Choose the inputs, then Run scan." };
  if (state.kind === "loading") status = { text: "Scanning…", tone: "muted" };
  else if (state.kind === "error" || state.kind === "unavailable") status = { text: "Failed", tone: "danger" };
  else if (state.kind === "stale") status = { text: "Exhibits changed: run again", tone: "warn" };
  else if (p) status = { text: p.outcome === "abstain" ? "Abstained" : (OUTCOME[p.outcome] ?? p.outcome), tone: p.outcome === "abstain" ? "warn" : undefined, note: data?.result.status === "insufficient" ? "Insufficient selection" : "Exploratory: no claim" };
  const who = pinned ? account(pinned.accountRef) : null;

  const boundaryCols: Column<Boundary>[] = [
    { id: "b", header: "Boundary", cell: (b) => <>{b.index} <span className={k.small}>(between windows {b.index - 1} and {b.index})</span></> },
    { id: "s", header: "Statistic", cell: (b) => (b.statistic == null ? "–" : b.statistic.toFixed(3)), align: "end", width: "110px" },
    { id: "e", header: "Eligible", cell: (b) => `${b.eligible ? "yes" : `no: ${INELIGIBLE[b.ineligible_reason ?? ""] ?? b.ineligible_reason}`}${b.tied_timestamp ? " · tied time" : ""}` },
  ];
  const confoundCols: Column<Confound>[] = [
    { id: "f", header: "Factor", cell: (c) => c.name },
    { id: "r", header: "Reference", cell: (c) => (c.status === "not_measured" ? "not measured" : `${c.reference_value ?? "–"} ${c.unit ?? ""}`) },
    { id: "s", header: "Scan", cell: (c) => (c.status === "not_measured" ? "not measured" : `${c.scan_value ?? "–"} ${c.unit ?? ""}`) },
  ];

  return (
    <div className={k.view} data-testid="style-change">
      <Panel
        title="Setup"
        titleId="sc-setup-h"
        help={
          <HelpTip title="Style change">
            Splits one account’s messages, in their order, into windows and compares each scan window with the reference windows before the
            reference end. It reads the order of the messages, not their times. A research method with no calibrated population: it cannot support
            a finding and never enters a comparison verdict or report.
          </HelpTip>
        }
      >
        <div className={k.setup}>
          <form className={s.form} onSubmit={run} aria-label="Scan selection">
            <label className={s.field}>
              <span>Account</span>
              <select className={s.account} aria-label="Account" value={form.account} onChange={(x) => setForm({ ...form, account: x.target.value })}>
                <option value="">Choose</option>
                {(accounts?.list ?? []).map((a) => (
                  <option key={a.ref} value={a.ref}>
                    {a.label} ({a.fileId})
                  </option>
                ))}
              </select>
            </label>
            <label className={s.field}>
              <span>Scan from ({zoneName(tz)})</span>
              <input type="datetime-local" value={form.start} onChange={(x) => setForm({ ...form, start: x.target.value })} />
            </label>
            <label className={s.field}>
              <span>Reference ends ({zoneName(tz)})</span>
              <input type="datetime-local" value={form.ref} onChange={(x) => setForm({ ...form, ref: x.target.value })} />
            </label>
            <label className={s.field}>
              <span>Scan to ({zoneName(tz)})</span>
              <input type="datetime-local" value={form.end} onChange={(x) => setForm({ ...form, end: x.target.value })} />
            </label>
            <Button type="submit" variant="primary">
              Run scan
            </Button>
            {problem && (
              <span className={k.problem} role="alert">
                {problem}
              </span>
            )}
          </form>
          <RunFacts
            def={def}
            scope={
              <>
                One account, in message order
                <small>{loc.scope.assumed ? "Assumed times included" : "Explicit times only"}; other filters not applied</small>
              </>
            }
            inputs={
              pinned ? (
                <>
                  {who ? `${who.label} (${who.fileId})` : "One account"}
                  <small>
                    <Timestamp value={pinned.start} zone={tz} style="short" /> to <Timestamp value={pinned.end} zone={tz} style="short" />
                  </small>
                </>
              ) : (
                <span className={k.muted}>Not chosen</span>
              )
            }
            run={status}
          />
        </div>
      </Panel>

      <ExperimentalNotice gate={def.status.gate ?? ""} data-testid="experimental-note">
        Exploratory: it reads the order of one account’s messages, not their times, and is never part of a comparison verdict or report.
      </ExperimentalNotice>

      <Panel title="Scan result" titleId="sc-h" meta={p ? `${p.windows.length} windows` : undefined} flush>
        <div className={k.body}>
          {!pinned && <p className={k.sub}>Choose one account, the scan range and where its reference interval ends, then run the scan.</p>}
          <LoadState state={state} what="style-change scan" onRetry={retry} />
          {data && p && (
            <>
              <PartialSources sources={data.sources} />
              <div className={s.outcome} data-testid="style-outcome" data-outcome={p.outcome}>
                <b>{OUTCOME[p.outcome] ?? p.outcome}</b>
                {p.abstentions.length > 0 && (
                  <ul aria-label="Why the scan abstained">
                    {p.abstentions.map((a) => (
                      <li key={a}>{ABSTAIN[a] ?? a}</li>
                    ))}
                  </ul>
                )}
                <span className={k.small}>
                  {data.result.status === "insufficient" ? "Insufficient selection. " : ""}
                  Exploratory: no claim is made{p.null_population ? `; null population ${p.null_population}` : "; no null population"}.
                </span>
              </div>
              <Counts
                label="What the scan used"
                items={[
                  ["Account messages", p.counts.n_account_messages],
                  ["Used in reference", p.counts.n_reference_used],
                  ["Used in scan", p.counts.n_scan_used],
                  ["Usable reference windows", `${p.counts.n_reference_windows_usable}/${p.counts.n_reference_windows}`],
                  ["Eligible boundaries", `${p.counts.n_boundaries_eligible}/${p.counts.n_boundaries}`],
                ]}
              />
              <p className={k.line}>
                <span>{p.counts.n_outside_range} outside the range</span>
                <span>Excluded: {excluded.length ? excluded.map(([x, n]) => `${n} ${EXCLUSION[x as string] ?? x}`).join(", ") : "none"}</span>
                <span>
                  {p.counts.n_reference_dropped_tail + p.counts.n_scan_dropped_tail} in partial tail windows, {p.counts.n_capped} capped
                </span>
                <span data-testid="policy">{policyText(p.selection.include_assumed ? "explicit_and_assumed" : "explicit_only")}</span>
              </p>
              <div className={s.winHead}>
                <span>Windows in message order (not to time scale). Select one to open its source rows in the inspector.</span>
                {region && (
                  <span>
                    Candidate region: boundaries {region.range_first}–{region.range_last}, uncalibrated
                  </span>
                )}
              </div>
              <div className={s.strip} role="group" aria-label="Windows: select one to see its source rows">
                {p.windows.map((x) => (
                  <button
                    key={x.index}
                    type="button"
                    className={s.win}
                    data-role={x.role}
                    data-usable={String(x.usable)}
                    data-region={String(inRegion(x.index))}
                    aria-pressed={selWin?.index === x.index}
                    aria-label={`Window ${x.index}, ${x.role}${x.usable ? "" : ", not usable"}${inRegion(x.index) ? ", after a boundary in the candidate region" : ""}: ${x.n_messages} messages`}
                    data-window={x.index}
                    onClick={() => go({ merge: { sw: selWin?.index === x.index ? undefined : String(x.index) } })}
                  >
                    {x.index}
                  </button>
                ))}
              </div>
              <p className={s.key} aria-hidden="true">
                <span>
                  <i data-k="reference" />
                  reference
                </span>
                <span>
                  <i />
                  scan
                </span>
                <span>
                  <i data-k="unusable" />
                  not usable
                </span>
                {region && (
                  <span>
                    <i data-k="region" />
                    candidate region
                  </span>
                )}
              </p>
              {data.result.evidence_refs.length > 0 && (
                <p className={k.line}>
                  <span>Rows either side of the peak boundary:</span>
                  {data.result.evidence_refs.map((r) => (
                    <button key={r.row_index} type="button" className={k.linkBtn} onClick={() => openRef(r)}>
                      {r.file_id} row {r.row_index}
                    </button>
                  ))}
                </p>
              )}
            </>
          )}
        </div>
        {data && p && (
          <>
            <details className={k.fold}>
              <summary>Possible confounds</summary>
              <DataTable caption="Possible confounds" hideCaption columns={confoundCols} rows={p.confounds} rowKey={(c) => c.name} />
            </details>
            <details className={k.fold}>
              <summary>Boundary statistics (descriptive, uncalibrated)</summary>
              <DataTable caption="Boundaries" hideCaption columns={boundaryCols} rows={p.boundaries} rowKey={(b) => String(b.index)} maxHeight="360px" />
            </details>
            <details className={k.fold}>
              <summary>Method and pinned selection</summary>
              <div className={k.foldPad}>
                <Facts
                  items={[
                    ["Account", `${account(p.selection.account_ref)?.label ?? p.selection.account_ref} (${p.selection.file_id})`],
                    [
                      "Reference",
                      <>
                        <Timestamp value={p.selection.start_utc} /> to <Timestamp value={p.selection.reference_end_utc} />
                      </>,
                    ],
                    [
                      "Scan",
                      <>
                        <Timestamp value={p.selection.reference_end_utc} /> to <Timestamp value={p.selection.end_utc} />
                      </>,
                    ],
                    ["Length band", p.length_band ?? "none"],
                    ["Tokenizer", p.tokenizer],
                    ["Features", p.feature_registry_version],
                    ["Config", <span key="c" className={k.mono}>{data.result.config_sha256.slice(0, 16)}</span>],
                    ["Snapshot", <span key="s" className={k.mono}>{data.snapshot.snapshot_id.slice(0, 16)}</span>],
                  ]}
                />
                <p className={k.sub}>A changed selection or exhibit needs a fresh run; this result stays tied to its snapshot.</p>
              </div>
            </details>
          </>
        )}
      </Panel>

      {selWin && <WindowInspector win={selWin} tz={tz} onOpen={openRef} onClose={() => go({ merge: { sw: undefined } })} />}
    </div>
  );
}

function WindowInspector({ win, tz, onOpen, onClose }: { win: StyleChangeWindow; tz: string; onOpen: (r: MessageRef) => void; onClose: () => void }) {
  return (
    <Inspector title={`Window ${win.index}`} subtitle="Style change · experimental" onClose={onClose}>
      <div data-testid="window-detail" className={k.insp}>
        <InspectorSection title="Window">
          <Facts
            items={[
              ["Window", `${win.index} · ${win.role}${win.usable ? "" : " · not usable"}`],
              [
                "Dates",
                <>
                  <Timestamp value={win.start_utc} zone={tz} /> to <Timestamp value={win.end_utc} zone={tz} />
                </>,
              ],
              [
                "Messages",
                `${win.n_messages} · ${win.n_tokens} tokens · median ${win.median_tokens_per_message} per message · ${win.n_conversations} conversation${win.n_conversations === 1 ? "" : "s"}`,
              ],
              [
                "Deviation",
                <>
                  {(win.family_deviation as [string, number | null][]).map(([f, d]) => `${f} ${d == null ? "–" : d.toFixed(2)}`).join(" · ") || "–"}
                  <span className={k.cellSub}>descriptive, standardized against the reference windows</span>
                </>,
              ],
            ]}
          />
        </InspectorSection>
        <InspectorSection title="Source rows">
          <div className={k.inspActions}>
            <Button small icon="external" onClick={() => onOpen(win.first_ref)}>
              first: {win.first_ref.file_id} row {win.first_ref.row_index}
            </Button>
            <Button small icon="external" onClick={() => onOpen(win.last_ref)}>
              last: {win.last_ref.file_id} row {win.last_ref.row_index}
            </Button>
          </div>
          <p className={k.sub}>Opens the message in Evidence (audited view). Back returns here.</p>
        </InspectorSection>
      </div>
    </Inspector>
  );
}
