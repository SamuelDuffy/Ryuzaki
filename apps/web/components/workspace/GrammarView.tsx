"use client";

import { useEffect, useState } from "react";
import { errorText, grammarView, type GrammarView as GrammarViewData, type ViewRecord } from "@/lib/api/client";
import g from "./GrammarView.module.css";

/** I4 grammar view, technical email only (mount it only when the pair's register is
 *  `email_technical`). On demand: nothing is sent until the examiner asks. The tokens are the
 *  questioned account's POSNoise skeleton (content words replaced by part-of-speech marks), each
 *  tinted by LambdaG: blue leans toward the known writer's grammar, orange toward other writers'.
 *  Display only: never stored or logged. */
export type GrammarViewProps = {
  known: File;
  knownSpeaker: string;
  questioned: File;
  questionedSpeaker: string;
  /** The QUESTIONED file of a saved case: the viewing is then recorded in its history. */
  record?: ViewRecord;
};

type Sentence = GrammarViewData["sentences"][number];
type Token = Sentence["tokens"][number];
type State =
  | { kind: "idle" }
  | { kind: "loading" }
  | { kind: "error"; message: string }
  | { kind: "done"; data: GrammarViewData };

const MARKS: [string, string][] = [
  ["#", "noun"],
  ["§", "name"],
  ["Ø", "verb"],
  ["@", "adjective"],
  ["©", "adverb"],
  ["µ", "number"],
];

const REASONS: Record<NonNullable<GrammarViewData["reason"]>, string> = {
  too_few_known_messages: "Too few known messages for a grammar view (10 or more needed).",
  no_questioned_text: "The questioned messages have no text to read.",
  reference_too_small: "The known sample is larger than the reference model allows.",
};

/** Tint scale: the 95th percentile of |lambdaG|, so one extreme token does not wash out the rest. */
function scaleOf(tokens: Token[]): number {
  const abs = tokens.map((t) => Math.abs(t.lambdag)).sort((a, b) => a - b);
  if (abs.length === 0) return 1;
  return Math.max(abs[Math.floor(0.95 * (abs.length - 1))] ?? 0, 1e-6);
}

function tint(lambdag: number, scale: number): string {
  const a = Math.min(1, Math.abs(lambdag) / scale);
  if (a < 0.08) return "transparent";
  return lambdag > 0 ? `rgba(28, 95, 166, ${(0.6 * a).toFixed(3)})` : `rgba(214, 110, 30, ${(0.55 * a).toFixed(3)})`;
}

function signed(x: number, digits = 2): string {
  const v = Math.abs(x).toFixed(digits);
  if (x > 0) return `+${v}`;
  return x < 0 ? `−${v}` : v;
}

function TokenSpan({ t, scale }: { t: Token; scale: number }) {
  const shown = t.kind === "end" ? "¶" : t.text;
  return (
    <span
      className={t.kind === "end" ? `${g.tok} ${g.end}` : g.tok}
      style={{ background: tint(t.lambdag, scale) }}
      title={`${t.kind === "end" ? "end of sentence" : t.text}  λ ${signed(t.lambdag)}`}
    >
      {shown}
    </span>
  );
}

function Legend() {
  return (
    <div className={g.legend}>
      <span className={g.key}>
        <span className={`${g.swatch} ${g.swatchKnown}`} aria-hidden="true" />
        leans known writer
      </span>
      <span className={g.key}>
        <span className={`${g.swatch} ${g.swatchOther}`} aria-hidden="true" />
        leans other writers
      </span>
      <span className={g.marks}>
        {MARKS.map(([m, name]) => (
          <span key={m}>
            <b className={g.mark}>{m}</b> {name}
          </span>
        ))}
        <span>
          <b className={g.mark}>¶</b> sentence end
        </span>
      </span>
    </div>
  );
}

function Skeleton({ data }: { data: GrammarViewData }) {
  const tokens = data.sentences.flatMap((s) => s.tokens);
  const scale = scaleOf(tokens);
  const byMessage = new Map<number, Sentence[]>();
  for (const s of data.sentences) byMessage.set(s.message, [...(byMessage.get(s.message) ?? []), s]);
  return (
    <ol className={g.messages}>
      {[...byMessage.entries()].map(([m, sents]) => (
        <li key={m} className={g.message}>
          <span className={g.msgLabel}>Message {m}</span>
          <p className={g.text}>
            {sents.flatMap((s, si) =>
              s.tokens.map((t, ti) => <TokenSpan key={`${si}-${ti}`} t={t} scale={scale} />),
            )}
          </p>
        </li>
      ))}
    </ol>
  );
}

function Result({ data }: { data: GrammarViewData }) {
  if (data.status === "inconclusive") {
    return <p className={g.note}>{data.reason ? REASONS[data.reason] : "Inconclusive."}</p>;
  }
  const r = data.reference;
  return (
    <>
      <Legend />
      <Skeleton data={data} />
      <p className={g.meta}>
        <span className={g.num}>λG {signed(data.lambdag ?? 0, 1)}</span> uncalibrated, explains grammar only
        <span aria-hidden="true"> · </span>
        {data.n_questioned_used} of {data.n_questioned_messages} questioned messages
        <span aria-hidden="true"> · </span>
        reference {r.n_authors.toLocaleString("en-GB")} writers, model {r.sha256.slice(0, 8)}
      </p>
    </>
  );
}

export default function GrammarView({ known, knownSpeaker, questioned, questionedSpeaker, record }: GrammarViewProps) {
  const [state, setState] = useState<State>({ kind: "idle" });
  const [open, setOpen] = useState(false);
  const recordKey = record ? `${record.caseId}/${record.fileId}` : "";

  // A different pair is a different view: drop the old tokens.
  useEffect(() => {
    setState({ kind: "idle" });
    setOpen(false);
  }, [known, knownSpeaker, questioned, questionedSpeaker, recordKey]);

  function load() {
    setOpen(true);
    if (state.kind === "done" || state.kind === "loading") return;
    setState({ kind: "loading" });
    grammarView({ known, knownSpeaker, questioned, questionedSpeaker }, record).then(
      (data) => setState({ kind: "done", data }),
      (e: unknown) => setState({ kind: "error", message: errorText(e, "The grammar view failed.") }),
    );
  }

  return (
    <section className={g.panel} aria-label="Grammar view (email only)">
      <div className={g.head}>
        <h3 className={g.label}>Grammar view (email only)</h3>
        <button
          type="button"
          className={g.toggle}
          aria-expanded={open}
          onClick={() => (open ? setOpen(false) : load())}
        >
          {open ? "Hide" : "Show"}
        </button>
      </div>
      {open && state.kind === "loading" && <p className={g.note}>Reading the grammar…</p>}
      {open && state.kind === "error" && (
        <p className={g.error} role="alert">
          {state.message}
        </p>
      )}
      {open && state.kind === "done" && <Result data={state.data} />}
    </section>
  );
}
