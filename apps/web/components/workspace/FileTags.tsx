"use client";

import { useRef, useState } from "react";
import { TAG_MAX_CHARS, cleanTag, tagProblem } from "@/lib/tags";
import s from "./workspace.module.css";
import t from "./FileTags.module.css";

/** The hint shown with the tag editor (F10): tags are labels only. */
export const TAGS_HINT = "Your own labels for sorting files. Tags never change what is compared, any score or any check.";

/** The tags on a file card: plain text inside the card's button (the card itself is the control). */
export function TileTags({ tags }: { tags: string[] }) {
  if (!tags.length) return null;
  return (
    <>
      <span className={s.srOnly}>Your tags: {tags.join(", ")}.</span>
      <span className={t.tileTags} aria-hidden="true">
        {tags.map((tag) => (
          <span key={tag} className={t.tileChip}>
            {tag}
          </span>
        ))}
      </span>
    </>
  );
}

/** Add and remove tags on the selected file. Each tag is a button that removes it. */
export function TagEditor({
  fileId,
  tags,
  known,
  onChange,
}: {
  fileId: string;
  tags: string[];
  /** Tags used elsewhere in the case, offered as suggestions. */
  known: string[];
  onChange: (tags: string[], said: string) => void;
}) {
  const [draft, setDraft] = useState("");
  const [problem, setProblem] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const chips = useRef<(HTMLButtonElement | null)[]>([]);
  const listId = `tag-suggestions-${fileId}`;
  const hintId = `tag-hint-${fileId}`;
  const problemId = `tag-problem-${fileId}`;

  const add = () => {
    const why = tagProblem(tags, draft);
    if (why) {
      setProblem(why);
      input.current?.focus();
      return;
    }
    const tag = cleanTag(draft);
    setProblem("");
    setDraft("");
    onChange([...tags, tag], `Tag “${tag}” added to ${fileId}.`);
  };

  const remove = (i: number) => {
    const tag = tags[i];
    onChange(
      tags.filter((_, j) => j !== i),
      `Tag “${tag}” removed from ${fileId}.`,
    );
    // Keep focus in place: the next tag, else the previous one, else the new-tag field.
    requestAnimationFrame(() => {
      const next = chips.current[i < tags.length - 1 ? i : i - 1];
      (next ?? input.current)?.focus();
    });
  };

  return (
    <div className={t.editor}>
      {tags.length > 0 && (
        <ul className={t.chips} aria-label={`Tags on ${fileId}`}>
          {tags.map((tag, i) => (
            <li key={tag}>
              <button
                type="button"
                ref={(el) => {
                  chips.current[i] = el;
                }}
                className={t.chip}
                aria-label={`Remove tag ${tag} from ${fileId}`}
                onClick={() => remove(i)}
              >
                {tag}
                <span className={t.chipX} aria-hidden="true">
                  ×
                </span>
              </button>
            </li>
          ))}
        </ul>
      )}
      <div className={t.add}>
        <input
          ref={input}
          className={t.input}
          value={draft}
          maxLength={TAG_MAX_CHARS + 20}
          list={listId}
          aria-label={`New tag for ${fileId}`}
          aria-describedby={problem ? `${problemId} ${hintId}` : hintId}
          aria-invalid={problem ? true : undefined}
          placeholder="e.g. seized phone"
          onChange={(e) => {
            setDraft(e.target.value);
            if (problem) setProblem("");
          }}
          onKeyDown={(e) => {
            if (e.key === "Enter") {
              e.preventDefault();
              add();
            }
          }}
        />
        <datalist id={listId}>
          {known
            .filter((k) => !tags.some((x) => x.toLocaleLowerCase("en-GB") === k.toLocaleLowerCase("en-GB")))
            .map((k) => (
              <option key={k} value={k} />
            ))}
        </datalist>
        <button type="button" className={`${s.secondary} ${t.addButton}`} onClick={add}>
          Add tag
        </button>
      </div>
      <p id={problemId} className={t.message} role="alert">
        {problem}
      </p>
      <p id={hintId} className={`${s.factNote} ${t.empty}`}>
        {tags.length === 0 && TAGS_HINT}
      </p>
    </div>
  );
}

/** Filter the file list by one tag. "Any tag" shows every file. */
export function TagFilter({
  tags,
  counts,
  active,
  onChoose,
}: {
  tags: string[];
  counts: Record<string, number>;
  active: string | null;
  onChoose: (tag: string | null) => void;
}) {
  if (!tags.length) return null;
  return (
    <div role="group" aria-label="Show files by tag" className={t.filterRow}>
      <span className={t.filterLabel} aria-hidden="true">
        Tags
      </span>
      <button type="button" className={t.filterChip} aria-pressed={active === null} onClick={() => onChoose(null)}>
        Any tag
      </button>
      {tags.map((tag) => (
        <button
          key={tag}
          type="button"
          className={t.filterChip}
          aria-pressed={active === tag}
          aria-label={`Only files tagged ${tag} (${counts[tag] ?? 0})`}
          onClick={() => onChoose(active === tag ? null : tag)}
        >
          {tag}
          <span className={`${t.count} ${s.num}`}>{counts[tag] ?? 0}</span>
        </button>
      ))}
    </div>
  );
}
