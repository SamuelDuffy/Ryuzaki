"use client";

// file-triage in the Evidence tab (no new tab): the sidebar's "File checks" section (filters by
// type mismatch, flag-set match and hiding known-good files, through the URL key `fc`; the
// case's hash sets and the import form), the table's "File checks" column, and the detail pane's
// "File checks" section (detected type, claimed type, method and detector version, and hash-set
// matches with each set's name and version, for the exhibit and a message's attachments).
// Hashes are imported into the local case only; nothing is looked up elsewhere.
import { Fragment, useState, type FormEvent } from "react";
import { errorText } from "@/lib/api/client";
import type { ArtifactRow } from "@/lib/api/artifacts";
import {
  DISPOSITION_NAME,
  FILE_CHECK_FILTERS,
  fileChecksApi,
  hashSetsChanged,
  isFlagged,
  isKnownGood,
  isMismatch,
  itemSummary,
  rowIndex,
  TYPE_STATUS,
  useFileChecks,
  type FileCheckFilter,
  type FileCheckItem,
  type HashSetDisposition,
  type RowChecks,
} from "@/lib/api/fileChecks";
import type { ArtifactColumn } from "./ArtifactTable";
import m from "./modules.module.css";
import r from "./review.module.css";
import a from "./artifacts.module.css";
import { useWorkspace } from "./workspace";
import { Button, buttonClass } from "@/components/ui";
import u from "@/components/ui/ui.module.css";
import h from "./hashSetForm.module.css";

/** The `fc` URL value as filters. */
export function fileCheckFilters(fc: string | undefined): FileCheckFilter[] {
  return (fc ?? "").split(",").filter(Boolean) as FileCheckFilter[];
}

/** The checks of the case, as a row lookup (null until read). */
export function useRowChecks(): ((row: ArtifactRow) => RowChecks) | null {
  const { caseData, epoch } = useWorkspace();
  const st = useFileChecks(caseData.case_id, epoch);
  if (st.kind !== "ready") return null;
  const look = rowIndex(st.data.result.payload.items);
  return (row) => look(row.ref.file_id, row.event?.ref ?? null);
}

/** Whether the case has anything a file-check column would show. */
export function useHasFileFindings(): boolean {
  const { caseData, epoch } = useWorkspace();
  const st = useFileChecks(caseData.case_id, epoch);
  return st.kind === "ready" && st.data.result.payload.items.some((i) => isMismatch(i) || i.hash_matches.length > 0);
}

function rowNotes(c: RowChecks): string[] {
  const out = c.exhibit ? itemSummary(c.exhibit) : [];
  for (const at of c.attachments) for (const x of itemSummary(at)) out.push(`attachment ${at.filename ?? at.attachment?.ordinal}: ${x}`);
  return out;
}

/** The cell's short labels (the full notes are the cell's title and in the detail pane). */
function rowLabels(c: RowChecks): string[] {
  const ex = c.exhibit;
  const out: string[] = [];
  if (ex && isMismatch(ex)) out.push("Type mismatch");
  if (c.attachments.some(isMismatch)) out.push("Attachment type mismatch");
  if (ex && isFlagged(ex)) out.push("Flag set");
  if (c.attachments.some(isFlagged)) out.push("Attachment in flag set");
  if (ex && isKnownGood(ex)) out.push("Known good");
  return out;
}

/** The labels as muted dot-separated text, the full note as its title. A screen reader hears
 *  a hidden semicolon between labels. */
function Labels({ c }: { c: RowChecks }) {
  const all = [c.exhibit, ...c.attachments].filter((x): x is FileCheckItem => !!x);
  const notes = rowLabels(c);
  const marks = [all.some(isMismatch) && "mismatch", all.some(isFlagged) && "flagged", c.exhibit && isKnownGood(c.exhibit) && "known_good"].filter(Boolean).join(" ");
  return (
    <span data-file-check={marks} title={rowNotes(c).join("; ") || undefined}>
      {notes.map((n, i) => (
        <Fragment key={n}>
          {i > 0 && (
            <>
              <span aria-hidden="true"> · </span>
              <span className={m.srOnly}>; </span>
            </>
          )}
          <span>{n}</span>
        </Fragment>
      ))}
    </span>
  );
}

/** The table's "File checks" column. A message row shows its exhibit's and its attachments'.
 *  Between 1101 and 1360 px it is hidden and the Notes cell carries the same labels
 *  (`fileCheckNotes`), so nothing sits past the table's right edge. */
export function fileCheckColumn(lookup: (row: ArtifactRow) => RowChecks): ArtifactColumn {
  return {
    key: "file-checks",
    head: "File checks",
    className: `${m.cNotes} ${m.cFileChecks}`,
    headClassName: m.cFileChecks,
    title: (row) => rowNotes(lookup(row)).join("; ") || undefined,
    cell: (row) => {
      const c = lookup(row);
      return rowLabels(c).length ? <Labels c={c} /> : "–";
    },
  };
}

/** The labels inside the Notes cell, shown only where the column is hidden (1101-1360 px). */
export function fileCheckNotes(lookup: (row: ArtifactRow) => RowChecks) {
  return function fileCheckNote(row: ArtifactRow, lead: boolean) {
    const c = lookup(row);
    if (!rowLabels(c).length) return null;
    return (
      <span className={m.fcInNotes}>
        {lead && (
          <>
            <span aria-hidden="true"> · </span>
            <span className={m.srOnly}>; </span>
          </>
        )}
        <Labels c={c} />
      </span>
    );
  };
}

const METHOD: Record<string, string> = { utf8_text: "UTF-8 text check", none: "no signature matched" };

function methodText(it: FileCheckItem): string {
  const ft = it.file_type;
  const how = ft.method === "signature" ? `signature ${ft.signature}` : (METHOD[ft.method ?? ""] ?? "not read");
  return `${how} · ${ft.detector} v${ft.detector_version}`;
}

function detectedText(it: FileCheckItem): string {
  const ft = it.file_type;
  if (ft.detected_label) return `${ft.detected_label} (${ft.detected_media_type})`;
  return ft.status === "not_read" ? "not read" : "not identified";
}

function hashText(it: FileCheckItem): string {
  if (it.hash_matches.length)
    return it.hash_matches.map((h) => `${DISPOSITION_NAME[h.disposition]}: ${h.name} ${h.version}${h.entry_name ? ` (as ${h.entry_name})` : ""}`).join("; ");
  return it.sha256 ? "no match" : "no hash (bytes not in the exhibit)";
}

function CheckTable({ it, label }: { it: FileCheckItem; label: string }) {
  const ft = it.file_type;
  return (
    <table className={a.cells} aria-label={label} data-testid="file-check" data-target={it.target} data-status={ft.status}>
      <tbody>
        <tr>
          <th scope="row">Content type</th>
          <td data-cell="detected">{detectedText(it)}</td>
        </tr>
        <tr>
          <th scope="row">Claimed</th>
          <td data-cell="claimed">
            {ft.claims.length
              ? ft.claims.map((c) => `${c.value}${c.source === "declared_media_type" ? " (declared)" : ""}${c.recognised ? "" : " (not in the table)"}`).join(", ")
              : "none"}
          </td>
        </tr>
        <tr>
          <th scope="row">Result</th>
          <td data-cell="result">{TYPE_STATUS[ft.status]}</td>
        </tr>
        <tr>
          <th scope="row">Method</th>
          <td data-cell="method">{methodText(it)}</td>
        </tr>
        <tr>
          <th scope="row">Hash sets</th>
          <td data-cell="hash-sets">{hashText(it)}</td>
        </tr>
      </tbody>
    </table>
  );
}

/** The detail pane's "File checks" section for the selected row. */
export function FileCheckDetail({ row }: { row: ArtifactRow }) {
  const lookup = useRowChecks();
  if (!lookup) return null;
  const c = lookup(row);
  if (!c.exhibit && !c.attachments.length) return null;
  return (
    <section className={r.section} aria-labelledby="file-check-h" data-testid="file-check-detail">
      <h3 id="file-check-h">File checks</h3>
      {c.exhibit && (
        <>
          <h4>
            Exhibit {c.exhibit.file_id}
            {c.exhibit.filename ? ` · ${c.exhibit.filename}` : ""}
          </h4>
          <CheckTable it={c.exhibit} label={`File check of exhibit ${c.exhibit.file_id}`} />
        </>
      )}
      {c.attachments.map((at) => (
        <Fragment key={at.item_id}>
          <h4>Attachment {at.filename ?? `#${(at.attachment?.ordinal ?? 0) + 1}`}</h4>
          <CheckTable it={at} label={`File check of attachment ${at.filename ?? at.item_id}`} />
        </Fragment>
      ))}
    </section>
  );
}

function ImportForm({ caseId, onDone }: { caseId: string; onDone: (note: string) => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [version, setVersion] = useState("");
  const [disposition, setDisposition] = useState<HashSetDisposition>("flag");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (!file) return setError("Choose a CSV file.");
    setBusy(true);
    setError("");
    try {
      const info = await fileChecksApi.importSet(caseId, file, { name, version, disposition });
      setName("");
      setVersion("");
      setFile(null);
      (e.target as HTMLFormElement).reset();
      hashSetsChanged();
      onDone(`Imported ${info.name} ${info.version}: ${info.n_hashes.toLocaleString("en-GB")} hashes.`);
    } catch (err) {
      setError(errorText(err, "The hash set could not be imported."));
    } finally {
      setBusy(false);
    }
  };
  // One column; every control full width at the design-system height; one primary action. The
  // file input is hidden from layout and its button shows the chosen name.
  return (
    <form className={h.form} onSubmit={(e) => void submit(e)} aria-label="Import a hash set" data-testid="hash-set-form">
      <div className={u.field}>
        <span id="hash-set-file">CSV file</span>
        <span className={h.fileRow}>
          <label className={buttonClass("secondary", { small: true })}>
            Choose file
            <input type="file" hidden accept=".csv,text/csv,text/plain" aria-labelledby="hash-set-file" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </label>
          <span className={h.fileName} title={file?.name}>
            {file ? file.name : "None chosen"}
          </span>
        </span>
      </div>
      <label className={u.field}>
        Set name
        <input className={u.input} value={name} onChange={(e) => setName(e.target.value)} required maxLength={100} />
      </label>
      <label className={u.field}>
        Version
        <input className={u.input} value={version} onChange={(e) => setVersion(e.target.value)} required maxLength={40} />
      </label>
      <label className={u.field}>
        Use
        <select className={u.input} value={disposition} onChange={(e) => setDisposition(e.target.value as HashSetDisposition)}>
          <option value="flag">Flag (files of interest)</option>
          <option value="known_good">Known good (can be hidden)</option>
        </select>
      </label>
      <Button type="submit" variant="primary" small disabled={busy}>
        {busy ? "Importing…" : "Import"}
      </Button>
      {error && (
        <p className={r.warn} role="alert">
          {error}
        </p>
      )}
    </form>
  );
}

/** The sidebar's "File checks" section (Evidence tab only). */
export function FileCheckFacets() {
  const { caseData, loc, go, epoch } = useWorkspace();
  const caseId = caseData.case_id;
  const st = useFileChecks(caseId, epoch);
  const [note, setNote] = useState("");
  if (loc.tab !== "evidence") return null;
  const on = fileCheckFilters(loc.params.fc);
  const flip = (f: FileCheckFilter) => {
    const next = on.includes(f) ? on.filter((x) => x !== f) : [...on, f];
    go({ merge: { fc: next.length ? [...next].sort().join(",") : undefined, op: undefined } });
  };
  const items = st.kind === "ready" ? st.data.result.payload.items : [];
  const sets = st.kind === "ready" ? st.data.result.payload.hash_sets : [];
  const count: Record<FileCheckFilter, number> = {
    type_mismatch: items.filter(isMismatch).length,
    hash_flagged: items.filter(isFlagged).length,
    hide_known_good: items.filter((i) => i.target === "exhibit" && isKnownGood(i)).length,
  };
  const remove = async (setId: string, label: string) => {
    try {
      await fileChecksApi.removeSet(caseId, setId);
      hashSetsChanged();
      setNote(`Removed ${label}.`);
    } catch (err) {
      setNote(errorText(err, "The hash set could not be removed."));
    }
  };
  return (
    <section className={m.sideSec} role="group" aria-label="File checks" data-testid="file-check-facets">
      <p className={m.listHead}>
        <span>File checks</span>
        <span className={m.listCount}>{st.kind === "ready" ? `${items.length} files` : "–"}</span>
      </p>
      {st.kind === "error" && <p className={r.warn}>The file checks could not be read.</p>}
      <ul className={m.rows}>
        {FILE_CHECK_FILTERS.map((f) => (
          <li key={f.key}>
            <label className={r.facetRow}>
              <input type="checkbox" checked={on.includes(f.key)} onChange={() => flip(f.key)} aria-label={f.name} />
              <span className={r.facetName}>{f.name}</span>
              <span className={r.facetNum} data-file-check-count={f.key}>
                {st.kind === "ready" ? count[f.key] : "–"}
              </span>
            </label>
          </li>
        ))}
      </ul>
      <details className={a.fields} data-testid="hash-sets">
        <summary>Hash sets ({sets.length})</summary>
        <ul className={r.list} aria-label="Hash sets">
          {sets.map((h) => (
            <li key={h.set_id} data-set={h.set_id}>
              <span>
                {h.name} {h.version}
                <span className={m.small}>
                  {" "}
                  · {DISPOSITION_NAME[h.disposition]} · {h.n_hashes.toLocaleString("en-GB")} hashes
                </span>
              </span>
              <button type="button" className={r.btnQuiet} onClick={() => void remove(h.set_id, `${h.name} ${h.version}`)}>
                Remove
              </button>
            </li>
          ))}
        </ul>
        <p className={m.small}>CSV with a sha256 (or SHA-256) column and an optional file_name column. Matched by SHA-256 on this machine only.</p>
        <ImportForm caseId={caseId} onDone={setNote} />
      </details>
      <p className={r.live} role="status" aria-live="polite">
        {note}
      </p>
      {st.kind === "ready" && items.some((i) => i.file_type.status === "not_read") && (
        <p className={m.small}>
          {items.filter((i) => i.file_type.status === "not_read").length} files not read (bytes not in the case, or the source is missing): their type is not checked.
        </p>
      )}
    </section>
  );
}
