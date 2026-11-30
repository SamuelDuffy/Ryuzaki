"use client";

import { useEffect, useRef, useState } from "react";
import { ApiError, type ApiClient } from "@/lib/api/client";
import type { DescribeResponse } from "@/lib/api/types";
import type { CaseFile } from "@/lib/demo/caseWorkspace";
import s from "./workspace.module.css";

type Described = Pick<DescribeResponse, "sentence" | "source">;
const key = (f: CaseFile) => `${f.id}:${f.sha256}`;

/** Asks the local assistant for one sentence per uploaded file, from the file's facts only
 *  (counts, dates, format: no names, no text). If the assistant is off, it stops asking and
 *  nothing is shown: the facts are already on the page. */
export function useFileDescriptions(files: CaseFile[], client: ApiClient): Record<string, Described> {
  const [done, setDone] = useState<Record<string, Described>>({});
  const asked = useRef(new Set<string>());
  const off = useRef(false);

  useEffect(() => {
    for (const f of files) {
      const k = key(f);
      if (!f.facts || off.current || asked.current.has(k)) continue;
      asked.current.add(k);
      client
        .describe({ facts: f.facts })
        .then((r) => setDone((cur) => ({ ...cur, [k]: { sentence: r.sentence, source: r.source } })))
        .catch((e: unknown) => {
          // Off (503) or the service isn't running (0): don't keep asking for every file.
          if (e instanceof ApiError && (e.status === 503 || e.status === 0)) off.current = true;
        });
    }
  }, [files, client]);

  return done;
}

/** The sentence as a row of the file's facts, labelled with who wrote it. */
export function FileDescription({ file, described }: { file: CaseFile; described: Record<string, Described> }) {
  const d = described[key(file)];
  if (!d) return null;
  return (
    <>
      <dt>Summary</dt>
      <dd data-testid="file-summary">
        {d.sentence}
        <span className={s.factNote}>
          {" "}
          {d.source === "assistant"
            ? "(written by the local assistant from the file facts)"
            : "(standard sentence from the file facts, not written by the assistant: its wording didn’t pass the checks)"}
        </span>
      </dd>
    </>
  );
}
