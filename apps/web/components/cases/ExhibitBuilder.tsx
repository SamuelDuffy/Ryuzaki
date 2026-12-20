"use client";

// RP09: the exhibit builder. Opened from the review toolbar (the selected rows) or from the
// Export area (the selection, or the current item). It lists the items in a labelled table with
// their review records, one "Original" and (images) one "Preview" tick per item, the examiner
// text opt-ins, and what the package leaves out. "Create package" asks the API to build, check
// and record the package, then saves the ZIP byte for byte. Nothing beyond metadata is ticked by
// default, and message text never enters the manifest or the viewer.
import { useEffect, useMemo, useRef, useState } from "react";
import { errorText, retentionWarns } from "@/lib/api/client";
import type { CaseExportRequest } from "@/lib/api/types";
import { exhibitApi, packageBlob, type ExhibitInclude, type ExhibitPlan, type ExhibitPlanItem, type ExhibitSelection } from "@/lib/api/exhibit";
import { Button } from "@/components/ui";
import f from "@/components/case/findings/findings.module.css";
import x from "./exhibit.module.css";

export type ExhibitResult = { label: string; item: Extract<CaseExportRequest["items"][number], { kind: "coverage" | "timeline" }> };

const STATE: Record<string, string> = { reviewed: "Reviewed", needs_follow_up: "Follow-up", not_relevant: "Not relevant" };
const REASON: Record<string, string> = {
  ref_other_case: "another case",
  source_deleted: "exhibit deleted",
  revision_incompatible: "exhibit changed",
  source_unavailable: "can’t be read",
  locator_unsupported: "not readable here",
  ref_not_found: "not found",
};
const OPT_INS: [ExhibitInclude, string][] = [
  ["note_text", "Note text"],
  ["tag_labels", "Tag labels"],
  ["query_text", "Search query text"],
];

function locator(it: ExhibitPlanItem): string {
  const l = it.ref.locator;
  if (l.kind === "message") return `Message row ${l.row_index}`;
  if (l.kind === "record") return `Record ${l.record_index}${l.source_line ? `, line ${l.source_line}` : ""}`;
  if (l.kind === "image") return l.region ? "Image region" : "Whole image";
  if (l.kind === "page") return `Page ${l.page_index}`;
  return "Whole file";
}

function size(n: number | null | undefined): string {
  if (n == null) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

function save(name: string, blob: Blob) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

const plural = (n: number, w: string) => `${n} ${w}${n === 1 ? "" : "s"}`;

export function ExhibitBuilder({
  caseId,
  selection,
  results,
  onClose,
  onDone,
}: {
  caseId: string;
  selection: ExhibitSelection;
  /** Analysis results the examiner can add (the coverage of the current selection). */
  results: ExhibitResult[];
  onClose: () => void;
  onDone: (note: string) => void;
}) {
  const [plan, setPlan] = useState<ExhibitPlan | null>(null);
  const [error, setError] = useState("");
  const [originals, setOriginals] = useState<Set<string>>(new Set());
  const [previews, setPreviews] = useState<Set<string>>(new Set());
  const [redacted, setRedacted] = useState<Set<string>>(new Set());
  const [include, setInclude] = useState<Set<ExhibitInclude>>(new Set());
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [busy, setBusy] = useState(false);
  const [needsAck, setNeedsAck] = useState(false);
  const heading = useRef<HTMLHeadingElement>(null);
  const selKey = JSON.stringify(selection);

  useEffect(() => {
    let live = true;
    setPlan(null);
    setError("");
    exhibitApi
      .plan(caseId, selection)
      .then((p) => live && setPlan(p))
      .catch((err) => live && setError(errorText(err, "The selection could not be read.")));
    heading.current?.focus();
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [caseId, selKey]);

  const items = useMemo(() => plan?.items ?? [], [plan]);
  const excluded = useMemo(() => {
    const n = (f: (it: ExhibitPlanItem) => boolean) => items.filter(f).length;
    const rows: [string, number, string][] = [
      ["Message text", n((it) => it.kind === "message" && !originals.has(it.artifact_id)), "Never copied into the manifest or viewer; only inside a ticked original message exhibit."],
      ["Original bytes", n((it) => !originals.has(it.artifact_id)), "Kept as a reference: exhibit, SHA-256 and locator."],
      ["Previews", n((it) => it.preview_possible && !previews.has(it.artifact_id)), "Derivatives, included only when ticked."],
      ["Note text", include.has("note_text") ? 0 : n((it) => it.n_notes > 0), "Its SHA-256 and length only."],
      ["Tag labels", include.has("tag_labels") ? 0 : n((it) => it.n_tags > 0), "The tag id only."],
      ["Search query text", include.has("query_text") ? 0 : n((it) => !!it.has_breadcrumb), "Its SHA-256 and length; the run reproduces in the case by its id."],
      ["Account and conversation names", items.length, "Never exported; refs are opaque ids."],
    ];
    return rows.filter(([, c]) => c > 0);
  }, [items, originals, previews, include]);
  let summary = error ? "" : "Reading the selection…";
  if (plan) summary = `${plural(items.length, "item")}${plan.n_unavailable ? ` · ${plan.n_unavailable} unavailable` : ""} · offline package with a read-only viewer`;
  const textOriginals = items.filter((it) => it.original_has_message_text && originals.has(it.artifact_id));

  const toggle = <T,>(set: Set<T>, setter: (s: Set<T>) => void, v: T, on: boolean) => {
    const next = new Set(set);
    if (on) next.add(v);
    else next.delete(v);
    setter(next);
  };

  const create = async (ack = false) => {
    if (!plan) return;
    setBusy(true);
    setError("");
    setNeedsAck(false);
    try {
      const res = await exhibitApi.create(caseId, {
        ...selection,
        include_originals: items.filter((it) => originals.has(it.artifact_id)).map((it) => it.artifact_id),
        include_previews: items.filter((it) => previews.has(it.artifact_id)).map((it) => it.artifact_id),
        include_redacted: items.flatMap((it) => (it.redacted_copies ?? []).map((c) => c.derivative_id)).filter((d) => redacted.has(d)),
        include: OPT_INS.map(([k]) => k).filter((k) => include.has(k)),
        results: results.filter((_, i) => picked.has(i)).map((r) => r.item),
      }, ack);
      save(res.file_name, packageBlob(res));
      const passed = res.checks.filter((c) => c.ok).length;
      onDone(
        `Exhibit package created: ${plural(res.n_items, "item")}, manifest ${res.manifest_sha256.slice(0, 12)}. Offline check passed (${passed} of ${res.checks.length}). ${
          res.contains_message_text ? "It holds message text inside the ticked originals." : "No message text."
        } Recorded in the case history.`,
      );
    } catch (err) {
      setError(errorText(err, "The package could not be made."));
      setNeedsAck(retentionWarns(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section
      className={x.panel}
      aria-labelledby="exhibit-h"
      data-testid="exhibit-builder"
      onKeyDown={(k) => {
        if (k.key === "Escape") {
          k.stopPropagation();
          onClose();
        }
      }}
    >
      <div className={x.head}>
        <h3 id="exhibit-h" ref={heading} tabIndex={-1}>
          Build exhibit
        </h3>
        <span className={x.muted}>{summary}</span>
      </div>

      {plan && (
        <div className={x.scroll}>
          <table className={x.table} aria-label="Exhibit items">
            <thead>
              <tr>
                <th scope="col">#</th>
                <th scope="col">Exhibit</th>
                <th scope="col">Item</th>
                <th scope="col">Review</th>
                <th scope="col">Found by</th>
                <th scope="col">Notes</th>
                <th scope="col">Original</th>
                <th scope="col">Preview</th>
                <th scope="col">Redacted copy</th>
              </tr>
            </thead>
            <tbody>
              {items.map((it) => {
                const review = [it.review_state ? STATE[it.review_state] : "Unreviewed", it.bookmarked ? "bookmarked" : "", it.n_tags ? plural(it.n_tags, "tag") : ""]
                  .filter(Boolean)
                  .join(" · ");
                return (
                  <tr key={it.artifact_id} data-artifact={it.artifact_id} data-status={it.status}>
                    <td>{it.index + 1}</td>
                    <td>
                      {it.ref.file_id}
                      <span className={x.sub}>{it.kind ?? "unknown"}</span>
                    </td>
                    <td>
                      {locator(it)}
                      {it.status === "unavailable" && <span className={x.warn}>Unavailable: {REASON[it.reason ?? ""] ?? it.reason}</span>}
                    </td>
                    <td>{review}</td>
                    <td>{it.has_breadcrumb ? "Search" : "—"}</td>
                    <td>{it.n_notes || "—"}</td>
                    <td>
                      <label className={x.pick}>
                        <input
                          type="checkbox"
                          checked={originals.has(it.artifact_id)}
                          disabled={it.status !== "available"}
                          onChange={(e) => toggle(originals, setOriginals, it.artifact_id, e.target.checked)}
                          aria-label={`Include the original of item ${it.index + 1} (${it.ref.file_id})`}
                        />
                        <span>
                          {size(it.original_bytes) || "—"}
                          {it.original_has_message_text && <span className={x.sub}>holds message text</span>}
                        </span>
                      </label>
                    </td>
                    <td>
                      {it.preview_possible ? (
                        <label className={x.pick}>
                          <input
                            type="checkbox"
                            checked={previews.has(it.artifact_id)}
                            onChange={(e) => toggle(previews, setPreviews, it.artifact_id, e.target.checked)}
                            aria-label={`Include the preview of item ${it.index + 1} (${it.ref.file_id})`}
                          />
                          <span>Derivative</span>
                        </label>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td>
                      {it.redacted_copies?.length
                        ? it.redacted_copies.map((c) => (
                            <label key={c.derivative_id} className={x.pick}>
                              <input
                                type="checkbox"
                                checked={redacted.has(c.derivative_id)}
                                onChange={(e) => toggle(redacted, setRedacted, c.derivative_id, e.target.checked)}
                                aria-label={`Include the redacted copy of item ${it.index + 1} (${it.ref.file_id}, ${c.target})`}
                                data-testid="include-redacted"
                              />
                              <span>
                                {size(c.n_bytes)}
                                <span className={x.sub}>redacted copy — not the original</span>
                              </span>
                            </label>
                          ))
                        : "—"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {plan && (
        <div className={x.options}>
          <fieldset className={x.group}>
            <legend>Examiner text</legend>
            {OPT_INS.map(([k, label]) => (
              <label key={k} className={x.pick}>
                <input type="checkbox" checked={include.has(k)} onChange={(e) => toggle(include, setInclude, k, e.target.checked)} />
                {label}
              </label>
            ))}
          </fieldset>
          {results.length > 0 && (
            <fieldset className={x.group}>
              <legend>Analysis results</legend>
              {results.map((r, i) => (
                <label key={r.label} className={x.pick}>
                  <input type="checkbox" checked={picked.has(i)} onChange={(e) => toggle(picked, setPicked, i, e.target.checked)} />
                  {r.label}
                </label>
              ))}
            </fieldset>
          )}
        </div>
      )}

      {plan && (
        <table className={x.table} aria-label="Excluded from this package">
          <thead>
            <tr>
              <th scope="col">Left out</th>
              <th scope="col">Items</th>
              <th scope="col">Rule</th>
            </tr>
          </thead>
          <tbody>
            {excluded.map(([what, n, rule]) => (
              <tr key={what}>
                <td>{what}</td>
                <td>{n}</td>
                <td className={x.muted}>{rule}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      {textOriginals.length > 0 && (
        <p className={x.warn} role="note">
          The ticked original{textOriginals.length === 1 ? "" : "s"} of {[...new Set(textOriginals.map((it) => it.ref.file_id))].join(", ")} hold message text: the package will
          contain it inside those files (never in the manifest or viewer).
        </p>
      )}
      {redacted.size > 0 && (
        <p className={x.muted} role="note">
          {redacted.size} redacted {redacted.size === 1 ? "copy" : "copies"} will be included, labelled “Redacted copy — not the original”, with the original’s hash, the redaction instructions, the leakage-check report
          and the approval. The checks run again when the package is built; a failed check stops the build.
        </p>
      )}
      {error && !needsAck && (
        <p className={x.warn} role="alert">
          {error}
        </p>
      )}
      {needsAck ? (
        <div className={f.ack} role="alert">
          <p>{error}</p>
          <div className={f.actions}>
            <Button variant="primary" onClick={() => void create(true)} disabled={busy}>
              Acknowledge and create (recorded)
            </Button>
            <Button variant="ghost" onClick={onClose}>
              Cancel
            </Button>
          </div>
        </div>
      ) : (
        <div className={f.actions}>
          <Button variant="primary" onClick={() => void create()} disabled={busy || !plan || !items.length}>
            {busy ? "Creating…" : "Create package"}
          </Button>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
        </div>
      )}
    </section>
  );
}
