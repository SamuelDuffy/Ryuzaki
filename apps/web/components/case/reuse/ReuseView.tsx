"use client";

// Analysis > Content reuse (Phase 03): verified exact, normalized and near-copy passages shared
// between messages in the scope. An algorithmic candidate from a bounded search, so partial
// recall, the candidate budget and list caps are shown. Setup (match classes, templates, the
// anchor message) and the run's scope, inputs, status and gate sit above the pairs; a pair opens
// in the inspector, where its two messages are read side by side only on request, through the
// audited message view, with the verified spans marked. Earliest observation is not authorship,
// transmission or direction.
//
// "Find matches for this message" (`ra=E1.4`, from Evidence or a pair) anchors the same search on
// one message. The last answers are kept in this browser tab's memory only (refs and spans, never
// text), so returning to the module is instant; nothing text-derived is kept by the server.
import { Fragment, useEffect, useMemo, useState } from "react";
import { api, errorText } from "@/lib/api/client";
import type { CaseReuseResponse, EvidenceMessageView, MessageRef, ReuseFirstObserved, ReuseOccurrence, ReusePair } from "@/lib/api/types";
import { instantText } from "@/lib/format/time";
import { messageParam } from "@/lib/evidenceView";
import { moduleById } from "@/lib/modules/registry";
import { moduleQuery, scopeSansCoverage, shown, useLoad, useWorkspace } from "@/components/cases/workspace";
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
  useShortcuts,
  type Column,
} from "@/components/ui";
import { Control, Counts, LoadState, PartialSources, RunFacts, Segmented, kit as k, type RunStatus } from "../analysis/kit";

const CLASSES = ["exact", "normalized", "near_copy"] as const;
const CLASS: Record<string, string> = { exact: "Exact", normalized: "Normalized", near_copy: "Near copy" };
const CLASS_OPTIONS = CLASSES.map((c) => [c, CLASS[c] as string] as const);
const EXTENT: Record<string, string> = { whole_message: "whole message", passage: "passage" };
const PARTIAL: Record<string, string> = {
  high_frequency_postings_skipped: "very common passages were not expanded pair by pair",
  seed_budget_exhausted: "the candidate budget ran out",
  source_unavailable: "an exhibit can’t be read",
};
const TEMPLATES = [
  ["include", "Include templates"],
  ["exclude", "Exclude templates"],
  ["only", "Templates only"],
] as const;

/** The anchor key (`ra`) of a message: exhibit and row. */
export const anchorParam = (r: MessageRef) => `${r.file_id}.${r.row_index}`;

function parseAnchor(ra: string | undefined): { fileId: string; rowIndex: number } | null {
  const [fileId, row] = (ra ?? "").split(".");
  return fileId && row ? { fileId, rowIndex: Number(row) } : null;
}

/** The last answers, in this browser tab's memory only: refs, spans and counts, never text. Keyed
 *  by case, scope and settings, shown only for the snapshot the workspace pins. */
type Kept = { data: CaseReuseResponse; at: number };
const kept = new Map<string, Kept>();
const KEEP = 6;
function keep(key: string, data: CaseReuseResponse) {
  kept.delete(key);
  kept.set(key, { data, at: Date.now() });
  for (const old of kept.keys()) if (kept.size > KEEP) kept.delete(old);
}
/** Searches still on their way: coming back to one that has not answered waits for it. */
const running = new Map<string, Promise<CaseReuseResponse>>();
function once(id: string, search: () => Promise<CaseReuseResponse>): Promise<CaseReuseResponse> {
  let p = running.get(id);
  if (!p) {
    p = search().finally(() => running.delete(id));
    running.set(id, p);
  }
  return p;
}

function firstText(f: ReuseFirstObserved, tz: string): string {
  const rest = [f.n_assumed ? `${f.n_assumed} assumed` : "", f.n_undated ? `${f.n_undated} undated` : ""].filter(Boolean).join(", ");
  const base = f.state === "none" || !f.utc ? "no explicit time" : `${f.state === "tied" ? "tied at " : ""}${instantText(f.utc, tz)}`;
  return rest ? `${base} (${rest} not used)` : base;
}

const where = (o: ReuseOccurrence) => `${o.ref.file_id} row ${o.ref.row_index}`;

/** One message's text with the verified span marked (UTF-16 offsets into the parsed view). */
function Marked({ view, o }: { view: EvidenceMessageView; o: ReuseOccurrence }) {
  const t = view.text;
  const a = Math.min(o.span.start_utf16, t.length);
  const z = Math.min(o.span.end_utf16, t.length);
  return (
    <p className={k.text}>
      {t.slice(0, a)}
      <mark>{t.slice(a, z)}</mark>
      {t.slice(z)}
    </p>
  );
}

type Views = { status: "idle" | "loading" | "failed"; message?: string } | { status: "shown"; left: EvidenceMessageView; right: EvidenceMessageView };

function PairInspector({ pair, onClose }: { pair: ReusePair; onClose: () => void }) {
  const { caseData, loc, go, accounts } = useWorkspace();
  const tz = loc.scope.tz;
  const label = (ref: string) => accounts?.list.find((a) => a.ref === ref)?.label ?? `account ${ref.slice(0, 6)}`;
  const [views, setViews] = useState<Views>({ status: "idle" });
  // The text belongs to this pair only: drop it when the pair changes.
  useEffect(() => setViews({ status: "idle" }), [pair.pair_id]);
  const open = async () => {
    setViews({ status: "loading" });
    try {
      const [left, right] = await Promise.all([api.evidenceMessage(caseData.case_id, pair.left.ref), api.evidenceMessage(caseData.case_id, pair.right.ref)]);
      setViews({ status: "shown", left, right });
    } catch (err) {
      setViews({ status: "failed", message: errorText(err, "The messages could not be opened.") });
    }
  };
  const sides: [string, ReuseOccurrence, number][] = [
    ["Earlier in source order", pair.left, pair.n_tokens_left],
    ["Later in source order", pair.right, pair.n_tokens_right],
  ];
  return (
    <Inspector title={`${CLASS[pair.match_class]} · ${EXTENT[pair.extent]}`} subtitle="Content reuse · algorithmic candidate" onClose={onClose}>
      <div className={k.insp} data-testid="reuse-pair">
        <p className={k.sub} data-testid="alignment-summary">
          Verified span of {pair.n_tokens_left} tokens in {where(pair.left)} and {pair.n_tokens_right} tokens in {where(pair.right)}; {pair.n_token_edits} token edit
          {pair.n_token_edits === 1 ? "" : "s"}; longest exact run {pair.longest_exact_run} tokens{pair.template ? "; part of a recurring template" : ""}. Only the verified span is
          marked.
        </p>
        {sides.map(([title, o, n], i) => (
          <InspectorSection key={title} title={title}>
            <Facts
              items={[
                ["Message", <span key="m" className={k.mono}>{where(o)}</span>],
                ["Account", label(o.account_ref)],
                ["Time", <Timestamp key="t" value={o.timestamp.utc} zone={tz} assumed={o.timestamp.status === "assumed"} />],
                ["Tokens", `${o.span.token_start}–${o.span.token_end} (${n})`],
              ]}
            />
            {views.status === "shown" && <Marked view={i === 0 ? views.left : views.right} o={o} />}
            <div className={k.inspActions}>
              <Button small icon="external" onClick={() => go({ tab: "evidence", merge: messageParam(o.ref) }, true)}>
                Open in Evidence
              </Button>
              <Button small icon="search" onClick={() => go({ merge: { rr: "1", ra: anchorParam(o.ref), rp: undefined } }, true)}>
                Find matches for this message
              </Button>
            </div>
          </InspectorSection>
        ))}
        <InspectorSection title="Text">
          {views.status !== "shown" ? (
            <div className={k.inspActions}>
              <Button small variant="primary" onClick={() => void open()} disabled={views.status === "loading"}>
                {views.status === "loading" ? "Opening…" : "Open both messages"}
              </Button>
              <span className={k.sub}>Opening is recorded in the case history, once per message.</span>
            </div>
          ) : (
            <p className={k.sub}>As parsed. Recorded in the case history; dropped when another pair is selected.</p>
          )}
          {views.status === "failed" && <AvailabilityState kind="error" inline title={views.message ?? "The messages could not be opened."} />}
        </InspectorSection>
        <p className={k.sub}>The earliest observation in this scope does not show who wrote the passage first, or that it was passed on.</p>
      </div>
    </Inspector>
  );
}

export default function ReuseView() {
  const def = moduleById("reuse")!;
  const w = useWorkspace();
  const { caseData, loc, go, accounts } = w;
  const scope = loc.scope;
  const tz = scope.tz;
  const run = !!loc.params.rr;
  const classes = (loc.params.rc ?? CLASSES.join(",")).split(",");
  const templates = (loc.params.rt ?? "include") as (typeof TEMPLATES)[number][0];
  const anchor = parseAnchor(loc.params.ra);
  const badDates = !!(scope.from && scope.to && scope.from > scope.to);
  const key = run && !badDates ? JSON.stringify([caseData.case_id, scopeSansCoverage(scope), classes, templates, loc.params.ra ?? null]) : null;
  const hit = key ? kept.get(key) : undefined;
  const memo = hit && hit.data.snapshot.snapshot_id === w.pin.current ? hit : undefined;
  const [again, setAgain] = useState<{ key: string; n: number } | null>(null);
  useEffect(() => setAgain((a) => (a && a.key === key ? a : null)), [key]);
  const live = key !== null && (!memo || again?.key === key);
  const loadKey = live ? `${key}#${again?.key === key ? again.n : 0}` : null;
  const [state, retry] = useLoad<CaseReuseResponse>(
    loadKey,
    () =>
      once(`${loadKey}@${w.pin.current ?? ""}`, () =>
        api.reuse(caseData.case_id, { ...moduleQuery(scope, w.pin), matchClasses: classes, templates, anchor: anchor ?? undefined }).then((d) => {
          if (key) keep(key, d);
          return d;
        }),
      ),
    "The reuse search could not be run.",
  );
  const failed = state.kind !== "idle" && state.kind !== "loading" && state.kind !== "ready";
  const data = failed ? null : (shown(state) ?? memo?.data ?? null);
  const computedAt = data && hit?.data === data ? hit.at : null;
  const runAgain = () => key && setAgain((a) => ({ key, n: (a?.key === key ? a.n : 0) + 1 }));
  const p = data?.result.payload;
  const label = (ref: string) => accounts?.list.find((a) => a.ref === ref)?.label ?? `account ${ref.slice(0, 6)}`;
  const selected = p?.pairs.find((x) => x.pair_id === loc.params.rp) ?? null;
  const select = (id: string | null) => go({ merge: { rp: id ?? undefined } });

  const toggleClass = (c: string) => {
    const next = CLASSES.filter((x) => (x === c ? !classes.includes(x) : classes.includes(x)));
    if (next.length) go({ merge: { rc: next.length === CLASSES.length ? undefined : next.join(), rp: undefined } });
  };

  useShortcuts(
    useMemo(
      () => [{ keys: "r", label: "Reuse: find repeats in the scope", group: "Content reuse", run: () => go({ merge: { rr: "1" } }) }],
      [go],
    ),
  );

  if (!caseData.files.length)
    return (
      <div className={k.view} data-testid="reuse">
        <AvailabilityState kind="empty" title="No exhibits yet. Add one to search it for reuse." data-state="empty" />
      </div>
    );

  let status: RunStatus = { text: "Not run", tone: "muted", note: "Find repeats runs the search." };
  if (badDates) status = { text: "Date range is reversed", tone: "danger" };
  else if (state.kind === "loading") status = { text: "Searching…", tone: "muted" };
  else if (failed) status = { text: "Failed", tone: "danger" };
  else if (data?.result.status === "insufficient") status = { text: "Insufficient: too little to search", tone: "warn" };
  else if (p)
    status = {
      text: `${p.n_pairs} pair${p.n_pairs === 1 ? "" : "s"}, ${p.n_groups} group${p.n_groups === 1 ? "" : "s"}`,
      tone: p.work.partial_recall ? "warn" : undefined,
      note: p.work.partial_recall ? "Partial recall" : "Bounded search",
    };

  const pairCols: Column<ReusePair>[] = [
    {
      id: "class",
      header: "Class",
      cell: (x) => (
        <>
          <span className={k.cellMain}>
            {CLASS[x.match_class]}
            {x.template && <span className={k.tag}>template</span>}
          </span>
          <span className={k.cellSub}>{EXTENT[x.extent]}</span>
        </>
      ),
      sortValue: (x) => x.match_class,
      width: "15%",
    },
    {
      id: "left",
      header: "Earlier",
      cell: (x) => (
        <>
          <span className={`${k.cellMain} ${k.mono}`}>{where(x.left)}</span>
          <span className={k.cellSub}>{label(x.left.account_ref)}</span>
        </>
      ),
    },
    {
      id: "right",
      header: "Later",
      cell: (x) => (
        <>
          <span className={`${k.cellMain} ${k.mono}`}>{where(x.right)}</span>
          <span className={k.cellSub}>{label(x.right.account_ref)}</span>
        </>
      ),
    },
    {
      id: "tokens",
      header: "Tokens",
      cell: (x) => (x.n_tokens_left === x.n_tokens_right ? x.n_tokens_left : `${x.n_tokens_left} / ${x.n_tokens_right}`),
      sortValue: (x) => x.n_tokens_left,
      align: "end",
      width: "80px",
    },
    { id: "edits", header: "Edits", cell: (x) => x.n_token_edits, sortValue: (x) => x.n_token_edits, align: "end", width: "64px" },
    { id: "first", header: "First observed", cell: (x) => <span className={k.small}>{firstText(x.first_observed, tz)}</span> },
    {
      id: "open",
      header: <span className={k.small}>Pair</span>,
      headerText: "Pair",
      cell: (x) => (
        <button
          type="button"
          className={k.linkBtn}
          aria-pressed={x.pair_id === selected?.pair_id}
          data-pair-button={x.pair_id}
          aria-label={`Compare ${where(x.left)} with ${where(x.right)}`}
          onClick={(e) => {
            e.stopPropagation();
            select(x.pair_id === selected?.pair_id ? null : x.pair_id);
          }}
        >
          Compare
        </button>
      ),
      width: "80px",
    },
  ];
  type Group = NonNullable<typeof p>["groups"][number];
  const groupCols: Column<Group>[] = [
    {
      id: "class",
      header: "Class",
      cell: (g) => (
        <>
          {CLASS[g.match_class]} <span className={k.small}>{EXTENT[g.extent]}</span>
          {g.template && <span className={k.tag}>{g.template_basis === "high_frequency_shingles" ? "template, pairs not listed" : "template"}</span>}
        </>
      ),
      width: "22%",
    },
    { id: "tokens", header: "Tokens", cell: (g) => g.n_tokens, align: "end", width: "72px" },
    { id: "occ", header: "Occurrences", cell: (g) => `${g.n_occurrences}${g.occurrences_truncated ? " (capped)" : ""}`, align: "end", width: "104px" },
    { id: "src", header: "Exhibits / accounts", cell: (g) => `${g.n_sources} / ${g.n_accounts}`, align: "end", width: "136px" },
    { id: "first", header: "First observed", cell: (g) => <span className={k.small}>{firstText(g.first_observed, tz)}</span> },
    {
      id: "where",
      header: "Messages",
      cell: (g) => (
        <>
          {g.occurrences.slice(0, 6).map((o, i) => (
            <Fragment key={`${o.ref.file_id}:${o.ref.row_index}`}>
              {i > 0 && ", "}
              <button type="button" className={k.linkBtn} onClick={() => go({ tab: "evidence", merge: messageParam(o.ref) }, true)}>
                {where(o)}
              </button>
            </Fragment>
          ))}
          {g.occurrences.length > 6 && <span className={k.small}> and {g.occurrences.length - 6} more</span>}
        </>
      ),
    },
  ];

  return (
    <div className={k.view} data-testid="reuse">
      <Panel
        title="Setup"
        titleId="reuse-setup-h"
        help={
          <HelpTip title="Content reuse">
            Finds passages shared between messages in the scope, each verified by token alignment. The search is bounded, so a missing pair is not
            proof of no reuse; messages under the token floor are not searched. The earliest observation is not authorship, transmission or
            direction. Inputs: the case scope (filters column) and the choices here.
          </HelpTip>
        }
      >
        <div className={k.setup}>
          <div className={k.controls}>
            <Control label="Match class">
              <Segmented label="Match class" options={CLASS_OPTIONS} value={classes as (typeof CLASSES)[number][]} multi onChange={toggleClass} />
            </Control>
            <Control label="Templates">
              <Segmented label="Templates" options={TEMPLATES} value={templates} onChange={(v) => go({ merge: { rt: v === "include" ? undefined : v, rp: undefined } })} />
            </Control>
            {!run && (
              <Button variant="primary" icon="search" onClick={() => go({ merge: { rr: "1" } })}>
                Find repeats
              </Button>
            )}
          </div>
          {anchor && (
            <p className={k.line} data-testid="reuse-anchor">
              <span>
                Matches for one message: <span className={k.mono}>{anchor.fileId}</span> row {anchor.rowIndex}
              </span>
              {p?.filters.anchor && (
                <button type="button" className={k.linkBtn} onClick={() => p.filters.anchor && go({ tab: "evidence", merge: messageParam(p.filters.anchor) }, true)}>
                  Open in Evidence
                </button>
              )}
              <button type="button" className={k.linkBtn} onClick={() => go({ merge: { ra: undefined, rp: undefined } }, true)}>
                Search the whole scope
              </button>
            </p>
          )}
          <RunFacts
            def={def}
            inputs={
              <>
                {classes.map((c) => CLASS[c]).join(", ")}
                <small>
                  {TEMPLATES.find(([v]) => v === templates)?.[1]}
                  {anchor ? ` · anchored on ${anchor.fileId} row ${anchor.rowIndex}` : ""}
                </small>
              </>
            }
            run={status}
          />
        </div>
      </Panel>

      <ExperimentalNotice gate={def.status.gate ?? ""}>Algorithmic candidate: each pair is verified by alignment, but the list is not complete.</ExperimentalNotice>

      <Panel title="Shared passages" titleId="reuse-h" meta={p ? `${p.pairs.length} of ${p.n_pairs} pairs` : undefined} flush>
        <div className={k.body}>
          {!run && <p className={k.sub}>Find repeats searches the scope. A large scope can take several seconds.</p>}
          <LoadState state={state} what="reuse search" onRetry={retry} slow="a large scope can take 10 s or more" />
          {data && p && (
            <>
              <p className={k.line} data-testid="reuse-computed">
                <span>
                  {computedAt ? `Computed ${instantText(computedAt, tz)}` : "Computed"} for this snapshot. Kept in this browser tab’s memory only (references, no
                  text), not stored.
                </span>
                <button type="button" className={k.linkBtn} onClick={runAgain} disabled={state.kind === "loading"}>
                  Run again
                </button>
              </p>
              <PartialSources sources={data.sources} />
              {(p.work.partial_recall || p.truncated || p.work.seed_budget_exhausted) && (
                <AvailabilityState kind="insufficient" inline title="Partial recall" data-state="partial-recall" role="note">
                  {[
                    p.work.partial_recall ? `${p.work.partial_reasons.map((r) => PARTIAL[r] ?? r).join("; ") || "search incomplete"}.` : "",
                    p.work.seed_budget_exhausted ? "The candidate budget was used up." : "",
                    p.truncated ? `Lists are capped: ${p.pairs.length} of ${p.n_pairs} pairs and ${p.groups.length} of ${p.n_groups} groups shown.` : "",
                  ]
                    .filter(Boolean)
                    .join(" ")}
                </AvailabilityState>
              )}
              <Counts
                label="What the search covered"
                items={[
                  ["Messages in scope", p.work.n_messages],
                  ["Searched", p.work.n_indexed],
                  [`Under ${p.config.min_index_tokens} tokens, not searched`, p.work.n_below_floor],
                  ["Pairs", p.n_pairs],
                  ["Groups", p.n_groups],
                ]}
              />
              {data.result.status === "insufficient" && (
                <AvailabilityState kind="insufficient" inline data-state="insufficient"
                  title={
                    data.result.reasons.includes("anchor_below_index_floor")
                      ? `This message is under ${p.config.min_index_tokens} tokens, so it is not searched. Nothing can be said about its reuse.`
                      : "Fewer than two messages are long enough to search."
                  }
                />
              )}
              {!p.pairs.length && (
                <p className={k.sub} data-state="empty">
                  {anchor && data.result.status === "insufficient"
                    ? "No search was made for this message."
                    : `No reuse of the chosen classes found ${anchor ? "for this message " : ""}in this scope.`}
                </p>
              )}
            </>
          )}
        </div>
        {data && p && p.pairs.length > 0 && (
          <DataTable
            caption="Reuse pairs"
            hideCaption
            columns={pairCols}
            rows={p.pairs}
            rowKey={(x) => x.pair_id}
            activeKey={selected?.pair_id ?? null}
            onActiveChange={(id) => id && id !== selected?.pair_id && select(id)}
            onOpen={(x) => select(x.pair_id)}
            rowLabel={(x) => `${where(x.left)} and ${where(x.right)}`}
            rowAttrs={(x) => ({ "data-pair": x.match_class })}
            maxHeight="560px"
          />
        )}
        {data && p && p.groups.length > 0 && (
          <details className={k.fold}>
            <summary>Groups of identical passages ({p.n_groups})</summary>
            <DataTable caption="Reuse groups" hideCaption columns={groupCols} rows={p.groups} rowKey={(g) => g.group_id} maxHeight="420px" />
          </details>
        )}
        {data && p && (
          <details className={k.fold}>
            <summary>Method</summary>
            <div className={k.foldPad}>
              <Facts
                items={[
                  ["Index", `${p.config.reuse_revision} · ${p.config.tokenizer} · ${p.config.normalization}`],
                  [
                    "Near copy",
                    p.config.near_copy_enabled ? `at least ${p.config.near_min_tokens} tokens, at most ${Math.round(p.config.near_max_edit_ratio * 100)}% token edits` : "off",
                  ],
                  ["Templates", `a passage in ${p.config.template_min_occurrences} or more messages`],
                  ["Work", `${p.work.n_candidate_pairs} candidate pairs, ${p.work.n_verified_hits} verified · ${p.work.n_postings_skipped} common postings skipped`],
                  ...(p.view_notes.length ? ([["Text view", p.view_notes.join(", ").replace(/_/g, " ")]] as [string, string][]) : []),
                ]}
              />
            </div>
          </details>
        )}
      </Panel>

      {selected && (
        <PairInspector
          pair={selected}
          onClose={() => {
            const id = selected.pair_id;
            select(null);
            requestAnimationFrame(() => document.querySelector<HTMLElement>(`[data-pair-button="${id}"]`)?.focus());
          }}
        />
      )}
    </div>
  );
}
