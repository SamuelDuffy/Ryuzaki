"use client";

// Connections > Call records (gap 5): carrier CDR exports read with one of two documented
// profiles (normalizer cdr-v1). Every row is listed with its source row: normalized call events,
// and excluded rows with their reasons (ambiguous or skipped local hour, undeclared zone, unknown
// direction, malformed row, a duplicate of a row in this or another upload). Overlapping uploads
// and observed counts per served number and other party are tables of their own. Numbers are
// compared by E.164 form only; nothing here is an identity or location conclusion. Reading the
// rows is recorded by the API before they are shown.
import { useEffect, useMemo, useState } from "react";
import { errorText } from "@/lib/api/client";
import { artifactParam } from "@/lib/api/artifacts";
import { cdrApi, type CdrConnection, type CdrEventRow, type CdrEventsResponse, type CdrOverlap, type CdrProfile } from "@/lib/api/cdr";
import { useWorkspace } from "@/components/cases/workspace";
import { AvailabilityState, Button, ButtonLink, DataTable, Facts, FilterBar, HelpTip, Inspector, InspectorSection, Panel, Timestamp, type Column } from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import { Reading } from "../timeline/states";
import s from "../timeline/timeline.module.css";

const REASON: Record<string, string> = {
  row_malformed: "Malformed row (cell count differs from the header)",
  time_absent: "No start time",
  time_unreadable: "Start time does not read under the profile",
  time_offset_missing: "Start time has no Z or offset",
  time_zone_undeclared: "No time zone declared",
  local_time_ambiguous: "Repeated local hour: two possible instants",
  local_time_nonexistent: "Skipped local hour: the time did not occur",
  event_type_unknown: "Event type not documented by the profile",
  direction_unknown: "Direction not documented by the profile",
  served_number_missing: "No served number",
  other_number_missing: "No other party",
  duration_absent: "No duration",
  duration_unreadable: "Duration does not read",
  duplicate_in_same_upload: "Duplicate of an earlier row in this upload",
  duplicate_in_other_upload: "Duplicate of a row in an earlier upload",
};
const NOTE: Record<string, string> = {
  tower_unreadable: "Cell identifier does not read",
  other_number_not_e164: "Other party has no E.164 form",
  served_number_not_e164: "Served number has no E.164 form",
};
const BASIS: Record<string, string> = {
  utc_by_profile: "UTC (Z)",
  explicit_offset: "Written offset",
  local_declared_zone: "Local time, declared zone",
};
const STATUS: Record<string, string> = { e164: "E.164", ambiguous: "No country", short_code: "Short code", not_a_number: "Not a number", invalid: "Invalid" };

const rowKey = (r: CdrEventRow) => r.artifact_id;
const minutes = (sec: number | null | undefined) => (sec == null ? "" : `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`);
const num = (p: CdrEventRow["record"]["other"]) => (p ? (p.e164 ?? p.original) : "");

function AddExport({ caseId, profiles, onAdded }: { caseId: string; profiles: CdrProfile[]; onAdded: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [profile, setProfile] = useState<string>(profiles[0]?.name ?? "");
  const [zone, setZone] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const chosen = profiles.find((p) => p.name === profile);
  const add = async () => {
    if (!file || !chosen) return;
    setBusy(true);
    setError("");
    try {
      await cdrApi.add(caseId, file, { profile: chosen.name, time_zone: chosen.needs_time_zone && zone.trim() ? zone.trim() : null });
      setFile(null);
      onAdded();
    } catch (err) {
      setError(errorText(err, "The export could not be added."));
    } finally {
      setBusy(false);
    }
  };
  return (
    <form
      className={s.form}
      onSubmit={(e) => {
        e.preventDefault();
        void add();
      }}
      aria-label="Add a carrier export"
    >
      <label className={u.field}>
        Export file (CSV)
        <input type="file" accept=".csv,text/csv" onChange={(e) => setFile(e.target.files?.[0] ?? null)} disabled={busy} />
      </label>
      <label className={u.field}>
        Profile
        <select className={u.input} value={profile} onChange={(e) => setProfile(e.target.value)} disabled={busy}>
          {profiles.map((p) => (
            <option key={p.name} value={p.name}>
              {p.title}
            </option>
          ))}
        </select>
      </label>
      {chosen?.needs_time_zone && (
        <label className={u.field}>
          Time zone of the written times
          <input className={u.input} value={zone} maxLength={64} placeholder="e.g. Europe/London" onChange={(e) => setZone(e.target.value)} disabled={busy} />
        </label>
      )}
      <Button type="submit" variant="primary" small disabled={busy || !file || !chosen}>
        Add export
      </Button>
      {chosen?.needs_time_zone && !zone.trim() && <span className={s.warnText}>Without a declared zone every row is kept but excluded.</span>}
      {error && (
        <span className={s.warnText} role="alert">
          {error}
        </span>
      )}
    </form>
  );
}

export default function CallRecordsView() {
  const w = useWorkspace();
  const caseId = w.caseData.case_id;
  const tz = w.loc.scope.tz || "UTC";
  const [profiles, setProfiles] = useState<CdrProfile[]>([]);
  const [data, setData] = useState<CdrEventsResponse | null>(null);
  const [error, setError] = useState("");
  const [shown, setShown] = useState<"all" | "normalized" | "excluded">("all");
  const [q, setQ] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const [tick, setTick] = useState(0);

  const hasCdr = (w.manifest?.exhibits ?? []).some((x) => x.source.importer === "carrier_cdr_csv");
  useEffect(() => {
    let live = true;
    cdrApi
      .profiles(caseId)
      .then((p) => live && setProfiles([...p.profiles]))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [caseId]);
  useEffect(() => {
    let live = true;
    setError("");
    if (!hasCdr && tick === 0) {
      setData(null);
      return;
    }
    cdrApi
      .events(caseId, { file_ids: w.loc.scope.fileIds })
      .then((d) => live && setData(d))
      .catch((err) => live && setError(errorText(err, "The call records could not be read.")));
    return () => {
      live = false;
    };
  }, [caseId, hasCdr, tick, w.epoch, w.loc.scope.fileIds]);

  const pl = data?.payload;
  const rows = useMemo(() => {
    const needle = q.trim().toLowerCase();
    return (pl?.rows ?? []).filter((r) => {
      if (shown !== "all" && r.status !== shown) return false;
      if (!needle) return true;
      return [num(r.record.served), num(r.record.other), r.record.native_record_id ?? "", ...r.reasons].some((v) => v.toLowerCase().includes(needle));
    });
  }, [pl, shown, q]);
  const sel = pl?.rows.find((r) => r.artifact_id === open) ?? null;

  const cols: Column<CdrEventRow>[] = [
    { id: "src", header: "Source row", cell: (r) => `${r.file_id} line ${r.record.source_line}`, sortValue: (r) => `${r.file_id}.${String(r.record.source_line).padStart(7, "0")}`, nowrap: true, width: "130px" },
    { id: "when", header: "Start", cell: (r) => (r.record.start_utc ? <Timestamp value={r.record.start_utc} zone={tz} /> : <span className={s.mono}>{r.record.native_time || "none"}</span>), sortValue: (r) => r.record.start_utc ?? "", nowrap: true },
    { id: "type", header: "Event", cell: (r) => [r.record.event_type, r.record.direction].filter(Boolean).join(", ") || "unknown", sortValue: (r) => r.record.event_type ?? "" },
    { id: "served", header: "Served number", cell: (r) => <span className={s.mono}>{num(r.record.served)}</span>, sortValue: (r) => num(r.record.served) },
    { id: "other", header: "Other party", cell: (r) => <span className={s.mono}>{num(r.record.other)}</span>, sortValue: (r) => num(r.record.other) },
    { id: "dur", header: "Duration", cell: (r) => minutes(r.record.duration_s), sortValue: (r) => r.record.duration_s ?? -1, align: "end", width: "88px" },
    { id: "status", header: "Status", cell: (r) => (r.status === "normalized" ? "Normalized" : `Excluded: ${r.reasons.map((x) => REASON[x] ?? x).join("; ")}`), sortValue: (r) => r.status },
  ];
  const conCols: Column<CdrConnection>[] = [
    { id: "served", header: "Served number", cell: (c) => <span className={s.mono}>{c.served.compared}</span>, sortValue: (c) => c.served.compared },
    { id: "other", header: "Other party", cell: (c) => <span className={s.mono}>{c.other.compared}</span>, sortValue: (c) => c.other.compared },
    { id: "form", header: "Compared as", cell: (c) => STATUS[c.other.status] ?? c.other.status },
    { id: "n", header: "Events", cell: (c) => c.n_events, sortValue: (c) => c.n_events, align: "end" },
    { id: "dir", header: "Out / in", cell: (c) => `${c.n_outgoing} / ${c.n_incoming}`, align: "end" },
    { id: "kind", header: "Voice / SMS", cell: (c) => `${c.n_voice} / ${c.n_sms}`, align: "end" },
    { id: "dur", header: "Total duration", cell: (c) => minutes(c.total_duration_s), sortValue: (c) => c.total_duration_s, align: "end" },
    { id: "first", header: "First", cell: (c) => <Timestamp value={c.first_utc} zone={tz} />, sortValue: (c) => c.first_utc, nowrap: true },
    { id: "last", header: "Last", cell: (c) => <Timestamp value={c.last_utc} zone={tz} />, sortValue: (c) => c.last_utc, nowrap: true },
  ];
  const ovCols: Column<CdrOverlap>[] = [
    { id: "pair", header: "Uploads", cell: (o) => o.file_ids.join(" and ") },
    { id: "from", header: "Shared period from", cell: (o) => <Timestamp value={o.start_utc} zone={tz} />, nowrap: true },
    { id: "to", header: "to", cell: (o) => <Timestamp value={o.end_utc} zone={tz} />, nowrap: true },
    { id: "dup", header: "In both", cell: (o) => o.n_duplicates, align: "end" },
    { id: "a", header: "Only in first", cell: (o) => o.n_only_first, align: "end" },
    { id: "b", header: "Only in second", cell: (o) => o.n_only_second, align: "end" },
  ];

  return (
    <div className={s.view} data-testid="call-records">
      <Panel
        title="Carrier exports"
        titleId="cdr-add-h"
        flush
        help={
          <HelpTip title="Carrier exports">
            Each export is read with one documented profile: an explicit map of which column holds the number, event type, direction, time, duration and cell. Values are kept as
            written. No zone is inferred and no code is guessed; a row that does not read is listed with its reason.
          </HelpTip>
        }
      >
        {profiles.length > 0 && <AddExport caseId={caseId} profiles={profiles} onAdded={() => void w.refresh().then(() => setTick((t) => t + 1))} />}
        {pl && pl.exhibits.length > 0 && (
          <div className={s.pad}>
            <DataTable
              caption="Carrier exports in scope"
              columns={[
                { id: "f", header: "Exhibit", cell: (x) => x.file_id },
                { id: "p", header: "Profile", cell: (x) => profiles.find((p) => p.name === x.profile)?.title ?? x.profile },
                { id: "z", header: "Declared zone", cell: (x) => x.time_zone ?? "none" },
                { id: "n", header: "Rows", cell: (x) => x.n_rows, align: "end" },
                { id: "ok", header: "Normalized", cell: (x) => x.n_normalized, align: "end" },
                { id: "ex", header: "Excluded", cell: (x) => x.n_excluded, align: "end" },
                { id: "st", header: "State", cell: (x) => (x.state === "readable" ? "Read" : "Unavailable") },
              ]}
              rows={[...pl.exhibits]}
              rowKey={(x) => x.file_id}
            />
          </div>
        )}
      </Panel>
      {error && (
        <AvailabilityState kind="error" title="The call records could not be read." role="alert" inline>
          {error}
        </AvailabilityState>
      )}
      {!pl && !error && hasCdr && <Reading />}
      {!hasCdr && !pl && (
        <AvailabilityState kind="empty" title="No carrier export in this case" inline>
          Add an export above with its profile.
        </AvailabilityState>
      )}
      {pl && (
        <>
          <Panel title="Call records" titleId="cdr-rows-h" flush meta={`${pl.n_normalized} normalized, ${pl.n_excluded} excluded of ${pl.n_rows}`}>
            <FilterBar query={q} onQuery={setQ} count={`${rows.length} rows`} active={!!q || shown !== "all"} onReset={() => { setQ(""); setShown("all"); }}>
              <label className={u.field}>
                Show
                <select className={u.input} value={shown} onChange={(e) => setShown(e.target.value as typeof shown)} aria-label="Rows to show">
                  <option value="all">All rows</option>
                  <option value="normalized">Normalized only</option>
                  <option value="excluded">Excluded only</option>
                </select>
              </label>
            </FilterBar>
            <DataTable
              caption="Call records"
              hideCaption
              columns={cols}
              rows={rows}
              rowKey={rowKey}
              activeKey={open}
              onActiveChange={(k) => setOpen(k)}
              rowAttrs={(r) => ({ "data-cdr": `${r.file_id}:${r.record.record_index}`, "data-status": r.status })}
              empty="No rows match."
              maxHeight="60vh"
            />
            {pl.truncated && <p className={s.note}>Only the first rows are listed; the counts cover every row.</p>}
          </Panel>
          <Panel title="Overlapping uploads" titleId="cdr-ov-h" flush meta={`${pl.overlaps.length}`}>
            <DataTable caption="Overlapping uploads" hideCaption columns={ovCols} rows={[...pl.overlaps]} rowKey={(o) => o.file_ids.join("-")} empty="No two exports cover the same period." />
          </Panel>
          <Panel
            title="Observed connections"
            titleId="cdr-con-h"
            flush
            meta={`${pl.connections.length}`}
            help={
              <HelpTip title="Observed connections">
                Normalized events per served number and other party, duplicates counted once. A number without an E.164 form is compared as written and never merged with one that has
                one. Counts are observations, not an association between people.
              </HelpTip>
            }
          >
            <DataTable caption="Observed connections" hideCaption columns={conCols} rows={[...pl.connections]} rowKey={(c) => `${c.served.compared}|${c.other.status}|${c.other.compared}`} empty="No normalized events." />
          </Panel>
        </>
      )}
      {sel && (
        <Inspector title={`${sel.file_id} line ${sel.record.source_line}`} subtitle={sel.status === "normalized" ? "Normalized call record" : "Excluded call record"} onClose={() => setOpen(null)}>
          <InspectorSection title="Normalized">
            <Facts
              items={[
                ["Status", sel.status === "normalized" ? "Normalized" : sel.reasons.map((x) => REASON[x] ?? x).join("; ")],
                ["Start (UTC)", sel.record.start_utc ? <Timestamp key="t" value={sel.record.start_utc} zone="UTC" /> : "not placed"],
                ["Time basis", sel.record.time_basis ? (BASIS[sel.record.time_basis] ?? sel.record.time_basis) : "none"],
                ...(sel.record.candidate_utc.length ? ([["Possible instants", sel.record.candidate_utc.map((t) => t.replace("+00:00", "Z")).join(" or ")]] as [string, string][]) : []),
                ["Event", [sel.record.event_type, sel.record.direction].filter(Boolean).join(", ") || "unknown"],
                ["Served number", sel.record.served ? `${num(sel.record.served)} (${STATUS[sel.record.served.status]})` : "not assigned"],
                ["Other party", sel.record.other ? `${num(sel.record.other)} (${STATUS[sel.record.other.status]})` : "not assigned"],
                ["Duration", sel.record.duration_s == null ? "none" : `${sel.record.duration_s} s`],
                ...sel.record.towers.map((t) => [`${t.role === "first" ? "First" : "Last"} cell`, t.status === "read" ? [t.mcc, t.mnc, t.lac, t.cell_id].filter(Boolean).join("-") : t.status] as [string, string]),
                ...(sel.record.notes.length ? ([["Notes", sel.record.notes.map((n) => NOTE[n] ?? n).join("; ")]] as [string, string][]) : []),
                ...(sel.duplicate_of ? ([["Duplicate of", `${sel.duplicate_of.file_id} record ${"record_index" in sel.duplicate_of.locator ? sel.duplicate_of.locator.record_index : ""}`]] as [string, string][]) : []),
              ]}
            />
          </InspectorSection>
          <InspectorSection title="As written">
            <Facts items={sel.record.raw.map((c) => [c.column, <span key={c.column} className={s.mono}>{c.value}{c.truncated ? " (cut)" : ""}</span>] as [string, React.ReactNode])} />
          </InspectorSection>
          <div className={s.actions}>
            <ButtonLink small href={`/case/${caseId}#evidence?f=${sel.file_id}&x=${artifactParam(sel.ref)}`}>
              Open source record
            </ButtonLink>
          </div>
        </Inspector>
      )}
    </div>
  );
}
