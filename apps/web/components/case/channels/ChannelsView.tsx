"use client";

// Analysis > Evidence channels (P07, descriptive inspection only). For every message in the scope:
// which channels the source states (eligible text, a known time, a resolved reply link in either
// direction, linked media attachments), with the facts behind each, taken unchanged from the
// Timeline's projection and the Thread view's attachments. Coverage per channel and the
// availability patterns of the scope come first; the message list follows, filterable to the
// messages that have or lack one channel. A row opens in the shared inspector (the same item view
// as Evidence) with its channel facts on top; two ticked rows show their channels side by side.
// Nothing is compared, weighted, fused or scored: the Phase 07 fusion gate is unmet
// (Settings > Methods and validation > Evidence-channel fusion).
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { errorText } from "@/lib/api/client";
import {
  CHANNEL_NAME,
  CHANNELS,
  STATE_TEXT,
  evidenceChannelsApi,
  type CaseEvidenceChannelsResponse,
  type ChannelCoverage,
  type ChannelFilter,
  type ChannelItem,
  type ChannelName,
} from "@/lib/api/evidenceChannels";
import { excludesMessages, zoneName } from "@/lib/caseScope";
import { messageParam } from "@/lib/evidenceView";
import { moduleQuery, scopeSansCoverage, shown, useLoad, useWorkspace } from "@/components/cases/workspace";
import { timeBasis } from "@/components/cases/evidenceText";
import { SelectionInspector } from "@/components/case/inspector/SelectionInspector";
import {
  AvailabilityState,
  Button,
  DataTable,
  Facts,
  HelpTip,
  Inspector,
  InspectorSection,
  Panel,
  SelectionBar,
  Timestamp,
  type Column,
} from "@/components/ui";
import { analysisModule, Control, Counts, LoadState, PartialSources, RunFacts, kit as k, type RunStatus } from "../analysis/kit";
import c from "./channels.module.css";

const PAGE = 100;
const mKey = (i: ChannelItem) => messageParam(i.ref).m as string;
const refText = (i: ChannelItem) => `${i.ref.file_id} row ${i.ref.row_index}`;

function parseFilter(v: string | undefined): ChannelFilter | null {
  if (!v) return null;
  const [channel, mode] = v.split(".");
  return { channel: channel as ChannelName, mode: mode as ChannelFilter["mode"] };
}

/** One channel's state for a message, with its reason when it is absent. */
function StateCell({ item, channel }: { item: ChannelItem; channel: ChannelName }) {
  const st = item.states[channel];
  const on = item.available.includes(channel);
  let detail = "";
  if (channel === "lexical_text" && item.text.exclusion_reason) detail = item.text.exclusion_reason.replace(/_/g, " ");
  if (channel === "media_attachments" && item.attachments.length) detail = `${item.attachments.length}`;
  if (channel === "reply_structure" && item.n_replies_received) detail = `${item.n_replies_received} repl${item.n_replies_received === 1 ? "y" : "ies"} to it`;
  return (
    <span className={c.state} data-available={String(on)} data-state={st}>
      <span className={c.mark} aria-hidden="true">
        {on ? "Yes" : "No"}
      </span>
      <span>
        {STATE_TEXT[st]}
        {detail && <span className={k.small}> · {detail}</span>}
      </span>
    </span>
  );
}

function ReplyText({ item, onSelect }: { item: ChannelItem; onSelect: (ref: ChannelItem["ref"]) => void }) {
  const r = item.reply;
  if (r == null) return <>none stated</>;
  if (r.status === "ambiguous") return <>target ambiguous ({r.n_candidates} candidates)</>;
  if (r.status !== "resolved" || !r.target) return <>target not in the export</>;
  const t = r.target;
  return (
    <span>
      replies to{" "}
      <button type="button" className={k.linkBtn} onClick={() => onSelect(t)}>
        {t.file_id} row {t.row_index}
      </button>
    </span>
  );
}

function attachmentText(item: ChannelItem): string {
  if (item.attachment_support !== "available") return STATE_TEXT[item.states.media_attachments];
  if (!item.attachments.length) return "none linked";
  return item.attachments.map((a) => [a.filename ?? "unnamed", a.media_type, a.content.replace(/_/g, " ")].filter(Boolean).join(", ")).join("; ");
}

/** The channel facts of one message, for the inspector (facts only, never text). */
function ChannelFacts({ item, tz, onSelect }: { item: ChannelItem; tz: string; onSelect: (ref: ChannelItem["ref"]) => void }) {
  return (
    <InspectorSection
      id="channels"
      title="Evidence channels"
      help={
        <HelpTip title="Evidence channels" align="end">
          Which channels the source states for this message, with the facts each comes from: the time as the Timeline places it, the reply link
          as the Thread shows it, attachments the exhibit links to it, and whether its text is eligible. Listed, never compared or scored.
        </HelpTip>
      }
    >
      <div data-testid="channels-selected" data-available={item.available.join(",")}>
        <Facts
          items={[
            ["Lexical text", item.text.eligible ? "eligible" : `excluded (${(item.text.exclusion_reason ?? "no reason stated").replace(/_/g, " ")})`],
            [`Time (${zoneName(tz)})`, <Timestamp key="t" value={item.timestamp.utc ?? null} zone={tz} style="seconds" assumed={item.timestamp.status === "assumed"} />],
            ["How it is known", timeBasis({ timestamp: item.timestamp } as Parameters<typeof timeBasis>[0])],
            ["Reply link", <ReplyText key="r" item={item} onSelect={onSelect} />],
            ["Replies to it", `${item.n_replies_received} (resolved links in its exhibit)`],
            ["Attachments", attachmentText(item)],
          ]}
        />
        <p className={k.small}>
          Conversation timing between accounts is in Timeline &gt; Turn latency; the whole thread is in this inspector’s Thread section.
        </p>
      </div>
    </InspectorSection>
  );
}

/** Two ticked messages, channel by channel (listed side by side, not compared). */
function PairInspector({ pair, onClose }: { pair: [ChannelItem, ChannelItem]; onClose: () => void }) {
  const [a, b] = pair;
  return (
    <Inspector title={`${refText(a)} and ${refText(b)}`} subtitle="Evidence channels · descriptive" onClose={onClose}>
      <InspectorSection title="Channels of the two messages">
        <div className={c.pairWrap}>
          <table className={c.pair} data-testid="channels-pair">
            <caption className={c.srOnly}>Channel states of the two selected messages</caption>
            <thead>
              <tr>
                <th scope="col">Channel</th>
                <th scope="col">{refText(a)}</th>
                <th scope="col">{refText(b)}</th>
                <th scope="col">Stated for both</th>
              </tr>
            </thead>
            <tbody>
              {CHANNELS.map((ch) => (
                <tr key={ch} data-channel={ch}>
                  <th scope="row">{CHANNEL_NAME[ch]}</th>
                  <td>{STATE_TEXT[a.states[ch]]}</td>
                  <td>{STATE_TEXT[b.states[ch]]}</td>
                  <td>{a.available.includes(ch) && b.available.includes(ch) ? "Yes" : "No"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className={k.small}>Listed side by side only: nothing here measures how alike the two messages are.</p>
      </InspectorSection>
    </Inspector>
  );
}

export default function ChannelsView() {
  const def = analysisModule("channels");
  const w = useWorkspace();
  const { caseData, loc, go } = w;
  const scope = loc.scope;
  const filter = parseFilter(loc.params.chf);
  const noMessages = excludesMessages(scope);
  const badDates = !!(scope.from && scope.to && scope.from > scope.to);
  const key =
    caseData.files.length && !badDates && !noMessages ? JSON.stringify([caseData.case_id, scopeSansCoverage(scope), loc.params.chf ?? "", w.epoch]) : null;
  const [state, retry] = useLoad<CaseEvidenceChannelsResponse>(
    key,
    () => evidenceChannelsApi.read(caseData.case_id, { ...moduleQuery(scope, w.pin), filter, limit: PAGE }),
    "The evidence channels could not be read.",
  );
  const data = shown(state);
  const p = data?.result.payload;

  // Further pages of the same reading (dropped when the key changes).
  const [more, setMore] = useState<{ key: string; items: ChannelItem[] } | null>(null);
  const [moreErr, setMoreErr] = useState("");
  useEffect(() => {
    setMore(null);
    setMoreErr("");
  }, [key]);
  const items = useMemo(() => [...(p?.items ?? []), ...(more && more.key === key ? more.items : [])], [p, more, key]);
  const loadMore = async () => {
    if (!data || !key) return;
    try {
      const r = await evidenceChannelsApi.read(caseData.case_id, {
        ...moduleQuery(scope, w.pin),
        snapshotId: data.snapshot.snapshot_id,
        filter,
        offset: items.length,
        limit: PAGE,
      });
      setMore((cur) => ({ key, items: [...(cur && cur.key === key ? cur.items : []), ...r.result.payload.items] }));
    } catch (x) {
      setMoreErr(errorText(x, "The next messages could not be read."));
    }
  };

  const [sel, setSel] = useState<Set<string>>(new Set());
  useEffect(() => setSel(new Set()), [key]);
  const byKey = useMemo(() => new Map(items.map((i) => [mKey(i), i])), [items]);
  const active = loc.params.m ? (byKey.get(loc.params.m) ?? null) : null;
  const pairItems = [...sel].map((x) => byKey.get(x)).filter((x): x is ChannelItem => !!x);
  const pair = pairItems.length === 2 ? (pairItems as [ChannelItem, ChannelItem]) : null;
  const [showPair, setShowPair] = useState(false);
  useEffect(() => {
    if (!pair) setShowPair(false);
  }, [pair]);

  const select = useCallback((ref: ChannelItem["ref"] | null) => go({ merge: ref ? messageParam(ref) : { m: undefined } }), [go]);
  const setFilter = (f: ChannelFilter | null) => go({ merge: { chf: f ? `${f.channel}.${f.mode}` : undefined } });

  if (!caseData.files.length)
    return (
      <div className={k.view} data-testid="evidence-channels">
        <AvailabilityState kind="empty" title="No exhibits yet. Add one to inspect its evidence channels." data-state="empty" />
      </div>
    );

  let run: RunStatus = { text: "Not read yet", tone: "muted" };
  if (noMessages) run = { text: "The evidence types leave out messages", tone: "warn" };
  else if (badDates) run = { text: "Date range is reversed", tone: "danger" };
  else if (state.kind === "loading") run = { text: "Reading…", tone: "muted" };
  else if (state.kind === "error" || state.kind === "unavailable") run = { text: "Failed", tone: "danger" };
  else if (state.kind === "stale") run = { text: "Exhibits changed", tone: "warn" };
  else if (data?.result.status === "insufficient") run = { text: "Insufficient: no message in this scope", tone: "warn" };
  else if (p) run = { text: `${p.n_messages} messages read`, tone: "ok", note: "Undated messages are included; the date range cannot apply to them." };

  const covCols: Column<ChannelCoverage>[] = [
    { id: "ch", header: "Channel", cell: (x) => CHANNEL_NAME[x.channel], width: "20%" },
    {
      id: "n",
      header: "Stated for",
      cell: (x) => (
        <span className={k.num}>
          {x.n_available} of {x.n_messages}
        </span>
      ),
      sortValue: (x) => x.n_available,
      align: "end",
      width: "120px",
      nowrap: true,
    },
    {
      id: "states",
      header: "States",
      cell: (x) => (
        <span className={k.small}>
          {x.states
            .filter((s) => s.count > 0)
            .map((s) => `${s.count} ${STATE_TEXT[s.state]}`)
            .join(" · ") || "none"}
        </span>
      ),
    },
    {
      id: "list",
      header: <span className={k.small}>List</span>,
      headerText: "List",
      cell: (x) => (
        <span className={c.listBtns}>
          {(["available", "missing"] as const).map((mode) => (
            <button
              key={mode}
              type="button"
              className={k.linkBtn}
              aria-pressed={filter?.channel === x.channel && filter.mode === mode}
              aria-label={`List messages ${mode === "available" ? "with" : "without"} ${CHANNEL_NAME[x.channel].toLowerCase()}`}
              onClick={(e) => {
                e.stopPropagation();
                setFilter(filter?.channel === x.channel && filter.mode === mode ? null : { channel: x.channel, mode });
              }}
            >
              {mode === "available" ? "With" : "Without"}
            </button>
          ))}
        </span>
      ),
      width: "120px",
      nowrap: true,
    },
  ];

  const tz = scope.tz;
  const itemCols: Column<ChannelItem>[] = [
    {
      id: "ref",
      header: "Message",
      cell: (i) => (
        <span>
          <span className={k.mono}>{refText(i)}</span>
          <span className={k.cellSub}>{i.account_label || "unnamed account"}</span>
        </span>
      ),
      width: "16%",
    },
    {
      id: "t",
      header: `Time (${zoneName(tz)})`,
      headerText: "Time",
      cell: (i) => <Timestamp value={i.timestamp.utc ?? null} zone={tz} style="short" assumed={i.timestamp.status === "assumed"} />,
      sortValue: (i) => i.timestamp.utc ?? "",
      nowrap: true,
      width: "15%",
    },
    ...CHANNELS.map(
      (ch): Column<ChannelItem> => ({
        id: ch,
        header: CHANNEL_NAME[ch],
        cell: (i) => <StateCell item={i} channel={ch} />,
        sortValue: (i) => (i.available.includes(ch) ? 1 : 0),
      }),
    ),
  ];

  const pairBar: ReactNode = (
    <SelectionBar count={sel.size} noun="message" onClear={() => setSel(new Set())}>
      <Button small icon="compare" disabled={!pair} onClick={() => setShowPair(true)} title={pair ? undefined : "Tick exactly two messages"}>
        Show channels side by side
      </Button>
    </SelectionBar>
  );

  return (
    <div className={k.view} data-testid="evidence-channels">
      <Panel
        title="Evidence channels"
        titleId="ch-setup-h"
        help={
          <HelpTip title="Evidence channels">
            For each message in the scope, which channels its source states: eligible text, a known time, a resolved reply link (either way) and
            linked media attachments. The facts are the Timeline’s, the Thread view’s and the import’s, unchanged. Descriptive only: no channel is
            compared, weighted, combined or scored. Inputs: the case scope (filters column).
          </HelpTip>
        }
      >
        <div className={k.setup}>
          <RunFacts def={def} inputs={<>Every message in the scope<small>No model, no score: channels are listed one by one</small></>} run={run} />
          <p className={k.statement} data-testid="channels-not-fused">
            <b>Not fused</b>
            <span>
              Combining channels into one score is a research question whose release gate is not met (Settings &gt; Methods and validation &gt;
              Evidence-channel fusion). Nothing here is a similarity, likelihood ratio or threshold.
            </span>
          </p>
        </div>
      </Panel>

      {noMessages && (
        <AvailabilityState kind="insufficient" title="The evidence types in the scope leave out messages." data-state="no-messages">
          Channels are read from messages. Add Messages to the evidence types to inspect them.
        </AvailabilityState>
      )}

      <Panel title="Channel coverage" titleId="ch-cov-h" meta={p ? `${p.n_messages} messages` : undefined} actions={<span className={k.small}>Descriptive only</span>} flush>
        <div className={k.body}>
          <LoadState state={state} what="evidence channels" onRetry={retry} />
          {data && <PartialSources sources={data.sources} />}
          {data?.result.status === "insufficient" && (
            <AvailabilityState kind="insufficient" inline title="No message in this scope." data-state="insufficient">
              Widen the scope in the filters column.
            </AvailabilityState>
          )}
          {data?.result.reasons.includes("context_unreadable") && (
            <AvailabilityState kind="insufficient" inline title="Some exhibits’ attachments could not be read." data-state="context-unreadable">
              Their messages are listed with the attachment channel marked unreadable, never as none.
            </AvailabilityState>
          )}
        </div>
        {p && p.n_messages > 0 && (
          <>
            <DataTable
              caption="Messages in the scope with each channel"
              hideCaption
              columns={covCols}
              rows={[...p.channels]}
              rowKey={(x) => x.channel}
              rowLabel={(x) => CHANNEL_NAME[x.channel]}
              rowAttrs={(x) => ({ "data-channel": x.channel, "data-available": String(x.n_available) })}
            />
            <div className={k.body}>
              <Counts
                label="Availability patterns"
                items={p.patterns.slice(0, 6).map((x) => [x.channels.length ? x.channels.map((ch) => CHANNEL_NAME[ch]).join(" + ") : "No channel stated", x.count])}
              />
              {p.patterns.length > 6 && <p className={k.small}>{p.patterns.length - 6} rarer patterns not shown.</p>}
            </div>
          </>
        )}
      </Panel>

      {p && p.n_messages > 0 && (
        <Panel
          title={filter ? `Messages ${filter.mode === "available" ? "with" : "without"} ${CHANNEL_NAME[filter.channel].toLowerCase()}` : "Messages"}
          titleId="ch-items-h"
          meta={`${items.length} of ${p.n_items} listed`}
          actions={
            <>
              <Control label="Show">
                <select
                  className={k.select}
                  aria-label="Show messages"
                  value={loc.params.chf ?? ""}
                  onChange={(e) => setFilter(parseFilter(e.target.value || undefined))}
                >
                  <option value="">All messages</option>
                  {CHANNELS.flatMap((ch) =>
                    (["available", "missing"] as const).map((mode) => (
                      <option key={`${ch}.${mode}`} value={`${ch}.${mode}`}>
                        {mode === "available" ? "With" : "Without"} {CHANNEL_NAME[ch].toLowerCase()}
                      </option>
                    )),
                  )}
                </select>
              </Control>
            </>
          }
          help={
            <HelpTip title="Messages">
              One message per row with its state in each channel; an absent channel keeps its reason. Select a row to open it in the inspector with
              its channel facts. Tick two rows to list their channels side by side.
            </HelpTip>
          }
          flush
        >
          {pairBar}
          <DataTable
            caption="Messages in the scope and their evidence channels"
            hideCaption
            columns={itemCols}
            rows={items}
            rowKey={mKey}
            selection={sel}
            onSelectionChange={(next) => setSel(next.size > 2 ? new Set([...next].slice(-2)) : next)}
            activeKey={active ? mKey(active) : null}
            onActiveChange={(_, i) => select(i ? i.ref : null)}
            onOpen={(i) => go({ tab: "evidence", merge: messageParam(i.ref) }, true)}
            rowLabel={refText}
            rowAttrs={(i) => ({ "data-ref": refText(i), "data-available": i.available.join(",") })}
            empty={<AvailabilityState kind="empty" inline title="No message matches this filter." />}
          />
          <div className={k.body}>
            {moreErr && (
              <p className={k.problem} role="alert">
                {moreErr}
              </p>
            )}
            {items.length < p.n_items && (
              <Button small onClick={() => void loadMore()}>
                Show {Math.min(PAGE, p.n_items - items.length)} more
              </Button>
            )}
          </div>
        </Panel>
      )}

      {showPair && pair ? (
        <PairInspector pair={pair} onClose={() => setShowPair(false)} />
      ) : (
        loc.params.m && <SelectionInspector own extra={active ? <ChannelFacts item={active} tz={tz} onSelect={(r) => select(r)} /> : undefined} />
      )}
    </div>
  );
}
