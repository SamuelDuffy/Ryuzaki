import type { InputFormat, SpeakerSummary } from "./api/types";

/** Speaker name used for TXT input: one message per line, single corpus-level author. */
export const TXT_SPEAKER = "txt_author";

export const MAX_INPUT_BYTES = 1_000_000;

export type LocalParse =
  | { ok: true; speakers: SpeakerSummary[] }
  | { ok: false; error: string };

/**
 * Client-side speaker listing (outline 06.2 step 5: show speakers on the user's device).
 * Only counts messages per speaker; the server's parse-preview is authoritative for quality.
 * Error messages never echo input content (CLAUDE.md rule 4).
 */
export function listSpeakers(format: InputFormat, content: string): LocalParse {
  if (content.trim() === "") return { ok: false, error: "No input yet." };
  if (new Blob([content]).size > MAX_INPUT_BYTES) {
    return { ok: false, error: "Input is larger than the 1 MB limit for this form." };
  }
  if (format === "txt") {
    const n = content.split(/\r?\n/).filter((l) => l.trim() !== "").length;
    return { ok: true, speakers: [{ speaker: TXT_SPEAKER, n_messages: n }] };
  }
  let data: unknown;
  try {
    data = JSON.parse(content);
  } catch {
    return { ok: false, error: "Not valid JSON." };
  }
  if (!Array.isArray(data)) {
    return { ok: false, error: "JSON must be an array of {speaker, content} objects." };
  }
  const counts = new Map<string, number>();
  for (const item of data) {
    if (
      typeof item !== "object" ||
      item === null ||
      typeof (item as { speaker?: unknown }).speaker !== "string" ||
      typeof (item as { content?: unknown }).content !== "string"
    ) {
      return { ok: false, error: "Every JSON item needs string `speaker` and `content` fields." };
    }
    const speaker = (item as { speaker: string }).speaker;
    counts.set(speaker, (counts.get(speaker) ?? 0) + 1);
  }
  if (counts.size === 0) return { ok: false, error: "JSON array is empty." };
  return {
    ok: true,
    speakers: [...counts].map(([speaker, n_messages]) => ({ speaker, n_messages })),
  };
}
