"use client";

// Event comparison: the examiner enters a wall time in the display zone and picks its UTC offset
// (two offsets in a repeated hour: the choice is required; none in a skipped hour), and a window
// length. The API answers with the adjacent before/after windows, their counts, the count
// difference and, only where coverage is declared for both windows, per-covered-hour rates. The
// event label is an annotation: no causal claim. Each window's count opens its records.
import { useEffect, useState, type FormEvent } from "react";
import { api } from "@/lib/api/client";
import type { CaseEventWindowsResponse } from "@/lib/api/types";
import { durText, fmtDateTime, isoZ, offsetAt, offsetText, wallOffsets, zoneName } from "@/lib/caseScope";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import { LoadNote, ModuleHead, PartialNote, PolicyTag } from "./ModuleParts";
import { moduleQuery, scopeSansCoverage, sentCoverage, shown, useLoad, useWorkspace } from "./workspace";

const UNITS: [string, number][] = [
  ["minutes", 60],
  ["hours", 3600],
  ["days", 86400],
];
/** Each exhibit's coverage status in words. */
const RATE: Record<string, string> = {
  compared: "declared, fully covered",
  coverage_not_declared: "not declared",
  incomplete_coverage: "incomplete coverage",
};
const rate = (x: number | null | undefined) => (x == null ? "" : x.toFixed(2));
const SIGN: Record<string, string> = { "1": "+", "-1": "−" };
const signed = (x: number | null | undefined) => (x == null ? "" : `${SIGN[String(Math.sign(x))] ?? ""}${Math.abs(x).toFixed(2)}`);

/** The largest unit that divides a window length (hours when none is set). */
const unitOf = (dur: number) => (dur ? ([86400, 3600].find((u) => dur % u === 0) ?? 60) : 3600);

/** "2026-03-01T07:42:00+01:00" -> its wall time "2026-03-01T07:42" and offset "+01:00". */
function splitEvent(ev: string | undefined): { wall: string; offset: string } {
  const x = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})(?::\d{2})?(Z|[+-]\d{2}:\d{2})$/.exec(ev ?? "");
  return x ? { wall: x[1] as string, offset: x[2] === "Z" ? "+00:00" : (x[2] as string) } : { wall: "", offset: "" };
}

export function EventCompare({ onWindow }: { onWindow: (startUtc: string, endUtc: string) => void }) {
  const w = useWorkspace();
  const { loc, go, caseData } = w;
  const tz = loc.scope.tz;
  const ev = loc.params.ev;
  const dur = Number(loc.params.dur ?? 0);
  const initial = splitEvent(ev);
  const [wall, setWall] = useState(initial.wall);
  const [offset, setOffset] = useState(initial.offset);
  const initialUnit = unitOf(dur);
  const [amount, setAmount] = useState(dur ? String(dur / initialUnit) : "1");
  const [unit, setUnit] = useState(initialUnit);
  const [problem, setProblem] = useState("");

  // A Back/Forward or reload restores the form from the URL.
  useEffect(() => {
    const s = splitEvent(ev);
    setWall(s.wall);
    setOffset(s.offset);
  }, [ev]);

  // The valid offsets of the wall time in the display zone (2 at a fall-back, 0 in a gap).
  const offsets = wall ? wallOffsets(wall, tz).map(offsetText) : [];
  const ambiguous = offsets.length > 1;
  const skipped = !!wall && offsets.length === 0;
  useEffect(() => {
    if (!offsets.length) return;
    // The offset restored from the URL stands; a newly typed repeated time needs a fresh choice.
    if (ev && `${wall}:00${offset}` === ev && offsets.includes(offset)) return;
    setOffset(ambiguous ? "" : (offsets[0] as string));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [wall, tz, offsets.join()]);

  const submit = (x: FormEvent) => {
    x.preventDefault();
    const n = Number(amount);
    if (!wall) return setProblem("Enter the event's date and time.");
    if (skipped) return setProblem(`This time does not exist in ${zoneName(tz)} (the clocks skipped it).`);
    if (!offset) return setProblem(`This time occurs twice in ${zoneName(tz)}: choose its UTC offset.`);
    if (!Number.isFinite(n) || n <= 0) return setProblem("Enter a window length above zero.");
    setProblem("");
    go({ merge: { ev: `${wall}:00${offset}`, dur: String(Math.round(n * unit)) } });
  };

  const key = ev && dur ? JSON.stringify([caseData.case_id, scopeSansCoverage(loc.scope), sentCoverage(loc.scope), ev, dur]) : null;
  const [state, retry] = useLoad<CaseEventWindowsResponse>(
    key,
    () => api.eventWindows(caseData.case_id, { ...moduleQuery(loc.scope, w.pin), event: ev ?? "", durationSeconds: dur }),
    "The event comparison could not be read.",
    { coverage: true },
  );
  const data = shown(state);
  const p = data?.result.payload;

  return (
    <section className={m.card} aria-labelledby="evc-h" data-testid="event-compare">
      <ModuleHead id="evc-h" title="Event comparison" meta={p && <PolicyTag label={p.time_policy.label} />} />
      <form className={m.form} onSubmit={submit} aria-label="Event and window">
        <label className={m.field}>
          <span>Event ({zoneName(tz)})</span>
          <input type="datetime-local" value={wall} onChange={(x) => setWall(x.target.value)} />
        </label>
        <label className={m.field}>
          <span>UTC offset</span>
          <select aria-label="UTC offset" value={offset} onChange={(x) => setOffset(x.target.value)} disabled={!offsets.length}>
            {(ambiguous || !offsets.length) && <option value="">{skipped ? "no such time" : "choose"}</option>}
            {offsets.map((o) => (
              <option key={o} value={o}>
                {o}
              </option>
            ))}
          </select>
        </label>
        <label className={m.field}>
          <span>Each window</span>
          <span className={m.inline}>
            <input className={m.short} type="number" min="1" step="any" value={amount} onChange={(x) => setAmount(x.target.value)} />
            <select aria-label="Window unit" value={unit} onChange={(x) => setUnit(Number(x.target.value))}>
              {UNITS.map(([name, s]) => (
                <option key={name} value={s}>
                  {name}
                </option>
              ))}
            </select>
          </span>
        </label>
        <button type="submit" className={e.action}>
          Compare
        </button>
        {ambiguous && <span className={m.warnNote}>Repeated hour in {zoneName(tz)}: the offset decides which instant.</span>}
        {problem && (
          <span className={e.warn} role="alert">
            {problem}
          </span>
        )}
      </form>

      {!key && <p className={m.muted}>Enter an event time and a window length to compare the records before and after it.</p>}
      <LoadNote state={state} what="event comparison" onRetry={retry} />
      {data && p && (
        <>
          <PartialNote sources={data.sources} />
          <div className={m.tableWrap}>
            <table className={m.table} aria-label="Windows before and after the event">
              <thead>
                <tr>
                  <th scope="col">Window</th>
                  <th scope="col">{zoneName(p.timezone)}</th>
                  <th scope="col">UTC</th>
                  <th scope="col" className={m.right}>
                    Records
                  </th>
                  <th scope="col" className={m.right}>
                    Explicit / assumed
                  </th>
                </tr>
              </thead>
              <tbody>
                {p.windows.map((x) => (
                  <tr key={x.side}>
                    <th scope="row">{x.side === "before" ? "Before" : "After"}</th>
                    <td className={m.nowrap}>
                      {fmtDateTime(x.start_utc, p.timezone)} – {fmtDateTime(x.end_utc, p.timezone)}
                    </td>
                    <td className={m.nowrap}>
                      {fmtDateTime(x.start_utc, "UTC")} – {fmtDateTime(x.end_utc, "UTC")}
                    </td>
                    <td className={m.right}>
                      <button
                        type="button"
                        className={m.link}
                        aria-label={`${x.count} records ${x.side} the event: list them`}
                        onClick={() => onWindow(isoZ(Date.parse(x.start_utc)), isoZ(Date.parse(x.end_utc)))}
                      >
                        {x.count}
                      </button>
                    </td>
                    <td className={m.num}>
                      {x.n_explicit} / {x.n_assumed}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className={m.facts}>
            <span>
              Count difference (after − before): <b>{p.count_difference > 0 ? `+${p.count_difference}` : p.count_difference}</b>
            </span>
            <span>Each window {durText(p.duration_seconds)}</span>
            <span>
              Event {fmtDateTime(p.event_utc, "UTC")} UTC ({offsetText(offsetAt(p.timezone, Date.parse(p.event_utc)))} in {zoneName(p.timezone)})
            </span>
          </p>
          <details className={m.fold} open={p.coverage_basis === "request_declared" || undefined}>
            <summary>Per exhibit and rates</summary>
            <div className={m.tableWrap}>
              <table className={`${m.table} ${m.wrapHead}`} aria-label="Per exhibit">
                <thead>
                  <tr>
                    <th scope="col">Exhibit and coverage</th>
                    <th scope="col" className={m.right}>
                      Before / after
                    </th>
                    <th scope="col" className={m.right}>
                      Covered
                    </th>
                    <th scope="col" className={m.right}>
                      Per covered hour
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {p.sources.map((s) => (
                    <tr key={s.file_id}>
                      <th scope="row">
                        {s.file_id}
                        <span className={m.rowSub} data-testid={`coverage-${s.file_id}`}>
                          {RATE[s.rate_status] ?? s.rate_status}
                        </span>
                      </th>
                      <td className={m.num}>
                        {s.before_count} / {s.after_count}
                      </td>
                      <td className={m.num} title={s.before_covered_seconds == null ? undefined : `${s.before_covered_seconds} s / ${s.after_covered_seconds ?? 0} s`}>
                        {s.before_covered_seconds == null
                          ? "—"
                          : `${durText(s.before_covered_seconds)} / ${durText(s.after_covered_seconds ?? 0)}`}
                      </td>
                      <td className={m.num}>
                        {s.rate_status === "compared"
                          ? `${rate(s.before_per_covered_hour)} → ${rate(s.after_per_covered_hour)} (${signed(s.rate_difference_per_covered_hour)})`
                          : "no rates"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
          <p className={m.foot}>
            The event is an annotation you entered. A difference in counts does not show that the event caused it.
            {p.coverage_basis === "none_declared"
              ? " No export coverage is declared in the scope, so no rates are given."
              : " Coverage is your declaration in the scope, not something the export establishes. Rates are given only where it covers both windows completely."}
          </p>
        </>
      )}
    </section>
  );
}
