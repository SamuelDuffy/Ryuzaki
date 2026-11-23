import type { QualityReport } from "@/lib/api/types";

function entries(record: Record<string, number> | undefined): string {
  const list = Object.entries(record ?? {});
  return list.length === 0 ? "none reported" : list.map(([k, v]) => `${k}: ${v}`).join(", ");
}

export function QualityCard({ title, quality }: { title: string; quality: QualityReport }) {
  const warnings = quality.warnings ?? [];
  return (
    <section className="card" aria-label={title}>
      <h3>{title}</h3>
      <p className={quality.sufficient ? "status ok" : "status warn"}>
        <span aria-hidden="true">{quality.sufficient ? "✓ " : "⚠ "}</span>
        {quality.sufficient ? "Sufficient input" : "Insufficient input: the comparison will be inconclusive"}
      </p>
      <dl className="facts">
        <dt>Eligible messages</dt>
        <dd>{quality.eligible_messages}</dd>
        <dt>Tokens</dt>
        <dd>{quality.total_tokens}</dd>
        <dt>Independent windows</dt>
        <dd>{quality.n_windows}</dd>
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
                {w}
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
