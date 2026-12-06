// Shared pieces of the research workbench (W3-D): every number names the committed file it came
// from (tooltip + data-source); a missing or non-"ok" value is shown as "unavailable", never a guess.
import type { ReactNode } from "react";
import { fmt, isAvailable, type MetricRecord } from "@/lib/research";
import styles from "./workbench.module.css";

export function Num({ text, source }: { text: string; source: string }) {
  const missing = text === "unavailable";
  return (
    <span className={missing ? styles.unavailable : styles.num} title={`Source: ${source}`} data-source={source}>
      {text}
    </span>
  );
}

export function Source({ paths }: { paths: string[] }) {
  return (
    <p className={styles.source}>
      Source{paths.length > 1 ? "s" : ""}:{" "}
      {paths.map((p, i) => (
        <span key={p}>
          {i > 0 && ", "}
          <code>{p}</code>
        </span>
      ))}
    </p>
  );
}

/** A metric record's value, or "unavailable" with the file's own reason in the tooltip. */
export function MetricValue({ r, src, digits = 3 }: { r: MetricRecord | undefined; src: string; digits?: number }) {
  if (!isAvailable(r)) {
    const why = r ? (r.warnings.length ? r.warnings.join("; ") : r.result_status) : "no record";
    return <Num text="unavailable" source={`${src} (${why})`} />;
  }
  return <Num text={fmt(r.value, digits)} source={src} />;
}

export function Ci({ r, src }: { r: MetricRecord | undefined; src: string }) {
  if (!isAvailable(r)) return null;
  if (r.ci_lower === null || r.ci_upper === null) {
    return (
      <span className={styles.ci}>
        CI <Num text="unavailable" source={src} />
      </span>
    );
  }
  return (
    <span className={styles.ci}>
      [<Num text={fmt(r.ci_lower)} source={src} />, <Num text={fmt(r.ci_upper)} source={src} />]
    </span>
  );
}

export function Loading({ what }: { what: string }) {
  return <p role="status">Loading {what}…</p>;
}

export function Card({ id, title, children }: { id: string; title: ReactNode; children: ReactNode }) {
  return (
    <section className="card" aria-labelledby={id}>
      <h2 id={id}>{title}</h2>
      {children}
    </section>
  );
}
