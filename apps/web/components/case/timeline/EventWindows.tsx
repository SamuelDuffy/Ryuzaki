"use client";

// Event comparison: the examiner enters a wall time in the display zone and picks its UTC offset
// (two offsets in a repeated hour: the choice is required; none in a skipped hour), and a window
// length. The API answers with the adjacent before/after windows, their counts, the difference
// and, only where coverage is declared for both windows, per-covered-hour rates. The event is an
// annotation: no causal claim. Each window's count lists its records in the dated list.
import { useEffect, useState, type FormEvent } from "react";
import { api } from "@/lib/api/client";
import type { CaseEventWindowsResponse } from "@/lib/api/types";
import { durText, isoZ, offsetAt, offsetText, wallOffsets, zoneName } from "@/lib/caseScope";
import { moduleQuery, scopeSansCoverage, sentCoverage, shown, useLoad, useWorkspace } from "@/components/cases/workspace";
import { Button, DataTable, HelpTip, Panel, Timestamp, type Column } from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { LoadState, PartialNote, PolicyLabel } from "./states";
import s from "./timeline.module.css";

const UNITS: [string, number][] = [
  ["minutes", 60],
  ["hours", 3600],
  ["days", 86400],
];
const RATE: Record<string, string> = {
  compared: "declared, fully covered",
  coverage_not_declared: "not declared",
  incomplete_coverage: "incomplete coverage",
};
const rate = (x: number | null | undefined) => (x == null ? "" : x.toFixed(2));
const SIGN: Record<string, string> = { "1": "+", "-1": "−" };
const signed = (x: number | null | undefined) => (x == null ? "" : `${SIGN[String(Math.sign(x))] ?? ""}${Math.abs(x).toFixed(2)}`);
const unitOf = (dur: number) => (dur ? ([86400, 3600].find((x) => dur % x === 0) ?? 60) : 3600);

function splitEvent(ev: string | undefined): { wall: string; offset: string } {
  const x = /^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})(?::\d{2})?(Z|[+-]\d{2}:\d{2})$/.exec(ev ?? "");
  return x ? { wall: x[1] as string, offset: x[2] === "Z" ? "+00:00" : (x[2] as string) } : { wall: "", offset: "" };
}

type Win = CaseEventWindowsResponse["result"]["payload"]["windows"][number];
type Src = CaseEventWindowsResponse["result"]["payload"]["sources"][number];

export function EventWindows({ onWindow }: { onWindow: (startUtc: string, endUtc: string) => void }) {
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

  useEffect(() => {
    const x = splitEvent(ev);
    setWall(x.wall);
    setOffset(x.offset);
  }, [ev]);

  const offsets = wall ? wallOffsets(wall, tz).map(offsetText) : [];
  const ambiguous = offsets.length > 1;
  const skipped = !!wall && offsets.length === 0;
  useEffect(() => {
    if (!offsets.length) return;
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
  const list = (x: Win) => onWindow(isoZ(Date.parse(x.start_utc)), isoZ(Date.parse(x.end_utc)));

  const winCols: Column<Win>[] = [
    { id: "side", header: "Window", cell: (x) => (x.side === "before" ? "Before" : "After"), width: "70px" },
    {
      id: "local",
      header: p ? zoneName(p.timezone) : "Display zone",
      cell: (x) => (
        <>
          <Timestamp value={x.start_utc} zone={p?.timezone} /> – <Timestamp value={x.end_utc} zone={p?.timezone} />
        </>
      ),
    },
    {
      id: "n",
      header: "Records",
      align: "end",
      width: "80px",
      cell: (x) => (
        <button type="button" className={s.cellBtn} aria-label={`${x.count} records ${x.side} the event: list them`} onClick={() => list(x)}>
          {x.count}
        </button>
      ),
    },
    { id: "ea", header: "Explicit / assumed", align: "end", width: "130px", cell: (x) => `${x.n_explicit} / ${x.n_assumed}` },
  ];
  const srcCols: Column<Src>[] = [
    {
      id: "f",
      header: "Exhibit and coverage",
      cell: (x) => (
        <>
          <span className={s.mono}>{x.file_id}</span>
          <span className={s.sub} data-testid={`coverage-${x.file_id}`}>
            {RATE[x.rate_status] ?? x.rate_status}
          </span>
        </>
      ),
    },
    { id: "ba", header: "Before / after", align: "end", cell: (x) => `${x.before_count} / ${x.after_count}` },
    {
      id: "cov",
      header: "Covered",
      align: "end",
      cell: (x) => (x.before_covered_seconds == null ? "none declared" : `${durText(x.before_covered_seconds)} / ${durText(x.after_covered_seconds ?? 0)}`),
    },
    {
      id: "rate",
      header: "Per covered hour",
      align: "end",
      cell: (x) =>
        x.rate_status === "compared"
          ? `${rate(x.before_per_covered_hour)} → ${rate(x.after_per_covered_hour)} (${signed(x.rate_difference_per_covered_hour)})`
          : "no rates",
    },
  ];

  return (
    <Panel
      title="Event comparison"
      titleId="evc-h"
      data-testid="event-compare"
      flush
      meta={p && <PolicyLabel label={p.time_policy.label} />}
      help={
        <HelpTip title="Event comparison">
          Counts records in two adjacent windows before and after a time you enter, with its explicit UTC offset. A difference in counts does not show that
          the event caused it. Rates are given only where your declared coverage covers both windows completely.
        </HelpTip>
      }
    >
      <form className={s.form} onSubmit={submit} aria-label="Event and window">
        <label className={u.field}>
          Event ({zoneName(tz)})
          <input className={u.input} type="datetime-local" value={wall} onChange={(x) => setWall(x.target.value)} />
        </label>
        <label className={u.field}>
          UTC offset
          <select className={u.input} aria-label="UTC offset" value={offset} onChange={(x) => setOffset(x.target.value)} disabled={!offsets.length}>
            {(ambiguous || !offsets.length) && <option value="">{skipped ? "no such time" : "choose"}</option>}
            {offsets.map((o) => (
              <option key={o} value={o}>
                {o}
              </option>
            ))}
          </select>
        </label>
        <label className={u.field}>
          Each window
          <span className={s.inline}>
            <input className={`${u.input} ${s.short}`} type="number" min="1" step="any" value={amount} onChange={(x) => setAmount(x.target.value)} />
            <select className={u.input} aria-label="Window unit" value={unit} onChange={(x) => setUnit(Number(x.target.value))}>
              {UNITS.map(([name, sec]) => (
                <option key={name} value={sec}>
                  {name}
                </option>
              ))}
            </select>
          </span>
        </label>
        <Button type="submit" variant="primary" small>
          Compare
        </Button>
        {ambiguous && <span className={s.warnText}>Repeated hour in {zoneName(tz)}: the offset decides which instant.</span>}
        {problem && (
          <span className={s.alert} role="alert">
            {problem}
          </span>
        )}
      </form>
      {!key && <p className={s.note}>Enter an event time and a window length to compare the records before and after it.</p>}
      <LoadState state={state} what="event comparison" onRetry={retry} />
      {data && p && (
        <>
          <PartialNote sources={data.sources} />
          <DataTable caption="Windows before and after the event" hideCaption columns={winCols} rows={p.windows} rowKey={(x) => x.side} onOpen={list} />
          <p className={s.facts}>
            <span>
              Count difference (after − before): <b>{p.count_difference > 0 ? `+${p.count_difference}` : p.count_difference}</b>
            </span>
            <span>Each window {durText(p.duration_seconds)}</span>
            <span>
              Event <Timestamp value={p.event_utc} /> ({offsetText(offsetAt(p.timezone, Date.parse(p.event_utc)))} in {zoneName(p.timezone)})
            </span>
          </p>
          <DataTable caption="Per exhibit" hideCaption columns={srcCols} rows={p.sources} rowKey={(x) => x.file_id} />
          <p className={s.foot}>
            The event is an annotation you entered. A difference in counts does not show that the event caused it.
            {p.coverage_basis === "none_declared"
              ? " No export coverage is declared in the scope, so no rates are given."
              : " Coverage is your declaration in the scope, not something the export establishes. Rates are given only where it covers both windows completely."}
          </p>
        </>
      )}
    </Panel>
  );
}
