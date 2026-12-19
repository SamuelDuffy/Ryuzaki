"use client";

// Declared export coverage, in the scope sidebar: the examiner's statement of when each exhibit's
// export was recording, as half-open intervals [start, end) per exhibit. The export does not
// establish it and nothing infers it. The declarations live in the URL scope (`cov`) and go with
// the heatmap, event and latency requests (covered hours, rates, coverage gaps). A bound is a
// wall time with an explicit UTC offset, filled in from the display zone when that zone gives it
// one offset; it is stored and shown in UTC.
import { useEffect, useState, type FormEvent } from "react";
import { COVERAGE_MAX, durText, fmtDateTime, isoZ, offsetText, wallOffsets, zoneName } from "@/lib/caseScope";
import v from "./caseView.module.css";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import { sentCoverage, useWorkspace } from "./workspace";

const OFFSET = /^([+-])(\d{2}):(\d{2})$/;
const validOffset = (o: string) => {
  const x = OFFSET.exec(o);
  return !!x && Number(x[2]) <= 14 && Number(x[3]) < 60;
};

type Decl = { raw: string; fileId: string; start: string; end: string };
const parse = (raw: string): Decl => {
  const [fileId = "", start = "", end = ""] = raw.split("/");
  return { raw, fileId, start, end };
};

/** One bound: a wall time and its offset. The offset follows the display zone until the examiner
 *  types one; a repeated hour leaves it empty (a choice is needed), a skipped one too. */
function useBound(tz: string) {
  const [wall, setWall] = useState("");
  const [offset, setOffsetRaw] = useState("");
  const [typed, setTyped] = useState(false);
  const offs = wall ? wallOffsets(wall, tz).map(offsetText) : [];
  let note = "";
  if (wall && !typed && offs.length > 1) note = `Repeated hour in ${zoneName(tz)}: enter ${offs.join(" or ")}.`;
  if (wall && !typed && !offs.length) note = `Not a time in ${zoneName(tz)}: enter an offset.`;
  useEffect(() => {
    if (typed || !wall) return;
    setOffsetRaw(offs.length === 1 ? (offs[0] as string) : "");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wall, tz, typed, offs.join()]);
  const setOffset = (o: string) => {
    setTyped(true);
    setOffsetRaw(o.trim());
  };
  const instant = wall && validOffset(offset) ? Date.parse(`${wall}:00${offset}`) : NaN;
  const reset = () => {
    setWall("");
    setOffsetRaw("");
    setTyped(false);
  };
  return { wall, setWall, offset, setOffset, note, instant, reset };
}

function Bound({ label, b, tz }: { label: string; b: ReturnType<typeof useBound>; tz: string }) {
  return (
    <div className={m.covBound}>
      <label className={m.field}>
        <span>
          {label} ({zoneName(tz)})
        </span>
        <input type="datetime-local" value={b.wall} onChange={(x) => b.setWall(x.target.value)} />
      </label>
      <label className={`${m.field} ${m.covOffset}`}>
        <span aria-hidden>UTC offset</span>
        <input
          aria-label={`${label} UTC offset`}
          value={b.offset}
          onChange={(x) => b.setOffset(x.target.value)}
          placeholder="+00:00"
          spellCheck={false}
          autoComplete="off"
        />
      </label>
      {b.note && <span className={`${m.warnNote} ${m.covSpan}`}>{b.note}</span>}
    </div>
  );
}

export function CoverageDeclarations() {
  const { caseData, loc, go, coverageProblem } = useWorkspace();
  const scope = loc.scope;
  const tz = scope.tz;
  const inScope = scope.fileIds.length ? caseData.files.filter((f) => scope.fileIds.includes(f.file_id)) : caseData.files;
  const [fileId, setFileId] = useState("");
  const start = useBound(tz);
  const end = useBound(tz);
  const [problem, setProblem] = useState("");
  const [adding, setAdding] = useState(false);
  const exhibit = inScope.some((f) => f.file_id === fileId) ? fileId : (inScope[0]?.file_id ?? "");

  const decls = scope.coverage.map(parse);
  const sent = sentCoverage(scope);
  const refused = coverageProblem && coverageProblem.coverage === sent.join() && sent.length ? coverageProblem.message : "";
  const groups = [...new Set(decls.map((d) => d.fileId))].sort((a, b) => Number(a.slice(1)) - Number(b.slice(1))).map((id) => ({
    id,
    file: caseData.files.find((f) => f.file_id === id),
    rows: decls.filter((d) => d.fileId === id),
  }));

  const set = (coverage: string[]) => go({ scope: { coverage: [...new Set(coverage)].sort() } });

  const submit = (x: FormEvent) => {
    x.preventDefault();
    if (!exhibit) return setProblem("Choose an exhibit in the scope.");
    for (const [name, b] of [
      ["start", start],
      ["end", end],
    ] as const) {
      if (!b.wall) return setProblem(`Enter the ${name}.`);
      if (!validOffset(b.offset)) return setProblem(`Enter the ${name}'s UTC offset, as +HH:MM or -HH:MM.`);
      if (Number.isNaN(b.instant)) return setProblem(`The ${name} is not a valid time.`);
    }
    if (start.instant >= end.instant) return setProblem("The start must be before the end.");
    const item = `${exhibit}/${isoZ(start.instant)}/${isoZ(end.instant)}`;
    if (scope.coverage.includes(item)) return setProblem("This declaration is already listed.");
    if (scope.coverage.length >= COVERAGE_MAX) return setProblem(`At most ${COVERAGE_MAX} declarations.`);
    setProblem("");
    set([...scope.coverage, item]);
    start.reset();
    end.reset();
  };

  const preview =
    !Number.isNaN(start.instant) && !Number.isNaN(end.instant) && start.instant < end.instant
      ? `${fmtDateTime(start.instant, "UTC")} – ${fmtDateTime(end.instant, "UTC")} UTC`
      : "";

  return (
    <section className={m.sideSec} role="group" aria-label="Declared coverage" data-testid="coverage-declarations">
      <div className={m.listHead}>
        <span>Declared coverage</span>
        <span className={m.listCount}>{decls.length || "none"}</span>
      </div>
      <p className={m.foot}>
        Your declaration of when each export was recording. The export does not establish it. The timeline uses it for covered hours,
        event rates and latency gaps.
      </p>

      {groups.map(({ id, file, rows }) => {
        const out = !file || !inScope.some((f) => f.file_id === id);
        return (
          <div key={id} className={m.group}>
            <p className={m.groupHead}>
              <span className={v.ex}>{id}</span> <span className={m.rowName}>{file?.filename ?? "not in this case"}</span>
            </p>
            <table className={m.covTable} aria-label={`Declared coverage of ${id}`}>
              <thead className={m.srOnly}>
                <tr>
                  <th scope="col">Interval in UTC, start included, end excluded</th>
                  <th scope="col">Remove</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((d) => {
                  const a = Date.parse(d.start);
                  const z = Date.parse(d.end);
                  const ok = !Number.isNaN(a) && !Number.isNaN(z);
                  return (
                    <tr key={d.raw} data-coverage={d.raw}>
                      <td>
                        <span className={m.covWhen}>{ok ? `${fmtDateTime(a, "UTC")} –` : `${d.start} –`}</span>
                        <span className={m.covWhen}>{ok ? `${fmtDateTime(z, "UTC")} UTC` : d.end}</span>
                        <span className={m.rowSub}>
                          {ok && z > a ? durText((z - a) / 1000) : "check the bounds"}
                          {out && file ? " · exhibit not in the scope: not sent" : ""}
                          {ok && tz !== "UTC" ? ` · ${fmtDateTime(a, tz)} – ${fmtDateTime(z, tz)} ${zoneName(tz)}` : ""}
                        </span>
                      </td>
                      <td className={m.right}>
                        <button
                          type="button"
                          className={m.link}
                          onClick={() => set(scope.coverage.filter((c) => c !== d.raw))}
                          aria-label={`Remove ${id} coverage from ${d.start} to ${d.end}`}
                        >
                          Remove
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        );
      })}
      {refused && (
        <span className={e.warn} role="alert" data-testid="coverage-refused">
          The service refused these declarations: {refused}
        </span>
      )}

      {adding ? (
        <form className={m.covForm} onSubmit={submit} aria-label="Declare coverage" noValidate>
          <label className={m.field}>
            <span>Exhibit</span>
            <select value={exhibit} onChange={(x) => setFileId(x.target.value)}>
              {inScope.map((f) => (
                <option key={f.file_id} value={f.file_id}>
                  {f.file_id} · {f.filename}
                </option>
              ))}
            </select>
          </label>
          <Bound label="From" b={start} tz={tz} />
          <Bound label="To" b={end} tz={tz} />
          <span className={m.rowSub}>{preview ? `From (included) to (excluded): ${preview}` : "From is included, To is excluded."}</span>
          {problem && (
            <span className={e.warn} role="alert">
              {problem}
            </span>
          )}
          <span className={m.inline}>
            <button type="submit" className={e.action}>
              Declare
            </button>
            <button
              type="button"
              className={m.link}
              onClick={() => {
                setAdding(false);
                setProblem("");
              }}
            >
              Cancel
            </button>
          </span>
        </form>
      ) : (
        <button type="button" className={m.link} onClick={() => setAdding(true)} disabled={!inScope.length}>
          Declare coverage
        </button>
      )}
    </section>
  );
}
