// Optional 11: an opened message's text with mention spans marked. Spans are UTF-16 offsets of
// exactly this text (the API binds them to the view's SHA-256); a span past the shown text (a
// message cut to 4,000 characters) or overlapping an earlier one is not drawn. The text nodes
// concatenate to the text unchanged, so a selection's offsets stay those of the plain text.
import x from "./entities.module.css";

export type TextMark = { start: number; end: number; key: string; current?: boolean; dismissed?: boolean };

export function MarkedText({ text, marks }: { text: string; marks: TextMark[] }) {
  const parts: React.ReactNode[] = [];
  let at = 0;
  for (const m of [...marks].sort((a, b) => a.start - b.start || a.end - b.end)) {
    if (m.start < at || m.end > text.length || m.start >= m.end) continue;
    if (m.start > at) parts.push(text.slice(at, m.start));
    parts.push(
      <mark
        key={m.key}
        className={x.mark}
        data-mention={m.key}
        data-current={m.current ? "true" : undefined}
        data-dismissed={m.dismissed ? "true" : undefined}
      >
        {text.slice(m.start, m.end)}
      </mark>,
    );
    at = m.end;
  }
  parts.push(text.slice(at));
  return <>{parts}</>;
}
