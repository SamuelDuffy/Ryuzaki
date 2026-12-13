// What each study found: the shared types. The words are written from the study's note; every
// number is a Fact, read at view time from the committed artifact file that holds it (CLAUDE.md
// rule 3), never typed here.

/** One number in a finding: a value inside a committed artifact file, and how to show it. */
export type Fact = {
  kind: "runs" | "analyses";
  id: string;
  file: string;
  path: (string | number)[];
  format: "pct" | "pp" | "dec1" | "dec2" | "dec3" | "int";
};
/** What a study found. `text` holds {0}, {1}, ... where facts[i] is shown. */
export type Finding = { text: string; facts: Fact[] };

export const fact =
  (kind: Fact["kind"], id: string, file: string) =>
  (format: Fact["format"], ...path: (string | number)[]): Fact => ({
    kind,
    id,
    file,
    path,
    format,
  });
