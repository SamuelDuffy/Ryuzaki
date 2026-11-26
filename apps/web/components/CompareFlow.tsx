"use client";

import { useRouter } from "next/navigation";
import { useEffect, useId, useRef, useState } from "react";
import { REPORT_STATES, TERMINAL_STATES, errorText } from "@/lib/api/client";
import { WRITING_REGISTERS, type JobStatus, type ParsePreviewResponse, type WritingRegister } from "@/lib/api/types";
import { DEMO_EXAMPLES } from "@/lib/demo/fixtures";
import { basePath, clientFor, type Mode } from "@/lib/mode";
import { EMPTY_PANEL, inputProblem, panelFile, type PanelValue } from "@/lib/parse";
import { InputPanel } from "./InputPanel";

type Previews = { a: ParsePreviewResponse; b: ParsePreviewResponse };

/** The speaker to submit: the only one, or the user's explicit choice when there are several. */
function chosenSpeaker(preview: ParsePreviewResponse, choice: string | null): string | null {
  if (preview.speakers.length === 1) return preview.speakers[0].speaker;
  return preview.speakers.some((s) => s.speaker === choice) ? choice : null;
}

function counts(record: Record<string, number>): string {
  const list = Object.entries(record);
  return list.length === 0 ? "none reported" : list.map(([k, v]) => `${k}: ${v}`).join(", ");
}

function SpeakerChoice({
  slot,
  preview,
  value,
  onChange,
}: {
  slot: "A" | "B";
  preview: ParsePreviewResponse;
  value: string | null;
  onChange: (speaker: string | null) => void;
}) {
  const id = useId();
  const single = preview.speakers.length === 1 ? preview.speakers[0] : null;
  return (
    <section className="card" aria-label={`Collection ${slot} speakers`}>
      <h3>Collection {slot}</h3>
      <dl className="facts">
        <dt>Format</dt>
        <dd>{preview.format.toUpperCase()}</dd>
        <dt>Eligible messages (all speakers)</dt>
        <dd>{preview.n_messages}</dd>
        <dt>Unparsed lines</dt>
        <dd>{preview.n_unparsed_lines}</dd>
        <dt>Excluded</dt>
        <dd>{counts(preview.excluded_reason_counts)}</dd>
        <dt>Parser</dt>
        <dd>{preview.parser_version}</dd>
      </dl>
      {single ? (
        <p className="hint">
          Single speaker &quot;{single.speaker}&quot; ({single.n_messages} eligible messages, {single.n_tokens} tokens).
        </p>
      ) : (
        <>
          <label htmlFor={`${id}-speaker`}>Speaker to compare in collection {slot} (required)</label>
          <select
            id={`${id}-speaker`}
            value={value ?? ""}
            onChange={(e) => onChange(e.target.value || null)}
            aria-required="true"
          >
            <option value="">Select one speaker…</option>
            {preview.speakers.map((s) => (
              <option key={s.speaker} value={s.speaker}>
                {s.speaker} ({s.n_messages} eligible messages, {s.n_tokens} tokens)
              </option>
            ))}
          </select>
          <p className="hint">Only the selected speaker&apos;s messages are used; other participants are excluded.</p>
        </>
      )}
      {preview.warnings.length > 0 && (
        <ul className="warnings">
          {preview.warnings.map((w) => (
            <li key={w}>
              <span aria-hidden="true">⚠ </span>
              {w}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function CompareFlow({ mode }: { mode: Mode }) {
  const router = useRouter();
  const client = clientFor(mode);
  const [step, setStep] = useState<"input" | "speakers" | "running">("input");
  const [a, setA] = useState<PanelValue>(EMPTY_PANEL);
  const [b, setB] = useState<PanelValue>(EMPTY_PANEL);
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [previews, setPreviews] = useState<Previews | null>(null);
  const [choiceA, setChoiceA] = useState<string | null>(null);
  const [choiceB, setChoiceB] = useState<string | null>(null);
  const [genre, setGenre] = useState<WritingRegister | "">("");
  const [caseRef, setCaseRef] = useState("");
  const [examiner, setExaminer] = useState("");
  const [job, setJob] = useState<JobStatus | null>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);

  useEffect(() => headingRef.current?.focus(), [step]);

  const missing: string[] = [];
  if (inputProblem(a)) missing.push("Collection A needs input.");
  if (inputProblem(b)) missing.push("Collection B needs input.");
  if (!consent) missing.push("Confirm you have permission to process both collections.");

  const speakerA = previews && chosenSpeaker(previews.a, choiceA);
  const speakerB = previews && chosenSpeaker(previews.b, choiceB);

  function reset() {
    setA(EMPTY_PANEL);
    setB(EMPTY_PANEL);
    setConsent(false);
    setPreviews(null);
    setChoiceA(null);
    setChoiceB(null);
    setGenre("");
    setCaseRef("");
    setExaminer("");
    setJob(null);
    setError(null);
    setStep("input");
  }

  async function runPreview() {
    setBusy(true);
    setError(null);
    try {
      const [pa, pb] = await Promise.all([
        client.parsePreview(panelFile("A", a)),
        client.parsePreview(panelFile("B", b)),
      ]);
      setPreviews({ a: pa, b: pb });
      setChoiceA(null);
      setChoiceB(null);
      setStep("speakers");
    } catch (e) {
      setError(errorText(e, "Unexpected error. Please try again."));
    } finally {
      setBusy(false);
    }
  }

  async function startComparison() {
    if (!speakerA || !speakerB) return;
    setBusy(true);
    setError(null);
    setStep("running");
    try {
      // The API runs comparisons synchronously and answers 201 with a terminal status;
      // the backoff loop only matters if a future API version returns a queued job.
      let status = await client.createComparison({
        file_a: panelFile("A", a),
        file_b: panelFile("B", b),
        speaker_a: speakerA,
        speaker_b: speakerB,
        ...(genre ? { writing_register: genre } : {}),
        ...(caseRef.trim() ? { case_reference: caseRef.trim() } : {}),
        ...(examiner.trim() ? { examiner: examiner.trim() } : {}),
      });
      setJob(status);
      let delay = 500;
      while (!TERMINAL_STATES.has(status.status)) {
        await new Promise((r) => setTimeout(r, delay));
        delay = Math.min(delay * 2, 8000);
        status = await client.getStatus(status.job_id);
        setJob(status);
      }
      if (REPORT_STATES.has(status.status)) {
        router.push(`${basePath(mode)}/report/${encodeURIComponent(status.job_id)}`);
        return;
      }
      setError(`The comparison ended without a report (status ${status.status}).`);
      setStep("speakers");
    } catch (e) {
      setError(errorText(e, "Unexpected error. Please try again."));
      setStep("speakers");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div>
      {error && (
        <p role="alert" className="error">
          <span aria-hidden="true">⚠ </span>
          {error}
        </p>
      )}

      {step === "input" && (
        <section aria-labelledby="step-input">
          <h2 id="step-input" ref={headingRef} tabIndex={-1}>
            Step 1 of 3: Add two collections
          </h2>
          {mode === "demo" && (
            <div className="card">
              <p>Demo mode accepts only bundled synthetic examples. Choose one to fill both panels:</p>
              <div className="button-row">
                {DEMO_EXAMPLES.map((ex) => (
                  <button
                    key={ex.example_id}
                    type="button"
                    onClick={() => {
                      setA({ format: ex.file_a.filename.endsWith(".json") ? "json" : "txt", content: ex.file_a.content });
                      setB({ format: ex.file_b.filename.endsWith(".json") ? "json" : "txt", content: ex.file_b.content });
                    }}
                  >
                    Load: {ex.title}
                  </button>
                ))}
              </div>
            </div>
          )}
          <div className="grid-2">
            <InputPanel slot="A" value={a} onChange={setA} readOnly={mode === "demo"} />
            <InputPanel slot="B" value={b} onChange={setB} readOnly={mode === "demo"} />
          </div>
          <label className="consent">
            <input type="checkbox" checked={consent} onChange={(e) => setConsent(e.target.checked)} /> I have the
            right and permission to process both collections.
          </label>
          {missing.length > 0 && (
            <ul className="hint" aria-label="Before continuing">
              {missing.map((m) => (
                <li key={m}>{m}</li>
              ))}
            </ul>
          )}
          <div className="button-row">
            <button type="button" className="primary" disabled={missing.length > 0 || busy} onClick={runPreview}>
              {busy ? "Reading files…" : "Continue to speaker selection"}
            </button>
          </div>
        </section>
      )}

      {step === "speakers" && previews && (
        <section aria-labelledby="step-speakers">
          <h2 id="step-speakers" ref={headingRef} tabIndex={-1}>
            Step 2 of 3: Choose one speaker per collection
          </h2>
          <p className="hint">
            Input quality (eligible messages, windows, sufficiency) is measured when the comparison runs and shown in
            the report. Insufficient input gives an INCONCLUSIVE result, never a guess.
            {mode === "demo" && " All figures below are counted from the DEMO FIXTURE synthetic text."}
          </p>
          <div className="grid-2">
            <SpeakerChoice slot="A" preview={previews.a} value={choiceA} onChange={setChoiceA} />
            <SpeakerChoice slot="B" preview={previews.b} value={choiceB} onChange={setChoiceB} />
          </div>
          <label htmlFor="genre">Kind of writing in both collections</label>
          <select id="genre" value={genre} onChange={(e) => setGenre(e.target.value as WritingRegister | "")}>
            <option value="">Not sure: detect automatically (less reliable for SMS and email)</option>
            {WRITING_REGISTERS.map(([v, label]) => (
              <option key={v} value={v}>
                {label}
              </option>
            ))}
          </select>
          <label htmlFor="case-ref">Case reference (optional, printed on the report)</label>
          <input id="case-ref" maxLength={200} value={caseRef} onChange={(e) => setCaseRef(e.target.value)} />
          <label htmlFor="examiner">Examiner name (optional, printed for signature)</label>
          <input id="examiner" maxLength={200} value={examiner} onChange={(e) => setExaminer(e.target.value)} />
          <p className="hint">
            The genre selects which validated population the result is calibrated against. An automatic check is still
            run and any disagreement is shown in the report.
          </p>
          <div className="button-row">
            <button type="button" className="primary" disabled={!speakerA || !speakerB || busy} onClick={startComparison}>
              Start comparison
            </button>
            <button type="button" disabled={busy} onClick={() => setStep("input")}>
              Back
            </button>
            <button type="button" disabled={busy} onClick={reset}>
              Discard inputs
            </button>
          </div>
          <p className="hint">
            The API does not keep files sent for speaker listing, so discarding only clears this page.
          </p>
        </section>
      )}

      {step === "running" && (
        <section aria-labelledby="step-running">
          <h2 id="step-running" ref={headingRef} tabIndex={-1}>
            Step 3 of 3: Analysis in progress
          </h2>
          <p role="status" aria-live="polite">
            Status: {job?.status ?? "submitting"}
            {job && job.stages_completed.length > 0 && ` (completed: ${job.stages_completed.join(", ")})`}
          </p>
          <p className="hint">The API runs each comparison in one request, so a running analysis cannot be cancelled.</p>
        </section>
      )}
    </div>
  );
}
