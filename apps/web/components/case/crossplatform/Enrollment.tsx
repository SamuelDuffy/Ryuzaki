"use client";

// The cross-platform enrollment record (Phase 10 new-data collection): pseudonymous specimens with
// declared consent and independent linkage, ordered units, and usable independent units per
// direction and truth cell against the planning floor. Counts only.
import { useState, type FormEvent } from "react";
import {
  crossPlatformApi,
  type EnrollmentCell,
  type EnrollmentRecord,
  type EnrollmentSpecimen,
  type EnrollmentSpecimenRequest,
  type EnrollmentUnit,
  type Platform,
  type WritingRegister,
} from "@/lib/api/crossPlatform";
import { Button, DataTable, HelpTip, Panel, type Column } from "@/components/ui";
import { Control, kit as k } from "../analysis/kit";
import { dirText, PLATFORMS, PLATFORM_TEXT, problem, REGISTERS, SPECIMEN_PROBLEM, TRUTH, UNIT_PROBLEM } from "./labels";
import x from "./crossPlatform.module.css";

const EMPTY_SPECIMEN: EnrollmentSpecimenRequest = {
  author_key: "",
  platform: "discord",
  writing_register: "chat",
  date: "",
  consent_declared: false,
  linkage_declared: false,
  previously_scored: false,
  split: "dev",
  thread_group: "",
  source_family: "",
  copy_family: "",
  n_messages: 0,
};

export function Enrollment({ caseId, record, onRecord }: { caseId: string; record: EnrollmentRecord | null; onRecord: (r: EnrollmentRecord) => void }) {
  const [f, setF] = useState<EnrollmentSpecimenRequest>(EMPTY_SPECIMEN);
  const [unit, setUnit] = useState({ k: "", q: "" });
  const [err, setErr] = useState("");
  const set = <K extends keyof EnrollmentSpecimenRequest>(key: K, v: EnrollmentSpecimenRequest[K]) => setF({ ...f, [key]: v });
  const run = async (fn: () => Promise<EnrollmentRecord>) => {
    setErr("");
    try {
      onRecord(await fn());
      return true;
    } catch (e) {
      setErr(problem(e));
      return false;
    }
  };
  const addSpecimen = async (ev: FormEvent) => {
    ev.preventDefault();
    if (!f.author_key || !f.date || !f.thread_group || !f.source_family || !f.copy_family) return setErr("Fill in the key, date and the three group labels.");
    if (await run(() => crossPlatformApi.addSpecimen(caseId, f))) setF({ ...EMPTY_SPECIMEN, platform: f.platform, split: f.split });
  };
  const addUnit = async (ev: FormEvent) => {
    ev.preventDefault();
    if (!unit.k || !unit.q) return setErr("Choose the known and the questioned specimen.");
    if (await run(() => crossPlatformApi.addUnit(caseId, unit.k, unit.q))) setUnit({ k: "", q: "" });
  };
  const specimens = record?.specimens ?? [];
  const short = (id: string) => {
    const s = specimens.find((x) => x.specimen_id === id);
    return s ? `${s.author_key} · ${PLATFORM_TEXT[s.platform]} · ${s.split}` : id.slice(0, 8);
  };
  const specimenCols: Column<EnrollmentSpecimen>[] = [
    { id: "k", header: "Key", cell: (s) => s.author_key, sortValue: (s) => s.author_key, width: "110px" },
    { id: "p", header: "Platform", cell: (s) => PLATFORM_TEXT[s.platform], width: "110px" },
    { id: "sp", header: "Split", cell: (s) => s.split, width: "60px" },
    { id: "n", header: "Messages", cell: (s) => s.n_messages, align: "end", width: "90px" },
    { id: "d", header: "Declared", cell: (s) => `${s.consent_declared ? "consent" : "no consent"}, ${s.linkage_declared ? "linkage" : "no linkage"}` },
    { id: "pr", header: "Problems", cell: (s) => (s.problems.length ? s.problems.map((x) => SPECIMEN_PROBLEM[x] ?? x).join("; ") : "None") },
    { id: "w", header: "", headerText: "Withdraw", cell: (s) => <Button small onClick={() => void run(() => crossPlatformApi.withdrawEntry(caseId, s.specimen_id))}>Withdraw</Button>, width: "100px" },
  ];
  const unitCols: Column<EnrollmentUnit>[] = [
    { id: "k", header: "Known", cell: (u) => short(u.known_specimen_id) },
    { id: "q", header: "Questioned", cell: (u) => short(u.questioned_specimen_id) },
    { id: "t", header: "Truth (declared linkage)", cell: (u) => TRUTH[u.truth], width: "150px" },
    { id: "u", header: "Counted", cell: (u) => (u.usable ? "Yes" : `No: ${u.problems.map((x) => UNIT_PROBLEM[x] ?? x).join("; ")}`) },
    { id: "w", header: "", headerText: "Withdraw", cell: (u) => <Button small onClick={() => void run(() => crossPlatformApi.withdrawEntry(caseId, u.unit_id))}>Withdraw</Button>, width: "100px" },
  ];
  const cellCols: Column<EnrollmentCell>[] = [
    { id: "d", header: "Direction", cell: (c) => dirText(c.direction.known_platform, c.direction.questioned_platform) },
    { id: "t", header: "Truth", cell: (c) => TRUTH[c.truth], width: "150px" },
    { id: "n", header: "Usable units", cell: (c) => c.n_usable, align: "end", width: "110px" },
    { id: "f", header: "Planning floor", cell: (c) => c.planning_floor, align: "end", width: "120px" },
    { id: "r", header: "Still needed", cell: (c) => c.n_remaining, align: "end", width: "110px" },
  ];

  return (
    <Panel
      title="Enrollment record (new-data collection)"
      titleId="xp-enrol-h"
      help={
        <HelpTip title="Enrollment record">
          Pseudonymous specimens from an independent enrollment process. Consent and the independent linkage check are your declarations of that process, recorded and not verified here.
          Units are counted per ordered direction and truth; a unit reusing a counted specimen is not independent. Counts only: nothing is scored.
        </HelpTip>
      }
    >
      <div className={k.setup}>
        <form onSubmit={addSpecimen} aria-label="Add a specimen" className={k.controls}>
          <Control label="Key">
            <input className={k.select} aria-label="Specimen key" value={f.author_key} onChange={(e) => set("author_key", e.target.value)} placeholder="w01" size={8} />
          </Control>
          <Control label="Platform">
            <select aria-label="Specimen platform" className={k.select} value={f.platform} onChange={(e) => set("platform", e.target.value as Platform)}>
              {PLATFORMS.map(([v, t]) => (
                <option key={v} value={v}>
                  {t}
                </option>
              ))}
            </select>
          </Control>
          <Control label="Register">
            <select aria-label="Specimen register" className={k.select} value={f.writing_register} onChange={(e) => set("writing_register", e.target.value as WritingRegister)}>
              {REGISTERS.map(([v, t]) => (
                <option key={v} value={v}>
                  {t}
                </option>
              ))}
            </select>
          </Control>
          <Control label="Date">
            <input type="date" className={k.select} aria-label="Specimen date" value={f.date} onChange={(e) => set("date", e.target.value)} />
          </Control>
          <Control label="Split">
            <select aria-label="Specimen split" className={k.select} value={f.split} onChange={(e) => set("split", e.target.value as EnrollmentSpecimenRequest["split"])}>
              <option value="dev">dev</option>
              <option value="cal">cal</option>
              <option value="final">final</option>
            </select>
          </Control>
          <Control label="Thread group">
            <input className={k.select} aria-label="Thread group" value={f.thread_group} onChange={(e) => set("thread_group", e.target.value)} size={6} />
          </Control>
          <Control label="Source family">
            <input className={k.select} aria-label="Source family" value={f.source_family} onChange={(e) => set("source_family", e.target.value)} size={6} />
          </Control>
          <Control label="Copy family">
            <input className={k.select} aria-label="Copy family" value={f.copy_family} onChange={(e) => set("copy_family", e.target.value)} size={6} />
          </Control>
          <Control label="Messages">
            <input type="number" min={0} className={k.select} aria-label="Messages" value={f.n_messages} onChange={(e) => set("n_messages", Number(e.target.value) || 0)} style={{ width: 80 }} />
          </Control>
          <label className={x.check}>
            <input type="checkbox" checked={f.consent_declared} onChange={(e) => set("consent_declared", e.target.checked)} /> Consent declared
          </label>
          <label className={x.check}>
            <input type="checkbox" checked={f.linkage_declared} onChange={(e) => set("linkage_declared", e.target.checked)} /> Independent linkage declared
          </label>
          <label className={x.check}>
            <input type="checkbox" checked={f.previously_scored} onChange={(e) => set("previously_scored", e.target.checked)} /> Previously scored
          </label>
          <Button type="submit" small>
            Add specimen
          </Button>
        </form>
        <form onSubmit={addUnit} aria-label="Add a unit" className={k.controls}>
          <Control label="Known specimen">
            <select aria-label="Known specimen" className={k.select} value={unit.k} onChange={(e) => setUnit({ ...unit, k: e.target.value })}>
              <option value="">Choose</option>
              {specimens.map((s) => (
                <option key={s.specimen_id} value={s.specimen_id}>
                  {short(s.specimen_id)}
                </option>
              ))}
            </select>
          </Control>
          <Control label="Questioned specimen">
            <select aria-label="Questioned specimen" className={k.select} value={unit.q} onChange={(e) => setUnit({ ...unit, q: e.target.value })}>
              <option value="">Choose</option>
              {specimens.map((s) => (
                <option key={s.specimen_id} value={s.specimen_id}>
                  {short(s.specimen_id)}
                </option>
              ))}
            </select>
          </Control>
          <Button type="submit" small>
            Add unit
          </Button>
        </form>
        {err && (
          <span className={k.problem} role="alert">
            {err}
          </span>
        )}
      </div>
      {record && (
        <div className={x.tables}>
          <DataTable caption="Usable independent units per direction and truth" columns={cellCols} rows={[...record.cells]} rowKey={(c) => `${c.direction.known_platform}.${c.direction.questioned_platform}.${c.truth}`} empty="No unit counted yet." data-testid="xp-cells" />
          <p className={k.sub}>{record.planning_source}</p>
          <DataTable caption="Specimens" columns={specimenCols} rows={[...record.specimens]} rowKey={(s) => s.specimen_id} empty="No specimen yet." data-testid="xp-specimens" />
          <DataTable caption="Units (known specimen, then questioned specimen)" columns={unitCols} rows={[...record.units]} rowKey={(u) => u.unit_id} empty="No unit yet." data-testid="xp-units" />
        </div>
      )}
    </Panel>
  );
}
