"use client";

// One case: what it asks, how far the work has got, a map of questioned accounts and the people
// they were compared with, and the lists behind it. Lines only ever join a questioned account to a
// person it was compared with, labelled with the actual answer: results are never chained, and
// people are never joined to each other by a result.
import { useEffect, useMemo, useState, type ReactNode } from "react";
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

const PLATFORM: Record<string, string> = {
  discord: "Discord",
  telegram: "Telegram",
  whatsapp: "WhatsApp",
  slack: "Slack",
  email: "Email",
  mbox: "Email",
};

type Lane = {
  file: CaseResponse["files"][number];
  accounts: string[];
  more: number;
};

/** The case map: one column per evidence file (its platform), the accounts that matter in it,
 *  "same person" links between columns, and one curved line per comparison labelled with the
 *  answer. Lines only join a questioned account to the account it was compared with. */
function CaseMap({
  k,
  people,
  comps,
}: {
  k: CaseResponse;
  people: Person[];
  comps: CaseComparison[];
}) {
  // Latest answer per questioned account and known person (first known account draws the line).
  const latest = new Map<string, CaseComparison>();
  for (const x of comps)
    latest.set(`${akey(x.questioned)}|${akey(x.known[0])}`, x);
  const qSet = new Set(comps.map((x) => akey(x.questioned)));
  const involved = new Set<string>([...qSet]);
  for (const x of comps) x.known.forEach((a) => involved.add(akey(a)));
  for (const p of people) p.accounts.forEach((a) => involved.add(akey(a)));
  if (!involved.size)
    return (
      <p className={v.emptyMap}>
        Nothing to map yet: run a comparison from this case, or link accounts as
        one person.
      </p>
    );

  // Lanes: files holding a questioned account first, then by how many involved accounts they hold.
  const lanes: Lane[] = k.files
    .map((file) => {
      const all = file.preview.speakers.map((x) => x.speaker);
      const acc = all.filter((a) =>
        involved.has(akey({ file_id: file.file_id, account: a })),
      );
      acc.sort(
        (x, y) =>
          Number(qSet.has(akey({ file_id: file.file_id, account: y }))) -
          Number(qSet.has(akey({ file_id: file.file_id, account: x }))),
      );
      return { file, accounts: acc, more: all.length - acc.length };
    })
    .filter((l) => l.accounts.length)
    .sort((x, y) => {
      const qx = x.accounts.some((a) =>
        qSet.has(akey({ file_id: x.file.file_id, account: a })),
      );
      const qy = y.accounts.some((a) =>
        qSet.has(akey({ file_id: y.file.file_id, account: a })),
      );
      return Number(qy) - Number(qx) || y.accounts.length - x.accounts.length;
    });

  const colW = 400;
  const W = colW * lanes.length;
  const pillW = 140;
  const pillH = 40;
  const rowH = 104;
  const top = 74;
  const maxRows = Math.max(...lanes.map((l) => l.accounts.length));
  const H = top + maxRows * rowH + 6;
  const pos = new Map<string, { x: number; y: number; lane: number }>();
  lanes.forEach((l, i) =>
    l.accounts.forEach((a, j) =>
      pos.set(akey({ file_id: l.file.file_id, account: a }), {
        x: i * colW + colW / 2,
        y: top + j * rowH + pillH / 2,
        lane: i,
      }),
    ),
  );

  type Pt = { x: number; y: number };
  /** A curve between two pills: side to side across columns, or out and back within one. */
  const curve = (
    a: { x: number; y: number; lane: number },
    b: { x: number; y: number; lane: number },
  ) => {
    let p0: Pt, p1: Pt, p2: Pt, p3: Pt;
    if (a.lane === b.lane) {
      const x = a.x + pillW / 2;
      p0 = { x, y: a.y };
      p1 = { x: x + 80, y: a.y };
      p2 = { x: x + 80, y: b.y };
      p3 = { x, y: b.y };
    } else {
      const dir = b.x > a.x ? 1 : -1;
      const x1 = a.x + (dir * pillW) / 2;
      const x2 = b.x - (dir * pillW) / 2;
      const c = Math.abs(x2 - x1) / 2;
      p0 = { x: x1, y: a.y };
      p1 = { x: x1 + dir * c, y: a.y };
      p2 = { x: x2 - dir * c, y: b.y };
      p3 = { x: x2, y: b.y };
    }
    const at = (t: number): Pt => {
      const u = 1 - t;
      return {
        x:
          u * u * u * p0.x +
          3 * u * u * t * p1.x +
          3 * u * t * t * p2.x +
          t * t * t * p3.x,
        y:
          u * u * u * p0.y +
          3 * u * u * t * p1.y +
          3 * u * t * t * p2.y +
          t * t * t * p3.y,
      };
    };
    return {
      d: `M ${p0.x} ${p0.y} C ${p1.x} ${p1.y}, ${p2.x} ${p2.y}, ${p3.x} ${p3.y}`,
      at,
    };
  };
  // Labels sit on their own line; each slides along it until it is clear of the others.
  const placed: Pt[] = [];
  const place = (c: ReturnType<typeof curve>, w: number, h: number): Pt => {
    for (const t of [0.78, 0.62, 0.5, 0.38, 0.88, 0.26]) {
      const q = c.at(t);
      if (
        placed.every((o) => Math.abs(o.x - q.x) > w || Math.abs(o.y - q.y) > h)
      ) {
        placed.push(q);
        return q;
      }
    }
    const q = c.at(0.5);
    placed.push(q);
    return q;
  };

  const links: { a: string; b: string }[] = [];
  for (const p of people)
    for (const x of p.accounts.slice(1))
      links.push({ a: akey(p.accounts[0]), b: akey(x) });

  return (
    <div className={v.mapWrap}>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className={v.map}
        style={{ minWidth: Math.min(W, 900) }}
        role="img"
        aria-label="Map of the case's accounts by file, and the comparisons between them"
      >
        {lanes.map((l, i) => (
          <g key={l.file.file_id}>
            {i > 0 && (
              <line
                x1={i * colW}
                x2={i * colW}
                y1={8}
                y2={H - 8}
                className={v.laneRule}
              />
            )}
            <text
              x={i * colW + colW / 2}
              y={26}
              textAnchor="middle"
              className={v.laneTitle}
            >
              {PLATFORM[l.file.preview.format] ?? l.file.preview.format}
            </text>
            <text
              x={i * colW + colW / 2}
              y={44}
              textAnchor="middle"
              className={v.laneSub}
            >
              {l.file.file_id} · {l.file.filename}
            </text>
            {l.more > 0 && (
              <text
                x={i * colW + colW / 2}
                y={top + l.accounts.length * rowH - 22}
                textAnchor="middle"
                className={v.laneSub}
              >
                + {l.more} other account{l.more === 1 ? "" : "s"}
              </text>
            )}
          </g>
        ))}
        {links.map(({ a, b }) => {
          const pa = pos.get(a);
          const pb = pos.get(b);
          if (!pa || !pb) return null;
          const c = curve(pa, pb);
          const m = c.at(0.5);
          return (
            <g key={`${a}~${b}`}>
              <path d={c.d} className={v.sameLink} />
              <text
                x={m.x}
                y={m.y - 8}
                textAnchor="middle"
                className={v.sameLabel}
              >
                same person
              </text>
            </g>
          );
        })}
        {(() => {
          // Result tags sit just beside the account compared against, stacked when several
          // results arrive at the same account; each line runs into its own tag.
          const TAG_W = 118;
          const TAG_H = 32;
          const byTarget = new Map<string, CaseComparison[]>();
          for (const x of latest.values()) {
            const t = akey(x.known[0]);
            byTarget.set(t, [...(byTarget.get(t) ?? []), x]);
          }
          const out: ReactNode[] = [];
          for (const [t, list] of byTarget) {
            const pb = pos.get(t);
            if (!pb) continue;
            const sorted = [...list].sort(
              (p1, p2) =>
                (pos.get(akey(p1.questioned))?.y ?? 0) -
                (pos.get(akey(p2.questioned))?.y ?? 0),
            );
            sorted.forEach((x, i) => {
              const pa = pos.get(akey(x.questioned));
              if (!pa) return;
              const dir = pa.x < pb.x ? -1 : pa.x > pb.x ? 1 : 1;
              const cx = pb.x + dir * (pillW / 2 + 12 + TAG_W / 2);
              const cy = pb.y + (i - (sorted.length - 1) / 2) * (TAG_H + 6);
              const tagEdge = cx - dir * (TAG_W / 2);
              const fromX =
                pa.lane === pb.lane
                  ? pa.x + pillW / 2
                  : pa.x - dir * (pillW / 2);
              const span = Math.abs(tagEdge - fromX) / 2;
              const sx = pa.lane === pb.lane ? 1 : -dir;
              const d =
                pa.lane === pb.lane
                  ? `M ${fromX} ${pa.y} C ${fromX + 90} ${pa.y}, ${tagEdge + 90} ${cy}, ${tagEdge + TAG_W} ${cy}`
                  : `M ${fromX} ${pa.y} C ${fromX + sx * span} ${pa.y}, ${tagEdge - sx * span} ${cy}, ${tagEdge} ${cy}`;
              const sub =
                x.log10_likelihood_ratio != null
                  ? strength(x.log10_likelihood_ratio)
                  : "";
              out.push(
                <g key={`${akey(x.questioned)}|${t}`}>
                  <path d={d} className={`${v.edge} ${v[`e${x.decision}`]}`} />
                  <line
                    x1={cx - dir * (TAG_W / 2) + dir * TAG_W}
                    y1={cy}
                    x2={pb.x + dir * (pillW / 2)}
                    y2={pb.y}
                    className={`${v.stub} ${v[`e${x.decision}`]}`}
                  />
                  <g transform={`translate(${cx},${cy})`}>
                    <rect
                      x={-TAG_W / 2}
                      y={-TAG_H / 2}
                      width={TAG_W}
                      height={TAG_H}
                      rx={TAG_H / 2}
                      className={`${v.edgeTag} ${v[`t${x.decision}`]}`}
                    />
                    <text textAnchor="middle" y={-2} className={v.edgeWord}>
                      {VERDICT[x.decision]}
                    </text>
                    <text textAnchor="middle" y={11} className={v.edgeSub}>
                      {sub}
                    </text>
                  </g>
                </g>,
              );
            });
          }
          return out;
        })()}
        {lanes.map((l) =>
          l.accounts.map((a) => {
            const key = akey({ file_id: l.file.file_id, account: a });
            const p = pos.get(key)!;
            const q = qSet.has(key);
            return (
              <g
                key={key}
                transform={`translate(${p.x - pillW / 2},${p.y - pillH / 2})`}
              >
                <rect
                  width={pillW}
                  height={pillH}
                  rx={pillH / 2}
                  className={q ? v.pillQ : v.pillK}
                />
                <text
                  x={pillW / 2}
                  y={q ? 17 : 25}
                  textAnchor="middle"
                  className={v.pillName}
                >
                  {a.length > 18 ? `${a.slice(0, 17)}…` : a}
                </text>
                {q && (
                  <text
                    x={pillW / 2}
                    y={31}
                    textAnchor="middle"
                    className={v.pillTag}
                  >
                    questioned
                  </text>
                )}
              </g>
            );
          }),
        )}
      </svg>
      <div className={v.legend}>
        <span>
          <i className={`${v.lg} ${v.lgS}`} /> Supports
        </span>
        <span>
          <i className={`${v.lg} ${v.lgX}`} /> Inconsistent
        </span>
        <span>
          <i className={`${v.lg} ${v.lgN}`} /> Inconclusive
        </span>
        <span>
          <i className={`${v.lg} ${v.lgL}`} /> Same person (your link)
        </span>
        <span className={v.legendNote}>
          Each line is one comparison. Results are never combined: two matches
          do not make a third.
        </span>
      </div>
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
          </div>
          <CaseMap k={k} people={people} comps={comps} />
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
