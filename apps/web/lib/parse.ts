import type { InputFormat } from "./api/types";

/** Per-file limit enforced by the API (larger files get 413). */
export const MAX_INPUT_BYTES = 2 * 1024 * 1024;
export const MAX_INPUT_LABEL = "2 MiB";

export type PanelValue = { format: InputFormat; content: string };

export const EMPTY_PANEL: PanelValue = { format: "txt", content: "" };

/** Client-side check before upload. Never echoes input content (CLAUDE.md rule 4). */
export function inputProblem(v: PanelValue): string | null {
  if (v.content.trim() === "") return "No input yet.";
  if (new Blob([v.content]).size > MAX_INPUT_BYTES) {
    return `Input is larger than the ${MAX_INPUT_LABEL} per-file limit.`;
  }
  return null;
}

/**
 * The panel as a multipart file. The API picks the parser from the file extension,
 * so pasted text is named after the selected format.
 */
export function panelFile(slot: "A" | "B", v: PanelValue): File {
  const type = v.format === "json" ? "application/json" : "text/plain";
  return new File([v.content], `collection_${slot.toLowerCase()}.${v.format}`, { type });
}
