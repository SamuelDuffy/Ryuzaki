"use client";

// XCASE: "Seen in other cases" in the artifact detail pane. On request (each query is audited in
// this case and in every pool case it searches), the selected artifact's identifiers (file
// SHA-256, platform account id, email addresses, and from xcase-v2 phone numbers and device ids;
// xcase-v3: carrier CDR numbers and numbers from confirmed number-to-alias links)
// are looked up in the other cases of this case's
// correlation pool. One row per hit: the identifier, the other case, the exhibit and field there,
// and whether it is a match (identical value) or a collision (same display name only: never a
// match). Identifiers and refs only; no message text. Pool membership is set in Overview.
import { useState } from "react";
import { api, errorText, ApiError } from "@/lib/api/client";
import type { ArtifactRef } from "@/lib/api/artifacts";
import { artifactParam } from "@/lib/api/artifacts";
import { correlationApi, type CorrelationHit, type CorrelationIdentifier, type CorrelationResponse } from "@/lib/api/correlation";
import { EMPTY_SCOPE, caseHash } from "@/lib/caseScope";
import e from "./evidence.module.css";
import m from "./modules.module.css";
import s from "./sectors.module.css";
import { buttonClass } from "@/components/ui/primitives";

const KIND: Record<string, string> = {
  file_sha256: "File SHA-256",
  native_account: "Account id",
  email_address: "Email address",
  phone_number: "Phone number",
  device_id: "Device id",
};
const FIELD: Record<string, string> = {
  exhibit_sha256: "exhibit hash",
  sender_native_id: "sender account id",
  sender_address: "sender address",
  recipient_address: "recipient address",
  sender_display_name: "sender display name",
  sms_address: "SMS address",
  shared_contact_phone: "shared contact",
  record_column: "record column",
  confirmed_number_link: "confirmed number link",
};
const REASON: Record<string, string> = {
  identical_value: "Match",
  same_display_name_different_native_id: "Not a match: same display name, different account id",
  same_display_name_no_native_id: "Not a match: same display name, no account id to compare",
  same_digits_different_normalization: "Not a match: same digits, different country or normalization",
  same_digits_no_country: "Not a match: same digits, no country stated on either side",
  same_imei_body_different_form: "Not a match: same IMEI body, another written form",
  same_serial_different_case: "Not a match: serial differs in letter case",
};
const NAMESPACE: Record<string, string> = {
  e164: "E.164",
  no_country: "no country stated",
  imei: "IMEI",
  imeisv: "IMEISV",
  serial: "serial",
  advertising_id: "advertising id",
};
const STATUS_NOTE: Record<string, string> = { not_parsed: "no reader parses them from this item", not_declared: "its identifier columns are not declared" };

const day = (t: string | null | undefined) => (t ? t.slice(0, 10) : "open");
const linkLabel = (hit: CorrelationHit) =>
  hit.link_id ? ` · that case's confirmed link ${hit.link_id.slice(0, 8)}, ${day(hit.link_valid_from)} to ${day(hit.link_valid_to)} (UTC): an examiner assertion` : "";

const otherLabel = (hit: CorrelationHit) => {
  if (!hit.other_value) return "";
  if (hit.field === "sender_display_name") return ` · account id ${hit.other_value}`;
  return ` · there: ${hit.other_value} (${NAMESPACE[hit.other_namespace ?? ""] ?? hit.other_namespace})`;
};

type Row = { key: string; ident: CorrelationIdentifier | null; hit: CorrelationHit };
type Load = { kind: "idle" } | { kind: "loading" } | { kind: "ready"; data: CorrelationResponse; names: Map<string, string> } | { kind: "not_joined" } | { kind: "failed"; message: string };

const shortValue = (i: CorrelationIdentifier) => (i.kind === "file_sha256" ? `${i.value.slice(0, 16)}…` : i.value);
const plural = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString("en-GB")} ${n === 1 ? one : many}`;

function href(hit: CorrelationHit): string {
  const first = hit.refs[0] ?? hit.exhibit;
  const l = first.locator;
  const params = l.kind === "message" ? { m: `${first.file_id}.${first.parse_revision}.${l.row_index}` } : { x: artifactParam(first) };
  return `/case/${hit.case_id}${caseHash({ tab: "evidence", scope: EMPTY_SCOPE, params })}`;
}

export function SeenInOtherCases({ caseId, artifactRef }: { caseId: string; artifactRef: ArtifactRef }) {
  const [load, setLoad] = useState<Load>({ kind: "idle" });

  const run = async () => {
    setLoad({ kind: "loading" });
    try {
      const [data, cases] = await Promise.all([correlationApi.correlate(caseId, artifactRef), api.listCases().catch(() => [])]);
      setLoad({ kind: "ready", data, names: new Map(cases.map((k) => [k.case_id, k.name])) });
    } catch (err) {
      if (err instanceof ApiError && err.code === "correlation_pool_not_joined") setLoad({ kind: "not_joined" });
      else setLoad({ kind: "failed", message: errorText(err, "The other cases could not be searched.") });
    }
  };

  if (load.kind === "idle")
    return (
      <div>
        <button type="button" className={buttonClass("secondary", { small: true })} onClick={() => void run()}>
          Look up in other cases
        </button>
        <p className={s.facts} style={{ marginTop: 6 }}>Searches this case’s correlation pool; each search is recorded in every case it reads.</p>
      </div>
    );
  return (
    <section aria-label="Seen in other cases" data-testid="seen-in-other-cases">
      <div className={s.body} style={{ paddingTop: 0 }}>
        {load.kind === "loading" && <p className={m.muted}>Searching the other cases in this case’s pool…</p>}
        {load.kind === "not_joined" && (
          <p className={s.note} data-state="not-joined">
            This case is not in a correlation pool, so no other case is searched. Join one under Correlation pool in the Overview tab.
          </p>
        )}
        {load.kind === "failed" && (
          <p className={e.warn} role="alert">
            {load.message}
          </p>
        )}
        {load.kind === "ready" && <Results data={load.data} names={load.names} />}
      </div>
    </section>
  );
}

function Results({ data, names }: { data: CorrelationResponse; names: Map<string, string> }) {
  const rows: Row[] = [];
  for (const i of data.identifiers)
    i.hits.forEach((hit, n) => rows.push({ key: `${i.identifier.kind}:${i.identifier.field}:${i.identifier.value}:${n}`, ident: i.identifier, hit }));
  for (const u of data.uncorrelated) u.hits.forEach((hit, n) => rows.push({ key: `u:${n}`, ident: null, hit }));
  const nMatch = rows.filter((r) => r.hit.relation === "match").length;
  const notCompared = data.kinds
    .filter((k) => k.status === "not_parsed" || k.status === "not_declared")
    .map((k) => `${KIND[k.kind]?.toLowerCase() ?? k.kind}s (${STATUS_NOTE[k.status]})`);
  const checked = [...new Set(data.identifiers.map((i) => `${KIND[i.identifier.kind]} (${FIELD[i.identifier.field]})`))];
  return (
    <>
      <p className={s.facts} data-testid="xcase-summary">
        Pool <b>{data.pool}</b> · {plural(data.members.length, "other case")} searched · {plural(nMatch, "match", "matches")} ·{" "}
        {plural(rows.length - nMatch, "collision")}
      </p>
      {data.status === "no_other_members" && (
        <p className={s.note} data-state="no-other-members">
          Inconclusive: no other case has joined this pool, so nothing was compared.
        </p>
      )}
      {data.status === "partial" && (
        <p className={e.warn} data-state="partial">
          Partial: some exhibits of the other cases could not be read and were not searched.
        </p>
      )}
      <p className={s.facts}>Compared: {checked.join(", ")}.</p>
      {!!data.uncorrelated.length && (
        <p className={s.facts}>The sender is known by display name only, so it is not compared; accounts with the same name are listed as collisions.</p>
      )}
      {data.status !== "no_other_members" && !rows.length && <p className={m.muted}>Not seen in the other cases of this pool.</p>}
      {!!rows.length && (
        <div>
          <table className={s.table} aria-label="Seen in other cases">
            <thead>
              <tr>
                <th scope="col">Identifier</th>
                <th scope="col">In other case</th>
              </tr>
            </thead>
            <tbody>
              {rows.map(({ key, ident, hit }) => (
                <tr key={`${key}:${hit.case_id}:${hit.exhibit.file_id}:${hit.field}`} data-relation={hit.relation}>
                  <td>
                    {ident ? KIND[ident.kind] : "Sender name"}
                    {ident && NAMESPACE[ident.namespace] && <span className={s.sub}>{NAMESPACE[ident.namespace]}</span>}
                    <span className={s.sub} title={ident?.value}>
                      {ident ? shortValue(ident) : "display name only"}
                    </span>
                    {ident?.link_id && <span className={s.sub}>from your confirmed link {ident.link_id.slice(0, 8)}</span>}
                  </td>
                  <td>
                    <b>{REASON[hit.reason]}</b>
                    <span className={s.sub}>
                      {names.get(hit.case_id) ?? "Case"} ({hit.case_id.slice(0, 8)}) · <a href={href(hit)}>{hit.exhibit.file_id}</a> {FIELD[hit.field]}
                    </span>
                    <span className={s.sub}>
                      {hit.field === "exhibit_sha256" ? "whole exhibit" : plural(hit.n_refs, hit.field === "sms_address" || hit.field === "shared_contact_phone" ? "row" : "item")}
                      {otherLabel(hit)}
                      {linkLabel(hit)}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {!!notCompared.length && <p className={s.facts}>Not compared: {notCompared.join(" and ")}.</p>}
      <details className={m.fold}>
        <summary>What a match means</summary>
        <p className={s.facts}>{data.limits}</p>
      </details>
    </>
  );
}
