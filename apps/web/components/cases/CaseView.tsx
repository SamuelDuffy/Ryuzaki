"use client";

// One case: what it asks, how far the work has got, a map of questioned accounts and the people
// they were compared with, and the lists behind it. Lines only ever join a questioned account to a
// person it was compared with, labelled with the actual answer: results are never chained, and
// people are never joined to each other by a result.
import { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { clientFor } from "@/lib/mode";
import type { CaseComparison, CaseResponse } from "@/lib/api/types";
import { SiteNav } from "@/components/site/SiteNav";
import { strength } from "@/components/workspace/WorkspaceReport";
import s from "@/components/workspace/workspace.module.css";
import c from "./cases.module.css";
import v from "./caseView.module.css";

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
  for (const l of k.links) {
    add(l.a);
    add(l.b);
    const ra = find(akey(l.a));
    const rb = find(akey(l.b));
    if (ra !== rb) parent.set(ra, rb);
  }
  for (const l of k.links) {
    const r = find(akey(l.a));
    if (!basis.has(r)) basis.set(r, new Set());
    basis
      .get(r)!
      .add(l.basis ? (BASIS[l.basis] ?? l.basis) : "basis not recorded");
  }
  for (const cmp of k.comparisons ?? []) {
    cmp.known.forEach(add);
    // Accounts pooled into one known side were asserted to be one person for that comparison.
    for (const x of cmp.known.slice(1)) {
      const ra = find(akey(cmp.known[0]));
      const rb = find(akey(x));
      if (ra !== rb) parent.set(ra, rb);
      if (!basis.has(rb)) basis.set(rb, new Set());
      basis.get(rb)!.add("pooled in a comparison");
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

function CaseMap({
  people,
  comps,
  label,
}: {
  people: Person[];
  comps: CaseComparison[];
  label: (a: Acc) => string;
}) {
  const questioned = [
    ...new Map(comps.map((x) => [akey(x.questioned), x.questioned])).values(),
  ];
  const personOf = (a: Acc) =>
    people.find((p) => p.accounts.some((x) => akey(x) === akey(a)));
  // Latest result per questioned account and person.
  const edges = new Map<string, { q: Acc; p: Person; cmp: CaseComparison }>();
  for (const x of comps) {
    const p = personOf(x.known[0]);
    if (p)
      edges.set(`${akey(x.questioned)}|${p.id}`, {
        q: x.questioned,
        p,
        cmp: x,
      });
  }
  const W = 880;
  const rowH = 120;
  const n = Math.max(questioned.length, Math.ceil(people.length / 2), 1);
  const H = n * rowH + 70;
  const top = 40;
  const qPos = new Map(
    questioned.map((q, i) => [
      akey(q),
      { x: W / 2, y: top + (i + 0.5) * rowH },
    ]),
  );
  // Each person sits beside the questioned account it was first compared with; left side first.
  const anchor = (p: Person) => {
    const e = [...edges.values()].find((x) => x.p.id === p.id);
    return e ? qPos.get(akey(e.q))!.y : H;
  };
  const sorted = [...people].sort((a, b) => anchor(a) - anchor(b));
  const used = { left: [] as number[], right: [] as number[] };
  const pPos = new Map<string, { x: number; y: number }>();
  for (const p of sorted) {
    const want = anchor(p) === H ? top + rowH * 0.5 : anchor(p);
    const side = used.left.length <= used.right.length ? "left" : "right";
    const taken = used[side];
    let y = want;
    while (taken.some((t) => Math.abs(t - y) < rowH * 0.9)) y += rowH * 0.9;
    taken.push(y);
    pPos.set(p.id, { x: side === "left" ? 150 : W - 150, y });
  }
  const Hh = Math.max(H, ...[...pPos.values()].map((x) => x.y + 70));
  const compared = new Set([...edges.values()].map((e) => e.p.id));
  if (!questioned.length && !people.length)
    return (
      <p className={v.emptyMap}>
        Nothing to map yet: link accounts as people, or run a comparison from
        this case.
      </p>
    );
  return (
    <div className={v.mapWrap}>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className={v.map}
        role="img"
        aria-label="Map of questioned accounts and the people they were compared with"
      >
        {[...edges.values()].map(({ q, p, cmp }) => {
          const a = qPos.get(akey(q))!;
          const b = pPos.get(p.id)!;
          const mx = b.x + (a.x - b.x) * 0.36;
          const my = b.y + (a.y - b.y) * 0.36;
          const word = VERDICT[cmp.decision];
          return (
            <g key={`${akey(q)}|${p.id}`}>
              <line
                x1={a.x}
                y1={a.y}
                x2={b.x}
                y2={b.y}
                className={`${v.edge} ${v[`e${cmp.decision}`]}`}
              />
              <g transform={`translate(${mx},${my})`}>
                <rect
                  x={-58}
                  y={-15}
                  width={116}
                  height={30}
                  rx={15}
                  className={`${v.edgeTag} ${v[`t${cmp.decision}`]}`}
                />
                <text textAnchor="middle" y={-1} className={v.edgeWord}>
                  {word}
                </text>
                <text textAnchor="middle" y={11} className={v.edgeSub}>
                  {cmp.log10_likelihood_ratio != null
                    ? strength(cmp.log10_likelihood_ratio)
                    : ""}
                </text>
              </g>
            </g>
          );
        })}
        {people.map((p) => {
          const b = pPos.get(p.id)!;
          const r = 30 + Math.min(p.accounts.length - 1, 3) * 5;
          return (
            <g
              key={p.id}
              transform={`translate(${b.x},${b.y})`}
              className={compared.has(p.id) ? undefined : v.faded}
            >
              <circle r={r} className={v.person} />
              <text textAnchor="middle" y={5} className={v.personName}>
                {p.accounts[0].account.slice(0, 12)}
              </text>
              <text textAnchor="middle" y={r + 16} className={v.nodeSub}>
                {p.accounts.length > 1
                  ? `${p.accounts.length} linked accounts`
                  : label(p.accounts[0])}
              </text>
              {!compared.has(p.id) && (
                <text textAnchor="middle" y={r + 30} className={v.nodeSub}>
                  not compared
                </text>
              )}
            </g>
          );
        })}
        {questioned.map((q) => {
          const a = qPos.get(akey(q))!;
          return (
            <g key={akey(q)} transform={`translate(${a.x},${a.y})`}>
              <rect
                x={-26}
                y={-26}
                width={52}
                height={52}
                transform="rotate(45)"
                rx={6}
                className={v.questioned}
              />
              <text textAnchor="middle" y={5} className={v.qName}>
                ?
              </text>
              <text textAnchor="middle" y={56} className={v.qLabel}>
                {q.account}
              </text>
              <text textAnchor="middle" y={71} className={v.nodeSub}>
                questioned · {label(q)}
              </text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}

export function CaseView({ caseId }: { caseId: string }) {
  const [k, setK] = useState<CaseResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState({ name: "", description: "" });

  useEffect(() => {
    clientFor("live")
      .getCase(caseId)
      .then(setK)
      .catch(() =>
        setError(
          "This case could not be opened. Is the Ryuzaki service running?",
        ),
      );
  }, [caseId]);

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
          <p className={c.err}>{error}</p>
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
      await clientFor("live").updateCase(caseId, {
        name: draft.name.trim() || k.name,
        description: draft.description.trim(),
      }),
    );
    setEditing(false);
  };
  const steps = [
    ["Files", k.files.length],
    ["Linked accounts", k.links.length],
    ["Questions", questions.length],
    ["Comparisons", comps.length],
  ] as const;

  return (
    <div className={s.root}>
      <SiteNav />
      <main className={c.main}>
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
                <button
                  type="button"
                  className={v.edit}
                  onClick={() => {
                    setDraft({
                      name: k.name,
                      description: k.description ?? "",
                    });
                    setEditing(true);
                  }}
                >
                  Edit
                </button>
              </p>
            </div>
          )}
          <Link
            href={`/?case=${caseId}`}
            className={`${c.primary} ${v.openBtn}`}
          >
            Compare in this case
          </Link>
        </div>

        <ol className={v.steps} aria-label="Work done on this case">
          {steps.map(([name, n]) => (
            <li key={name} className={n > 0 ? v.done : undefined}>
              <b>{n}</b>
              <span>{name}</span>
            </li>
          ))}
        </ol>

        <section className={v.panel} aria-labelledby="map-h">
          <div className={v.panelHead}>
            <h2 id="map-h">Map</h2>
            <span className={v.panelNote}>
              Lines join a questioned account to a person it was compared with,
              labelled with the answer. Results are never combined: two matches
              do not make a third.
            </span>
          </div>
          <CaseMap people={people} comps={comps} label={label} />
        </section>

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
                  <b>{p.accounts[0].account}</b>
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
          <h2 id="e-h">Evidence</h2>
          <ul className={v.files}>
            {k.files.map((f) => (
              <li key={f.file_id}>
                <span className={v.ex}>{f.file_id}</span>
                <b>{f.filename}</b>
                <span className={v.panelNote}>
                  {f.preview.speakers.length} accounts · {f.preview.n_messages}{" "}
                  messages
                </span>
              </li>
            ))}
            {!k.files.length && (
              <li className={v.none}>
                No files yet. Add them from “Compare in this case”.
              </li>
            )}
          </ul>
        </section>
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
