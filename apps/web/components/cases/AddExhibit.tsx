"use client";

// Add one exhibit to a saved case from the Case View. A records file (CSV / JSON) whose format
// isn't recognised gets the field-mapping screen first; the approved mapping is saved with it.
import { useRef, useState } from "react";
import { ApiError, api, errorText } from "@/lib/api/client";
import type { FieldMapping, FileStructure, MappingProposalShown, MappingSource } from "@/lib/api/types";
import { setMapping } from "@/lib/fieldMapping";
import { FieldMappingPanel } from "@/components/workspace/FieldMappingPanel";
import e from "./evidence.module.css";

/** The "+ Add exhibit" control (for the exhibits row) and its panel (errors, field mapping). */
export function useAddExhibit(caseId: string, onAdded: () => Promise<void>) {
  const input = useRef<HTMLInputElement>(null);
  const [pending, setPending] = useState<{ file: File; structure: FileStructure } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const save = async (f: File) => {
    await api.addCaseFile(caseId, f);
    setPending(null);
    await onAdded();
  };

  const pick = async (f: File | undefined) => {
    if (!f) return;
    setBusy(true);
    setError("");
    setPending(null);
    try {
      try {
        await api.parsePreview(f);
      } catch (err) {
        if (!(err instanceof ApiError && err.code === "needs_mapping")) throw err;
        setPending({ file: f, structure: await api.fileStructure(f) });
        return;
      }
      await save(f);
    } catch (err) {
      setError(errorText(err, "The file could not be added. Is the Ryuzaki service running?"));
    } finally {
      setBusy(false);
      if (input.current) input.current.value = "";
    }
  };

  const approve = (mapping: FieldMapping, source: MappingSource, _preview: unknown, shown?: MappingProposalShown) => {
    if (!pending) return;
    setMapping(pending.file, mapping, source, shown);
    setBusy(true);
    save(pending.file)
      .catch((err: unknown) => setError(errorText(err, "The file could not be added.")))
      .finally(() => setBusy(false));
  };

  const control = (
    <span className={e.addWrap}>
      <input
        ref={input}
        type="file"
        className={e.hiddenInput}
        aria-label="Add an exhibit"
        tabIndex={-1}
        onChange={(x) => void pick(x.target.files?.[0])}
      />
      <button type="button" className={e.addChip} onClick={() => input.current?.click()} disabled={busy}>
        {busy ? "Adding…" : "+ Add exhibit"}
      </button>
    </span>
  );
  const panel = (
    <>
      {error && (
        <p className={e.warn} role="alert">
          {error}
        </p>
      )}
      {pending && (
        <div className={e.mapping}>
          <p className={e.hint}>
            <b>{pending.file.name}</b> is a records file: choose its fields before it is added.{" "}
            <button type="button" className={e.clear} onClick={() => setPending(null)}>
              Cancel
            </button>
          </p>
          <FieldMappingPanel structure={pending.structure} upload={pending.file} onApprove={approve} />
        </div>
      )}
    </>
  );
  return { control, panel };
}
