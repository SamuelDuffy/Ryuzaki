import type { EvidenceMessageView } from "@/lib/api/types";

/** The audited message view of the current selection (in memory only). */
export type Opened =
  | { key: string; status: "loading" }
  | { key: string; status: "shown"; view: EvidenceMessageView }
  | { key: string; status: "failed"; message: string };
