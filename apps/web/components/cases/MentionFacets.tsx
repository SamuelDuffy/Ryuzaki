"use client";

// Optional 11: the sidebar's mention filters (the ScopeSidebar `sections` slot), on the Evidence
// tab. One radio row per mention type, per examiner entity and per string group that needs
// attention (one string in several exhibits, linked to several entities, or partly linked),
// with counts over the whole case. Choosing one filters the artifact table through the URL key
// `mn` (a type, `e.<entity id>` or `g.<group id>`; never a value). Entity labels are the
// examiner's own; mention values are never shown here.
import { useCallback, useEffect, useState } from "react";
import { entitiesApi, onEntities, TYPE_NAME, type EntitiesOverview } from "@/lib/api/entities";
import m from "./modules.module.css";
import r from "./review.module.css";
import { useWorkspace } from "./workspace";

function groupText(g: EntitiesOverview["groups"][number]): string {
  const parts = [`${g.n_mentions} mentions`];
  if (g.n_namespaces > 1) parts.push(`${g.n_namespaces} namespaces`);
  if (g.entity_ids.length > 1) parts.push(`${g.entity_ids.length} entities`);
  else if (g.entity_ids.length && g.n_unlinked) parts.push(`${g.n_unlinked} not linked`);
  return `Same string · ${parts.join(" · ")}`;
}

export function MentionFacets() {
  const { caseData, loc, go, epoch } = useWorkspace();
  const caseId = caseData.case_id;
  const enabled = loc.tab === "evidence";
  const [ov, setOv] = useState<EntitiesOverview | null>(null);
  const load = useCallback(() => {
    entitiesApi
      .overview(caseId)
      .then(setOv)
      .catch(() => setOv(null));
  }, [caseId]);
  useEffect(() => {
    if (enabled) load();
  }, [enabled, load, epoch]);
  useEffect(() => onEntities(load), [load]);

  if (!enabled) return null;
  const mn = loc.params.mn ?? "";
  const pick = (v: string | undefined) => go({ merge: { mn: v, op: undefined } });
  const types = (ov?.types ?? []).filter((t) => t.n_mentions > 0);
  const total = types.reduce((a, t) => a + t.n_mentions, 0);
  const row = (key: string, value: string | undefined, name: string, n: number | null) => (
    <li key={key}>
      <label className={r.facetRow}>
        <input type="radio" name="mention-filter" checked={mn === (value ?? "")} onChange={() => pick(value)} />
        <span className={r.facetName}>{name}</span>
        {n !== null && <span className={r.facetNum}>{n.toLocaleString("en-GB")}</span>}
      </label>
    </li>
  );

  return (
    <section className={m.sideSec} role="group" aria-label="Mentions" data-testid="mention-facets">
      <p className={m.listHead}>
        <span>Mentions</span>
        <span className={m.listCount}>{ov ? total.toLocaleString("en-GB") : "–"}</span>
      </p>
      <ul className={m.rows} aria-label="Mention types">
        {row("any", undefined, "Any or none", null)}
        {types.map((t) => row(t.type, t.type, TYPE_NAME[t.type], t.n_messages))}
      </ul>
      {ov && ov.entities.length > 0 && (
        <>
          <p className={m.listHead}>
            <span>Entities</span>
            <span className={m.listCount}>{ov.entities.length}</span>
          </p>
          <ul className={m.rows} aria-label="Entities">
            {ov.entities.map((e) => row(e.entity_id, `e.${e.entity_id}`, e.label, e.links.length))}
          </ul>
        </>
      )}
      {ov && ov.groups.length > 0 && (
        <>
          <p className={m.listHead}>
            <span>Needs attention</span>
            <span className={m.listCount}>{ov.groups.length}</span>
          </p>
          <ul className={m.rows} aria-label="Strings that need attention">
            {ov.groups.map((g) => row(g.group_id, `g.${g.group_id}`, groupText(g), null))}
          </ul>
        </>
      )}
      {mn.startsWith("g.") && !ov?.groups.some((g) => `g.${g.group_id}` === mn) && (
        <ul className={m.rows}>{row(mn, mn, "Same string as the selected mention", null)}</ul>
      )}
    </section>
  );
}
