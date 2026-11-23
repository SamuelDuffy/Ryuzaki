"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { ApiError, REPORT_STATES, TERMINAL_STATES } from "@/lib/api/client";
import type { JobStatus, ParsePreviewResponse, QualityReport } from "@/lib/api/types";
import { DEMO_EXAMPLES } from "@/lib/demo/fixtures";
import { basePath, clientFor, type Mode } from "@/lib/mode";
import { EMPTY_PANEL, InputPanel, effectiveSpeaker, type PanelValue } from "./InputPanel";
import { QualityCard } from "./QualityCard";

type Preflight = {
  a: ParsePreviewResponse & { quality: QualityReport; selected_speaker: string };
  b: ParsePreviewResponse & { quality: QualityReport; selected_speaker: string };
};

function message(e: unknown): string {
  return e instanceof ApiError ? e.message : "Unexpected error. Please try again.";
}

export function CompareFlow({ mode }: { mode: Mode }) {
  const router = useRouter();
  const client = clientFor(mode);
  const [step, setStep] = useState<"input" | "preflight" | "running">("input");
  const [a, setA] = useState<PanelValue>(EMPTY_PANEL);
  const [b, setB] = useState<PanelValue>(EMPTY_PANEL);
  const [consent, setConsent] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [preflight, setPreflight] = useState<Preflight | null>(null);
  const [job, setJob] = useState<JobStatus | null>(null);
  const headingRef = useRef<HTMLHeadingElement>(null);

  useEffect(() => headingRef.current?.focus(), [step]);

  const speakerA = effectiveSpeaker(a);
  const speakerB = effectiveSpeaker(b);
  const missing: string[] = [];
  if (!speakerA) missing.push("Collection A needs valid input and one selected speaker.");
  if (!speakerB) missing.push("Collection B needs valid input and one selected speaker.");
  if (!consent) missing.push("Confirm you have permission to process both collections.");

  function reset() {
    setA(EMPTY_PANEL);
    setB(EMPTY_PANEL);
    setConsent(false);
    setPreflight(null);
    setJob(null);
    setError(null);
    setStep("input");
  }

  async function runPreflight() {
    if (!speakerA || !speakerB) return;
    setBusy(true);
    setError(null);
    try {
      const [pa, pb] = await Promise.all([
        client.parsePreview({ format: a.format, content: a.content, selected_speaker: speakerA }),
        client.parsePreview({ format: b.format, content: b.content, selected_speaker: speakerB }),
      ]);
      if (!pa.quality || !pb.quality || !pa.selected_speaker || !pb.selected_speaker) {
        throw new ApiError(422, "The API did not return a quality report for the selected speaker.");
      }
      setPreflight({
        a: { ...pa, quality: pa.quality, selected_speaker: pa.selected_speaker },
        b: { ...pb, quality: pb.quality, selected_speaker: pb.selected_speaker },
      });
      setStep("preflight");
    } catch (e) {
      setError(message(e));
    } finally {
      setBusy(false);
    }
  }

  async function startComparison() {
    if (!preflight) return;
    setBusy(true);
    setError(null);
    try {
      let status = await client.createComparison({
        dataset_a: { upload_id: preflight.a.upload_id, selected_speaker: preflight.a.selected_speaker },
        dataset_b: { upload_id: preflight.b.upload_id, selected_speaker: preflight.b.selected_speaker },
        mode: "authorship_verification",
        retain_report: false,
        client_request_id: crypto.randomUUID(),
      });
      setJob(status);
      setStep("running");
      // Poll with exponential backoff (outline 10.4).
      let delay = 500;
      while (!TERMINAL_STATES.has(status.status)) {
        await new Promise((r) => setTimeout(r, delay));
        delay = Math.min(delay * 2, 8000);
        status = await client.getStatus(status.job_id);
        setJob(status);
      }
      if (REPORT_STATES.has(status.status)) {
        router.push(`${basePath(mode)}/report/${encodeURIComponent(status.job_id)}`);
      } else {
        setError(`The comparison ended without a report (status ${status.status}).`);
      }
    } catch (e) {
      setError(message(e));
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
                      setA({ format: ex.format_a, content: ex.content_a, speaker: null });
                      setB({ format: ex.format_b, content: ex.content_b, speaker: null });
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
            <button type="button" className="primary" disabled={missing.length > 0 || busy} onClick={runPreflight}>
              {busy ? "Checking…" : "Continue to quality check"}
            </button>
          </div>
        </section>
      )}

      {step === "preflight" && preflight && (
        <section aria-labelledby="step-preflight">
          <h2 id="step-preflight" ref={headingRef} tabIndex={-1}>
            Step 2 of 3: Quality check before analysis
          </h2>
          {mode === "demo" && <p className="hint">Quality windows and warnings below are DEMO FIXTURE values.</p>}
          <div className="grid-2">
            <QualityCard title={`Collection A — speaker ${preflight.a.selected_speaker}`} quality={preflight.a.quality} />
            <QualityCard title={`Collection B — speaker ${preflight.b.selected_speaker}`} quality={preflight.b.quality} />
          </div>
          {!(preflight.a.quality.sufficient && preflight.b.quality.sufficient) && (
            <p className="status warn">
              <span aria-hidden="true">⚠ </span>
              At least one collection is insufficient. The result will be INCONCLUSIVE rather than a guess.
            </p>
          )}
          <div className="button-row">
            <button type="button" className="primary" disabled={busy} onClick={startComparison}>
              Start comparison
            </button>
            <button type="button" disabled={busy} onClick={() => setStep("input")}>
              Back
            </button>
            <button type="button" disabled={busy} onClick={reset}>
              Cancel and discard inputs
            </button>
          </div>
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
        </section>
      )}
    </div>
  );
}
