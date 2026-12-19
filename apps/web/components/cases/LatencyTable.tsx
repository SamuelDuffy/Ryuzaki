"use client";

// Turn latency per observed conversation: transitions from the last record of one account's run
// to the first record of the next account's, with n, median and range, the rules beside them,
// and each transition's preceding and opening records (they open in the Evidence tab).
// No prediction, no response guarantee, no attribution.
import { Fragment, useState } from "react";
import { api } from "@/lib/api/client";
import type { CaseTurnLatencyResponse, MessageRef } from "@/lib/api/types";
import { durText } from "@/lib/caseScope";
import { messageParam } from "@/lib/evidenceView";
import v from "./caseView.module.css";
import m from "./modules.module.css";
import { LoadNote, ModuleHead, PartialNote, PolicyTag } from "./ModuleParts";
import { moduleQuery, scopeSansCoverage, sentCoverage, shown, useLoad, useWorkspace } from "./workspace";

const WITHHELD: Record<string, string> = {
  undated_row: "withheld: a record has no usable time",
  assumed_time_excluded: "withheld: assumed times excluded by the policy",
};
const SKIP: Record<string, string> = {
  timestamp_tie: "tied times",
  outside_range: "outside the range",
  coverage_gap: "coverage gap",
};

export function LatencyTable() {
  const w = useWorkspace();
  const { loc, caseData, go, accounts } = w;
  const [open, setOpen] = useState<string | null>(null);
  const key = JSON.stringify([caseData.case_id, scopeSansCoverage(loc.scope), sentCoverage(loc.scope)]);
  const [state, retry] = useLoad<CaseTurnLatencyResponse>(
    caseData.files.length && !(loc.scope.from && loc.scope.to && loc.scope.from > loc.scope.to) ? key : null,
    () => api.turnLatency(caseData.case_id, moduleQuery(loc.scope, w.pin)),
    "The turn latency could not be read.",
    { coverage: true },
  );
  const data = shown(state);
  const p = data?.result.payload;
  const label = (ref: string) => accounts?.list.find((a) => a.ref === ref)?.label ?? `account ${ref.slice(0, 6)}`;
  const openRef = (r: MessageRef) => go({ tab: "evidence", merge: messageParam(r) }, true);

  return (
    <section className={m.card} aria-labelledby="lat-h" data-testid="latency">
      <ModuleHead id="lat-h" title="Turn latency" meta={p && <PolicyTag label={p.time_policy.label} />} />
      <LoadNote state={state} what="turn latency" onRetry={retry} />
      {data && p && (
        <>
          <PartialNote sources={data.sources} />
          <details className={m.fold}>
            <summary>How transitions are measured</summary>
            <ul className={m.rules}>
              <li>A run is consecutive records of one account, over every record of the conversation.</li>
              <li>A transition is the last record of a run to the first record of the next account’s run.</li>
              <li>Order: UTC time, then source row. A tie between two accounts at either end is skipped.</li>
              <li>A conversation with an undated record is withheld whole.</li>
              <li>The account filter keeps transitions opened by a selected account.</li>
              <li>{p.coverage_basis === "none_declared" ? "No export coverage is declared." : "Gaps outside declared coverage are skipped."}</li>
            </ul>
          </details>
          {p.conversations.length ? (
            <div className={m.tableWrap}>
              <table className={m.table} aria-label="Turn latency per conversation">
                <thead>
                  <tr>
                    <th scope="col">Conversation</th>
                    <th scope="col" className={m.right}>
                      Records
                    </th>
                    <th scope="col" className={m.right}>
                      Transitions
                    </th>
                    <th scope="col" className={m.right}>
                      Median
                    </th>
                    <th scope="col" className={m.right}>
                      Range
                    </th>
                    <th scope="col">Skipped</th>
                    <th scope="col">
                      <span className={m.srOnly}>Details</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {p.conversations.map((c) => {
                    const id = `${c.file_id}:${c.conversation_ref}`;
                    const isOpen = open === id;
                    return (
                      <Fragment key={id}>
                        <tr>
                          <td>
                            <span className={v.ex}>{c.file_id}</span>{" "}
                            <span className={m.mono} title={c.conversation_ref}>
                              {c.conversation_ref.slice(0, 8)}
                            </span>
                          </td>
                          <td className={m.num}>{c.n_records}</td>
                          <td className={m.num}>{c.status === "withheld" ? "–" : c.n_transitions}</td>
                          <td className={m.num}>{c.median_seconds == null ? "–" : durText(c.median_seconds)}</td>
                          <td className={m.num}>
                            {c.min_seconds == null || c.max_seconds == null ? "–" : `${durText(c.min_seconds)} – ${durText(c.max_seconds)}`}
                          </td>
                          <td className={m.small}>
                            {c.status === "withheld"
                              ? WITHHELD[c.withheld_reason ?? ""] ?? "withheld"
                              : [
                                  ...c.skipped.map((s) => `${s.count} ${SKIP[s.reason] ?? s.reason}`),
                                  c.n_other_responders ? `${c.n_other_responders} opened by other accounts` : "",
                                ]
                                  .filter(Boolean)
                                  .join(" · ") || "none"}
                          </td>
                          <td className={m.right}>
                            {c.transitions.length > 0 && (
                              <button
                                type="button"
                                className={m.link}
                                aria-expanded={isOpen}
                                onClick={() => setOpen(isOpen ? null : id)}
                              >
                                {isOpen ? "Hide" : "Transitions"}
                              </button>
                            )}
                          </td>
                        </tr>
                        {isOpen && (
                          <tr className={m.subRow}>
                            <td colSpan={7}>
                              <table className={m.table} aria-label="Transitions">
                                <thead>
                                  <tr>
                                    <th scope="col">Preceding</th>
                                    <th scope="col">Opening</th>
                                    <th scope="col" className={m.right}>
                                      Latency
                                    </th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {c.transitions.map((t) => (
                                    <tr key={`${t.preceding.row_index}>${t.opening.row_index}`}>
                                      <td>
                                        {label(t.preceding_account_ref)}{" "}
                                        <button type="button" className={m.link} onClick={() => openRef(t.preceding)}>
                                          row {t.preceding.row_index}
                                        </button>
                                      </td>
                                      <td>
                                        {label(t.opening_account_ref)}{" "}
                                        <button type="button" className={m.link} onClick={() => openRef(t.opening)}>
                                          row {t.opening.row_index}
                                        </button>
                                      </td>
                                      <td className={m.num}>{durText(t.seconds)}</td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                              {c.n_transitions > c.transitions.length && (
                                <p className={m.muted}>First {c.transitions.length} of {c.n_transitions} listed.</p>
                              )}
                            </td>
                          </tr>
                        )}
                      </Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <p className={m.muted} data-state="empty">
              No conversations in this scope.
            </p>
          )}
          {p.n_records_without_conversation > 0 && (
            <p className={m.foot}>{p.n_records_without_conversation} records have no conversation and are not measured.</p>
          )}
        </>
      )}
    </section>
  );
}
