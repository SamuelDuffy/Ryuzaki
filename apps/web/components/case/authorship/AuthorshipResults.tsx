"use client";

// Analysis > Authorship: the comparisons run in this case. The comparison map (one grid per pair
// of files, the latest answer per account pair; results never chained or combined), the questions
// (each questioned account and its comparisons) and the people (accounts joined by your links or
// pooled as known writing). The modes (Compare, Cross-compare) sit above with their status and
// model availability; a comparison opens in the inspector with its report and a Compare rerun.
import { useMemo, useState } from "react";
import type { CaseComparison, CaseResponse } from "@/lib/api/types";
import { strength } from "@/components/workspace/WorkspaceReport";
import { useWorkspace } from "@/components/cases/workspace";
import v from "./authorship.module.css";
import { moduleById } from "@/lib/modules/registry";
import { ButtonLink, DataTable, Facts, HelpTip, Inspector, InspectorSection, Panel, StatusLabel, Timestamp, type Column } from "@/components/ui";
import { analysisModule, RunFacts, kit as k, modelGate, useComparisonModel } from "../analysis/kit";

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

type Mode = { id: "compare" | "cross-compare"; href: string; action: string };
type Row = { r: CaseComparison; times: number };

const accText = (a: Acc) => `${a.account} (${a.file_id})`;

export default function AuthorshipResults() {
  const def = analysisModule("authorship");
  const w = useWorkspace();
  const kase = w.caseData;
  const [model, retryModel] = useComparisonModel();
  const gate = modelGate(model);
  const people = useMemo(() => buildPeople(kase), [kase]);
  const comps = kase.comparisons;
  const rows = useMemo(() => {
    const byQ = new Map<string, CaseComparison[]>();
    for (const x of comps) byQ.set(akey(x.questioned), [...(byQ.get(akey(x.questioned)) ?? []), x]);
    return [...byQ.values()].flatMap((list) => collapse(list));
  }, [comps]);
  const [active, setActive] = useState<string | null>(null);
  const sel = rows.find((x) => x.r.job_id === active) ?? null;
  const fileName = (id: string) => kase.files.find((f) => f.file_id === id)?.filename ?? id;
  const base = `/case/${kase.case_id}`;
  const questioned = new Set(comps.map((x) => akey(x.questioned))).size;

  const modes: Mode[] = [
    { id: "compare", href: `${base}/compare`, action: "New comparison" },
    { id: "cross-compare", href: `${base}/cross-compare`, action: "Open Cross-compare" },
  ];
  const modeCols: Column<Mode>[] = [
    { id: "m", header: "Mode", cell: (m) => <b>{moduleById(m.id)?.label}</b>, width: "15%" },
    { id: "s", header: "Status", cell: (m) => <StatusLabel status={analysisModule(m.id).status.kind} />, width: "130px" },
    { id: "w", header: "What it does", cell: (m) => <span className={v.sub} title={moduleById(m.id)?.summary}>{moduleById(m.id)?.summary}</span> },
    {
      id: "a",
      header: <span className={k.small}>Open</span>,
      headerText: "Open",
      cell: (m) => (
        <ButtonLink href={m.href} small variant={m.id === "compare" ? "primary" : "secondary"} icon={m.id === "compare" ? "compare" : "matrix"}>
          {m.action}
        </ButtonLink>
      ),
      width: "190px",
    },
  ];
  const cols: Column<Row>[] = [
    {
      id: "q",
      header: "Questioned",
      cell: ({ r }) => (
        <>
          <b>{r.questioned.account}</b>
          <span className={v.sub}>
            {r.questioned.file_id} · {fileName(r.questioned.file_id)}
          </span>
        </>
      ),
      sortValue: ({ r }) => r.questioned.account,
    },
    {
      id: "k",
      header: "Known",
      cell: ({ r }) => (
        <>
          {r.known.map((x) => x.account).join(" + ")}
          <span className={v.sub}>{r.known.length > 1 ? "pooled: your assumption of one person" : `${r.known[0]?.file_id} · ${fileName(r.known[0]?.file_id ?? "")}`}</span>
        </>
      ),
      sortValue: ({ r }) => r.known.map((x) => x.account).join(" "),
    },
    {
      id: "d",
      header: "Answer",
      cell: ({ r }) => (
        <span className={v.answer} data-decision={r.decision}>
          {VERDICT[r.decision] ?? r.decision}
        </span>
      ),
      sortValue: ({ r }) => r.decision,
      width: "120px",
    },
    { id: "s", header: "Strength", cell: ({ r }) => (r.log10_likelihood_ratio != null ? strength(r.log10_likelihood_ratio) : "no strength"), width: "150px" },
    { id: "n", header: "Runs", cell: ({ times }) => times, align: "end", width: "64px" },
    { id: "t", header: "Latest", cell: ({ r }) => <Timestamp value={r.time} style="date" />, sortValue: ({ r }) => r.time, nowrap: true, width: "140px" },
  ];
  const personCols: Column<Person>[] = [
    { id: "p", header: "Person", cell: (p) => <b>{p.accounts[0]?.account}</b>, width: "22%" },
    { id: "a", header: "Accounts", cell: (p) => <span title={p.accounts.map(accText).join(", ")}>{p.accounts.map(accText).join(", ")}</span> },
    { id: "b", header: "Basis", cell: (p) => (p.accounts.length > 1 ? `linked by you: ${p.basis.join(", ") || "basis not recorded"}` : "known writing in a comparison"), width: "34%" },
  ];

  return (
    <div className={k.view} data-testid="authorship">
      <Panel
        title="Setup"
        titleId="au-setup-h"
        help={
          <HelpTip title="Authorship">
            Compare asks whether one questioned sample’s writing is consistent with a known writer, inside the deployed model’s validation population
            (outside it the answer is Inconclusive). Cross-compare is exploratory screening of many pairs; a screened pair goes to Compare as a draft for
            you to confirm. Results are never chained or combined.
          </HelpTip>
        }
        flush
      >
        <DataTable caption="Authorship modes" hideCaption columns={modeCols} rows={modes} rowKey={(m) => m.id} />
        <div className={k.body}>
          <RunFacts
            def={def}
            scope={
              <>
                Whole exhibits
                <small>Each comparison names its accounts; the case filters are not applied</small>
              </>
            }
            inputs={
              <>
                {comps.length} comparison{comps.length === 1 ? "" : "s"}
                <small>
                  {questioned} questioned account{questioned === 1 ? "" : "s"}
                </small>
              </>
            }
            run={comps.length ? { text: `${comps.length} run in this case`, tone: "ok" } : { text: "None run yet", tone: "muted" }}
            model={model}
            onModelRetry={retryModel}
          />
          {gate && model.state !== "loading" && <p className={v.gate}>New comparisons are unavailable: {gate}</p>}
        </div>
      </Panel>

      <Panel title="Comparisons" titleId="au-comp-h" meta={rows.length ? `${rows.length}` : undefined} flush>
        <DataTable
          caption="Comparisons run in this case"
          hideCaption
          columns={cols}
          rows={rows}
          rowKey={(x) => x.r.job_id}
          activeKey={active}
          onActiveChange={(id) => setActive(id)}
          onOpen={(x) => setActive(x.r.job_id)}
          rowLabel={(x) => `${x.r.questioned.account} against ${x.r.known.map((a) => a.account).join(" + ")}`}
          empty="No comparisons yet. Use New comparison to run one."
        />
      </Panel>

      <Panel title="Comparison map" titleId="map-h" flush>
        <CaseMap k={kase} comps={comps} />
      </Panel>

      <Panel title="People" titleId="p-h" meta={people.length ? `${people.length}` : undefined} flush>
        <DataTable
          caption="People: accounts linked by you or used as known writing"
          hideCaption
          columns={personCols}
          rows={people}
          rowKey={(p) => p.id}
          empty="No people yet. People appear when you link accounts or use one as known writing."
        />
      </Panel>

      {sel && (
        <Inspector title={`${sel.r.questioned.account} against ${sel.r.known.map((x) => x.account).join(" + ")}`} subtitle="Authorship · comparison" onClose={() => setActive(null)}>
          <InspectorSection title="Answer">
            <Facts
              items={[
                [
                  "Answer",
                  <span key="a" className={v.answer} data-decision={sel.r.decision}>
                    {VERDICT[sel.r.decision] ?? sel.r.decision}
                  </span>,
                ],
                ["Strength", sel.r.log10_likelihood_ratio != null ? strength(sel.r.log10_likelihood_ratio) : "no strength"],
                ["Runs", `${sel.times}${sel.times > 1 ? " (same accounts, same answer)" : ""}`],
                ["Latest", <Timestamp key="t" value={sel.r.time} />],
              ]}
            />
            <p className={k.sub}>The answer holds only inside the model’s validation population; the report names it. Comparisons are never combined.</p>
          </InspectorSection>
          <InspectorSection title="Samples">
            <Facts
              items={[
                ["Questioned", accText(sel.r.questioned)],
                ["Known", sel.r.known.map(accText).join(" + ")],
                ["Job", <span key="j" className={k.mono}>{sel.r.job_id}</span>],
              ]}
            />
          </InspectorSection>
          <div className={k.inspActions}>
            <ButtonLink
              small
              variant="primary"
              icon="reports"
              href={`/report/${encodeURIComponent(sel.r.job_id)}?case=${kase.case_id}&questioned=${sel.r.questioned.file_id}&known=${sel.r.known[0]?.file_id ?? ""}`}
            >
              Open report
            </ButtonLink>
            {sel.r.known.length === 1 && (
              <ButtonLink
                small
                icon="compare"
                href={`${base}/compare?q=${encodeURIComponent(`${sel.r.questioned.file_id}:${sel.r.questioned.account}`)}&k=${encodeURIComponent(`${sel.r.known[0]?.file_id}:${sel.r.known[0]?.account}`)}`}
              >
                Compare again
              </ButtonLink>
            )}
          </div>
        </Inspector>
      )}
    </div>
  );
}

