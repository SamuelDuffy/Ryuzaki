"use client";

// The Style change module (Phase 04): EXPERIMENTAL, exploratory, claim off. One account, a scan
// range and an earlier reference interval, run on the pinned selection. The result shows the
// outcome or the specific abstention first, then the ordered windows (reference shaded) with the
// candidate region if any; a window opens its first and last source rows in the Evidence tab.
// Nothing here is a conclusion, and none of it enters a comparison verdict or report.
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { api } from "@/lib/api/client";
import type { CaseStyleChangeResponse, MessageRef, StyleChangeWindow } from "@/lib/api/types";
import { fmtDateTime, isoZ, offsetAt, wallToUtc, zoneName } from "@/lib/caseScope";
import { messageParam } from "@/lib/evidenceView";
import v from "./caseView.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import { LoadNote, ModuleHead, PartialNote, PolicyTag } from "./ModuleParts";
import { shown, useLoad, useWorkspace } from "./workspace";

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

/** "YYYY-MM-DDTHH:MM" in the display zone for an ISO instant. */
const toWall = (iso: string | undefined, tz: string) => (iso ? new Date(Date.parse(iso) + offsetAt(tz, Date.parse(iso))).toISOString().slice(0, 16) : "");

export function StyleChangePanel() {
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
    () => api.styleChange(caseData.case_id, { ...(pinned ?? { accountRef: "", start: "", referenceEnd: "", end: "" }), includeAssumed: loc.scope.assumed, snapshotId: w.pin.current ?? undefined }),
    "The style-change scan could not be run.",
  );
  const data = shown(state);
  const p = data?.result.payload;
  const label = (ref: string) => accounts?.list.find((a) => a.ref === ref);

  const run = (x: FormEvent) => {
    x.preventDefault();
    if (!form.account) return setProblem("Choose one account.");
    if (!form.start || !form.ref || !form.end) return setProblem("Enter the scan start, the reference end and the scan end.");
    const [s, r, z] = [form.start, form.ref, form.end].map((x2) => wallToUtc(x2, tz)) as [number, number, number];
    if (!(s < r && r < z)) return setProblem("The scan start must be before the reference end, and the reference end before the scan end.");
    setProblem("");
    go({ merge: { sa: form.account, ss: isoZ(s), sr: isoZ(r), se: isoZ(z), sw: undefined } });
  };

  const openRef = (r: MessageRef) => go({ tab: "evidence", merge: messageParam(r) }, true);
  const selWin = pr.sw !== undefined && p ? (p.windows.find((x) => x.index === Number(pr.sw)) ?? null) : null;
  const loc10 = p?.localization;
  const inRegion = (i: number) => !!loc10 && i >= loc10.range_first && i <= loc10.range_last;
  const excluded = useMemo(() => (p?.counts.n_excluded ?? []).filter(([, n]) => (n as number) > 0), [p]);

  if (!caseData.files.length)
    return (
      <section className={m.card}>
        <p className={e.state} data-state="empty">
          No exhibits yet. Add one to scan an account.
        </p>
      </section>
    );

  return (
    <section className={m.card} aria-labelledby="sc-h" data-testid="style-change">
      <ModuleHead id="sc-h" title="Style change" meta={<span className={m.experimental}>Experimental · exploratory</span>} />
      <p className={m.expNote} data-testid="experimental-note">
        A research method with no calibrated population: it cannot support a finding, and it is never part of a comparison verdict or
        report. It reads the order of one account’s messages, not their times.
      </p>

      <form className={m.form} onSubmit={run} aria-label="Scan selection">
        <label className={m.field}>
          <span>Account</span>
          <select aria-label="Account" value={form.account} onChange={(x) => setForm({ ...form, account: x.target.value })}>
            <option value="">choose</option>
            {(accounts?.list ?? []).map((a) => (
              <option key={a.ref} value={a.ref}>
                {a.label} ({a.fileId})
              </option>
            ))}
          </select>
        </label>
        <label className={m.field}>
          <span>Scan from ({zoneName(tz)})</span>
          <input type="datetime-local" value={form.start} onChange={(x) => setForm({ ...form, start: x.target.value })} />
        </label>
        <label className={m.field}>
          <span>Reference ends ({zoneName(tz)})</span>
          <input type="datetime-local" value={form.ref} onChange={(x) => setForm({ ...form, ref: x.target.value })} />
        </label>
        <label className={m.field}>
          <span>Scan to ({zoneName(tz)})</span>
          <input type="datetime-local" value={form.end} onChange={(x) => setForm({ ...form, end: x.target.value })} />
        </label>
        <button type="submit" className={e.action}>
          Run scan
        </button>
        {problem && (
          <span className={e.warn} role="alert">
            {problem}
          </span>
        )}
      </form>

      {!pinned && <p className={m.muted}>Choose one account, the scan range and where its reference interval ends, then run the scan.</p>}
      <LoadNote state={state} what="style-change scan" onRetry={retry} />
      {data && p && (
        <>
          <PartialNote sources={data.sources} />
          <div className={m.outcome} data-testid="style-outcome" data-outcome={p.outcome}>
            <b>{OUTCOME[p.outcome] ?? p.outcome}</b>
            {p.abstentions.length > 0 && (
              <ul aria-label="Why the scan abstained">
                {p.abstentions.map((a) => (
                  <li key={a}>{ABSTAIN[a] ?? a}</li>
                ))}
              </ul>
            )}
            <span className={m.muted}>
              {data.result.status === "insufficient" ? "Insufficient selection. " : ""}
              Exploratory: no claim is made{p.null_population ? `; null population ${p.null_population}` : "; no null population"}.
            </span>
          </div>

          <ol className={`${e.tiles} ${m.tiles5}`} aria-label="What the scan used">
            <li>
              <b>{p.counts.n_account_messages}</b>
              <span>Account messages</span>
            </li>
            <li>
              <b>{p.counts.n_reference_used}</b>
              <span>Used in reference</span>
            </li>
            <li>
              <b>{p.counts.n_scan_used}</b>
              <span>Used in scan</span>
            </li>
            <li>
              <b>
                {p.counts.n_reference_windows_usable}/{p.counts.n_reference_windows}
              </b>
              <span>Usable reference windows</span>
            </li>
            <li>
              <b>
                {p.counts.n_boundaries_eligible}/{p.counts.n_boundaries}
              </b>
              <span>Eligible boundaries</span>
            </li>
          </ol>
          <p className={m.facts}>
            <span>{p.counts.n_outside_range} outside the range</span>
            <span>
              Excluded: {excluded.length ? excluded.map(([k, n]) => `${n} ${EXCLUSION[k as string] ?? k}`).join(", ") : "none"}
            </span>
            <span>
              {p.counts.n_reference_dropped_tail + p.counts.n_scan_dropped_tail} in partial tail windows, {p.counts.n_capped} capped
            </span>
            <PolicyTag label={p.selection.include_assumed ? "explicit_and_assumed" : "explicit_only"} />
          </p>

          <div className={m.winBlock}>
            <div className={m.winHead}>
              <span className={m.muted}>Windows in message order (not to time scale). Shaded: reference.</span>
              {loc10 && (
                <span className={m.muted}>
                  Candidate region: boundaries {loc10.range_first}–{loc10.range_last}, uncalibrated
                </span>
              )}
            </div>
            <div className={m.winStrip} role="group" aria-label="Windows: select one to see its source rows">
              {p.windows.map((x) => (
                <button
                  key={x.index}
                  type="button"
                  className={[m.win, x.role === "reference" ? m.winRef : "", x.usable ? "" : m.winUnusable, inRegion(x.index) ? m.winRegion : "", selWin?.index === x.index ? m.winSel : ""].join(" ")}
                  aria-pressed={selWin?.index === x.index}
                  aria-label={`Window ${x.index}, ${x.role}${x.usable ? "" : ", not usable"}${inRegion(x.index) ? ", after a boundary in the candidate region" : ""}: ${x.n_messages} messages`}
                  data-window={x.index}
                  onClick={() => go({ merge: { sw: selWin?.index === x.index ? undefined : String(x.index) } })}
                >
                  {x.index}
                </button>
              ))}
            </div>
            {selWin ? (
              <WindowDetail w={selWin} tz={tz} onOpen={openRef} />
            ) : (
              <p className={m.muted}>Select a window to see its dates and open its first and last source rows.</p>
            )}
          </div>

          {data.result.evidence_refs.length > 0 && (
            <p className={m.facts}>
              <span>Rows either side of the peak boundary:</span>
              {data.result.evidence_refs.map((r) => (
                <button key={r.row_index} type="button" className={m.link} onClick={() => openRef(r)}>
                  {r.file_id} row {r.row_index}
                </button>
              ))}
            </p>
          )}

          <details className={m.fold}>
            <summary>Possible confounds</summary>
            <table className={m.table} aria-label="Possible confounds">
              <thead>
                <tr>
                  <th scope="col">Factor</th>
                  <th scope="col">Reference</th>
                  <th scope="col">Scan</th>
                </tr>
              </thead>
              <tbody>
                {p.confounds.map((c) => (
                  <tr key={c.name}>
                    <td>{c.name}</td>
                    <td>{c.status === "not_measured" ? "not measured" : `${c.reference_value ?? "–"} ${c.unit ?? ""}`}</td>
                    <td>{c.status === "not_measured" ? "not measured" : `${c.scan_value ?? "–"} ${c.unit ?? ""}`}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
          <details className={m.fold}>
            <summary>Boundary statistics (descriptive, uncalibrated)</summary>
            <div className={m.tableWrap}>
              <table className={m.table} aria-label="Boundaries">
                <thead>
                  <tr>
                    <th scope="col">Boundary</th>
                    <th scope="col" className={m.right}>
                      Statistic
                    </th>
                    <th scope="col">Eligible</th>
                  </tr>
                </thead>
                <tbody>
                  {p.boundaries.map((b) => (
                    <tr key={b.index}>
                      <td>
                        {b.index} <span className={m.small}>(between windows {b.index - 1} and {b.index})</span>
                      </td>
                      <td className={m.num}>{b.statistic == null ? "–" : b.statistic.toFixed(3)}</td>
                      <td>
                        {b.eligible ? "yes" : `no: ${INELIGIBLE[b.ineligible_reason ?? ""] ?? b.ineligible_reason}`}
                        {b.tied_timestamp ? " · tied time" : ""}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
          <details className={m.fold}>
            <summary>Method and pinned selection</summary>
            <dl className={e.meta}>
              <dt>Account</dt>
              <dd>
                {label(p.selection.account_ref)?.label ?? p.selection.account_ref} <span className={v.ex}>{p.selection.file_id}</span>
              </dd>
              <dt>Reference</dt>
              <dd>
                {fmtDateTime(p.selection.start_utc, "UTC")} – {fmtDateTime(p.selection.reference_end_utc, "UTC")} UTC
              </dd>
              <dt>Scan</dt>
              <dd>
                {fmtDateTime(p.selection.reference_end_utc, "UTC")} – {fmtDateTime(p.selection.end_utc, "UTC")} UTC
              </dd>
              <dt>Length band</dt>
              <dd>{p.length_band ?? "none"}</dd>
              <dt>Tokenizer</dt>
              <dd>{p.tokenizer}</dd>
              <dt>Features</dt>
              <dd>{p.feature_registry_version}</dd>
              <dt>Config</dt>
              <dd className={m.mono}>{data.result.config_sha256.slice(0, 16)}</dd>
              <dt>Snapshot</dt>
              <dd className={m.mono}>{data.snapshot.snapshot_id.slice(0, 16)}</dd>
            </dl>
            <p className={m.foot}>A changed selection or exhibit needs a fresh run; this result stays tied to its snapshot.</p>
          </details>
        </>
      )}
    </section>
  );
}

function WindowDetail({ w, tz, onOpen }: { w: StyleChangeWindow; tz: string; onOpen: (r: MessageRef) => void }) {
  return (
    <div className={m.winDetail} data-testid="window-detail">
      <dl className={e.meta}>
        <dt>Window</dt>
        <dd>
          {w.index} · {w.role}
          {w.usable ? "" : " · not usable"}
        </dd>
        <dt>Dates</dt>
        <dd>
          {fmtDateTime(w.start_utc, tz)} – {fmtDateTime(w.end_utc, tz)} <span className={m.small}>{zoneName(tz)}</span>
        </dd>
        <dt>Messages</dt>
        <dd>
          {w.n_messages} · {w.n_tokens} tokens · median {w.median_tokens_per_message} per message · {w.n_conversations} conversation
          {w.n_conversations === 1 ? "" : "s"}
        </dd>
        <dt>Source rows</dt>
        <dd>
          <button type="button" className={m.link} onClick={() => onOpen(w.first_ref)}>
            first: {w.first_ref.file_id} row {w.first_ref.row_index}
          </button>{" "}
          ·{" "}
          <button type="button" className={m.link} onClick={() => onOpen(w.last_ref)}>
            last: {w.last_ref.file_id} row {w.last_ref.row_index}
          </button>
        </dd>
        <dt>Deviation from reference</dt>
        <dd>
          {(w.family_deviation as [string, number | null][]).map(([f, d]) => `${f} ${d == null ? "–" : d.toFixed(2)}`).join(" · ") || "–"}
          <span className={e.sub}>descriptive, standardized against the reference windows</span>
        </dd>
      </dl>
    </div>
  );
}
