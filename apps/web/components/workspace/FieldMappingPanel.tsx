"use client";

import { useEffect, useId, useRef, useState } from "react";
import { errorText, type ApiClient } from "@/lib/api/client";
import type { FieldMapping, FileStructure, MappingProposal, MappingSource, ParsePreviewResponse } from "@/lib/api/types";
import { ROLES, fieldSummary, shapeText, toMapping, type Role } from "@/lib/fieldMapping";
import s from "./workspace.module.css";
import p from "./AgentPanel.module.css";
import a from "./AccountPreview.module.css";

type Draft = Partial<Record<Role, string>>;

const fromMapping = (m: FieldMapping): Draft => ({
  speaker: m.speaker,
  text: m.text,
  timestamp: m.timestamp ?? "",
  conversation_id: m.conversation_id ?? "",
});

const sameMapping = (x: FieldMapping | null | undefined, y: FieldMapping | null) =>
  !!x && !!y && ROLES.every((r) => (x[r.key] ?? null) === (y[r.key] ?? null));

const PROPOSAL_TITLE: Record<MappingProposal["assistant"], string> = {
  used: "Suggested by the local assistant: check it before using",
  off: "Suggested by fixed rules: the local assistant is off",
  unavailable: "Suggested by fixed rules: the local assistant didn’t answer",
  rejected: "Suggested by fixed rules: the assistant’s suggestion didn’t pass the checks",
};

/**
 * F7b field-mapping screen for a CSV / JSON records file whose format isn't recognised.
 * The examiner chooses which fields hold the account, the message text, the time and the
 * conversation, from the file's structure only (kinds, fill rates, value shapes; never values).
 * "Suggest" asks the local assistant (A4) and shows its proposal with reasons; it only fills
 * the choices when the examiner copies it. "Preview" reads the file with the chosen mapping and
 * shows the counts; "Use this mapping" (enabled only after a preview of exactly these choices)
 * turns the file into a normal card.
 */
export function FieldMappingPanel({
  structure,
  upload,
  client,
  onApprove,
}: {
  structure: FileStructure;
  upload: File | undefined;
  client: ApiClient;
  onApprove: (mapping: FieldMapping, source: MappingSource, preview: ParsePreviewResponse) => void;
}) {
  const id = useId();
  const [draft, setDraft] = useState<Draft>({});
  const [proposal, setProposal] = useState<MappingProposal | null>(null);
  const [asking, setAsking] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const [preview, setPreview] = useState<{ mapping: FieldMapping; result: ParsePreviewResponse } | null>(null);
  const [error, setError] = useState("");
  const [showRows, setShowRows] = useState(false);
  const proposalHeading = useRef<HTMLHeadingElement>(null);
  const previewHeading = useRef<HTMLHeadingElement>(null);

  const mapping = toMapping(draft);
  const previewed = preview && sameMapping(preview.mapping, mapping) ? preview.result : null;
  const source: MappingSource = proposal?.mapping && sameMapping(proposal.mapping, mapping) ? proposal.source : "examiner";
  const byPath = new Map(structure.fields.map((f) => [f.path, f]));
  const chosen = ROLES.map((r) => draft[r.key]).filter((x): x is string => !!x);
  const repeated = chosen.length !== new Set(chosen).size;

  useEffect(() => {
    if (proposal) proposalHeading.current?.focus();
  }, [proposal]);
  useEffect(() => {
    if (preview) previewHeading.current?.focus();
  }, [preview]);

  const suggest = async () => {
    if (!upload || asking) return;
    setAsking(true);
    setError("");
    try {
      setProposal(await client.mappingProposal(upload));
    } catch (e) {
      setError(errorText(e, "No suggestion: is the Ryuzaki service running?"));
    } finally {
      setAsking(false);
    }
  };

  const runPreview = async () => {
    if (!upload || !mapping || previewing) return;
    setPreviewing(true);
    setError("");
    try {
      setPreview({ mapping, result: await client.parsePreview(upload, mapping) });
    } catch (e) {
      setPreview(null);
      setError(errorText(e, "The file could not be read with this mapping. Is the Ryuzaki service running?"));
    } finally {
      setPreviewing(false);
    }
  };

  const fieldLabel = (path: string) => {
    const f = byPath.get(path);
    return f ? `${path} (${fieldSummary(f)})` : path;
  };

  const roleLabel = (key: string) => ROLES.find((r) => r.key === key)?.label ?? key;

  return (
    <div className={a.box} data-testid="field-mapping">
      <h3 className={s.h3}>Map the fields</h3>
      <p className={s.legend}>
        Choose which field holds each part of a message. Fields are described by their kind and
        how often they’re filled; no values from the file are shown or sent to the assistant.
        Nothing is read until you preview.
      </p>
      <p className={p.hint}>
        {structure.n_records.toLocaleString("en-GB")} records, {structure.fields.length} fields
        {structure.n_fields_hidden > 0 &&
          ` (${structure.n_fields_hidden} more hidden: their names don’t look like column names or they’re rarely filled)`}
        .
      </p>

      <div className={p.edit}>
        {ROLES.map((r) => (
          <FieldSelect
            key={r.key}
            id={`${id}-${r.key}`}
            label={r.required ? r.label : `${r.label} (optional)`}
            value={draft[r.key] ?? ""}
            placeholder={r.required ? "Choose a field" : "Not used"}
            options={structure.fields.map((f) => ({ value: f.path, label: fieldLabel(f.path) }))}
            onChange={(v) => setDraft((d) => ({ ...d, [r.key]: v }))}
          />
        ))}
      </div>
      {repeated && <p className={p.hint}>Each field can be used for one thing only.</p>}

      <div className={s.actionButtons + " " + p.buttons}>
        <button type="button" className={s.secondary} onClick={suggest} disabled={!upload || asking} aria-busy={asking}>
          {asking ? "Suggesting…" : "Suggest"}
        </button>
        <button
          type="button"
          className={s.secondary}
          onClick={runPreview}
          disabled={!upload || !mapping || repeated || previewing}
          aria-busy={previewing}
        >
          {previewing ? "Reading…" : "Preview"}
        </button>
        <button
          type="button"
          className={s.primary}
          disabled={!previewed || !mapping || previewed.n_messages === 0}
          onClick={() => previewed && mapping && onApprove(mapping, source, previewed)}
        >
          Use this mapping
        </button>
      </div>
      {!previewed && mapping && !repeated && (
        <p className={p.hint}>Preview the counts before using the mapping.</p>
      )}
      {error && (
        <p className={a.error} role="alert">
          {error}
        </p>
      )}

      {proposal && (
        <div className={`${p.result} ${p.proposal}`} data-testid="mapping-proposal">
          <h4 ref={proposalHeading} tabIndex={-1} className={p.resultTitle}>
            {proposal.mapping ? PROPOSAL_TITLE[proposal.assistant] : "No suggestion"}
          </h4>
          {proposal.mapping ? (
            <>
              <dl className={s.facts}>
                {ROLES.filter((r) => proposal.mapping?.[r.key]).map((r) => (
                  <FactRow
                    key={r.key}
                    term={roleLabel(r.key)}
                    value={proposal.mapping?.[r.key] ?? ""}
                    note={proposal.reasons?.[r.key]}
                  />
                ))}
              </dl>
              {proposal.rejected_because?.includes("reason_replaced") && (
                <p className={p.hint}>Some of the assistant’s reasons were replaced by standard ones.</p>
              )}
              <p className={p.hint}>
                A suggestion is never used on its own. Copy it to the choices, preview the counts,
                then decide.
              </p>
              <div className={s.actionButtons + " " + p.buttons}>
                <button
                  type="button"
                  className={s.secondary}
                  onClick={() => proposal.mapping && setDraft(fromMapping(proposal.mapping))}
                >
                  Copy to the choices
                </button>
              </div>
            </>
          ) : (
            <p className={p.resultText}>
              No field looks like message text with an account beside it. Choose the fields yourself.
            </p>
          )}
        </div>
      )}

      {previewed && preview && (
        <div className={`${p.result} ${p.plain}`} data-testid="mapping-preview">
          <h4 ref={previewHeading} tabIndex={-1} className={p.resultTitle}>
            Preview: {previewed.n_messages.toLocaleString("en-GB")} messages from{" "}
            {previewed.speakers.length} account{previewed.speakers.length === 1 ? "" : "s"}
          </h4>
          <dl className={s.facts}>
            <dt>Accounts</dt>
            <dd>
              {previewed.speakers
                .slice(0, 5)
                .map((x) => `${x.speaker} (${x.n_messages.toLocaleString("en-GB")})`)
                .join(", ")}
              {previewed.speakers.length > 5 && `, and ${previewed.speakers.length - 5} more`}
            </dd>
            <dt>Skipped</dt>
            <dd>
              {previewed.n_unparsed_lines.toLocaleString("en-GB")} record
              {previewed.n_unparsed_lines === 1 ? "" : "s"} with no account or no text
              {Object.entries(previewed.excluded_reason_counts).map(([k, n]) => `; ${n} ${k.replaceAll("_", " ")}`)}
            </dd>
            {previewed.warnings.length > 0 && (
              <>
                <dt>Warnings</dt>
                <dd>{previewed.warnings.join(" ")}</dd>
              </>
            )}
          </dl>
          {previewed.n_messages === 0 && (
            <p className={p.resultText}>No messages could be read with this mapping. Choose other fields.</p>
          )}
        </div>
      )}

      {structure.sample_rows.length > 0 && (
        <>
          <button
            type="button"
            className={s.inlineAction}
            aria-expanded={showRows}
            aria-controls={`${id}-rows`}
            onClick={() => setShowRows(!showRows)}
          >
            {showRows ? "Hide sample rows" : `Show ${structure.sample_rows.length} sample row${structure.sample_rows.length === 1 ? "" : "s"} (values hidden)`}
          </button>
          <div id={`${id}-rows`}>
            {showRows &&
              structure.sample_rows.map((row, i) => (
                <div key={i} className={a.sample}>
                  <p className={p.hint}>Record {i + 1}</p>
                  <dl className={s.facts}>
                    {Object.entries(row).map(([path, shape]) => (
                      <FactRow key={path} term={path} value={shapeText(shape)} />
                    ))}
                  </dl>
                </div>
              ))}
          </div>
        </>
      )}
    </div>
  );
}

function FieldSelect({
  id,
  label,
  value,
  placeholder,
  options,
  onChange,
}: {
  id: string;
  label: string;
  value: string;
  placeholder: string;
  options: { value: string; label: string }[];
  onChange: (v: string) => void;
}) {
  return (
    <>
      <label className={p.label} htmlFor={id}>
        {label}
      </label>
      <select id={id} className={p.select} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">{placeholder}</option>
        {options.map((o) => (
          <option key={o.value} value={o.value}>
            {o.label}
          </option>
        ))}
      </select>
    </>
  );
}

function FactRow({ term, value, note }: { term: string; value: string; note?: string }) {
  return (
    <>
      <dt>{term}</dt>
      <dd>
        {value}
        {note && <span className={s.factNote}> ({note})</span>}
      </dd>
    </>
  );
}
