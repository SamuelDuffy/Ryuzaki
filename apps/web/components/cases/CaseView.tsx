"use client";

// One case: what it asks, how far the work has got, a map of questioned accounts and the people
// they were compared with, and the lists behind it. Lines only ever join a questioned account to a
// person it was compared with, labelled with the actual answer: results are never chained, and
// people are never joined to each other by a result.
// Tabs: Overview (the above) and the case workspace modules: Evidence (the case's messages as
// metadata, with the audited message view), Timeline, Communications, Reuse, Writing features
// and Style change. The
// modules share one scope bar and one scope (exhibits, accounts, dates, display zone, time
// policy), kept in the URL hash with each module's own keys (refs only), so moving between
// modules keeps it and Back returns to the previous view.
import { useCallback, useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import Link from "next/link";
import { ApiError, api } from "@/lib/api/client";
import type { CaseComparison, CaseResponse } from "@/lib/api/types";
import { SiteNav } from "@/components/site/SiteNav";
import { strength } from "@/components/workspace/WorkspaceReport";
import { artifactsApi, type CaseManifest } from "@/lib/api/artifacts";
import { EMPTY_SCOPE, caseHash, excludesMessages, parseCaseHash, type CaseLocation, type CaseParams, type CaseTab } from "@/lib/caseScope";
import s from "@/components/workspace/workspace.module.css";
import c from "./cases.module.css";
import v from "./caseView.module.css";
import m from "./modules.module.css";
import { useAddExhibit } from "./AddExhibit";
import { CommunicationsPanel } from "./CommunicationsPanel";
import { CorrelationPoolPanel } from "./CorrelationPoolPanel";
import { DependenciesPanel } from "./DependenciesPanel";
import { EvidencePanel } from "./EvidencePanel";
import { AcquisitionsPanel } from "./AcquisitionsPanel";
import { HypothesesPanel } from "./HypothesesPanel";
import { ObjectionsPanel } from "./ObjectionsPanel";
import { FragilityPanel } from "./FragilityPanel";
import { InvestigationPanel } from "./InvestigationPanel";
import { LeadReviewPanel } from "./LeadReviewPanel";
import { ReusePanel } from "./ReusePanel";
import { ReviewFacets } from "./ReviewFacets";
import { MentionFacets } from "./MentionFacets";
import { FileCheckFacets } from "./FileChecks";
import { ReviewSessionBar, ReviewSessionPlan, useReviewSessions } from "./ReviewSession";
import { ScopeSidebar } from "./ScopeSidebar";
import { CaseSearchBar } from "./CaseSearchBar";
import { SearchFacets } from "./SearchFacets";
import { StyleChangePanel } from "./StyleChangePanel";
import { TimelinePanel } from "./TimelinePanel";
import { recordsByFile, useScopeAccounts } from "./useScopeAccounts";
import { WritingFeaturesPanel } from "./WritingFeaturesPanel";
import { WorkspaceContext, type Workspace } from "./workspace";

const TABS: [CaseTab, string][] = [
  ["overview", "Overview"],
  ["evidence", "Evidence"],
  ["timeline", "Timeline"],
  ["communications", "Communications"],
  ["reuse", "Reuse"],
  ["writing", "Writing features"],
  ["style", "Style change"],
];

type Acc = { file_id: string; account: string };
type Person = { id: string; accounts: Acc[]; basis: string[] };
const akey = (a: Acc) => `${a.file_id}\u0000${a.account}`;
const VERDICT: Record<string, string> = {
  SUPPORTS: "Supports",
  INCONSISTENT: "Inconsistent",
  INCONCLUSIVE: "Inconclusive",
};
const BASIS: Record<string, string> = {
  account_names: "similar account names",
  case_documents: "case documents",
  examiner_knowledge: "your knowledge",
  other: "other",
};

/** People = accounts joined by the examiner's links (connected groups), plus any other account
 *  used as known writing. Questioned accounts are kept apart. */
function buildPeople(k: CaseResponse): Person[] {
  const parent = new Map<string, string>();
  const acc = new Map<string, Acc>();
  const find = (x: string): string => {
    const p = parent.get(x) ?? x;
    if (p === x) return x;
    const r = find(p);
    parent.set(x, r);
    return r;
  };
  const add = (a: Acc) => {
    acc.set(akey(a), a);
    if (!parent.has(akey(a))) parent.set(akey(a), akey(a));
  };
  const basis = new Map<string, Set<string>>();
  const addBasis = (r: string, text: string) => basis.set(r, (basis.get(r) ?? new Set<string>()).add(text));
  for (const l of k.links) {
    add(l.a);
    add(l.b);
    const ra = find(akey(l.a));
    const rb = find(akey(l.b));
    if (ra !== rb) parent.set(ra, rb);
  }
  for (const l of k.links) {
    const r = find(akey(l.a));
    addBasis(r, l.basis ? (BASIS[l.basis] ?? l.basis) : "basis not recorded");
  }
  for (const cmp of k.comparisons) {
    cmp.known.forEach(add);
    // Accounts pooled into one known side were asserted to be one person for that comparison.
    const [head, ...rest] = cmp.known;
    for (const x of rest) {
      if (!head) break;
      const ra = find(akey(head));
      const rb = find(akey(x));
      if (ra !== rb) parent.set(ra, rb);
      addBasis(rb, "pooled in a comparison");
    }
  }
  const groups = new Map<string, Acc[]>();
  for (const [key, a] of acc) {
    const r = find(key);
    groups.set(r, [...(groups.get(r) ?? []), a]);
  }
  return [...groups.entries()].map(([r, accounts]) => ({
    id: r,
    accounts,
    basis: [...(basis.get(r) ?? [])],
  }));
}

/** Identical repeat runs (same accounts, same answer) shown once, with how often they were run. */
function collapse(
  rows: CaseComparison[],
): { r: CaseComparison; times: number }[] {
  const m = new Map<string, { r: CaseComparison; times: number }>();
  for (const r of rows) {
    const k2 = `${r.known.map(akey).join("|")}#${r.decision}`;
    const prev = m.get(k2);
    m.set(k2, { r, times: (prev?.times ?? 0) + 1 });
  }
  return [...m.values()];
}

const PLATFORM: Record<string, string> = {
  discord: "Discord",
  telegram: "Telegram",
  whatsapp: "WhatsApp",
  slack: "Slack",
  email: "Email",
  mbox: "Email",
};

/** Most accounts a block shows before folding the uncompared rest into a count. */
const MAX_COLS = 8;

/** The case map: one small grid per pair of evidence files, the questioned file down the side and
 *  the file it was compared with across the top, so each axis is a single source. Each square is
 *  the latest answer for that pair; a pooled comparison appears under every account it pooled.
 *  Squares are never combined: two matches do not make a third. */
function CaseMap({ k, comps }: { k: CaseResponse; comps: CaseComparison[] }) {
  // null until the examiner opens or closes a grid: grids holding a Supports start open.
  const [open, setOpen] = useState<Set<string> | null>(null);
  const fileOf = new Map(k.files.map((f) => [f.file_id, f]));
  const platform = (id: string) => {
    const f = fileOf.get(id);
    return f ? (PLATFORM[f.preview.format] ?? f.preview.format) : id;
  };

  // Latest comparison per questioned account x known account, and how often that exact
  // comparison (same accounts on both sides) was run.
  type Hit = { r: CaseComparison; times: number };
  const cells = new Map<string, Hit>();
  const runs = new Map<string, number>();
  const blocks = new Map<string, { qf: string; kf: string }>();
  for (const x of comps) {
    const sig = `${akey(x.questioned)}#${x.known.map(akey).join("|")}`;
    const times = (runs.get(sig) ?? 0) + 1;
    runs.set(sig, times);
    for (const a of x.known) {
      cells.set(`${akey(x.questioned)}>${akey(a)}`, { r: x, times });
      const b = `${x.questioned.file_id}>${a.file_id}`;
      if (!blocks.has(b))
        blocks.set(b, { qf: x.questioned.file_id, kf: a.file_id });
    }
  }
  if (!blocks.size)
    return (
      <p className={v.emptyMap}>
        Nothing to map yet: run a comparison from this case.
      </p>
    );
  const order = new Map(k.files.map((f, i) => [f.file_id, i]));
  // Pairs of files holding a Supports first, then in file order.
  const supports = new Set(
    [...cells.entries()]
      .filter(([, h]) => h.r.decision === "SUPPORTS")
      .map(([c]) => {
        const [q = "", a = ""] = c.split(">");
        return `${q.split("\u0000")[0]}>${a.split("\u0000")[0]}`;
      }),
  );
  const list = [...blocks.values()].sort(
    (a, b) =>
      Number(supports.has(`${b.qf}>${b.kf}`)) -
        Number(supports.has(`${a.qf}>${a.kf}`)) ||
      (order.get(a.qf) ?? 0) - (order.get(b.qf) ?? 0) ||
      (order.get(a.kf) ?? 0) - (order.get(b.kf) ?? 0),
  );

  const blockData = list.map(({ qf, kf }) => {
    const qFile = fileOf.get(qf);
    const kFile = fileOf.get(kf);
    const rows = [
      ...new Set(
        [...cells.keys()]
          .filter(
            (c) => c.startsWith(`${qf}\u0000`) && c.includes(`>${kf}\u0000`),
          )
          .map((c) => (c.split(">")[0] ?? "").slice(qf.length + 1)),
      ),
    ];
    const all = kFile?.preview.speakers.map((x) => x.speaker) ?? [];
    const hit = (q: string, a: string) =>
      cells.get(
        `${akey({ file_id: qf, account: q })}>${akey({ file_id: kf, account: a })}`,
      );
    const tally: Record<string, number> = {};
    let gaps = 0;
    for (const q of rows)
      for (const a of all) {
        if (qf === kf && a === q) continue;
        const h = hit(q, a);
        if (h) tally[h.r.decision] = (tally[h.r.decision] ?? 0) + 1;
        else gaps += 1;
      }
    const compared = all.filter((a) => rows.some((q) => hit(q, a)));
    const rest = all.filter((a) => !compared.includes(a));
    const shown = [
      ...compared,
      ...rest.slice(0, Math.max(0, MAX_COLS - compared.length)),
    ];
    return {
      key: `${qf}>${kf}`,
      qf,
      kf,
      qFile,
      kFile,
      rows,
      shown,
      hidden: all.length - shown.length,
      hit,
      tally,
      gaps,
    };
  });
  const isOpen = (key: string) => (open ? open.has(key) : supports.has(key));
  const toggle = (key: string) => {
    const next = new Set(blockData.map((d) => d.key).filter(isOpen));
    if (next.has(key)) next.delete(key);
    else next.add(key);
    setOpen(next);
  };
  const allOpen = blockData.every((d) => isOpen(d.key));

  return (
    <div className={v.stack}>
      <div className={v.stackTools}>
        <p className={v.gridCap}>
          One grid per pair of files: questioned accounts down the side, the
          accounts they were compared with across the top.
        </p>
        <button
          type="button"
          className={v.allBtn}
          onClick={() =>
            setOpen(allOpen ? new Set() : new Set(blockData.map((d) => d.key)))
          }
        >
          {allOpen ? "Close all" : "Open all"}
        </button>
      </div>
      {blockData.map((d) => (
        <details key={d.key} className={v.block} open={isOpen(d.key)}>
          <summary
            className={v.blockSum}
            onClick={(e) => {
              e.preventDefault();
              toggle(d.key);
            }}
          >
            <span className={v.blockHead}>
              <span className={v.ex}>{d.qf}</span> {platform(d.qf)}{" "}
              <span className={v.arrow}>compared with</span>{" "}
              <span className={v.ex}>{d.kf}</span> {platform(d.kf)}
              {d.qf === d.kf && (
                <>
                  {" "}
                  <span className={v.arrow}>(same file)</span>
                </>
              )}
            </span>
            <span className={v.tally}>
              {(["SUPPORTS", "INCONSISTENT", "INCONCLUSIVE"] as const)
                .filter((x) => d.tally[x])
                .map((x) => (
                  <span key={x} className={`${v.badge} ${v[`b${x}`]}`}>
                    {d.tally[x]} {VERDICT[x]}
                  </span>
                ))}
              {d.gaps > 0 && (
                <span className={v.gapCount}>{d.gaps} not compared</span>
              )}
            </span>
          </summary>
          <div className={v.blockBody}>
            <p className={v.blockFiles}>
              {d.qFile?.filename}
              {d.qf !== d.kf && <> · {d.kFile?.filename}</>}
            </p>
            <div className={v.gridScroll}>
              <table className={v.grid}>
                <thead>
                  <tr>
                    <td className={v.gCorner} />
                    {d.shown.map((a) => (
                      <th key={a} scope="col" className={v.gCol} title={a}>
                        {a}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {d.rows.map((q) => (
                    <tr key={q}>
                      <th scope="row" className={v.gRow} title={q}>
                        {q}
                      </th>
                      {d.shown.map((a) => {
                        if (d.qf === d.kf && a === q)
                          return (
                            <td
                              key={a}
                              className={v.gSelf}
                              aria-label="same account"
                            />
                          );
                        const h = d.hit(q, a);
                        if (!h)
                          return (
                            <td key={a} className={v.gNone}>
                              <span aria-label="not compared">–</span>
                            </td>
                          );
                        const pooled = h.r.known.filter(
                          (x) => !(x.file_id === d.kf && x.account === a),
                        );
                        return (
                          <td key={a}>
                            <div
                              className={`${v.gCell} ${v[`b${h.r.decision}`]}`}
                            >
                              <b>{VERDICT[h.r.decision]}</b>
                              <span>
                                {h.r.log10_likelihood_ratio != null
                                  ? strength(h.r.log10_likelihood_ratio)
                                  : "no strength"}
                                {h.times > 1 ? ` · run ${h.times}×` : ""}
                              </span>
                              {pooled.length > 0 && (
                                <span className={v.gOnly}>
                                  pooled with{" "}
                                  {pooled
                                    .map((x) => `${x.account} (${x.file_id})`)
                                    .join(", ")}
                                </span>
                              )}
                            </div>
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {d.hidden > 0 && (
              <p className={v.blockFiles}>
                + {d.hidden} other account{d.hidden === 1 ? "" : "s"} in {d.kf},
                not compared
              </p>
            )}
          </div>
        </details>
      ))}
      <p className={v.gFoot}>
        Each square is one comparison, the latest if it was run more than once;
        a dash is not compared yet. Results are never combined: two matches do
        not make a third.
      </p>
    </div>
  );
}

/** A message-only module while the evidence-type filter leaves messages out: no counts. */
function MessagesExcluded({ onClear }: { onClear: () => void }) {
  return (
    <section className={v.panel} data-state="messages-excluded">
      <p className={m.muted}>This view reads messages; the type filter excludes them.</p>
      <button type="button" className={m.link} onClick={onClear}>
        Show every type
      </button>
    </section>
  );
}

const GONE = "This case is no longer available: it was deleted or its retention period ended.";

export function CaseView({ caseId }: { caseId: string }) {
  const [k, setK] = useState<CaseResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState({ name: "", description: "" });
  const [loc, setLoc] = useState<CaseLocation>({ tab: "overview", scope: EMPTY_SCOPE, params: {} });
  const [epoch, setEpoch] = useState(0);
  const [note, setNote] = useState("");
  const [coverageProblem, setCoverageProblem] = useState<Workspace["coverageProblem"]>(null);
  const pin = useRef<string | null>(null);
  const locRef = useRef(loc);
  locRef.current = loc;
  const tabRefs = useRef(new Map<CaseTab, HTMLButtonElement>());

  // The tab, scope and module keys from the hash (a reload keeps them), and again on Back/Forward.
  useEffect(() => {
    const read = () => setLoc(parseCaseHash(window.location.hash));
    read();
    window.addEventListener("popstate", read);
    return () => window.removeEventListener("popstate", read);
  }, []);

  /** Write a new location into the URL (push: a history entry; else replace) and the state. */
  const go = useCallback<Workspace["go"]>((to, push = false) => {
    const cur = locRef.current;
    const tab = to.tab ?? cur.tab;
    const scope = { ...cur.scope, ...to.scope };
    // A new exhibit or account scope makes a pinned module selection meaningless: drop those keys.
    const scopeMoved =
      !!to.scope &&
      (scope.fileIds.join() !== cur.scope.fileIds.join() || scope.accountRefs.join() !== cur.scope.accountRefs.join());
    const timeMoved =
      !!to.scope &&
      (scope.from !== cur.scope.from || scope.to !== cur.scope.to || scope.tz !== cur.scope.tz || scope.assumed !== cur.scope.assumed);
    // A selection made inside the old scope (a message, an edge, a window, a bucket or cell) is
    // dropped when the scope moves, unless the same change names it again.
    const drop = [...(scopeMoved ? ["m", "x", "edge", "sw", "ra", "rp", "wf"] : []), ...(timeMoved ? ["b", "cell"] : [])];
    const params: CaseParams =
      to.params ?? { ...Object.fromEntries(Object.entries(cur.params).filter(([key]) => !drop.includes(key))), ...to.merge };
    const next: CaseLocation = { tab, scope, params };
    locRef.current = next;
    const hash = caseHash(next);
    const url = `${window.location.pathname}${window.location.search}${hash}`;
    if (`${window.location.pathname}${window.location.search}${window.location.hash}` !== url) {
      if (push) window.history.pushState(null, "", url);
      else window.history.replaceState(null, "", url);
    }
    setLoc(next);
  }, []);

  const load = useCallback(
    () =>
      api
        .getCase(caseId)
        .then(setK)
        .catch((e: unknown) =>
          setError(
            e instanceof ApiError && e.status === 404
              ? GONE
              : "This case could not be opened. Is the Ryuzaki service running?",
          ),
        ),
    [caseId],
  );

  useEffect(() => {
    void load();
  }, [load]);

  const refresh = useCallback(async () => {
    pin.current = null;
    await load().catch(() => undefined);
    setEpoch((n) => n + 1);
  }, [load]);

  // The case manifest (every exhibit, message or not: RP01), read again whenever the case is.
  const [manifest, setManifest] = useState<CaseManifest | null>(null);
  const nFiles = k?.files.length ?? -1;
  useEffect(() => {
    if (nFiles < 0) return;
    let live = true;
    artifactsApi
      .manifest(caseId)
      // A body without a snapshot is not a manifest (an older or failing API): treat as none.
      .then((x) => live && setManifest((x as Partial<CaseManifest> | null)?.snapshot ? x : null))
      .catch(() => live && setManifest(null));
    return () => {
      live = false;
    };
  }, [caseId, epoch, nFiles]);

  const adder = useAddExhibit(caseId, refresh);
  // ER07: a review session limits the whole case to released material (enforced by the API).
  const review = useReviewSessions(caseId, epoch);
  const [planning, setPlanning] = useState(false);
  const onReview = useCallback(async () => {
    setPlanning(false);
    go({ scope: { fileIds: [], accountRefs: [], coverage: [] }, params: {} });
    await refresh();
  }, [go, refresh]);
  const accounts = useScopeAccounts(caseId, epoch, k?.files.length ?? 0);
  const records = useMemo(() => recordsByFile(accounts), [accounts]);
  const [sideOpen, setSideOpen] = useState(true);

  const onTabKey = (e: KeyboardEvent<HTMLButtonElement>) => {
    const i = TABS.findIndex(([t]) => t === loc.tab);
    const to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: TABS.length - 1 }[e.key];
    const next = to === undefined ? undefined : TABS[(to + TABS.length) % TABS.length]?.[0];
    if (!next) return;
    e.preventDefault();
    go({ tab: next }, true);
    tabRefs.current.get(next)?.focus();
  };

  const workspace = useMemo<Workspace | null>(
    () => (k ? { caseData: k, loc, go, pin, epoch, refresh, accounts, setNote, manifest, coverageProblem, setCoverageProblem } : null),
    [k, loc, go, epoch, refresh, accounts, manifest, coverageProblem],
  );
  const tab = loc.tab;

  const people = useMemo(() => (k ? buildPeople(k) : []), [k]);
  const comps = useMemo(() => k?.comparisons ?? [], [k]);
  const fileName = (id: string) =>
    k?.files.find((f) => f.file_id === id)?.filename ?? id;
  const label = (a: Acc) => `${a.file_id} · ${fileName(a.file_id)}`;
  const questions = useMemo(() => {
    const m = new Map<string, { q: Acc; rows: CaseComparison[] }>();
    for (const x of comps) {
      const key = akey(x.questioned);
      m.set(key, { q: x.questioned, rows: [...(m.get(key)?.rows ?? []), x] });
    }
    return [...m.values()];
  }, [comps]);

  if (error)
    return (
      <div className={s.root}>
        <SiteNav />
        <main className={c.main}>
          <p className={c.err} role="alert">
            {error}
          </p>
          {/* Full-site review: the error used to be a dead end, with no way to retry or leave. */}
          <p className={v.errActions}>
            {error !== GONE && (
              <button
                type="button"
                className={v.inlineLink}
                onClick={() => {
                  setError(null);
                  void load();
                }}
              >
                Try again
              </button>
            )}
            <Link href="/case">Back to cases</Link>
          </p>
        </main>
      </div>
    );
  if (!k)
    return (
      <div className={s.root}>
        <SiteNav />
        <main className={c.main}>
          <p className={c.sub}>Opening the case…</p>
        </main>
      </div>
    );

  const save = async () => {
    setK(
      await api.updateCase(caseId, {
        name: draft.name.trim() || k.name,
        description: draft.description.trim(),
      }),
    );
    setEditing(false);
  };
  const steps = [
    // Every exhibit (messages, images, records, video, files), as the Evidence tab and the scope
    // sidebar count them; the message files alone until the manifest has loaded.
    ["Exhibits", manifest?.exhibits.length ?? k.files.length],
    ["Linked accounts", k.links.length],
    ["Questions", questions.length],
    ["Comparisons", comps.length],
  ] as const;

  return (
    <div className={s.root}>
      <SiteNav />
      <main className={tab === "overview" ? c.main : `${c.main} ${m.wide}`}>
        <p className={v.crumb}>
          <Link href="/case">Cases</Link> / {k.name}
        </p>
        <div className={c.head}>
          {editing ? (
            <form
              className={v.editForm}
              onSubmit={(e) => {
                e.preventDefault();
                void save();
              }}
            >
              <input
                aria-label="Case name"
                value={draft.name}
                maxLength={200}
                onChange={(e) => setDraft({ ...draft, name: e.target.value })}
              />
              <input
                aria-label="Description"
                value={draft.description}
                maxLength={500}
                onChange={(e) =>
                  setDraft({ ...draft, description: e.target.value })
                }
              />
              <div className={c.formActions}>
                <button type="submit" className={c.primary}>
                  Save
                </button>
                <button
                  type="button"
                  className={c.ghost}
                  onClick={() => setEditing(false)}
                >
                  Cancel
                </button>
              </div>
            </form>
          ) : (
            <div>
              <h1>{k.name}</h1>
              <p className={c.sub}>
                {k.description || "No description."}{" "}
                {!review.active && (
                <button
                  type="button"
                  className={v.edit}
                  onClick={() => {
                    setDraft({
                      name: k.name,
                      description: k.description,
                    });
                    setEditing(true);
                  }}
                >
                  Edit
                </button>
                )}
              </p>
            </div>
          )}
          {!review.active && review.loaded && (
            <div className={v.headActions}>
              <button type="button" className={c.ghost} aria-expanded={planning} onClick={() => setPlanning((x) => !x)}>
                Review session
              </button>
              <Link
                href={`/?case=${caseId}`}
                className={`${c.primary} ${v.openBtn}`}
              >
                Compare in this case
              </Link>
            </div>
          )}
        </div>
        {review.active && <ReviewSessionBar caseId={caseId} session={review.active} onChange={onReview} />}
        {!review.active && planning && (
          <ReviewSessionPlan caseId={caseId} manifest={manifest} sessions={review.sessions} onStarted={onReview} onCancel={() => setPlanning(false)} />
        )}

        <ol className={v.steps} aria-label="Work done on this case">
          {steps.map(([name, n]) => (
            <li key={name} className={n > 0 ? v.done : undefined}>
              <b>{n}</b>
              <span>{name}</span>
            </li>
          ))}
        </ol>

        {workspace && <WorkspaceContext.Provider value={workspace}><CaseSearchBar /></WorkspaceContext.Provider>}

        <div className={v.tabs} role="tablist" aria-label="Case views">
          {TABS.map(([t, name]) => (
            <button
              key={t}
              ref={(el) => {
                if (el) tabRefs.current.set(t, el);
              }}
              type="button"
              role="tab"
              id={`tab-${t}`}
              aria-selected={tab === t}
              aria-controls={tab === t ? `tabpanel-${t}` : undefined}
              tabIndex={tab === t ? 0 : -1}
              className={v.tab}
              onClick={() => go({ tab: t }, true)}
              onKeyDown={onTabKey}
            >
              {name}
            </button>
          ))}
        </div>

        {tab !== "overview" && workspace && (
          <WorkspaceContext.Provider value={workspace}>
            <div className={sideOpen ? m.layout : `${m.layout} ${m.layoutClosed}`}>
              <ScopeSidebar add={review.active ? undefined : adder.control} sections={
                  <>
                    <SearchFacets />
                    <ReviewFacets />
                    <MentionFacets />
                    <FileCheckFacets />
                  </>
                } open={sideOpen} onToggle={() => setSideOpen((x) => !x)} />
              <div role="tabpanel" id={`tabpanel-${tab}`} aria-labelledby={`tab-${tab}`} className={v.tabPanel}>
              {adder.panel}
              <p className={m.live} role="status" aria-live="polite">
                {note}
              </p>
              {tab === "evidence" && <EvidencePanel />}
              {/* The Timeline reads every evidence type (RP11); the other modules read messages. */}
              {tab === "timeline" && <TimelinePanel />}
              {tab !== "evidence" && tab !== "timeline" && excludesMessages(loc.scope) ? (
                <MessagesExcluded onClear={() => go({ scope: { kinds: [] } })} />
              ) : (
                <>
                  {tab === "communications" && <CommunicationsPanel />}
                  {tab === "reuse" && <ReusePanel />}
                  {tab === "writing" && <WritingFeaturesPanel />}
                  {tab === "style" && <StyleChangePanel />}
                </>
              )}
              </div>
            </div>
          </WorkspaceContext.Provider>
        )}
        {tab === "overview" && (
        <div role="tabpanel" id="tabpanel-overview" aria-labelledby="tab-overview" className={v.tabPanel}>
        <section className={v.panel} aria-labelledby="map-h">
          <div className={v.panelHead}>
            <h2 id="map-h">Comparison map</h2>
          </div>
          <CaseMap k={k} comps={comps} />
        </section>

        <HypothesesPanel caseId={caseId} />
        <AcquisitionsPanel caseId={caseId} />
        <ObjectionsPanel caseId={caseId} loc={loc} go={go} />
        <FragilityPanel caseId={caseId} messageFiles={k.files.map((x) => x.file_id)} go={go} />
        <InvestigationPanel caseId={caseId} go={go} />
        <LeadReviewPanel caseId={caseId} loc={loc} go={go} />

        <div className={v.cols}>
          <section className={v.panel} aria-labelledby="q-h">
            <h2 id="q-h">Questions</h2>
            {!questions.length && (
              <p className={v.none}>
                No comparisons yet. Use “Compare in this case” to run one.
              </p>
            )}
            {questions.map(({ q, rows }) => (
              <div key={akey(q)} className={v.question}>
                <p className={v.qHead}>
                  <b>{q.account}</b>{" "}
                  <span className={v.panelNote}>{label(q)}</span>
                </p>
                <ul className={v.rows}>
                  {collapse(rows).map(({ r, times }) => (
                    <li key={r.job_id}>
                      <span className={`${v.badge} ${v[`b${r.decision}`]}`}>
                        {VERDICT[r.decision]}
                      </span>
                      <span>
                        vs <b>{r.known.map((x) => x.account).join(" + ")}</b>
                        {r.log10_likelihood_ratio != null && (
                          <span className={v.panelNote}>
                            {" "}
                            · {strength(r.log10_likelihood_ratio)}
                          </span>
                        )}
                      </span>
                      <span className={v.when}>
                        {times > 1 ? `run ${times} times · ` : ""}
                        {new Date(r.time).toLocaleDateString("en-GB", {
                          day: "numeric",
                          month: "short",
                        })}
                      </span>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </section>

          <section className={v.panel} aria-labelledby="p-h">
            <h2 id="p-h">People</h2>
            {!people.length && (
              <p className={v.none}>
                No people yet. People appear when you link accounts or use one
                as known writing.
              </p>
            )}
            <ul className={v.people}>
              {people.map((p) => (
                <li key={p.id}>
                  <b>{p.accounts[0]?.account}</b>
                  <span className={v.panelNote}>
                    {p.accounts.map(label).join(" · ")}
                  </span>
                  {p.accounts.length > 1 && (
                    <span className={v.panelNote}>
                      {p.accounts.length} accounts linked by you (
                      {p.basis.join(", ") || "basis not recorded"})
                    </span>
                  )}
                </li>
              ))}
            </ul>
          </section>
        </div>

        <section className={v.panel} aria-labelledby="e-h">
          <h2 id="e-h">Message files</h2>
          <ul className={v.files}>
            {k.files.map((f) => (
              <li key={f.file_id}>
                <span className={v.ex}>{f.file_id}</span>
                <b>{f.filename}</b>
                <span className={v.panelNote}>
                  {f.preview.speakers.length} accounts · {records?.get(f.file_id) ?? f.preview.n_messages}{" "}
                  messages
                </span>
              </li>
            ))}
            {!k.files.length && (
              <li className={v.none}>
                No files yet. Add them from “Compare in this case” or the
                Evidence tab.
              </li>
            )}
          </ul>
          {manifest && manifest.exhibits.length > k.files.length && (
            <p className={v.panelNote}>
              {manifest.exhibits.length - k.files.length} more exhibits (images, records, video and
              other files) are listed in the{" "}
              <button type="button" className={v.inlineLink} onClick={() => go({ tab: "evidence" }, true)}>
                Evidence tab
              </button>
              .
            </p>
          )}
        </section>
        <DependenciesPanel caseId={caseId} reloadKey={`${epoch}:${k.files.length}:${manifest?.snapshot.snapshot_id ?? ""}`} go={go} />
        <CorrelationPoolPanel caseId={caseId} />
        </div>
        )}
        <p className={v.panelNote}>
          Kept on this computer until{" "}
          {new Date(k.delete_after).toLocaleDateString("en-GB", {
            day: "numeric",
            month: "long",
            year: "numeric",
          })}
          . Full record and settings:{" "}
          <Link href={`/workspace?case=${caseId}`}>
            detailed case workspace
          </Link>
          .
        </p>
      </main>
    </div>
  );
}
