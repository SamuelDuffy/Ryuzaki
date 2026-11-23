"use client";

import { useId, useState, type ChangeEvent } from "react";
import type { InputFormat } from "@/lib/api/types";
import { MAX_INPUT_BYTES, MAX_INPUT_LABEL, inputProblem, type PanelValue } from "@/lib/parse";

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
  const problem = inputProblem(value);

  async function onFile(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    setFileError(null);
    if (!file) return;
    const name = file.name.toLowerCase();
    const format: InputFormat | null = name.endsWith(".json") ? "json" : name.endsWith(".txt") ? "txt" : null;
    if (!format) {
      setFileError("Only .txt or .json chat exports are accepted.");
      return;
    }
    if (file.size > MAX_INPUT_BYTES) {
      setFileError(`File is larger than the ${MAX_INPUT_LABEL} per-file limit.`);
      return;
    }
    onChange({ format, content: await file.text() });
  }

  return (
    <fieldset className="card panel" aria-describedby={`${id}-help`}>
      <legend>Collection {slot}</legend>
      <p id={`${id}-help`} className="hint">
        Paste or upload a UTF-8 chat export: TXT (for example{" "}
        <code>[YYYY-MM-DD HH:MM:SS] Speaker: message</code> per line) or JSON (array of <code>{"{speaker, content, timestamp?}"}</code>). Maximum {MAX_INPUT_LABEL}. The API lists
        the speakers in the next step.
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
              onChange={() => onChange({ ...value, format: f })}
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
        onChange={(e) => onChange({ ...value, content: e.target.value })}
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

      {value.content.trim() !== "" && problem && (
        <p role="alert" className="error">
          <span aria-hidden="true">⚠ </span>
          {problem}
        </p>
      )}
    </fieldset>
  );
}
