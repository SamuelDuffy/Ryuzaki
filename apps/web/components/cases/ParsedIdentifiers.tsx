"use client";

// XCASE-PHONE: "Parsed identifiers" in the shared inspector. Phone numbers and device ids the
// selected item carries, parsed by ident-v1: each with its original as written, its type, its
// normalized form and status. A number written without a country stays ambiguous (never given
// one). Values are shown on request (the API records the view). For a record exhibit (device or
// cell-sector log) the examiner first declares which columns hold which identifier type.
import { useEffect, useState } from "react";
import type { ArtifactRow } from "@/lib/api/artifacts";
import { errorText } from "@/lib/api/client";
import { identifiersApi, type ArtifactIdentifiersResponse, type IdentifierColumnKind, type IdentifierColumnsState, type ParsedIdentifier } from "@/lib/api/identifiers";
import { buttonClass } from "@/components/ui/primitives";
import { useWorkspace } from "@/components/cases/workspace";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import s from "./sectors.module.css";

const COLUMN_KINDS: { kind: IdentifierColumnKind; label: string }[] = [
  { kind: "phone_number", label: "Phone number column" },
  { kind: "imei", label: "IMEI column" },
  { kind: "serial", label: "Serial number column" },
  { kind: "advertising_id", label: "Advertising id column" },
];
const SOURCE: Record<string, string> = {
  sms_backup_address: "SMS address",
  telegram_shared_contact: "Shared contact",
  record_column: "Column",
};
const TYPE: Record<string, string> = { imei: "IMEI", imeisv: "IMEISV", serial: "Serial", advertising_id: "Advertising id" };
const STATUS: Record<string, string> = {
  e164: "E.164",
  ambiguous: "Ambiguous: no country stated",
  short_code: "Short code (not compared)",
  not_a_number: "Sender name (not compared)",
  invalid: "Not valid (not compared)",
  valid: "Valid",
  check_digit_absent: "Check digit absent",
};
const REASON: Record<string, string> = {
  international_prefix_without_country: "00 prefix, dialling country unknown",
  unknown_country_code: "unassigned country code",
  too_short: "too short",
  too_long: "too long",
  letters: "letters",
  bad_characters: "characters a number does not hold",
  empty: "empty",
  check_digit_failed: "check digit fails",
  wrong_length: "wrong length",
  not_digits: "not digits",
  not_uuid: "not a UUID",
  zeroed: "all zeros (tracking limited)",
};

type Load = { kind: "idle" } | { kind: "loading" } | { kind: "ready"; data: ArtifactIdentifiersResponse } | { kind: "failed"; message: string };

type Described = { type: string; original: string; normalized: string; status: string };
const why = (r: string | null | undefined) => (r && r !== "no_country" ? ` (${REASON[r] ?? r})` : "");

function describe(i: ParsedIdentifier): Described {
  const p = i.phone;
  if (p) return { type: "Phone number", original: p.original, normalized: p.e164 ?? p.digits ?? "", status: `${STATUS[p.status] ?? p.status}${why(p.reason)}` };
  const d = i.device;
  if (!d) return { type: "", original: "", normalized: "", status: "" };
  return { type: TYPE[d.kind] ?? d.kind, original: d.original, normalized: d.value ?? "", status: `${STATUS[d.status] ?? d.status}${why(d.reason)}` };
}

export function ParsedIdentifiers({ caseId, row }: { caseId: string; row: ArtifactRow }) {
  // Only a device log (reader `device_log_csv`) takes an identifier-column declaration; other
  // record exhibits (location CSVs) have none to ask for, and the API answers 404 for them.
  const { manifest } = useWorkspace();
  const record =
    row.kind === "record" && !!manifest?.exhibits.some((x) => x.source.file_id === row.ref.file_id && x.source.importer === "device_log_csv");
  const [load, setLoad] = useState<Load>({ kind: "idle" });
  const [columns, setColumns] = useState<IdentifierColumnsState | null>(null);

  useEffect(() => {
    if (!record) return;
    let live = true;
    identifiersApi
      .columns(caseId, row.ref.file_id)
      .then((c) => live && setColumns(c))
      .catch(() => live && setColumns({ file_id: row.ref.file_id }));
    return () => {
      live = false;
    };
  }, [caseId, record, row.ref.file_id]);

  const show = async () => {
    setLoad({ kind: "loading" });
    try {
      setLoad({ kind: "ready", data: await identifiersApi.parsed(caseId, row.ref) });
    } catch (err) {
      setLoad({ kind: "failed", message: errorText(err, "The identifiers could not be read.") });
    }
  };

  return (
    <section aria-label="Parsed identifiers" data-testid="parsed-identifiers" className={s.body} style={{ paddingTop: 0 }}>
      {record && columns && (
        <ColumnsForm
          caseId={caseId}
          state={columns}
          onSaved={(c) => {
            setColumns(c);
            setLoad({ kind: "idle" });
          }}
        />
      )}
      {load.kind === "idle" && (
        <div>
          <button type="button" className={buttonClass("secondary", { small: true })} onClick={() => void show()}>
            Show identifiers
          </button>
          <p className={s.facts} style={{ marginTop: 6 }}>
            Phone numbers and device ids this item carries, parsed by ident-v1. Showing them is recorded in the case history.
          </p>
        </div>
      )}
      {load.kind === "loading" && <p className={m.muted}>Reading identifiers…</p>}
      {load.kind === "failed" && (
        <p className={e.warn} role="alert">
          {load.message}
        </p>
      )}
      {load.kind === "ready" && <Results data={load.data} />}
    </section>
  );
}

function Results({ data }: { data: ArtifactIdentifiersResponse }) {
  if (data.status === "not_declared")
    return (
      <p className={s.note} data-state="not-declared">
        Not read: declare which columns of this record exhibit hold phone numbers or device ids first.
      </p>
    );
  if (data.status === "not_parsed")
    return (
      <p className={s.note} data-state="not-parsed">
        No reader parses phone numbers or device ids from this kind of item.
      </p>
    );
  if (data.status === "unavailable")
    return (
      <p className={e.warn} data-state="unavailable">
        Unavailable: the exhibit can’t be read as it was added.
      </p>
    );
  if (data.status === "none") return <p className={m.muted}>No phone number or device id in this item.</p>;
  return (
    <>
      <table className={s.table} aria-label="Parsed identifiers">
        <thead>
          <tr>
            <th scope="col">Where</th>
            <th scope="col">Type</th>
            <th scope="col">As written</th>
            <th scope="col">Compared as</th>
            <th scope="col">Status</th>
          </tr>
        </thead>
        <tbody>
          {data.identifiers.map((i, n) => {
            const d = describe(i);
            return (
              <tr key={`${i.source}:${i.item}:${i.column ?? ""}:${n}`} data-status={i.phone?.status ?? i.device?.status}>
                <td>
                  {SOURCE[i.source] ?? i.source}
                  <span className={s.sub}>{i.column ?? `item ${i.item}`}</span>
                </td>
                <td>{d.type}</td>
                <td className={s.mono}>{d.original}</td>
                <td className={s.mono}>{d.normalized || "—"}</td>
                <td>{d.status}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className={s.facts}>
        {data.n_identifiers > data.identifiers.length
          ? `${data.identifiers.length} of ${data.n_identifiers} shown. `
          : ""}
        Parser {data.parser_version}. A number without a stated country is never given one; it is compared only as a collision, never a match.
      </p>
    </>
  );
}

function ColumnsForm({ caseId, state, onSaved }: { caseId: string; state: IdentifierColumnsState; onSaved: (s: IdentifierColumnsState) => void }) {
  const initial = Object.fromEntries(COLUMN_KINDS.map(({ kind }) => [kind, state.declaration?.columns.find((c) => c.kind === kind)?.column ?? ""]));
  const [form, setForm] = useState<Record<string, string>>(initial);
  const [open, setOpen] = useState(!state.declaration);
  const [error, setError] = useState<string | null>(null);
  const declared = state.declaration?.columns ?? [];

  const save = async () => {
    const columns = COLUMN_KINDS.map(({ kind }) => ({ column: (form[kind] ?? "").trim(), kind })).filter((c) => c.column);
    if (!columns.length) return setError("Name at least one column.");
    setError(null);
    try {
      onSaved(await identifiersApi.declare(caseId, state.file_id, { columns }));
      setOpen(false);
    } catch (err) {
      setError(errorText(err, "The declaration was not saved."));
    }
  };

  if (!open)
    return (
      <p className={s.facts} data-testid="identifier-columns">
        Identifier columns: {declared.map((c) => `${c.column} (${COLUMN_KINDS.find((k) => k.kind === c.kind)?.label.replace(" column", "").toLowerCase()})`).join(", ")}{" "}
        <button type="button" className={buttonClass("ghost", { small: true })} onClick={() => setOpen(true)}>
          Change
        </button>
      </p>
    );
  return (
    <form
      className={s.form}
      aria-label="Identifier columns"
      onSubmit={(ev) => {
        ev.preventDefault();
        void save();
      }}
    >
      <fieldset>
        <legend>Identifier columns of this exhibit</legend>
        <p className={s.facts}>Header names, exactly as written. Only these columns are read; nothing is inferred from other columns.</p>
        {COLUMN_KINDS.map(({ kind, label }) => (
          <label key={kind} className={s.field}>
            {label}
            <input value={form[kind] ?? ""} onChange={(ev) => setForm({ ...form, [kind]: ev.target.value })} autoComplete="off" />
          </label>
        ))}
      </fieldset>
      {error && (
        <p className={e.warn} role="alert">
          {error}
        </p>
      )}
      <div>
        <button type="submit" className={buttonClass("secondary", { small: true })}>
          Save columns
        </button>
      </div>
    </form>
  );
}
