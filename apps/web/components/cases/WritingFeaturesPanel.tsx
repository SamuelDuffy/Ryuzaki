"use client";

// The Writing features module (Phase 09): descriptive only. Rows in registry order, each a pooled
// ratio with its numerator, denominator and units; rows that can't be measured stay listed as
// unavailable (never zero). There is no comparable reference, so nothing here says whether a
// value is usual or distinctive. Stability compares the two time halves. A row opens the records
// that contribute to it; their text opens in the Evidence tab (the audited message view).
import { useCallback, useEffect, useState } from "react";
import { api, errorText } from "@/lib/api/client";
import type { CaseWritingFeaturesResponse, FeatureRow, MessageRef, WritingSensitivity } from "@/lib/api/types";
import { fmtDateTime, fmtDay, zoneName } from "@/lib/caseScope";
import { messageParam, refKey } from "@/lib/evidenceView";
import v from "./caseView.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import { LoadNote, ModuleHead, PartialNote, PolicyTag } from "./ModuleParts";
import { moduleQuery, scopeSansCoverage, shown, useLoad, useWorkspace } from "./workspace";

const UNAVAILABLE: Record<string, string> = {
  no_applicable_messages: "no message it applies to",
  language_not_declared: "needs a declared language",
  language_not_supported: "not available for this language",
};
const CANNOT: Record<string, string> = {
  too_few_blocks: "too few messages to estimate",
  feature_unavailable: "feature unavailable",
  undefined_in_resamples: "undefined in resamples",
};

function num(x: number | null | undefined, d = 3): string {
  if (x == null) return "–";
  return Number.isInteger(x) ? String(x) : x.toFixed(d);
}

type Stability = CaseWritingFeaturesResponse["result"]["payload"]["stability"]["rows"][number];

function halvesText(s: Stability): string {
  return s.uncertainty.state === "estimated" ? `[${num(s.uncertainty.lower)}, ${num(s.uncertainty.upper)}]` : CANNOT[s.uncertainty.reason ?? ""] ?? "no interval";
}

/** First half → second with its interval. When neither half has a value (an unavailable
 *  feature), the reason alone, not "– → – feature unavailable". */
function Halves({ s }: { s: Stability | undefined }) {
  if (!s) return <>–</>;
  if (s.first.rate == null && s.second.rate == null)
    return <span className={m.small}>{CANNOT[s.uncertainty.reason ?? ""] ?? "no value in either half"}</span>;
  return (
    <>
      {num(s.first.rate)} → {num(s.second.rate)}
      <span className={m.small}> {halvesText(s)}</span>
    </>
  );
}

type Page = { rows: { ref: MessageRef; account_ref: string; utc: string | null; status: string; numerator: number; denominator: number; applicable: boolean }[]; total: number; next: string | null };

function FeatureRecords({ row, snapshot }: { row: FeatureRow; snapshot: string }) {
  const w = useWorkspace();
  const { caseData, loc, go, accounts } = w;
  const tz = loc.scope.tz;
  const applicability = loc.params.wa ?? "applicable";
  const [page, setPage] = useState<{ key: string; data: Page } | null>(null);
  const [err, setErr] = useState("");
  const label = (ref: string) => accounts?.list.find((a) => a.ref === ref)?.label ?? `account ${ref.slice(0, 6)}`;
  const key = JSON.stringify([row.name, applicability, scopeSansCoverage(loc.scope), loc.params.we, loc.params.wl, w.epoch]);
  const load = useCallback(
    async (cursor: string | null): Promise<Page> => {
      const r = await api.writingFeatureRecords(caseData.case_id, {
        ...moduleQuery(loc.scope, w.pin),
        snapshotId: w.pin.current ?? snapshot,
        feature: row.name,
        applicability,
        eligibility: loc.params.we ? "all_messages" : undefined,
        language: loc.params.wl,
        limit: 50,
        cursor: cursor ?? undefined,
      });
      return {
        rows: r.records.map((x) => ({ ref: x.ref, account_ref: x.account_ref, utc: x.timestamp.utc, status: x.timestamp.status, numerator: x.numerator, denominator: x.denominator, applicable: x.applicable })),
        total: r.n_records,
        next: r.next_cursor ?? null,
      };
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [key],
  );
  useEffect(() => {
    let live = true;
    setErr("");
    load(null)
      .then((d) => live && setPage({ key, data: d }))
      .catch((x: unknown) => live && setErr(errorText(x, "The records could not be read.")));
    return () => {
      live = false;
    };
  }, [key, load]);
  const data = page?.key === key ? page.data : null;
  const more = async () => {
    if (!data?.next) return;
    try {
      const p = await load(data.next);
      setPage((cur) => (cur && cur.key === key ? { key, data: { ...p, rows: [...cur.data.rows, ...p.rows] } } : cur));
    } catch (x) {
      setErr(errorText(x, "The records could not be read."));
    }
  };
  return (
    <section className={m.card} aria-labelledby="wfr-h" data-testid="feature-records">
      <ModuleHead id="wfr-h" title={`Records for ${row.name.replace(/_/g, " ")}`} meta={data && `${data.total} records`}>
        <span className={m.segGroup} role="group" aria-label="Applicability">
          {[
            ["applicable", "Applies"],
            ["not_applicable", "Does not apply"],
            ["all", "All"],
          ].map(([k, name]) => (
            <button key={k} type="button" className={m.seg} aria-pressed={applicability === k} onClick={() => go({ merge: { wa: k === "applicable" ? undefined : k } })}>
              {name}
            </button>
          ))}
        </span>
        <button type="button" className={m.link} onClick={() => go({ merge: { wf: undefined, wa: undefined } })}>
          Close
        </button>
      </ModuleHead>
      <p className={m.muted}>{row.definition}</p>
      {err && (
        <p className={e.warn} role="alert">
          {err}
        </p>
      )}
      {!data && !err && <p className={m.muted}>Reading the records…</p>}
      {data &&
        (data.rows.length ? (
          <div className={m.tableWrap}>
            <table className={m.table} aria-label="Contributing records">
              <thead>
                <tr>
                  <th scope="col">Time ({zoneName(tz)})</th>
                  <th scope="col">Exhibit</th>
                  <th scope="col">Row</th>
                  <th scope="col">Account</th>
                  <th scope="col" className={m.right}>
                    Numerator
                  </th>
                  <th scope="col" className={m.right}>
                    Denominator ({row.denominator_unit})
                  </th>
                  <th scope="col">
                    <span className={m.srOnly}>Open</span>
                  </th>
                </tr>
              </thead>
              <tbody>
                {data.rows.map((x) => (
                  <tr key={refKey(x.ref)} data-record={`${x.ref.file_id}:${x.ref.row_index}`}>
                    <td className={m.nowrap}>
                      {x.utc ? fmtDateTime(x.utc, tz) : "–"}
                      {x.status === "assumed" && <span className={m.small}> assumed</span>}
                    </td>
                    <td>
                      <span className={v.ex}>{x.ref.file_id}</span>
                    </td>
                    <td className={m.num}>{x.ref.row_index}</td>
                    <td className={m.who}>{label(x.account_ref)}</td>
                    <td className={m.num}>{num(x.numerator)}</td>
                    <td className={m.num}>{x.applicable ? num(x.denominator) : "does not apply"}</td>
                    <td className={m.right}>
                      <button
                        type="button"
                        className={m.link}
                        aria-label={`Open ${x.ref.file_id} row ${x.ref.row_index} in Evidence`}
                        onClick={() => go({ tab: "evidence", merge: messageParam(x.ref) }, true)}
                      >
                        Open
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className={m.muted} data-state="empty">
            No records.
          </p>
        ))}
      {data?.next && (
        <button type="button" className={e.more} onClick={() => void more()}>
          Show more ({data.total - data.rows.length} left)
        </button>
      )}
    </section>
  );
}

export function WritingFeaturesPanel() {
  const w = useWorkspace();
  const { caseData, loc, go } = w;
  const scope = loc.scope;
  const tz = scope.tz;
  const eligibility = loc.params.we ? "all_messages" : "scoring_eligible";
  const language = loc.params.wl;
  const sensitive = loc.params.ws === "1";
  const badDates = !!(scope.from && scope.to && scope.from > scope.to);
  const key = caseData.files.length && !badDates ? JSON.stringify([caseData.case_id, scopeSansCoverage(scope), eligibility, language ?? "", sensitive]) : null;
  const [state, retry] = useLoad<CaseWritingFeaturesResponse & { sensitivity?: WritingSensitivity }>(
    key,
    () =>
      api.writingFeatures(caseData.case_id, {
        ...moduleQuery(scope, w.pin),
        eligibility,
        language,
        sensitivity: sensitive ? "exclude_verified_reuse" : undefined,
      }),
    "The writing features could not be read.",
  );
  const data = shown(state);
  const p = data?.result.payload;
  const row = p?.features.find((f) => f.name === loc.params.wf) ?? null;
  const sens = sensitive ? data?.sensitivity : undefined;
  const sensRows = new Map((sens?.profile.features ?? []).map((r) => [r.name, r]));
  const whole = sens?.slices[0];
  const stab = new Map((p?.stability.rows ?? []).map((r) => [r.name, r]));

  if (!caseData.files.length)
    return (
      <section className={m.card}>
        <p className={e.state} data-state="empty">
          No exhibits yet. Add one to describe its writing.
        </p>
      </section>
    );

  return (
    <>
      <section className={m.card} aria-labelledby="wf-h" data-testid="writing-features">
        <ModuleHead id="wf-h" title="Writing features" meta={<span className={m.experimental}>Descriptive only</span>}>
          <span className={m.segGroup} role="group" aria-label="Messages measured">
            <button type="button" className={m.seg} aria-pressed={eligibility === "scoring_eligible"} onClick={() => go({ merge: { we: undefined } })}>
              Scoring-eligible
            </button>
            <button type="button" className={m.seg} aria-pressed={eligibility === "all_messages"} onClick={() => go({ merge: { we: "all" } })}>
              All messages
            </button>
          </span>
          <label className={m.inline}>
            <span className={m.muted}>Language</span>
            <select aria-label="Language" value={language ?? ""} onChange={(x) => go({ merge: { wl: x.target.value || undefined } })}>
              <option value="">not declared</option>
              <option value="en">English (declared)</option>
            </select>
          </label>
          <button type="button" className={m.seg} aria-pressed={sensitive} data-testid="sensitivity-toggle" onClick={() => go({ merge: { ws: sensitive ? undefined : "1" } })}>
            Sensitivity: exclude verified reuse
          </button>
        </ModuleHead>
        <LoadNote state={state} what="writing features" onRetry={retry} />
        {data && p && (
          <>
            <PartialNote sources={data.sources} />
            <div className={m.outcome} data-testid="no-reference">
              <b>No comparable reference</b>
              <span className={m.muted}>
                {p.statement} Not claimed:{" "}
                {p.not_claimed.join(", ").replace(/_/g, " ")}.
              </span>
            </div>
            <ol className={`${e.tiles} ${m.tiles5}`} aria-label="Messages measured">
              <li>
                <b>{p.volume.n_parsed_in_scope}</b>
                <span>Messages in scope</span>
              </li>
              <li>
                <b>{p.volume.n_eligible}</b>
                <span>Measured</span>
              </li>
              <li>
                <b>{p.volume.n_excluded}</b>
                <span>Excluded</span>
              </li>
              <li>
                <b>{p.volume.n_tokens}</b>
                <span>Word tokens</span>
              </li>
              <li>
                <b>{p.volume.n_accounts}</b>
                <span>Accounts</span>
              </li>
            </ol>
            {sens && whole && (
              <div className={m.outcome} data-testid="sensitivity-note">
                <b>
                  Sensitivity: {whole.n_excluded} of {whole.n_baseline_eligible} measured messages left out, {whole.n_retained} kept
                </b>
                <span className={m.muted}>
                  Left out: complete messages that carry a verified reused passage ({whole.exclusions.map((x) => `${x.count} ${x.reuse_class.replace(/_/g, " ")}`).join(", ") || "none"}). Templates count as reuse.
                  This shows how much recurring text drives each value. Descriptive only, not a correction or a reference.
                  {sens.policy.reuse_partial && " The reuse search was bounded, so some reused messages may remain."} Policy {sens.policy.version}, reuse engine {sens.policy.reuse_revision}.
                </span>
                {sens.slices.length > 2 && (
                  <span className={m.small} data-testid="sensitivity-slices">
                    By account:{" "}
                    {sens.slices.slice(1).map((x) => `${w.accounts?.list.find((a) => a.ref === x.account_ref)?.label ?? `account ${(x.account_ref ?? "").slice(0, 6)}`} ${x.n_excluded} of ${x.n_baseline_eligible}`).join("; ")}
                  </span>
                )}
              </div>
            )}
            {data.result.status === "insufficient" && <p className={m.muted}>No message in this scope can be measured.</p>}
            <div className={m.tableWrap}>
              <table className={m.table} aria-label="Writing features in registry order">
                <thead>
                  <tr>
                    <th scope="col">Feature</th>
                    <th scope="col" className={m.right}>
                      Value
                    </th>
                    <th scope="col">Units</th>
                    <th scope="col" className={m.right}>
                      Numerator / denominator
                    </th>
                    <th scope="col" className={m.right}>
                      Applies to
                    </th>
                    {sens && (
                      <th scope="col" className={m.right}>
                        Without verified reuse
                      </th>
                    )}
                    <th scope="col" className={m.right}>
                      First half → second
                    </th>
                    <th scope="col">
                      <span className={m.srOnly}>Records</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {p.features.map((f) => {
                    const s = stab.get(f.name);
                    const on = row?.name === f.name;
                    return (
                      <tr key={f.name} aria-selected={on} className={on ? m.rowSel : undefined} data-feature={f.name} data-status={f.status}>
                        <td title={f.definition}>
                          <span className={m.who}>{f.name.replace(/_/g, " ")}</span> <span className={m.small}>{f.group}</span>
                          {f.thin && f.status === "available" && <span className={m.tag}>few messages</span>}
                        </td>
                        <td className={m.num}>{f.status === "available" ? num(f.rate) : "unavailable"}</td>
                        <td className={m.small}>{f.status === "available" ? f.units : UNAVAILABLE[f.reason ?? ""] ?? f.reason}</td>
                        <td className={`${m.num} ${m.wrapNum}`}>
                          {f.status === "available" ? (
                            <>
                              <span className={m.nowrap}>
                                {num(f.numerator, 1)} / {num(f.denominator, 1)}
                              </span>{" "}
                              {f.denominator_unit}
                            </>
                          ) : (
                            "–"
                          )}
                        </td>
                        <td className={m.num}>
                          {f.n_applicable} of {f.n_eligible}
                        </td>
                        {sens && (
                          <td className={m.num} data-testid="sensitivity-cell">
                            {(() => {
                              const x = sensRows.get(f.name);
                              if (!x || x.status !== "available") return "unavailable";
                              return (
                                <>
                                  {num(x.rate)}
                                  <span className={m.small}>
                                    {" "}
                                    {num(x.numerator, 1)} / {num(x.denominator, 1)}, {x.n_applicable} of {x.n_eligible}
                                  </span>
                                </>
                              );
                            })()}
                          </td>
                        )}
                        <td className={m.num}>
                          <Halves s={s} />
                        </td>
                        <td className={m.right}>
                          {f.status === "available" && (
                            <button
                              type="button"
                              className={m.link}
                              aria-pressed={on}
                              aria-label={`Records for ${f.name.replace(/_/g, " ")}`}
                              onClick={() => go({ merge: { wf: on ? undefined : f.name, wa: undefined } })}
                            >
                              Records
                            </button>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <p className={m.facts}>
              <span>
                Stability halves:{" "}
                {p.stability.status === "available"
                  ? `${p.stability.first_half.n_messages} + ${p.stability.second_half.n_messages} messages by time`
                  : `not estimated (${(p.stability.reason ?? "too few dated messages").replace(/_/g, " ")})`}
              </span>
              {p.stability.first_half.start_utc && (
                <span>
                  {fmtDay(p.stability.first_half.start_utc, tz)} – {fmtDay(p.stability.first_half.end_utc ?? p.stability.first_half.start_utc, tz)} vs{" "}
                  {p.stability.second_half.start_utc ? fmtDay(p.stability.second_half.start_utc, tz) : "–"} –{" "}
                  {p.stability.second_half.end_utc ? fmtDay(p.stability.second_half.end_utc, tz) : "–"}
                </span>
              )}
              <span>{p.stability.n_undated_or_unusable} undated or unusable</span>
              <PolicyTag label={p.policy.include_assumed_times ? "explicit_and_assumed" : "explicit_only"} />
            </p>
            <p className={m.foot}>
              Each value pools every applicable message (sum of numerators over sum of denominators). Registry {p.registry_version}; rows with
              fewer than {p.thin_below} applicable messages are marked.
            </p>
          </>
        )}
      </section>
      {row && data && <FeatureRecords key={row.name} row={row} snapshot={data.snapshot.snapshot_id} />}
    </>
  );
}
