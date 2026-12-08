"use client";

// The case's files as tiles, with the usable / needs-attention filter and the tag filter.
// Remount it (new `key`) to reset both filters, e.g. after files are added.
import { useState } from "react";
import { isUsableFile, type CaseFile, type WsRules } from "@/lib/caseWorkspace";
import { caseTags, hasTag, type FileTags } from "@/lib/tags";
import { TagFilter, TileTags } from "./FileTags";
import s from "./workspace.module.css";

type Filter = "all" | "usable" | "attention";

function tileStatus(f: CaseFile, rules: WsRules): { text: string; ok: boolean } {
  if (f.structure) return { text: "Needs a field mapping", ok: false };
  if (f.origin === "upload" && f.problem) return { text: "Couldn’t be read", ok: false };
  if (f.register === "none") return { text: "Needs extracting before use", ok: false };
  const rule = rules.byRegister[f.register];
  if (!rule) return { text: "Can’t be compared: no calibration", ok: false };
  const usable = f.accounts.filter((a) => a.messages >= rule.minQuestioned).length;
  const total = f.accounts.length + (f.smallAccounts?.length ?? 0);
  if (total === 1) return { text: usable ? "1 account, usable" : "1 account, too short", ok: usable > 0 };
  if (usable === total) return { text: `All ${total} accounts usable`, ok: true };
  return { text: `${usable} of ${total} accounts usable`, ok: usable > 0 };
}

const passes = (key: Filter, usable: boolean) => key === "all" || (key === "usable") === usable;

export function FileGrid({
  files,
  rules,
  tags,
  selected,
  onSelect,
  status,
  onStatus,
}: {
  files: CaseFile[];
  rules: WsRules;
  tags: FileTags;
  selected: string;
  onSelect: (id: string, scroll: boolean) => void;
  /** Screen-reader status for filtering and tagging. */
  status: string;
  onStatus: (text: string) => void;
}) {
  const [filter, setFilter] = useState<Filter>("all");
  const [tagFilter, setTagFilter] = useState<string | null>(null);
  const allTags = caseTags(tags, files.map((f) => f.id));
  const tagCounts = Object.fromEntries(allTags.map((t) => [t, files.filter((f) => hasTag(tags[f.id] ?? [], t)).length]));
  // A filter on a tag that no file has any more shows every file again.
  const activeTag = tagFilter && allTags.find((t) => hasTag([t], tagFilter)) ? tagFilter : null;
  const visibleFor = (key: Filter, tag: string | null) =>
    files.filter((f) => passes(key, isUsableFile(f, rules)) && (!tag || hasTag(tags[f.id] ?? [], tag)));
  const shown = visibleFor(filter, activeTag);
  const nUsable = files.filter((f) => isUsableFile(f, rules)).length;
  const filters: { key: Filter; label: string }[] = [
    { key: "all", label: `All ${files.length}` },
    { key: "usable", label: `Usable ${nUsable}` },
    { key: "attention", label: `Needs attention ${files.length - nUsable}` },
  ];
  /** Keep a visible file selected when a filter hides the current one. */
  const keepVisible = (visible: CaseFile[]) => {
    if (!visible.some((f) => f.id === selected) && visible[0]) onSelect(visible[0].id, false);
  };
  const chooseFilter = (key: Filter) => {
    setFilter(key);
    keepVisible(visibleFor(key, activeTag));
  };
  const chooseTag = (tag: string | null) => {
    setTagFilter(tag);
    const visible = visibleFor(filter, tag);
    keepVisible(visible);
    const n = `${visible.length} file${visible.length === 1 ? "" : "s"}`;
    onStatus(tag ? `Showing ${n} tagged ${tag}.` : `Showing ${n}, any tag.`);
  };

  return (
    <section aria-labelledby="pool-title" className={s.pool}>
      <div className={s.poolHead}>
        <h2 id="pool-title" className={s.h2}>
          Files in this case
        </h2>
        <div role="group" aria-label="Show files" className={s.filters}>
          {filters.map((fl) => (
            <button
              key={fl.key}
              type="button"
              className={s.filter}
              aria-pressed={filter === fl.key}
              onClick={() => chooseFilter(fl.key)}
            >
              {fl.label}
            </button>
          ))}
        </div>
      </div>
      <TagFilter tags={allTags} counts={tagCounts} active={activeTag} onChoose={chooseTag} />
      <p className={s.srOnly} role="status">
        {status}
      </p>
      {shown.length === 0 && <p className={s.factNote}>No files match these filters.</p>}
      <div className={s.grid}>
        {shown.map((f) => {
          const st = tileStatus(f, rules);
          return (
            <button
              key={f.id}
              type="button"
              className={s.tile}
              aria-pressed={f.id === selected}
              aria-controls="file-detail"
              onClick={() => onSelect(f.id, true)}
            >
              <span className={s.tileTop}>
                <span className={s.exhibit}>
                  <span className={s.exhibitHole} aria-hidden="true" />
                  {f.id}
                </span>
                <span className={s.tileSize}>{f.size}</span>
              </span>
              <span className={s.tileName}>{f.name}</span>
              <span className={s.tileDesc}>
                {f.format}. {f.covers}.
              </span>
              <TileTags tags={tags[f.id] ?? []} />
              <span className={st.ok ? s.statusOk : s.statusProblem}>{st.text}</span>
            </button>
          );
        })}
      </div>
    </section>
  );
}
