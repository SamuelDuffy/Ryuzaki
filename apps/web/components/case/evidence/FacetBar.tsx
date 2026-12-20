"use client";

// Evidence facets above the list (case-first-ui.md: "facets above the list"): one menu per facet
// (Review, Mentions, File checks, Fields; Search while a search is open). Each button names its
// active choice, so the filters in force are always visible without opening a menu. The menus'
// content stays mounted (hidden while closed) so its counts are read once and kept. Escape or a
// click outside closes a menu and returns focus to its button. Every choice is a URL key (ids
// only), so reload and Back keep it.
import { useEffect, useRef, useState, type ReactNode } from "react";
import type { ArtifactFacets, FieldName } from "@/lib/api/artifacts";
import { STATE_NAME, type ReviewStateFilter } from "@/lib/api/review";
import { TYPE_NAME } from "@/lib/api/entities";
import { FILE_CHECK_FILTERS } from "@/lib/api/fileChecks";
import { Button, Icon } from "@/components/ui";
import { ReviewFacets } from "@/components/cases/ReviewFacets";
import { MentionFacets } from "@/components/cases/MentionFacets";
import { SearchFacets } from "@/components/cases/SearchFacets";
import { FileCheckFacets, fileCheckFilters } from "@/components/cases/FileChecks";
import { useWorkspace } from "@/components/cases/workspace";
import x from "./evidence.module.css";

const FIELD_NAME: Record<FieldName, string> = {
  time: "Time",
  account: "Account",
  conversation: "Conversation",
  native_id: "Native id",
  reply: "Reply",
  text: "Text",
  dimensions: "Pixel size",
  location: "Location",
  pages: "Pages",
  streams: "Streams",
};

function FacetMenu({ id, label, value, active, wide, help, children }: { id: string; label: string; value?: string; active?: boolean; wide?: boolean; help?: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const btn = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!open) return;
    const down = (e: MouseEvent) => {
      if (box.current && !box.current.contains(e.target as Node)) setOpen(false);
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.preventDefault();
        setOpen(false);
        btn.current?.focus();
      }
    };
    document.addEventListener("mousedown", down);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("mousedown", down);
      document.removeEventListener("keydown", key);
    };
  }, [open]);
  return (
    <div className={x.facet} ref={box}>
      <button
        ref={btn}
        type="button"
        className={x.facetBtn}
        aria-expanded={open}
        aria-controls={`facet-${id}`}
        data-active={active || undefined}
        data-facet={id}
        onClick={() => setOpen((o) => !o)}
      >
        {label}
        {value && <span className={x.facetValue}>{value}</span>}
        <Icon name="chevron-down" size={12} />
      </button>
      <div id={`facet-${id}`} className={x.facetPop} data-wide={wide || undefined} hidden={!open}>
        {children}
        {help && <p className={x.facetHelp}>{help}</p>}
      </div>
    </div>
  );
}

function FieldCoverage({ facets }: { facets: ArtifactFacets }) {
  const names = Object.keys(FIELD_NAME) as FieldName[];
  return (
    <table className={x.fieldTable} aria-label="Fields in this selection">
      <thead>
        <tr>
          <th scope="col">Field</th>
          <th scope="col">Has it</th>
          <th scope="col">Missing</th>
          <th scope="col">Not read</th>
        </tr>
      </thead>
      <tbody>
        {names.map((n) => (
          <tr key={n} data-field={n}>
            <td>{FIELD_NAME[n]}</td>
            <td>{facets.provided[n]}</td>
            <td>{facets.missing[n]}</td>
            <td>{facets.unsupported[n]}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

const join = (xs: string[]) => (xs.length > 2 ? `${xs.length} chosen` : xs.join(", "));

export function FacetBar({ facets, listFilters }: { facets: ArtifactFacets | null; listFilters: boolean }) {
  const { loc, go } = useWorkspace();
  const p = loc.params;
  const states = (p.rv ?? "").split(",").filter(Boolean) as ReviewStateFilter[];
  const review = [...states.map((s) => STATE_NAME[s]), ...(p.bm === "1" ? ["Bookmarked"] : []), ...(p.tg ? ["a tag"] : [])];
  const mn = p.mn ?? "";
  let mention = "";
  if (mn.startsWith("e.")) mention = "an entity";
  else if (mn.startsWith("g.")) mention = "a string group";
  else if (mn) mention = (TYPE_NAME as Record<string, string | undefined>)[mn] ?? mn;
  const fc = fileCheckFilters(p.fc).map((f) => FILE_CHECK_FILTERS.find((d) => d.key === f)?.name ?? f);
  const any = review.length > 0 || !!mn || fc.length > 0;
  return (
    <div className={x.facets} role="group" aria-label="Evidence filters" data-testid="evidence-facets">
      <span className={x.facetsLabel}>
        <Icon name="filter" size={13} /> Filters
      </span>
      <FacetMenu id="review" label="Review" value={join(review)} active={review.length > 0} help="Review state, bookmarks and tags narrow this list; the search itself is not changed.">
        <ReviewFacets />
      </FacetMenu>
      <FacetMenu id="mentions" label="Mentions" value={mention} active={!!mn} help="Rows with a mention of this type, entity or string. Mention values are never shown here.">
        <MentionFacets />
      </FacetMenu>
      <FacetMenu id="file-checks" label="File checks" value={join(fc)} active={fc.length > 0} wide help="Type mismatches and hash-set matches, checked on this computer only.">
        <FileCheckFacets />
      </FacetMenu>
      {p.s && (
        <FacetMenu id="search" label="Search" value="matches by source" active wide help="Counts cover every match of the run. Unticking a source runs the search again without it.">
          <SearchFacets />
        </FacetMenu>
      )}
      {facets && (
        <FacetMenu id="fields" label="Fields" wide help="For each field: rows that have it, rows whose reader reads it but that lack it, and rows whose reader can't read it.">
          <FieldCoverage facets={facets} />
        </FacetMenu>
      )}
      {any && listFilters && (
        <Button variant="ghost" small icon="reset" onClick={() => go({ merge: { rv: undefined, bm: undefined, tg: undefined, mn: undefined, fc: undefined, op: undefined } })}>
          Clear filters
        </Button>
      )}
      {any && !listFilters && <span className={x.selWhy}>These filters do not apply to this view.</span>}
    </div>
  );
}
