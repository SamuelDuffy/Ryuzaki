"use client";

// The Reuse module (Phase 03): verified exact, normalized and near-copy passages shared between
// messages in the scope. An algorithmic candidate: the list comes from a bounded search, so
// partial recall, the candidate budget and list caps are shown. The response holds refs and
// spans only; a pair's two messages are read side by side only on request, through the audited
// message view, and the verified spans are marked. Earliest observation is not authorship,
// transmission or direction.
//
// "Find matches for this message" (`ra=E1.4`, from the Evidence tab or a pair) anchors the same
// search on one message. The last answers are kept in this browser tab's memory only (refs and
// spans, never text), so returning to the tab is instant; nothing text-derived is kept by the
// server.
import { Fragment, useEffect, useRef, useState } from "react";
import { api, errorText } from "@/lib/api/client";
import type { CaseReuseResponse, EvidenceMessageView, MessageRef, ReuseFirstObserved, ReuseOccurrence, ReusePair } from "@/lib/api/types";
import { fmtDateTime, zoneName } from "@/lib/caseScope";
import { messageParam } from "@/lib/evidenceView";
import v from "./caseView.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import { LoadNote, ModuleHead, PartialNote } from "./ModuleParts";
import { moduleQuery, scopeSansCoverage, shown, useLoad, useWorkspace } from "./workspace";

const CLASSES = ["exact", "normalized", "near_copy"] as const;
const CLASS: Record<string, string> = { exact: "Exact", normalized: "Normalized", near_copy: "Near copy" };
const EXTENT: Record<string, string> = { whole_message: "whole message", passage: "passage" };
const PARTIAL: Record<string, string> = {
  high_frequency_postings_skipped: "very common passages were not expanded pair by pair",
  seed_budget_exhausted: "the candidate budget ran out",
  source_unavailable: "an exhibit can’t be read",
};
const TEMPLATES: [string, string][] = [
  ["include", "Include templates"],
  ["exclude", "Exclude templates"],
  ["only", "Templates only"],
];

/** The anchor key (`ra`) of a message: exhibit and row. */
export const anchorParam = (r: MessageRef) => `${r.file_id}.${r.row_index}`;

function parseAnchor(ra: string | undefined): { fileId: string; rowIndex: number } | null {
  const [fileId, row] = (ra ?? "").split(".");
  return fileId && row ? { fileId, rowIndex: Number(row) } : null;
}

/** The last answers, in this browser tab's memory only: refs, spans and counts, never text.
 *  Keyed by case, scope and settings, and shown only for the snapshot the workspace pins. A
 *  reload forgets them; "Run again" replaces one. */
type Kept = { data: CaseReuseResponse; at: number };
const kept = new Map<string, Kept>();
const KEEP = 6;
function keep(key: string, data: CaseReuseResponse) {
  kept.delete(key);
  kept.set(key, { data, at: Date.now() });
  for (const old of kept.keys()) if (kept.size > KEEP) kept.delete(old);
}
/** Searches still on their way, by load key and snapshot: coming back (Back, or the tab) to a
 *  search that has not answered yet waits for it instead of sending the same search again. */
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
  const base = f.state === "none" || !f.utc ? "no explicit time" : `${f.state === "tied" ? "tied at " : ""}${fmtDateTime(f.utc, tz)}`;
  return rest ? `${base} (${rest} not used)` : base;
}

function Side({ o, label }: { o: ReuseOccurrence; label: string }) {
  return (
    <>
      {/* The reference and the account each stay whole (an address may break only before its
          "@"); a narrow cell puts the account below. */}
      <span className={m.nowrap}>
        <span className={v.ex}>{o.ref.file_id}</span> <span className={m.small}>row {o.ref.row_index}</span>
      </span>{" "}
      <span className={m.who}>
        {label.split(/(?=@)/).map((part, i) => (
          <Fragment key={i}>
            {i > 0 && <wbr />}
            <span className={m.nowrap}>{part}</span>
          </Fragment>
        ))}
      </span>
    </>
  );
}

/** One message's text with the verified span marked (UTF-16 offsets into the parsed view). */
function Marked({ view, o }: { view: EvidenceMessageView; o: ReuseOccurrence }) {
  const t = view.text;
  const a = Math.min(o.span.start_utf16, t.length);
  const z = Math.min(o.span.end_utf16, t.length);
  return (
    <p className={m.reuseText}>
      {t.slice(0, a)}
      <mark>{t.slice(a, z)}</mark>
      {t.slice(z)}
    </p>
  );
}

function PairDrawer({ pair, reveal, onClose }: { pair: ReusePair; reveal: boolean; onClose: () => void }) {
  const { caseData, loc, go, accounts } = useWorkspace();
  const box = useRef<HTMLElement>(null);
  // Opened from the pair table above: bring the pair into view (the table keeps the focus).
  useEffect(() => {
    const el = box.current;
    if (!reveal || !el) return;
    const r = el.getBoundingClientRect();
    if (r.top < 0 || r.top > window.innerHeight - 160) el.scrollIntoView({ block: "start" });
  }, [reveal, pair.pair_id]);
  const tz = loc.scope.tz;
  const label = (ref: string) => accounts?.list.find((a) => a.ref === ref)?.label ?? `account ${ref.slice(0, 6)}`;
  const [views, setViews] = useState<{ status: "idle" | "loading" | "failed"; message?: string } | { status: "shown"; left: EvidenceMessageView; right: EvidenceMessageView }>({ status: "idle" });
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
    <section ref={box} className={`${m.card} ${m.drawer}`} aria-labelledby="pair-h" data-testid="reuse-pair">
      <ModuleHead id="pair-h" title="Pair" meta={`${CLASS[pair.match_class]} · ${EXTENT[pair.extent]}`}>
        <button type="button" className={m.link} onClick={onClose}>
          Close
        </button>
      </ModuleHead>
      <p className={m.muted} data-testid="alignment-summary">
        Verified span of {pair.n_tokens_left} tokens in {pair.left.ref.file_id} row {pair.left.ref.row_index} and {pair.n_tokens_right} tokens in{" "}
        {pair.right.ref.file_id} row {pair.right.ref.row_index}; {pair.n_token_edits} token edit{pair.n_token_edits === 1 ? "" : "s"}; longest exact run{" "}
        {pair.longest_exact_run} tokens{pair.template ? "; part of a recurring template" : ""}. Only the verified span is marked.
      </p>
      <div className={m.pairCols}>
        {sides.map(([title, o, n], i) => (
          <div key={title} className={m.pairSide}>
            <p className={m.recCaption}>{title}</p>
            <p className={m.muted}>
              <Side o={o} label={label(o.account_ref)} />
            </p>
            <p className={m.small}>
              {o.timestamp.utc ? `${fmtDateTime(o.timestamp.utc, tz)} ${zoneName(tz)}` : "no time"}
              {o.timestamp.status === "assumed" ? " · time assumed" : ""} · tokens {o.span.token_start}–{o.span.token_end} ({n})
            </p>
            {views.status === "shown" && <Marked view={i === 0 ? views.left : views.right} o={o} />}
            <span className={m.sideLinks}>
              <button type="button" className={m.link} onClick={() => go({ tab: "evidence", merge: messageParam(o.ref) }, true)}>
                Open in Evidence
              </button>
              <button type="button" className={m.link} onClick={() => go({ merge: { rr: "1", ra: anchorParam(o.ref), rp: undefined } }, true)}>
                Find matches for this message
              </button>
            </span>
          </div>
        ))}
      </div>
      {views.status !== "shown" && (
        <div className={e.openRow}>
          <button type="button" className={e.action} onClick={() => void open()} disabled={views.status === "loading"}>
            {views.status === "loading" ? "Opening…" : "Open both messages"}
          </button>
          <span className={e.sub}>Opening is recorded in the case history, once per message.</span>
        </div>
      )}
      {views.status === "shown" && <span className={e.sub}>As parsed. Recorded in the case history.</span>}
      {views.status === "failed" && (
        <p className={e.warn} role="alert">
          {views.message}
        </p>
      )}
      <p className={m.foot}>The earliest observation in this scope does not show who wrote the passage first, or that it was passed on.</p>
    </section>
  );
}

export function ReusePanel() {
  const w = useWorkspace();
  const { caseData, loc, go, accounts } = w;
  const scope = loc.scope;
  const tz = scope.tz;
  const run = !!loc.params.rr;
  const [reveal, setReveal] = useState(false);
  const classes = (loc.params.rc ?? CLASSES.join(",")).split(",");
  const templates = loc.params.rt ?? "include";
  const anchor = parseAnchor(loc.params.ra);
  const badDates = !!(scope.from && scope.to && scope.from > scope.to);
  const key = run && !badDates ? JSON.stringify([caseData.case_id, scopeSansCoverage(scope), classes, templates, loc.params.ra ?? null]) : null;
  // A kept answer for this key and the pinned snapshot is shown at once; the search runs only
  // when there is none, or on "Run again".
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

  const toggleClass = (c: string) => {
    const next = CLASSES.filter((x) => (x === c ? !classes.includes(x) : classes.includes(x)));
    if (next.length) go({ merge: { rc: next.length === CLASSES.length ? undefined : next.join(), rp: undefined } });
  };

  if (!caseData.files.length)
    return (
      <section className={m.card}>
        <p className={e.state} data-state="empty">
          No exhibits yet. Add one to search it for reuse.
        </p>
      </section>
    );

  return (
    <>
      <section className={m.card} aria-labelledby="reuse-h" data-testid="reuse">
        <ModuleHead id="reuse-h" title="Reuse" meta={<span className={m.experimental}>Algorithmic candidate</span>}>
          <span className={m.segGroup} role="group" aria-label="Match class">
            {CLASSES.map((c) => (
              <button key={c} type="button" className={m.seg} aria-pressed={classes.includes(c)} onClick={() => toggleClass(c)}>
                {CLASS[c]}
              </button>
            ))}
          </span>
          <span className={m.segGroup} role="group" aria-label="Templates">
            {TEMPLATES.map(([k, name]) => (
              <button key={k} type="button" className={m.seg} aria-pressed={templates === k} onClick={() => go({ merge: { rt: k === "include" ? undefined : k, rp: undefined } })}>
                {name}
              </button>
            ))}
          </span>
        </ModuleHead>
        <p className={m.expNote}>
          Passages shared between messages in the scope, each verified by alignment. The search is bounded, so a missing pair is not proof of
          no reuse. Messages under the token floor are not searched.
        </p>
        {anchor && (
          <div className={m.anchorRow} data-testid="reuse-anchor">
            <span>
              Matches for one message: <span className={v.ex}>{anchor.fileId}</span> row {anchor.rowIndex}
            </span>
            {p?.filters.anchor && (
              <button type="button" className={m.link} onClick={() => p.filters.anchor && go({ tab: "evidence", merge: messageParam(p.filters.anchor) }, true)}>
                Open in Evidence
              </button>
            )}
            <button type="button" className={m.link} onClick={() => go({ merge: { ra: undefined, rp: undefined } }, true)}>
              Search the whole scope
            </button>
          </div>
        )}
        {!run && (
          <div className={m.inline}>
            <button type="button" className={e.action} onClick={() => go({ merge: { rr: "1" } })}>
              Find repeats
            </button>
            <span className={m.muted}>Across the scope above. A large scope can take several seconds.</span>
          </div>
        )}
        <LoadNote state={state} what="reuse search" onRetry={retry} slow="a large scope can take 10 s or more" />
        {data && p && (
          <>
            <p className={m.computed} data-testid="reuse-computed">
              <span>
                {computedAt ? `Computed ${fmtDateTime(computedAt, tz)} ${zoneName(tz)}` : "Computed"} for this snapshot. Kept in this browser
                tab’s memory only (references, no text), not stored.
              </span>
              <button type="button" className={m.link} onClick={runAgain} disabled={state.kind === "loading"}>
                Run again
              </button>
            </p>
            <PartialNote sources={data.sources} />
            {(p.work.partial_recall || p.truncated || p.work.seed_budget_exhausted) && (
              <p className={e.partial} data-state="partial-recall" role="note">
                {[
                  p.work.partial_recall
                    ? `Partial recall: ${p.work.partial_reasons.map((r) => PARTIAL[r] ?? r).join("; ") || "search incomplete"}`
                    : "",
                  p.work.seed_budget_exhausted ? "The candidate budget was used up." : "",
                  p.truncated ? `Lists are capped: ${p.pairs.length} of ${p.n_pairs} pairs and ${p.groups.length} of ${p.n_groups} groups shown.` : "",
                ]
                  .filter(Boolean)
                  .join(" ")}
              </p>
            )}
            <ol className={`${e.tiles} ${m.tiles5}`} aria-label="What the search covered">
              <li>
                <b>{p.work.n_messages}</b>
                <span>Messages in scope</span>
              </li>
              <li>
                <b>{p.work.n_indexed}</b>
                <span>Searched</span>
              </li>
              <li>
                <b>{p.work.n_below_floor}</b>
                <span>Under {p.config.min_index_tokens} tokens, not searched</span>
              </li>
              <li>
                <b>{p.n_pairs}</b>
                <span>Pairs</span>
              </li>
              <li>
                <b>{p.n_groups}</b>
                <span>Groups</span>
              </li>
            </ol>
            {data.result.status === "insufficient" && (
              <p className={m.muted} data-state="insufficient">
                {data.result.reasons.includes("anchor_below_index_floor")
                  ? `This message is under ${p.config.min_index_tokens} tokens, so it is not searched. Nothing can be said about its reuse.`
                  : "Fewer than two messages are long enough to search."}
              </p>
            )}
            {p.pairs.length ? (
              <div className={`${m.evScroll} ${m.recScroll}`}>
                <table className={m.evTable} aria-label="Reuse pairs">
                  <thead>
                    <tr>
                      <th scope="col">Class</th>
                      <th scope="col">Earlier</th>
                      <th scope="col">Later</th>
                      <th scope="col" className={m.right}>
                        Tokens
                      </th>
                      <th scope="col" className={m.right}>
                        Edits
                      </th>
                      <th scope="col">First observed ({zoneName(tz)})</th>
                      <th scope="col">
                        <span className={m.srOnly}>Compare</span>
                      </th>
                    </tr>
                  </thead>
                  <tbody>
                    {p.pairs.map((x) => (
                      <tr key={x.pair_id} aria-selected={x.pair_id === selected?.pair_id} className={x.pair_id === selected?.pair_id ? m.rowSel : undefined} data-pair={x.match_class}>
                        <td className={m.classCell}>
                          {CLASS[x.match_class]} <span className={m.small}>{EXTENT[x.extent]}</span>
                          {x.template && <span className={m.tag}>template</span>}
                        </td>
                        <td className={m.wrap}>
                          <Side o={x.left} label={label(x.left.account_ref)} />
                        </td>
                        <td className={m.wrap}>
                          <Side o={x.right} label={label(x.right.account_ref)} />
                        </td>
                        <td className={m.num}>
                          {x.n_tokens_left === x.n_tokens_right ? x.n_tokens_left : `${x.n_tokens_left} / ${x.n_tokens_right}`}
                        </td>
                        <td className={m.num}>{x.n_token_edits}</td>
                        <td className={`${m.small} ${m.wrap}`}>{firstText(x.first_observed, tz)}</td>
                        <td className={m.right}>
                          <button
                            type="button"
                            className={m.link}
                            aria-pressed={x.pair_id === selected?.pair_id}
                            data-pair-button={x.pair_id}
                            aria-label={`Compare ${x.left.ref.file_id} row ${x.left.ref.row_index} with ${x.right.ref.file_id} row ${x.right.ref.row_index}`}
                            onClick={() => {
                              setReveal(x.pair_id !== selected?.pair_id);
                              go({ merge: { rp: x.pair_id === selected?.pair_id ? undefined : x.pair_id } });
                            }}
                          >
                            Compare
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className={e.state} data-state="empty">
                {anchor && data.result.status === "insufficient"
                  ? "No search was made for this message."
                  : `No reuse of the chosen classes found ${anchor ? "for this message " : ""}in this scope.`}
              </p>
            )}
            {p.groups.length > 0 && (
              <details className={m.fold}>
                <summary>Groups of identical passages ({p.n_groups})</summary>
                <div className={m.tableWrap}>
                  <table className={m.table} aria-label="Reuse groups">
                    <thead>
                      <tr>
                        <th scope="col">Class</th>
                        <th scope="col" className={m.right}>
                          Tokens
                        </th>
                        <th scope="col" className={m.right}>
                          Occurrences
                        </th>
                        <th scope="col" className={m.right}>
                          Exhibits / accounts
                        </th>
                        <th scope="col">First observed</th>
                        <th scope="col">Occurrences</th>
                      </tr>
                    </thead>
                    <tbody>
                      {p.groups.map((g) => (
                        <tr key={g.group_id}>
                          <td className={m.nowrap}>
                            {CLASS[g.match_class]} <span className={m.small}>{EXTENT[g.extent]}</span>
                            {g.template && <span className={m.tag}>{g.template_basis === "high_frequency_shingles" ? "template, pairs not listed" : "template"}</span>}
                          </td>
                          <td className={m.num}>{g.n_tokens}</td>
                          <td className={m.num}>
                            {g.n_occurrences}
                            {g.occurrences_truncated ? " (capped)" : ""}
                          </td>
                          <td className={m.num}>
                            {g.n_sources} / {g.n_accounts}
                          </td>
                          <td className={m.small}>{firstText(g.first_observed, tz)}</td>
                          <td>
                            {g.occurrences.slice(0, 12).map((o, i) => (
                              <Fragment key={`${o.ref.file_id}:${o.ref.row_index}`}>
                                {i > 0 && ", "}
                                <button type="button" className={m.link} onClick={() => go({ tab: "evidence", merge: messageParam(o.ref) }, true)}>
                                  {o.ref.file_id} row {o.ref.row_index}
                                </button>
                              </Fragment>
                            ))}
                            {g.occurrences.length > 12 && <span className={m.small}> +{g.occurrences.length - 12}</span>}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </details>
            )}
            <details className={m.fold}>
              <summary>Method</summary>
              <dl className={e.meta}>
                <dt>Index</dt>
                <dd>
                  {p.config.reuse_revision} · {p.config.tokenizer} · {p.config.normalization}
                </dd>
                <dt>Near copy</dt>
                <dd>
                  {p.config.near_copy_enabled
                    ? `at least ${p.config.near_min_tokens} tokens, at most ${Math.round(p.config.near_max_edit_ratio * 100)}% token edits`
                    : "off"}
                </dd>
                <dt>Templates</dt>
                <dd>a passage in {p.config.template_min_occurrences} or more messages</dd>
                <dt>Work</dt>
                <dd>
                  {p.work.n_candidate_pairs} candidate pairs, {p.work.n_verified_hits} verified · {p.work.n_postings_skipped} common postings skipped
                </dd>
                {p.view_notes.length > 0 && (
                  <>
                    <dt>Text view</dt>
                    <dd>{p.view_notes.join(", ").replace(/_/g, " ")}</dd>
                  </>
                )}
              </dl>
            </details>
          </>
        )}
      </section>
      {selected && (
        <PairDrawer
          pair={selected}
          reveal={reveal}
          onClose={() => {
            // Focus goes back to the pair's Compare button, not to the page.
            const id = selected.pair_id;
            go({ merge: { rp: undefined } });
            requestAnimationFrame(() => document.querySelector<HTMLElement>(`[data-pair-button="${id}"]`)?.focus());
          }}
        />
      )}
    </>
  );
}
