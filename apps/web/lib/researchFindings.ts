// What each study found, keyed by the study code in researchCatalog.ts. One file per catalogue
// group under ./findings; the words come from each study's note and every number is a Fact read
// at view time from a committed artifact file (CLAUDE.md rule 3), never typed here.
import { built } from "./findings/built";
import { candidates } from "./findings/candidates";
import type { Finding } from "./findings/fact";
import { forensic } from "./findings/forensic";
import { stress } from "./findings/stress";
import { tools } from "./findings/tools";

export type { Fact, Finding } from "./findings/fact";

export const FINDINGS: Partial<Record<string, Finding>> = {
  ...forensic,
  ...built,
  ...stress,
  ...candidates,
  ...tools,
};
