"use client";

// Add exhibits to a saved case from the Case View (RP02): the chosen files go through the
// intake queue, which reads each one, flags duplicates and name collisions, and commits what it
// can. A records file (CSV / JSON) whose format isn't recognised gets the field-mapping screen
// first; the approved mapping is saved with it.
import { useRef } from "react";
import { useIntakeQueue } from "./IntakeQueue";
import e from "./evidence.module.css";

/** The "+ Add exhibit" control (for the exhibits row) and its panel (the intake queue). */
export function useAddExhibit(caseId: string, onAdded: () => Promise<void>) {
  const input = useRef<HTMLInputElement>(null);
  const queue = useIntakeQueue(caseId, onAdded);

  const control = (
    <span className={e.addWrap}>
      <input
        ref={input}
        type="file"
        multiple
        className={e.hiddenInput}
        aria-label="Add an exhibit"
        tabIndex={-1}
        onChange={(x) => {
          const chosen = Array.from(x.target.files ?? []);
          if (input.current) input.current.value = "";
          void queue.add(chosen);
        }}
      />
      <button type="button" className={e.addChip} onClick={() => input.current?.click()} disabled={queue.busy}>
        {queue.busy ? "Adding…" : "+ Add exhibit"}
      </button>
    </span>
  );
  return { control, panel: queue.view };
}
