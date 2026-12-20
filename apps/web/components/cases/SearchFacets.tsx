"use client";

// The sidebar's "Search" section (RP04): the current run's counts over every hit, by evidence
// type and match source (ticking a source keeps only its hits: the run is read again with that
// facet filter, and the counts stay those of the whole run), by exhibit and by field. Shown only
// while a search is open (`s`).
import { searchApi, sourceName } from "@/lib/api/search";
import v from "./caseView.module.css";
import { useCaseSearch } from "./useCaseSearch";
import x from "@/components/case/evidence/evidence.module.css";
import { useWorkspace } from "./workspace";

const KIND: Record<string, string> = { message: "Message", record: "Record", image: "Image", document: "Document", video: "Video", audio: "Audio", unsupported: "File" };

export function SearchFacets() {
  const { caseData, loc, go } = useWorkspace();
  const run = useCaseSearch();
  if (run.kind !== "ready") return null;
  const r = run.run;
  const f = r.facets;
  const picked = r.breadcrumb.filters.match_sources ?? [];
  const flip = async (source: string) => {
    const next = picked.includes(source) ? picked.filter((x) => x !== source) : [...picked, source];
    const s = loc.params.s;
    if (!s) return;
    const again = await searchApi.rerun(caseData.case_id, s, undefined, { match_sources: next, fields: r.breadcrumb.filters.fields });
    go({ merge: { s: again.search_id } });
  };
  return (
    <section className={x.fGroup} role="group" aria-label="Search" data-testid="search-facets">
      <p className={x.fHead}>
        <span>Search</span>
        <span className={x.fNum} data-testid="search-n-hits">
          {r.n_hits} in {r.n_artifacts_hit}
        </span>
      </p>
      <ul className={x.fRows} aria-label="Matches by type and source">
        {f.by_source.map((c) => (
          <li key={`${c.kind}|${c.match_source}`}>
            <label className={x.fRow}>
              <input
                type="checkbox"
                checked={!picked.length || picked.includes(c.match_source)}
                onChange={() => void flip(c.match_source)}
                aria-label={`${KIND[c.kind] ?? c.kind}, ${sourceName(c.match_source)}`}
              />
              <span className={x.fName}>
                {KIND[c.kind] ?? c.kind} · {sourceName(c.match_source)}
              </span>
              <span className={x.fNum} data-source-count={c.match_source}>
                {c.n_hits}
              </span>
            </label>
          </li>
        ))}
      </ul>
      {f.by_exhibit.length > 0 && (
        <ul className={x.fRows} aria-label="Matches by exhibit">
          {f.by_exhibit.map((c) => (
            <li key={c.file_id} className={x.fStatic}>
              <span className={v.ex}>{c.file_id}</span>
              <span className={x.fNum}>
                {c.n_hits} in {c.n_artifacts}
              </span>
            </li>
          ))}
        </ul>
      )}
      {f.by_field.length > 0 && (
        <ul className={x.fRows} aria-label="Matches by field">
          {f.by_field.map((c) => (
            <li key={`${c.field}|${c.match_source}`} className={x.fStatic}>
              <span className={x.fName}>{c.field}</span>
              <span className={x.fNum}>{c.n_hits}</span>
            </li>
          ))}
        </ul>
      )}
      {r.facets.n_hits !== r.n_hits && <p className={x.fNote}>Counts cover every match; the list shows the ticked sources.</p>}
    </section>
  );
}
