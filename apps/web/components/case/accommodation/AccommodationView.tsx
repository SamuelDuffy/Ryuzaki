"use client";

// Analysis > Accommodation (ER08): EXPERIMENTAL and descriptive only. Lists every ordered pair of
// accounts with an explicit reply link in the scoped exhibits (the focal account replying to the
// partner) and, for each, the rule of Codex's protocol that excluded it or its built windows.
// Choosing a dyad (URL keys af, ap) shows the rule trace, the matched and excluded replies, the
// early and late windows (each message opens in Evidence, the audited view) and the pooled Phase
// 09 values per window and role. No difference, score, interval, test or influence statement is
// computed; the topic and exposure alternatives sit beside every view.
import type { ReactNode } from "react";
import {
  accommodationApi,
  type CaseAccommodationDyadResponse,
  type CaseAccommodationResponse,
  type DyadSummary,
} from "@/lib/api/accommodation";
import type { MessageRef } from "@/lib/api/types";
import { messageParam } from "@/lib/evidenceView";
import {
  shown,
  useLoad,
  useWorkspace,
  type Load,
} from "@/components/cases/workspace";
import {
  AvailabilityState,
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
import {
  analysisModule,
  Control,
  Counts,
  LoadState,
  PartialSources,
  RunFacts,
  kit as k,
  num,
  type RunStatus,
} from "../analysis/kit";

const DYAD_RULE: Record<string, string> = {
  no_explicit_replies:
    "No explicit reply from the focal account to the partner",
  no_matched_reply: "No reply with a matched third-party control",
  fewer_than_four_matched_replies: "Fewer than four matched replies",
  gap_below_minimum: "Early and late replies less than 30 days apart",
  repeated_text: "Repeated text among the twelve window messages",
};
const REPLY_RULE: Record<string, string> = {
  focal_message_excluded: "reply excluded by a message rule",
  partner_message_excluded: "partner message excluded by a message rule",
  partner_in_other_conversation: "partner message in another conversation",
  conversation_too_small: "conversation has fewer than three usable messages",
  parent_not_earlier: "partner message is not earlier",
  dyad_already_matched_in_conversation:
    "a reply in this conversation was already matched",
  no_matched_control: "no earlier third-party message of matching length",
};
const MESSAGE_RULE: Record<string, string> = {
  quoted_lines: "quote-marked lines",
  undated: "no usable time",
  assumed_time: "assumed time (policy)",
  length_out_of_range: "outside 8 to 150 words",
  no_conversation: "no conversation",
};
const TRACE: Record<string, string> = {
  explicit_replies: "At least one explicit reply",
  matched_replies: "At least one reply with a matched control",
  four_matched_replies: "At least four matched replies",
  minimum_gap: "Last early to first late reply, days",
  distinct_texts: "Distinct texts among the window messages",
};
const ROLE: Record<string, string> = {
  focal: "Focal reply",
  partner: "Partner message",
  control: "Third-party control",
};
const UNAVAILABLE: Record<string, string> = {
  not_applicable: "not applicable",
  language_not_declared: "needs a declared language",
  language_not_supported: "not available for this language",
};

type Detail = CaseAccommodationDyadResponse["result"]["payload"];
type WinMsg = Detail["windows"][number]["messages"][number] & {
  window: string;
};
type FeatureRow = {
  feature: string;
  units: string;
  window: string;
  cells: Record<string, Detail["features"][number]>;
};

const counted = (
  xs: { reason: string; count: number }[],
  names: Record<string, string>,
) =>
  xs.length
    ? xs.map((x) => `${x.count} ${names[x.reason] ?? x.reason}`).join(", ")
    : "none";

/** The alternatives that every view states beside its content. */
function Alternatives({ items }: { items: string[] }) {
  return (
    <div className={k.body} data-testid="alternatives">
      <p className={k.statement}>
        <b>Other explanations to weigh</b>
        <span>
          Nothing here says that either account influenced, adapted to or is the
          other, and no change is tested.
        </span>
      </p>
      <ul className={k.sub} aria-label="Other explanations">
        {items.map((a) => (
          <li key={a}>{a}</li>
        ))}
      </ul>
    </div>
  );
}

export default function AccommodationView() {
  const def = analysisModule("accommodation");
  const w = useWorkspace();
  const { caseData, loc, go } = w;
  const tz = loc.scope.tz;
  const focal = loc.params.af;
  const partner = loc.params.ap;
  const language = loc.params.al;
  const fileIds = loc.scope.fileIds;

  const listKey = caseData.files.length
    ? JSON.stringify([caseData.case_id, fileIds, loc.scope.assumed])
    : null;
  const [state, retry] = useLoad<CaseAccommodationResponse>(
    listKey,
    () =>
      accommodationApi.dyads(caseData.case_id, {
        fileIds,
        includeAssumed: loc.scope.assumed,
        snapshotId: w.pin.current ?? undefined,
      }),
    "The dyads could not be read.",
  );
  const data = shown(state);
  const p = data?.result.payload;
  const snapshotId = data?.snapshot.snapshot_id;
  const detailKey =
    focal && partner && snapshotId
      ? JSON.stringify([listKey, focal, partner, language ?? "", snapshotId])
      : null;
  const [dstate, dretry] = useLoad<CaseAccommodationDyadResponse>(
    detailKey,
    () =>
      accommodationApi.dyad(caseData.case_id, {
        snapshotId: snapshotId ?? "",
        focal: focal ?? "",
        partner: partner ?? "",
        fileIds,
        includeAssumed: loc.scope.assumed,
        language,
      }),
    "The dyad could not be read.",
  );
  const detail = shown(dstate);
  const d = detail?.result.payload;
  const openRef = (r: MessageRef) =>
    go({ tab: "evidence", merge: messageParam(r) }, true);
  const dyadKey = (x: DyadSummary) =>
    `${x.focal_account_ref}.${x.partner_account_ref}`;
  const active = focal && partner ? `${focal}.${partner}` : null;
  const activeDyad = p?.dyads.find((x) => dyadKey(x) === active) ?? null;

  if (!caseData.files.length)
    return (
      <div className={k.view} data-testid="accommodation">
        <AvailabilityState
          kind="empty"
          title="No exhibits yet. Add a message exhibit with reply links to build windows."
          data-state="empty"
        />
      </div>
    );

  let status: RunStatus = { text: "Reading…", tone: "muted" };
  if (state.kind === "error" || state.kind === "unavailable")
    status = { text: "Failed", tone: "danger" };
  else if (state.kind === "stale")
    status = { text: "Exhibits changed: read again", tone: "warn" };
  else if (p)
    status =
      data.result.status === "insufficient"
        ? {
            text: "No explicit reply links",
            tone: "warn",
            note: "Nothing to select from",
          }
        : {
            text: `${p.coverage.n_dyads_windows_built} of ${p.coverage.n_dyads_considered} dyads with windows`,
            note: "Descriptive selection: no claim",
          };

  const dyadCols: Column<DyadSummary>[] = [
    {
      id: "f",
      header: "Focal account (replies)",
      cell: (x) => <span className={k.cellMain}>{x.focal_label}</span>,
      sortValue: (x) => x.focal_label,
      width: "22%",
    },
    {
      id: "p",
      header: "Partner (replied to)",
      cell: (x) => <span className={k.cellMain}>{x.partner_label}</span>,
      sortValue: (x) => x.partner_label,
      width: "22%",
    },
    { id: "e", header: "Exhibit", cell: (x) => x.file_id, width: "72px" },
    {
      id: "r",
      header: "Explicit replies",
      cell: (x) => x.n_explicit_replies,
      sortValue: (x) => x.n_explicit_replies,
      align: "end",
      width: "96px",
    },
    {
      id: "m",
      header: "Matched",
      cell: (x) => x.n_matched_replies,
      sortValue: (x) => x.n_matched_replies,
      align: "end",
      width: "80px",
    },
    {
      id: "s",
      header: "Selection",
      cell: (x) =>
        x.status === "windows_built" ? (
          "Windows built"
        ) : (
          <span className={k.cellSub}>
            Excluded: {DYAD_RULE[x.excluded_by ?? ""] ?? x.excluded_by}
          </span>
        ),
      sortValue: (x) => (x.status === "windows_built" ? 0 : 1),
    },
  ];

  return (
    <div className={k.view} data-testid="accommodation">
      <Panel
        title="Setup"
        titleId="acc-setup-h"
        help={
          <HelpTip title="Accommodation">
            Builds the matched windows of Codex’s exploratory protocol for a
            dyad with explicit reply links: two replies early and two late, at
            least 30 days apart, each with the partner message it answers and a
            third-party message from the same conversation as a control. It
            shows which rule excluded a dyad, and the Phase 09 writing-feature
            values of each window. It computes no change, score or test and
            never concludes that anyone influenced or adapted to anyone.
          </HelpTip>
        }
      >
        <div className={k.setup}>
          <div className={k.controls}>
            <Control label="Language">
              <select
                className={k.select}
                aria-label="Language"
                value={language ?? ""}
                onChange={(x) =>
                  go({ merge: { al: x.target.value || undefined } })
                }
              >
                <option value="">Not declared</option>
                <option value="en">English (declared)</option>
              </select>
            </Control>
          </div>
          <RunFacts
            def={def}
            scope={
              <>
                {fileIds.length
                  ? `Exhibits ${fileIds.join(", ")}`
                  : "All message exhibits"}
                <small>
                  {loc.scope.assumed
                    ? "Assumed times included"
                    : "Explicit times only"}
                  ; account, date and type filters not applied
                </small>
              </>
            }
            inputs={
              activeDyad ? (
                <>
                  {activeDyad.focal_label} replying to{" "}
                  {activeDyad.partner_label}
                  <small>
                    Language{" "}
                    {language ? `${language} (declared)` : "not declared"}
                  </small>
                </>
              ) : (
                <span className={k.muted}>Choose a dyad below</span>
              )
            }
            run={status}
          />
        </div>
      </Panel>

      <ExperimentalNotice
        gate={def.status.gate ?? ""}
        data-testid="experimental-note"
      >
        A descriptive selection of conversation windows. It makes no causal,
        influence, identity, authorship or accommodation claim and no
        significance verdict, and it is not part of any report.
      </ExperimentalNotice>

      <Panel
        title="Dyads with explicit reply links"
        titleId="acc-dyads-h"
        meta={p ? `${p.dyads.length}` : undefined}
        flush
      >
        <div className={k.body}>
          <LoadState state={state} what="dyads" onRetry={retry} />
          {data && p && (
            <>
              <PartialSources sources={data.sources} />
              <Counts
                label="Coverage"
                items={[
                  ["Messages", p.coverage.n_messages],
                  ["Usable messages", p.coverage.n_messages_eligible],
                  ["Explicit replies", p.coverage.n_explicit_replies],
                  ["Dyads considered", p.coverage.n_dyads_considered],
                  ["Dyads with windows", p.coverage.n_dyads_windows_built],
                ]}
              />
              <p className={k.line} data-testid="coverage-exclusions">
                <span>
                  Messages excluded:{" "}
                  {counted(p.coverage.messages_excluded, MESSAGE_RULE)}
                </span>
                <span>
                  Dyads excluded:{" "}
                  {counted(p.coverage.dyads_excluded, DYAD_RULE)}
                </span>
              </p>
              {p.dyads.length === 0 && (
                <AvailabilityState
                  kind="insufficient"
                  title="No explicit reply links in these exhibits"
                  data-state="insufficient"
                  inline
                >
                  Windows need replies whose source records the message they
                  answer (email In-Reply-To, chat reply ids).
                </AvailabilityState>
              )}
            </>
          )}
        </div>
        {p && p.dyads.length > 0 && (
          <DataTable
            caption="Dyads with explicit reply links"
            hideCaption
            columns={dyadCols}
            rows={p.dyads}
            rowKey={dyadKey}
            activeKey={active}
            onActiveChange={(_key, row) =>
              go({
                merge: {
                  af: row?.focal_account_ref,
                  ap: row?.partner_account_ref,
                },
              })
            }
            rowAttrs={(x) => ({ "data-status": x.status })}
            maxHeight="320px"
          />
        )}
        {p && <Alternatives items={p.alternatives} />}
      </Panel>

      {focal && partner && (
        <DyadDetail
          state={dstate}
          retry={dretry}
          d={d}
          tz={tz}
          onOpen={openRef}
        />
      )}
      {activeDyad && (
        <Inspector
          title="Dyad"
          subtitle="Accommodation · experimental"
          onClose={() => go({ merge: { af: undefined, ap: undefined } })}
        >
          <div className={k.insp} data-testid="dyad-inspector">
            <InspectorSection title="Accounts">
              <Facts
                items={[
                  ["Focal (replies)", activeDyad.focal_label],
                  ["Partner (replied to)", activeDyad.partner_label],
                  ["Exhibit", activeDyad.file_id],
                ]}
              />
            </InspectorSection>
            <InspectorSection title="Selection">
              <Facts
                items={[
                  [
                    "Status",
                    activeDyad.status === "windows_built"
                      ? "Windows built"
                      : `Excluded: ${DYAD_RULE[activeDyad.excluded_by ?? ""] ?? activeDyad.excluded_by}`,
                  ],
                  [
                    "Replies",
                    `${activeDyad.n_explicit_replies} explicit, ${activeDyad.n_matched_replies} matched`,
                  ],
                  [
                    "Replies excluded",
                    counted(activeDyad.replies_excluded, REPLY_RULE),
                  ],
                  [
                    "Window gap",
                    activeDyad.gap_days == null
                      ? "not reached"
                      : `${num(activeDyad.gap_days, 1)} days`,
                  ],
                ]}
              />
            </InspectorSection>
          </div>
        </Inspector>
      )}
    </div>
  );
}

function DyadDetail({
  state,
  retry,
  d,
  tz,
  onOpen,
}: {
  state: Load<CaseAccommodationDyadResponse>;
  retry: () => void;
  d: Detail | undefined;
  tz: string;
  onOpen: (r: MessageRef) => void;
}) {
  const msgs: WinMsg[] = (d?.windows ?? []).flatMap((win) =>
    win.messages.map((m) => ({ ...m, window: win.window })),
  );
  const msgCols: Column<WinMsg>[] = [
    {
      id: "w",
      header: "Window",
      cell: (m) => (m.window === "early" ? "Early" : "Late"),
      width: "72px",
    },
    {
      id: "r",
      header: "Reply",
      cell: (m) => m.reply_index + 1,
      align: "end",
      width: "60px",
    },
    {
      id: "o",
      header: "Role",
      cell: (m) => ROLE[m.role] ?? m.role,
      width: "20%",
    },
    {
      id: "t",
      header: "Time",
      cell: (m) => (
        <Timestamp
          value={m.timestamp.utc}
          zone={tz}
          assumed={m.timestamp.status === "assumed"}
          style="short"
        />
      ),
      nowrap: true,
    },
    {
      id: "c",
      header: "Conversation",
      cell: (m) => (
        <span className={k.mono}>{m.conversation_ref.slice(0, 8)}</span>
      ),
      width: "110px",
    },
    {
      id: "s",
      header: "Source",
      cell: (m) => (
        <button
          type="button"
          className={k.linkBtn}
          onClick={() => onOpen(m.ref)}
          aria-label={`Open ${m.ref.file_id} row ${m.ref.row_index} in Evidence`}
        >
          {m.ref.file_id} row {m.ref.row_index}
        </button>
      ),
      width: "120px",
    },
  ];
  const rows: FeatureRow[] = [];
  for (const f of d?.features ?? []) {
    let row = rows.find(
      (r) => r.feature === f.feature && r.window === f.window,
    );
    if (!row)
      rows.push(
        (row = {
          feature: f.feature,
          units: f.units,
          window: f.window,
          cells: {},
        }),
      );
    row.cells[f.role] = f;
  }
  const value = (f: Detail["features"][number] | undefined): ReactNode => {
    if (!f) return "–";
    if (f.value == null)
      return (
        <span className={k.cellSub}>
          {UNAVAILABLE[f.unavailable ?? ""] ?? f.unavailable}
        </span>
      );
    return (
      <>
        {num(f.value)}
        <span className={k.cellSub}>
          {num(f.numerator, 0)} / {num(f.denominator, 0)}
        </span>
      </>
    );
  };
  const featureCols: Column<FeatureRow>[] = [
    {
      id: "f",
      header: "Feature",
      cell: (r) => (
        <>
          <span className={k.cellMain}>{r.feature}</span>
          <span className={k.cellSub}>{r.units}</span>
        </>
      ),
      width: "26%",
    },
    {
      id: "w",
      header: "Window",
      cell: (r) => (r.window === "early" ? "Early" : "Late"),
      width: "72px",
    },
    ...(["focal", "partner", "control"] as const).map((role) => ({
      id: role,
      header: ROLE[role],
      cell: (r: FeatureRow) => value(r.cells[role]),
      align: "end" as const,
    })),
  ];
  const traceRows = d?.trace ?? [];
  return (
    <Panel
      title="Dyad windows"
      titleId="acc-dyad-h"
      meta={
        d && (d.dyad.status === "windows_built" ? "Windows built" : "Excluded")
      }
      flush
    >
      <div
        className={k.body}
        data-testid="dyad-detail"
        data-status={d?.dyad.status}
      >
        <LoadState state={state} what="dyad" onRetry={retry} />
        {d && d.dyad.status === "excluded" && (
          <AvailabilityState
            kind="insufficient"
            title={`Excluded: ${DYAD_RULE[d.dyad.excluded_by ?? ""] ?? d.dyad.excluded_by}`}
            data-state="excluded"
            inline
          >
            No windows are built for this dyad. The rule trace below shows the
            rule that stopped it.
          </AvailabilityState>
        )}
      </div>
      {d && (
        <>
          <DataTable
            caption="Rule trace"
            columns={[
              { id: "r", header: "Rule", cell: (c) => TRACE[c.rule] ?? c.rule },
              {
                id: "o",
                header: "Observed",
                cell: (c) =>
                  c.observed == null
                    ? "–"
                    : num(c.observed, c.rule === "minimum_gap" ? 1 : 0),
                align: "end",
                width: "96px",
              },
              {
                id: "q",
                header: "Required",
                cell: (c) =>
                  c.required == null
                    ? "–"
                    : `${c.rule === "distinct_texts" ? "" : "at least "}${num(c.required, 0)}`,
                width: "110px",
              },
              {
                id: "s",
                header: "Result",
                cell: (c) =>
                  c.state === "not_reached" ? "not reached" : c.state,
                width: "100px",
              },
            ]}
            rows={traceRows}
            rowKey={(c) => c.rule}
            rowAttrs={(c) => ({ "data-rule": c.rule, "data-state": c.state })}
          />
          {msgs.length > 0 && (
            <DataTable
              caption="Window messages (each opens in Evidence)"
              columns={msgCols}
              rows={msgs}
              rowKey={(m) => `${m.window}.${m.ref.row_index}`}
              onOpen={(m) => onOpen(m.ref)}
            />
          )}
          {rows.length > 0 && (
            <DataTable
              caption="Writing features per window and role (Phase 09 pooled values, descriptive)"
              columns={featureCols}
              rows={rows}
              rowKey={(r) => `${r.feature}.${r.window}`}
            />
          )}
          {d.excluded_replies.length > 0 && (
            <DataTable
              caption="Explicit replies the rules excluded"
              columns={[
                {
                  id: "t",
                  header: "Time",
                  cell: (x) => (
                    <Timestamp
                      value={x.timestamp.utc}
                      zone={tz}
                      style="short"
                    />
                  ),
                  nowrap: true,
                  width: "30%",
                },
                {
                  id: "r",
                  header: "Rule",
                  cell: (x) => REPLY_RULE[x.reason] ?? x.reason,
                },
                {
                  id: "s",
                  header: "Source",
                  cell: (x) => (
                    <button
                      type="button"
                      className={k.linkBtn}
                      onClick={() => onOpen(x.focal)}
                    >
                      {x.focal.file_id} row {x.focal.row_index}
                    </button>
                  ),
                  width: "120px",
                },
              ]}
              rows={d.excluded_replies}
              rowKey={(x) => String(x.focal.row_index)}
            />
          )}
          <Alternatives items={d.alternatives} />
        </>
      )}
    </Panel>
  );
}
