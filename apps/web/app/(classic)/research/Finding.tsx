"use client";

// A study's finding: its words from the note, each number read now from the artifact file that
// holds it (CLAUDE.md rule 3). A number that can't be read shows as "unavailable", never a guess.
import { Fragment, useEffect, useState } from "react";
import { analysisPath, research, runPath } from "@/lib/research";
import type { Fact, Finding as FindingT } from "@/lib/researchFindings";
import styles from "./workbench.module.css";

const files = new Map<string, Promise<unknown>>();

function load(f: Fact): Promise<unknown> {
  const key = `${f.kind}/${f.id}/${f.file}`;
  let p = files.get(key);
  if (!p) {
    p = f.kind === "runs" ? research.runFile(f.id, f.file) : research.analysisFile(f.id, f.file);
    files.set(key, p);
  }
  return p;
}

function pick(body: unknown, path: Fact["path"]): number | null {
  let at: unknown = body;
  for (const k of path) {
    if (at === null || typeof at !== "object") return null;
    at = (at as Record<string | number, unknown>)[k];
  }
  return typeof at === "number" && Number.isFinite(at) ? at : null;
}

function show(v: number, format: Fact["format"]): string {
  switch (format) {
    case "pct":
      return `${(v * 100).toFixed(1)}%`;
    case "pp":
      return (v * 100).toFixed(1);
    case "dec1":
      return v.toFixed(1);
    case "dec2":
      return v.toFixed(2);
    case "dec3":
      return v.toFixed(3);
    case "int":
      return Math.round(v).toLocaleString("en-US");
  }
}

const source = (f: Fact) => (f.kind === "runs" ? runPath(f.id, f.file) : analysisPath(f.id, f.file));

export function Finding({ finding }: { finding: FindingT }) {
  const [values, setValues] = useState<(string | null)[] | null>(null);

  useEffect(() => {
    let live = true;
    void Promise.all(
      finding.facts.map((f) =>
        load(f).then(
          (body) => {
            const v = pick(body, f.path);
            return v === null ? null : show(v, f.format);
          },
          () => null,
        ),
      ),
    ).then((vs) => live && setValues(vs));
    return () => {
      live = false;
    };
  }, [finding]);

  const parts = finding.text.split(/\{(\d+)\}/);
  return (
    <p className={styles.finding}>
      <span className={styles.findingLabel}>Found</span>
      {parts.map((part, i) => {
        if (i % 2 === 0) return <Fragment key={i}>{part}</Fragment>;
        const f = finding.facts[Number(part)];
        const v = values?.[Number(part)];
        if (!f) return <Fragment key={i}>unavailable</Fragment>;
        return (
          <strong key={i} className={styles.fact} title={`From ${source(f)}`}>
            {values === null ? "…" : (v ?? "unavailable")}
          </strong>
        );
      })}
    </p>
  );
}
