"use client";

// BT05 (experimental) "Sector check" in the record detail pane. For a carrier-record exhibit the
// examiner names the columns that hold the site and sector, the dated inventory exhibit and its
// columns, and the time zone of each file; the check says, per record, whether the record and the
// documented infrastructure agree at the record's time. Conflicts, overlapping effective dates,
// time-zone ambiguity, unresolved changes and missing history are shown as ambiguous or not
// decided, never guessed. Sector records only: no handset location, no attribution to a person.
import { useMemo, useState } from "react";
import { errorText } from "@/lib/api/client";
import type { ArtifactRow, ArtifactSourceStatus } from "@/lib/api/artifacts";
import { sectorsApi, type CaseSectorsResponse, type SectorCheckRow, type SectorInventoryRow } from "@/lib/api/sectors";
import e from "./evidence.module.css";
import s from "./sectors.module.css";
import { ExperimentalNotice } from "@/components/ui/States";
import { StatusLabel } from "@/components/ui/primitives";

const VERDICT: Record<string, string> = {
  agrees: "Record and inventory agree",
  disagrees: "Record and inventory disagree",
  ambiguous: "Ambiguous",
  abstained: "Not decided",
};
const VERDICT_SHORT: Record<string, string> = {
  agrees: "agrees",
  disagrees: "disagrees",
  ambiguous: "ambiguous",
  abstained: "not decided",
};
const REASON: Record<string, string> = {
  valid_at_time: "One inventory row lists this site and sector at this time.",
  period_not_started: "The inventory lists this site and sector, but only from a later date.",
  period_ended: "The inventory lists this site and sector, but its period ended before this time.",
  sector_not_documented: "The inventory lists this site, but never this sector.",
  boundary_uncertain: "The time is too close to an effective date to say which side it is on.",
  overlapping_effective_dates: "More than one inventory row lists this site and sector at this time.",
  conflicting_inventory_rows: "Inventory rows for different physical sectors share this site and sector at this time.",
  unresolved_inventory_change: "Only inventory rows with an unresolved period list this site and sector.",
  history_gap: "The time falls in a gap between two periods of this site and sector.",
  time_zone_ambiguous: "The local time can mean two instants (a clock change) and they give different answers.",
  time_absent: "The record has no time.",
  time_unreadable: "The record's time does not match the declared format.",
  identifier_missing: "The record has no site or no sector.",
  time_zone_undeclared: "A time zone is not declared for the records or the inventory.",
  local_time_nonexistent: "This local time does not exist (the clocks skipped it).",
  site_not_in_inventory: "The inventory does not list this site at all, so it can’t say.",
  before_inventory_history: "The time is before the inventory’s documented history begins.",
  after_inventory_history: "The time is after the inventory’s documented history ends.",
};
const REASON_SHORT: Record<string, string> = {
  valid_at_time: "valid at this time",
  period_not_started: "period not started",
  period_ended: "period ended",
  sector_not_documented: "sector not documented",
  boundary_uncertain: "near an effective date",
  overlapping_effective_dates: "overlapping dates",
  conflicting_inventory_rows: "conflicting rows",
  unresolved_inventory_change: "unresolved change",
  history_gap: "gap in history",
  time_zone_ambiguous: "clock change",
  time_absent: "no time",
  time_unreadable: "time unreadable",
  identifier_missing: "no site or sector",
  time_zone_undeclared: "no time zone declared",
  local_time_nonexistent: "time does not exist",
  site_not_in_inventory: "site not listed",
  before_inventory_history: "before the history",
  after_inventory_history: "after the history",
};
const ROLE: Record<string, string> = {
  valid_at_time: "valid at this time",
  same_identifier: "same site and sector, other period",
  unresolved: "period unresolved",
  uncertain_boundary: "boundary too close",
};
const UNRESOLVED: Record<string, string> = {
  missing_start: "no start date",
  unreadable_period: "period unreadable",
  flagged_status: "flagged as not final",
};

type Form = {
  inventory: string;
  evSite: string;
  evSector: string;
  evZone: string;
  invSite: string;
  invSector: string;
  invTo: string;
  invEntity: string;
  invStatus: string;
  invUnresolved: string;
  invSource: string;
  invZone: string;
};
const BLANK: Form = {
  inventory: "",
  evSite: "",
  evSector: "",
  evZone: "",
  invSite: "",
  invSector: "",
  invTo: "",
  invEntity: "",
  invStatus: "",
  invUnresolved: "",
  invSource: "",
  invZone: "",
};
const opt = (x: string) => (x.trim() ? x.trim() : null);

function documentedTo(c: { open_ended: boolean; documented_to_utc?: string | null }): string {
  if (c.open_ended) return "now (still in force)";
  return c.documented_to_utc ? `${c.documented_to_utc} UTC` : "unknown";
}

function period(r: SectorInventoryRow): string {
  const from = r.effective_from_text ?? "no start";
  const to = r.effective_to_text ?? "still in force";
  return `${from} to ${to}`;
}

export function SectorCheck({ caseId, row, sources }: { caseId: string; row: ArtifactRow; sources: ArtifactSourceStatus[] }) {
  const [form, setForm] = useState<Form>(BLANK);
  const [result, setResult] = useState<CaseSectorsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [all, setAll] = useState(false);
  const others = sources.filter((x) => x.kind === "record" && x.file_id !== row.ref.file_id);
  const set = (k: keyof Form) => (x: { target: { value: string } }) => setForm((f) => ({ ...f, [k]: x.target.value }));
  const inventory = form.inventory || others[0]?.file_id || "";
  const ready = !!(inventory && form.evSite.trim() && form.evSector.trim() && form.invSite.trim() && form.invSector.trim() && form.invTo.trim());

  const run = async () => {
    setBusy(true);
    setError(null);
    try {
      setResult(
        await sectorsApi.check(caseId, {
          events: {
            file_id: row.ref.file_id,
            site_column: form.evSite.trim(),
            sector_column: form.evSector.trim(),
            time_zone: opt(form.evZone),
          },
          inventory: {
            file_id: inventory,
            site_column: form.invSite.trim(),
            sector_column: form.invSector.trim(),
            effective_to_column: form.invTo.trim(),
            entity_column: opt(form.invEntity),
            status_column: opt(form.invStatus),
            unresolved_values: form.invUnresolved
              .split(",")
              .map((x) => x.trim())
              .filter(Boolean),
            source_column: opt(form.invSource),
            time_zone: opt(form.invZone),
          },
        }),
      );
    } catch (err) {
      setResult(null);
      setError(errorText(err, "The sector check could not be run."));
    } finally {
      setBusy(false);
    }
  };

  const loc = row.ref.locator;
  const index = loc.kind === "record" ? loc.record_index : -1;
  const payload = result?.result.payload;
  const mine: SectorCheckRow | undefined = payload?.rows.find((r) => r.ref.file_id === row.ref.file_id && r.ref.record_index === index);
  const counts = useMemo(() => {
    const c: Record<string, number> = {
      agrees: 0,
      disagrees: 0,
      ambiguous: 0,
      abstained: 0,
    };
    for (const r of payload?.rows ?? []) c[r.verdict] = (c[r.verdict] ?? 0) + 1;
    return c;
  }, [payload]);

  return (
    <details className={s.box} data-testid="sector-check">
      <summary>
        Sector check <StatusLabel status="experimental" />
      </summary>
      <div className={s.body}>
        <ExperimentalNotice gate="Inventory matching without a validation population: a sector record is not a handset location and attributes nothing to a person." />
        <p className={s.note} data-testid="sector-note">
          Compares the site and sector each record names with a dated inventory. It concerns sector records only: it is not a handset location and does not
          attribute anything to a person. Times and effective dates are read in the zones you declare.
        </p>
        {others.length === 0 ? (
          <p className={s.note}>Add the dated site/sector inventory as another record exhibit to run this check.</p>
        ) : (
          <form
            className={s.form}
            aria-label="Sector check settings"
            onSubmit={(x) => {
              x.preventDefault();
              void run();
            }}
          >
            <fieldset>
              <legend>These carrier records ({row.ref.file_id})</legend>
              <label className={s.field}>
                Event site column
                <input value={form.evSite} onChange={set("evSite")} />
              </label>
              <label className={s.field}>
                Event sector column
                <input value={form.evSector} onChange={set("evSector")} />
              </label>
              <label className={s.field}>
                Event time zone
                <input value={form.evZone} onChange={set("evZone")} placeholder="Europe/London, UTC or +01:00" />
              </label>
            </fieldset>
            <fieldset>
              <legend>Dated inventory</legend>
              <label className={s.field}>
                Inventory exhibit
                <select value={inventory} onChange={set("inventory")}>
                  {others.map((x) => (
                    <option key={x.file_id} value={x.file_id}>
                      {x.file_id} {x.filename}
                    </option>
                  ))}
                </select>
              </label>
              <label className={s.field}>
                Inventory site column
                <input value={form.invSite} onChange={set("invSite")} />
              </label>
              <label className={s.field}>
                Inventory sector column
                <input value={form.invSector} onChange={set("invSector")} />
              </label>
              <label className={s.field}>
                Effective-to column
                <input value={form.invTo} onChange={set("invTo")} />
              </label>
              <label className={s.field}>
                Physical sector column
                <input value={form.invEntity} onChange={set("invEntity")} placeholder="optional" />
              </label>
              <label className={s.field}>
                Status column
                <input value={form.invStatus} onChange={set("invStatus")} placeholder="optional" />
              </label>
              <label className={s.field}>
                Unresolved status values
                <input value={form.invUnresolved} onChange={set("invUnresolved")} placeholder="comma separated" />
              </label>
              <label className={s.field}>
                Source column
                <input value={form.invSource} onChange={set("invSource")} placeholder="optional" />
              </label>
              <label className={s.field}>
                Inventory time zone
                <input value={form.invZone} onChange={set("invZone")} placeholder="Europe/London, UTC or +01:00" />
              </label>
              <span className={s.note}>
                The effective-from column is the inventory exhibit’s declared time column. Effective-to is exclusive; empty means still in force.
              </span>
            </fieldset>
            <div className={s.actions}>
              <button type="submit" className={e.action} disabled={busy || !ready}>
                {busy ? "Checking…" : "Check sectors"}
              </button>
            </div>
          </form>
        )}
        {error && (
          <p className={e.warn} role="alert">
            {error}
          </p>
        )}
        {payload && (
          <>
            {mine ? (
              <div className={s.verdict} data-testid="sector-verdict" data-verdict={mine.verdict}>
                <b>{VERDICT[mine.verdict]}</b>
                <span>
                  Names site {mine.site ?? "–"}, sector {mine.sector ?? "–"} at <span className={s.mono}>{row.native_time || "(no time)"}</span>
                  {mine.time_utc.length > 0 && <> ({mine.time_utc.map((t) => `${t} UTC`).join(" or ")})</>}.
                </span>
                {mine.reasons.map((r) => (
                  <span key={r}>{REASON[r] ?? r}</span>
                ))}
              </div>
            ) : (
              <p className={s.note}>This record is not in the checked set.</p>
            )}
            {mine && mine.links.length > 0 && (
              <div className={s.scroll}>
                <table className={s.table} aria-label="Inventory rows behind this verdict">
                  <thead>
                    <tr>
                      <th scope="col">Inventory row</th>
                      <th scope="col">Site / sector</th>
                      <th scope="col">Effective (as written)</th>
                    </tr>
                  </thead>
                  <tbody>
                    {mine.links.map((l) => {
                      const inv = payload.inventory[l.inventory_index];
                      if (!inv) return null;
                      return (
                        <tr key={`${l.inventory_index}:${l.role}`}>
                          <td>
                            <span className={s.mono}>
                              {inv.ref.file_id} line {inv.ref.source_row}
                            </span>
                            <span className={s.sub}>{inv.source_text ?? "no source text"}</span>
                          </td>
                          <td>
                            {inv.site} / {inv.sector}
                            <span className={s.sub}>{ROLE[l.role] ?? l.role}</span>
                          </td>
                          <td>
                            {period(inv)}
                            {inv.period === "unresolved" && <> ({UNRESOLVED[inv.unresolved_reason ?? ""] ?? "unresolved"})</>}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
            <p className={s.facts} data-testid="sector-coverage">
              Checked {payload.rows.length} records: {counts.agrees} agree, {counts.disagrees} disagree, {counts.ambiguous} ambiguous, {counts.abstained} not
              decided. Inventory: {payload.coverage.n_rows} rows, {payload.coverage.n_unresolved} unresolved, {payload.coverage.n_sites} sites; documented from{" "}
              {payload.coverage.documented_from_utc ?? "unknown"} UTC to {documentedTo(payload.coverage)}. A site the inventory does not list is not decided.
            </p>
            <div className={s.actions}>
              <button type="button" className={e.action} aria-expanded={all} onClick={() => setAll((x) => !x)}>
                {all ? "Hide checked records" : "Show checked records"}
              </button>
            </div>
            {all && (
              <div className={s.scroll}>
                <table className={s.table} aria-label="Checked records">
                  <thead>
                    <tr>
                      <th scope="col">Record</th>
                      <th scope="col">Site / sector</th>
                      <th scope="col">Result</th>
                    </tr>
                  </thead>
                  <tbody>
                    {payload.rows.map((r) => (
                      <tr
                        key={r.ref.record_index}
                        aria-current={r.ref.record_index === index ? "true" : undefined}
                        data-testid={`sector-row-${r.ref.native_record_id ?? r.ref.record_index}`}
                      >
                        <td>
                          <span className={s.mono}>{r.ref.native_record_id ?? `line ${r.ref.source_row}`}</span>
                          <span className={s.sub}>{r.ref.native_time || "no time"}</span>
                        </td>
                        <td>
                          {r.site ?? "–"} / {r.sector ?? "–"}
                        </td>
                        <td>
                          {VERDICT_SHORT[r.verdict]}
                          <span className={s.sub}>{r.reasons.map((x) => REASON_SHORT[x] ?? x).join(", ")}</span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </>
        )}
      </div>
    </details>
  );
}
