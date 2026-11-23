import type { QualityReport } from "@/lib/api/types";
import { warningText } from "@/lib/semantics";

function entries(record: Record<string, number> | undefined): string {
  const list = Object.entries(record ?? {});
  return list.length === 0 ? "none reported" : list.map(([k, v]) => `${k}: ${v}`).join(", ");
}

/** Optional stats are shown only as the API sent them; null/absent means "unavailable". */
function optional(v: number | null | undefined, format: (n: number) => string = String): string {
  return v === null || v === undefined ? "unavailable" : format(v);
}

function duration(seconds: number): string {
  if (seconds < 60) return `${Math.round(seconds)} s`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours} h ${minutes % 60} min`;
  return `${Math.floor(hours / 24)} days ${hours % 24} h`;
}

export function QualityCard({ title, quality }: { title: string; quality: QualityReport }) {
  const warnings = quality.warnings ?? [];
  return (
    <section className="card" aria-label={title}>
      <h3>{title}</h3>
      <p className={quality.sufficient ? "status ok" : "status warn"}>
        <span aria-hidden="true">{quality.sufficient ? "✓ " : "⚠ "}</span>
        {quality.sufficient ? "Sufficient input" : "Insufficient input: the comparison is inconclusive"}
      </p>
      <dl className="facts">
        <dt>Eligible messages</dt>
        <dd>{quality.eligible_messages}</dd>
        <dt>Messages before exclusions</dt>
        <dd>{optional(quality.n_total_messages)}</dd>
        <dt>Tokens</dt>
        <dd>{quality.total_tokens}</dd>
        <dt>Unique words</dt>
        <dd>{optional(quality.unique_words)}</dd>
        <dt>Independent windows</dt>
        <dd>{quality.n_windows}</dd>
        <dt>Conversations</dt>
        <dd>{optional(quality.n_conversations)}</dd>
        <dt>Time span</dt>
        <dd>{optional(quality.time_span_seconds, duration)}</dd>
        <dt>Languages</dt>
        <dd>{entries(quality.languages)}</dd>
        <dt>Excluded</dt>
        <dd>{entries(quality.excluded_reason_counts)}</dd>
      </dl>
      {warnings.length > 0 && (
        <>
          <h4>Warnings</h4>
          <ul className="warnings">
            {warnings.map((w) => (
              <li key={w}>
                <span aria-hidden="true">⚠ </span>
                {warningText(w)}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
