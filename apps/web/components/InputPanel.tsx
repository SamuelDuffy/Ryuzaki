"use client";

import { useId, useMemo, useState, type ChangeEvent } from "react";
import type { InputFormat } from "@/lib/api/types";
import { MAX_INPUT_BYTES, TXT_SPEAKER, listSpeakers } from "@/lib/parse";

export type PanelValue = { format: InputFormat; content: string; speaker: string | null };

export const EMPTY_PANEL: PanelValue = { format: "txt", content: "", speaker: null };

/** Speaker selected for submission, or null when the user still has to choose. */
export function effectiveSpeaker(v: PanelValue): string | null {
  const parsed = listSpeakers(v.format, v.content);
  if (!parsed.ok) return null;
  if (parsed.speakers.length === 1) return parsed.speakers[0].speaker;
  return parsed.speakers.some((s) => s.speaker === v.speaker) ? v.speaker : null;
}

export function InputPanel({
  slot,
  value,
  onChange,
  readOnly,
}: {
  slot: "A" | "B";
  value: PanelValue;
  onChange: (v: PanelValue) => void;
  readOnly: boolean;
}) {
  const id = useId();
  const [fileError, setFileError] = useState<string | null>(null);
  const parsed = useMemo(() => listSpeakers(value.format, value.content), [value.format, value.content]);

  async function onFile(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    setFileError(null);
    if (!file) return;
    if (file.size > MAX_INPUT_BYTES) {
      setFileError("File is larger than the 1 MB limit for this form.");
      return;
    }
    const format: InputFormat = file.name.toLowerCase().endsWith(".json") ? "json" : "txt";
    onChange({ format, content: await file.text(), speaker: null });
  }

  return (
    <fieldset className="card panel" aria-describedby={`${id}-help`}>
      <legend>Collection {slot}</legend>
      <p id={`${id}-help`} className="hint">
        Paste or upload UTF-8 TXT (one message per line, one author) or JSON (array of{" "}
        <code>{"{speaker, content}"}</code>). Maximum 1 MB.
      </p>

      <div className="radio-row" role="radiogroup" aria-label={`Format for collection ${slot}`}>
        {(["txt", "json"] as const).map((f) => (
          <label key={f}>
            <input
              type="radio"
              name={`${id}-format`}
              value={f}
              checked={value.format === f}
              disabled={readOnly}
              onChange={() => onChange({ ...value, format: f, speaker: null })}
            />{" "}
            {f.toUpperCase()}
          </label>
        ))}
      </div>

      <label htmlFor={`${id}-text`}>Messages for collection {slot}</label>
      <textarea
        id={`${id}-text`}
        rows={8}
        value={value.content}
        readOnly={readOnly}
        onChange={(e) => onChange({ ...value, content: e.target.value, speaker: null })}
      />

      {!readOnly && (
        <>
          <label htmlFor={`${id}-file`}>Or upload a file for collection {slot}</label>
          <input id={`${id}-file`} type="file" accept=".txt,.json,text/plain,application/json" onChange={onFile} />
          {fileError && (
            <p role="alert" className="error">
              {fileError}
            </p>
          )}
        </>
      )}

      {value.content.trim() !== "" && !parsed.ok && (
        <p role="alert" className="error">
          <span aria-hidden="true">⚠ </span>
          {parsed.error}
        </p>
      )}

      {parsed.ok && parsed.speakers.length === 1 && (
        <p className="hint">
          {parsed.speakers[0].speaker === TXT_SPEAKER
            ? `TXT input: ${parsed.speakers[0].n_messages} non-empty lines, treated as one author.`
            : `Single speaker "${parsed.speakers[0].speaker}" (${parsed.speakers[0].n_messages} messages).`}
        </p>
      )}

      {parsed.ok && parsed.speakers.length > 1 && (
        <>
          <label htmlFor={`${id}-speaker`}>Speaker to compare in collection {slot} (required)</label>
          <select
            id={`${id}-speaker`}
            value={value.speaker ?? ""}
            onChange={(e) => onChange({ ...value, speaker: e.target.value || null })}
            aria-required="true"
          >
            <option value="">Select one speaker…</option>
            {parsed.speakers.map((s) => (
              <option key={s.speaker} value={s.speaker}>
                {s.speaker} ({s.n_messages} messages)
              </option>
            ))}
          </select>
          <p className="hint">Only the selected speaker&apos;s messages are used; other participants are excluded.</p>
        </>
      )}
    </fieldset>
  );
}
