/**
 * Examiner tags on case files (F10): short free-text labels such as "seized phone" or
 * "disputed". They are the examiner's own labels for sorting the case's files: they never
 * change what is compared, any score or any gate. Same rules as the service
 * (PUT /v1/cases/{id}/files/{file}/tags), so a saved list comes back unchanged.
 */

export const TAG_MAX_CHARS = 40;
export const TAGS_MAX = 12;

/** Tags by exhibit id. */
export type FileTags = Record<string, string[]>;

/** Control and text-direction characters: the service refuses them (invalid_tag). */
const UNSAFE = /[\u0000-\u001f\u007f-\u009f\u200e\u200f\u202a-\u202e\u2066-\u2069]/;

const fold = (t: string) => t.toLocaleLowerCase("en-GB");

/** Trim and collapse inner spaces; "" when nothing is left. */
export const cleanTag = (t: string) => t.replace(/\s+/g, " ").trim();

export const hasTag = (tags: string[], t: string) => tags.some((x) => fold(x) === fold(t));

/** Why a tag can't be added (or null when it can). */
export function tagProblem(tags: string[], raw: string): string | null {
  const t = cleanTag(raw);
  if (!t) return "Type a tag first.";
  if (UNSAFE.test(t)) return "A tag can’t contain control or text-direction characters.";
  if (t.length > TAG_MAX_CHARS) return `A tag can be at most ${TAG_MAX_CHARS} characters.`;
  if (hasTag(tags, t)) return "That tag is already on this file.";
  if (tags.length >= TAGS_MAX) return `A file can have at most ${TAGS_MAX} tags.`;
  return null;
}

/** Every tag used in the case, once each (first spelling wins), sorted for display. */
export function caseTags(tags: FileTags, ids: string[]): string[] {
  const out: string[] = [];
  for (const id of ids) for (const t of tags[id] ?? []) if (!hasTag(out, t)) out.push(t);
  return out.sort((a, b) => a.localeCompare(b, "en-GB", { sensitivity: "base" }));
}

export const tagsKey = (tags: string[] | undefined) => (tags ?? []).join("\u0001");
