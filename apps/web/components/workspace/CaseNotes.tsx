"use client";

import { useEffect, useRef, useState } from "react";
import { eventTime } from "@/lib/caseHistory";
import type { SavedCase } from "./CaseBar";
import s from "./workspace.module.css";
import p from "./AgentPanel.module.css";
import l from "./AliasPanel.module.css";
import n from "./CaseNotes.module.css";

/** The service's limit on the notes (CaseUpdateRequest.notes max_length). */
export const NOTES_MAX = 20_000;
export const NOTES_TITLE_ID = "case-notes-title";

const count = (k: number) => k.toLocaleString("en-GB");

/**
 * The examiner's notes on a saved case (F3). Saved only when they press Save notes; leaving the
 * page with unsaved notes asks first (useSavedCase), and Compare waits until they are saved or
 * discarded. The text stays with the case: the audit trail records each save's revision,
 * length and SHA-256, never the text.
 */
function notesSummary(saving: boolean, dirty: boolean, savedAt: string | null, hasNotes: boolean): string {
  if (saving) return "Saving…";
  if (dirty) return "Unsaved changes";
  if (savedAt) return `Saved ${eventTime(savedAt)}`;
  return hasNotes ? "Saved" : "No notes";
}

export function CaseNotes({ c }: { c: SavedCase }) {
  const saved = c.saved;
  const caseId = saved?.case_id;
  const hasNotes = !!saved?.notes;
  // Folded by default when the case has no notes, like Linked accounts.
  const [open, setOpen] = useState(hasNotes);
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState("");
  const [failed, setFailed] = useState(false);
  // Save and Discard disable or remove the button that was pressed; focus goes back to the text
  // box instead of being dropped on the page (review 2026-12-01).
  const box = useRef<HTMLTextAreaElement>(null);

  // Another case: fold or unfold by its notes, and drop the last case's status line.
  useEffect(() => {
    setOpen(hasNotes);
    setStatus("");
    setFailed(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- only when the case changes
  }, [caseId]);

  if (!saved) return null;

  const savedAt = saved.notes_saved_at ?? null;
  const summary = notesSummary(saving, c.notesDirty, savedAt, !!saved.notes);

  const save = async () => {
    if (!c.notesDirty || saving) return;
    setSaving(true);
    setStatus("Saving the notes…");
    const error = await c.saveNotes();
    setSaving(false);
    setFailed(!!error);
    setStatus(error ?? "Notes saved with the case.");
    box.current?.focus();
  };

  const discard = () => {
    c.discardNotes();
    setFailed(false);
    setStatus("Changes discarded. The saved notes are shown.");
    box.current?.focus();
  };

  return (
    <section aria-labelledby={NOTES_TITLE_ID} className={p.panel}>
      <div className={p.head}>
        <h2 id={NOTES_TITLE_ID} tabIndex={-1} className={`${s.questionLabel} ${l.heading}`}>
          Case notes
        </h2>
        <span className={l.summary}>
          <span className={c.notesDirty ? n.unsaved : s.rulesSource}>{summary}</span>
          <button
            type="button"
            className={s.secondary}
            aria-label="Case notes details"
            aria-expanded={open}
            aria-controls={open ? "case-notes-body" : undefined}
            onClick={() => {
              setOpen(!open);
              // Nothing stale is left to read once the notes are folded away.
              if (open && !failed) setStatus("");
            }}
          >
            {open ? "Hide" : "Show"}
          </button>
        </span>
      </div>

      {open && (
        <div id="case-notes-body" className={l.body}>
          <p className={p.resultText}>
            Your own notes on this case. They are kept with the case on this computer and saved
            only when you press Save notes. The audit trail records when you saved them and how
            long they are, never what they say.
          </p>
          <div className={n.field}>
            <label className={p.label} htmlFor="case-notes-text">
              Notes
            </label>
            <textarea
              ref={box}
              id="case-notes-text"
              className={n.text}
              rows={8}
              maxLength={NOTES_MAX}
              spellCheck
              aria-describedby="case-notes-hint"
              value={c.notesDraft}
              onChange={(e) => {
                c.setNotesDraft(e.target.value);
                // "Saved" no longer holds once they type; the summary says "Unsaved changes".
                if (status && !failed) setStatus("");
              }}
              onKeyDown={(e) => {
                if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
                  e.preventDefault();
                  void save();
                }
              }}
            />
            <span id="case-notes-hint" className={p.hint}>
              <span className={s.num}>{count(c.notesDraft.length)}</span> of {count(NOTES_MAX)} characters.
              Not included in the comparison-setup download.
            </span>
          </div>
          <div className={l.foot}>
            <span className={p.hint}>
              {savedAt && (
                <>
                  Last saved <time dateTime={savedAt}>{eventTime(savedAt)}</time>
                  {saved.notes_revision > 1 ? ` (saved ${count(saved.notes_revision)} times)` : ""}
                </>
              )}
              {!savedAt && (saved.notes ? "Saved before save times were kept" : "Not saved yet")}
            </span>
            <span className={s.actionButtons}>
              {c.notesDirty && (
                <button type="button" className={s.secondary} disabled={saving} onClick={discard}>
                  Discard changes
                </button>
              )}
              <button type="button" className={s.secondary} disabled={!c.notesDirty || saving} onClick={() => void save()}>
                {saving ? "Saving…" : "Save notes"}
              </button>
            </span>
          </div>
        </div>
      )}
      <p className={`${failed ? n.problem : p.hint} ${l.status}`} role="status">
        {status}
      </p>
    </section>
  );
}
