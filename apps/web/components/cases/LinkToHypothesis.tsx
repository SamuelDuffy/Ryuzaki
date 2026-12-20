"use client";

// ER04: "Link to hypothesis" in the Evidence detail pane. The examiner picks one of the case's
// questions and one observation or test in it; the selected item's ArtifactRef is added to that
// entry's sources and the matrix is saved at the revision just read (a save from elsewhere in
// between is refused, not overwritten). Only the ref is sent, never content.
import { useState } from "react";
import { errorText } from "@/lib/api/client";
import { locatorKey, type ArtifactRef } from "@/lib/api/artifacts";
import { entriesOf, hypothesesApi, type HypothesisMatrixOut } from "@/lib/api/hypotheses";
import e from "./evidence.module.css";
import h from "./hypotheses.module.css";
import m from "./modules.module.css";
import { refLabel } from "@/components/case/findings/refs";
import { buttonClass } from "@/components/ui/primitives";

const region = (r: ArtifactRef) => JSON.stringify(("region" in r.locator && r.locator.region) || null);
const same = (x: ArtifactRef, y: ArtifactRef) =>
  x.file_id === y.file_id &&
  x.file_sha256 === y.file_sha256 &&
  x.parse_revision === y.parse_revision &&
  locatorKey(x) === locatorKey(y) &&
  region(x) === region(y);

export function LinkToHypothesis({ caseId, artifactRef }: { caseId: string; artifactRef: ArtifactRef }) {
  const [list, setList] = useState<HypothesisMatrixOut[] | null>(null);
  const [open, setOpen] = useState(false);
  const [matrixId, setMatrixId] = useState("");
  const [entryId, setEntryId] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  const [error, setError] = useState("");

  const start = async () => {
    setOpen(true);
    setNote("");
    setError("");
    try {
      const got = (await hypothesesApi.list(caseId)).matrices;
      setList(got);
      const first = got[0];
      setMatrixId(first?.matrix.matrix_id ?? "");
      setEntryId(first?.matrix.observations[0]?.observation_id ?? first?.matrix.tests[0]?.test_id ?? "");
    } catch (err) {
      setError(errorText(err, "The hypotheses could not be read."));
    }
  };
  const record = list?.find((r) => r.matrix.matrix_id === matrixId);
  const entries = record
    ? [
        ...record.matrix.observations.map((o) => ({ id: o.observation_id, text: o.statement })),
        ...record.matrix.tests.map((t) => ({ id: t.test_id, text: t.statement })),
      ]
    : [];

  const link = async () => {
    if (!record || !entryId) return;
    const body = entriesOf(record.matrix);
    const has = [...body.observations, ...body.tests].some(
      (x) => ("observation_id" in x ? x.observation_id : x.test_id) === entryId && x.sources.some((r) => same(r, artifactRef)),
    );
    if (has) {
      setNote(`Already a source of ${entryId}.`);
      return;
    }
    setBusy(true);
    setError("");
    try {
      await hypothesesApi.save(caseId, record.matrix.matrix_id, record.revision, {
        ...body,
        observations: body.observations.map((o) => (o.observation_id === entryId ? { ...o, sources: [...o.sources, artifactRef] } : o)),
        tests: body.tests.map((t) => (t.test_id === entryId ? { ...t, sources: [...t.sources, artifactRef] } : t)),
      });
      setOpen(false);
      setNote(`Linked ${refLabel(artifactRef)} to ${entryId}.`);
    } catch (err) {
      setError(errorText(err, "The link could not be saved."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      {!open && (
        <button type="button" className={buttonClass("secondary", { small: true })} onClick={() => void start()}>
          Link to hypothesis
        </button>
      )}
      <p className={m.live} role="status" aria-live="polite">
        {note}
      </p>
      {open && (
        <fieldset className={h.link} aria-label="Link to hypothesis">
          {error && (
            <p className={e.warn} role="alert">
              {error}
            </p>
          )}
          {list && !list.length && <p className={m.muted}>No hypotheses yet: add a question in the Overview tab.</p>}
          {!!list?.length && (
            <>
              <label className={m.field}>
                Question
                <select
                  value={matrixId}
                  onChange={(x) => {
                    setMatrixId(x.target.value);
                    const r = list.find((y) => y.matrix.matrix_id === x.target.value);
                    setEntryId(r?.matrix.observations[0]?.observation_id ?? r?.matrix.tests[0]?.test_id ?? "");
                  }}
                >
                  {list.map((r) => (
                    <option key={r.matrix.matrix_id} value={r.matrix.matrix_id}>
                      {r.matrix.question}
                    </option>
                  ))}
                </select>
              </label>
              <label className={m.field}>
                Observation or test
                <select value={entryId} onChange={(x) => setEntryId(x.target.value)}>
                  {entries.map((x) => (
                    <option key={x.id} value={x.id}>
                      {x.id} · {x.text.length > 60 ? `${x.text.slice(0, 60)}…` : x.text}
                    </option>
                  ))}
                </select>
              </label>
              {!entries.length && <p className={m.muted}>This question has no observations or tests yet.</p>}
            </>
          )}
          <div className={e.exportActions}>
            <button type="button" className={e.action} disabled={busy || !entryId} onClick={() => void link()}>
              {busy ? "Linking…" : "Link"}
            </button>
            <button type="button" className={e.clear} onClick={() => setOpen(false)}>
              Cancel
            </button>
          </div>
        </fieldset>
      )}
    </div>
  );
}
