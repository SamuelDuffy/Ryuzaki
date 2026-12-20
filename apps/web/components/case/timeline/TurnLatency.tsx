"use client";

// Turn latency per observed conversation: transitions from the last record of one account's run
// to the first record of the next account's, with n, median and range, and the rules beside
// them. A conversation row opens its transitions in the inspector; each transition's preceding
// and opening records open in Evidence. No prediction, no response guarantee, no attribution.
import { api } from "@/lib/api/client";
import type { CaseTurnLatencyResponse, MessageRef } from "@/lib/api/types";
import { durText } from "@/lib/caseScope";
import { messageParam } from "@/lib/evidenceView";
import { moduleQuery, scopeSansCoverage, sentCoverage, shown, useLoad, useWorkspace } from "@/components/cases/workspace";
import { Button, DataTable, HelpTip, Inspector, InspectorSection, Panel, type Column } from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { LoadState, PartialNote, PolicyLabel } from "./states";
import s from "./timeline.module.css";

const WITHHELD: Record<string, string> = {
  undated_row: "withheld: a record has no usable time",
  assumed_time_excluded: "withheld: assumed times excluded by the policy",
};
const SKIP: Record<string, string> = { timestamp_tie: "tied times", outside_range: "outside the range", coverage_gap: "coverage gap" };

type Conv = CaseTurnLatencyResponse["result"]["payload"]["conversations"][number];
const convId = (c: Conv) => `${c.file_id}:${c.conversation_ref}`;

function skipped(c: Conv): string {
  if (c.status === "withheld") return WITHHELD[c.withheld_reason ?? ""] ?? "withheld";
  return (
    [...c.skipped.map((x) => `${x.count} ${SKIP[x.reason] ?? x.reason}`), c.n_other_responders ? `${c.n_other_responders} opened by other accounts` : ""]
      .filter(Boolean)
      .join(" · ") || "none"
  );
}

export function TurnLatency({ open, onOpen }: { open: string | null; onOpen: (id: string | null) => void }) {
  const w = useWorkspace();
  const { loc, caseData, go, accounts } = w;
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
  const active = p?.conversations.find((c) => convId(c) === open) ?? null;

  const cols: Column<Conv>[] = [
    {
      id: "c",
      header: "Conversation",
      cell: (c) => (
        <span className={s.mono} title={c.conversation_ref}>
          {c.file_id} {c.conversation_ref.slice(0, 8)}
        </span>
      ),
      sortValue: (c) => convId(c),
      nowrap: true,
    },
    { id: "n", header: "Records", cell: (c) => c.n_records, sortValue: (c) => c.n_records, align: "end", width: "100px" },
    { id: "t", header: "Transitions", cell: (c) => (c.status === "withheld" ? "none" : c.n_transitions), sortValue: (c) => c.n_transitions, align: "end", width: "120px" },
    { id: "med", header: "Median", cell: (c) => (c.median_seconds == null ? "none" : durText(c.median_seconds)), sortValue: (c) => c.median_seconds ?? null, align: "end", width: "90px" },
    {
      id: "rng",
      header: "Range",
      cell: (c) => (c.min_seconds == null || c.max_seconds == null ? "none" : `${durText(c.min_seconds)} – ${durText(c.max_seconds)}`),
      align: "end",
      nowrap: true,
    },
    { id: "sk", header: "Skipped", cell: (c) => <span className={s.notes}>{skipped(c)}</span> },
    {
      id: "open",
      header: <span className={u.srOnly}>Transitions</span>,
      headerText: "Transitions",
      width: "150px",
      align: "end",
      cell: (c) =>
        c.transitions.length > 0 ? (
          <Button
            small
            variant="ghost"
            aria-expanded={open === convId(c)}
            onClick={(e) => {
              e.stopPropagation();
              onOpen(open === convId(c) ? null : convId(c));
            }}
          >
            Show transitions
          </Button>
        ) : null,
    },
  ];

  return (
    <Panel
      title="Turn latency"
      titleId="lat-h"
      data-testid="latency"
      flush
      meta={p && <PolicyLabel label={p.time_policy.label} />}
      help={
        <HelpTip title="Turn latency">
          Time from the last record of one account’s run to the first record of the next account’s run, per observed conversation. A description of the
          records, never a prediction or an attribution.
        </HelpTip>
      }
    >
      <LoadState state={state} what="turn latency" onRetry={retry} />
      {data && p && (
        <>
          <PartialNote sources={data.sources} />
          <DataTable
            caption="Turn latency per conversation"
            hideCaption
            columns={cols}
            rows={p.conversations}
            rowKey={convId}
            activeKey={open}
            onActiveChange={(k, c) => c && c.transitions.length > 0 && onOpen(k)}
            onOpen={(c) => c.transitions.length > 0 && onOpen(convId(c))}
            rowLabel={(c) => `${c.file_id} conversation ${c.conversation_ref.slice(0, 8)}`}
            empty={<span data-state="empty">No conversations in this scope.</span>}
          />
          <details className={s.fold}>
            <summary>How transitions are measured</summary>
            <ul className={s.rules}>
              <li>A run is consecutive records of one account, over every record of the conversation.</li>
              <li>A transition is the last record of a run to the first record of the next account’s run.</li>
              <li>Order: UTC time, then source row. A tie between two accounts at either end is skipped.</li>
              <li>A conversation with an undated record is withheld whole.</li>
              <li>The account filter keeps transitions opened by a selected account.</li>
              <li>{p.coverage_basis === "none_declared" ? "No export coverage is declared." : "Gaps outside declared coverage are skipped."}</li>
            </ul>
          </details>
          {p.n_records_without_conversation > 0 && <p className={s.foot}>{p.n_records_without_conversation} records have no conversation and are not measured.</p>}
        </>
      )}
      {active && (
        <Inspector title={`Conversation ${active.conversation_ref.slice(0, 8)}`} subtitle={`Turn latency · ${active.file_id}`} onClose={() => onOpen(null)}>
          <InspectorSection title="Summary">
            <p className={s.placement}>
              {active.n_transitions} transitions · median {active.median_seconds == null ? "none" : durText(active.median_seconds)} · skipped: {skipped(active)}
            </p>
          </InspectorSection>
          <InspectorSection title="Transitions">
            <table className={s.mini} aria-label="Transitions">
              <thead>
                <tr>
                  <th scope="col">Preceding</th>
                  <th scope="col">Opening</th>
                  <th scope="col" className={s.end}>
                    Latency
                  </th>
                </tr>
              </thead>
              <tbody>
                {active.transitions.map((t) => (
                  <tr key={`${t.preceding.row_index}>${t.opening.row_index}`}>
                    <td>
                      {label(t.preceding_account_ref)}{" "}
                      <button type="button" className={s.cellBtn} onClick={() => openRef(t.preceding)}>
                        row {t.preceding.row_index}
                      </button>
                    </td>
                    <td>
                      {label(t.opening_account_ref)}{" "}
                      <button type="button" className={s.cellBtn} onClick={() => openRef(t.opening)}>
                        row {t.opening.row_index}
                      </button>
                    </td>
                    <td className={s.end}>
                      {durText(t.seconds)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {active.n_transitions > active.transitions.length && (
              <p className={s.noteInline}>
                First {active.transitions.length} of {active.n_transitions} listed.
              </p>
            )}
          </InspectorSection>
        </Inspector>
      )}
    </Panel>
  );
}
