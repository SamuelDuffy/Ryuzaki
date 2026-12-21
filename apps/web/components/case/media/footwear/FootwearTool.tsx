"use client";

// BT06 (experimental): footwear comparison on the selected image. Panels, top to bottom:
//   1. Declaration: questioned impression or known reference, its lineage, the scale, the
//      examiner's outsole coverage, and the impression region and scale endpoints marked on the
//      image; or, for a format copy, the original it is linked to (ER09 declared derivative).
//   2. Image quality: resolution and scale, coverage, the versioned contrast and blur measures
//      and the explicit state (low quality, insufficient coverage, not assessed).
//   3. Comparison (questioned images): beside one reference the examiner chooses (URL `fwr`).
//   4. Reference gallery: the declared references and the completeness note.
// Nothing retrieves, ranks or proposes a reference; no state here is a source attribution.
import { useEffect, useMemo, useState } from "react";
import { errorText } from "@/lib/api/client";
import { artifactParam, type ArtifactRef, type ArtifactRow, type ArtifactSourceStatus } from "@/lib/api/artifacts";
import { dependenciesApi } from "@/lib/api/dependencies";
import { footwearApi, type CaseFootwear, type FootwearImageDeclaration, type FootwearPayload, type QualityRecord, type Rect } from "@/lib/api/footwear";
import { shown as shownData, useLoad, useWorkspace } from "@/components/cases/workspace";
import { AvailabilityState, Button, DataTable, Facts, HelpTip, Panel, type Column } from "@/components/ui";
import { DeclForm, ErrorLine, Field, FieldGroup, LoadState, Note, Tally, examClass as x } from "../../examine/ExamParts";
import { Comparison } from "./Comparison";
import { FIT, Viewer, type Box, type Mark, type Px, type View } from "./Viewer";
import { useShownImage } from "./useShownImage";
import { CAPTURES, FLAG, MEASURES_REASON, METHODS, REASON, STATE } from "./words";
import s from "./footwear.module.css";

type Role = "" | "questioned" | "reference";
type Draft = {
  role: Role;
  label: string;
  design: string;
  size: string;
  side: "left" | "right" | "unknown";
  method: FootwearImageDeclaration["impression_method"];
  capture: FootwearImageDeclaration["capture"];
  scale: "present" | "absent";
  scaleMm: string;
  coverage: string;
  region: Rect | null;
  scaleEnds: [Px, Px] | null;
};
type MarkMode = "region" | "scale";

const blank: Draft = {
  role: "",
  label: "",
  design: "",
  size: "",
  side: "unknown",
  method: "scene_impression",
  capture: "photograph_perpendicular",
  scale: "present",
  scaleMm: "",
  coverage: "",
  region: null,
  scaleEnds: null,
};

function fromDecl(d: FootwearImageDeclaration): Draft {
  return {
    role: d.role,
    label: (d.role === "reference" ? d.physical_shoe : d.scene_item) ?? "",
    design: d.design ?? "",
    size: d.size ?? "",
    side: d.side,
    method: d.impression_method,
    capture: d.capture,
    scale: d.scale_present ? "present" : "absent",
    scaleMm: d.scale_mark ? String(d.scale_mark.length_mm) : "",
    coverage: d.coverage_percent == null ? "" : String(d.coverage_percent),
    region: d.impression_region ?? null,
    scaleEnds: d.scale_mark ? [d.scale_mark.start, d.scale_mark.end] : null,
  };
}

const opt = (v: string) => (v.trim() === "" ? null : v.trim());

function toDecl(ref: ArtifactRef, d: Draft): FootwearImageDeclaration | string {
  if (d.role === "") return "Choose a role.";
  if (d.role === "reference" && (!d.label.trim() || !d.design.trim())) return "A reference names its physical shoe and design.";
  const cov = d.coverage.trim() === "" ? null : Number(d.coverage);
  if (cov !== null && !(Number.isInteger(cov) && cov >= 0 && cov <= 100)) return "Coverage is a whole percentage from 0 to 100.";
  const mm = Number(d.scaleMm);
  if (d.scaleEnds && d.scale === "present" && !(mm > 0)) return "Enter the known length between the scale endpoints.";
  const reference = d.role === "reference";
  return {
    image: ref,
    role: d.role,
    physical_shoe: reference ? opt(d.label) : null,
    scene_item: reference ? null : opt(d.label),
    design: opt(d.design),
    size: reference ? opt(d.size) : null,
    side: d.side,
    impression_method: d.method,
    capture: d.capture,
    scale_present: d.scale === "present",
    scale_mark: d.scale === "present" && d.scaleEnds ? { start: d.scaleEnds[0], end: d.scaleEnds[1], length_mm: mm } : null,
    coverage_percent: cov,
    impression_region: d.region,
  };
}

const rectOf = (a: Px, b: Px): Rect => ({ x0: Math.min(a.x, b.x), y0: Math.min(a.y, b.y), x1: Math.max(a.x, b.x), y1: Math.max(a.y, b.y) });
const rectText = (r: Rect) => `${r.x0},${r.y0} to ${r.x1},${r.y1}`;
const num = (v: number | null | undefined, d = 3) => (v == null ? "–" : v.toFixed(d));

function DeclarationPanel({
  row,
  payload,
  images,
  onSaved,
}: {
  row: ArtifactRow;
  payload: FootwearPayload;
  images: ArtifactRow[];
  onSaved: () => void;
}) {
  const w = useWorkspace();
  const caseId = w.caseData.case_id;
  const fid = row.ref.file_id;
  const state = payload.images.find((i) => i.declaration.image.file_id === fid) ?? null;
  const copy = payload.copies.find((c) => c.file_id === fid) ?? null;
  const [d, setD] = useState<Draft>(state ? fromDecl(state.declaration) : blank);
  const [mode, setMode] = useState<MarkMode>("region");
  const [pending, setPending] = useState<Px | null>(null);
  const [view, setView] = useState<View>(FIT);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const [copyOf, setCopyOf] = useState("");
  const [img, show] = useShownImage(caseId, row.ref);
  const dims = row.dimensions;
  const patch = (p: Partial<Draft>) => {
    setD((v) => ({ ...v, ...p }));
    setMsg("");
  };

  const place = (p: Px) => {
    if (!pending) return setPending(p);
    if (pending.x === p.x && pending.y === p.y) return;
    if (mode === "region") patch({ region: rectOf(pending, p) });
    else patch({ scaleEnds: [pending, p] });
    setPending(null);
  };

  const save = async () => {
    const body = toDecl(row.ref, d);
    if (typeof body === "string") return setErr(body);
    setErr("");
    try {
      await footwearApi.declare(caseId, body);
      setMsg("Declaration saved. Recorded in the case history.");
      onSaved();
    } catch (e) {
      setErr(errorText(e, "The declaration could not be saved."));
    }
  };
  const withdraw = async () => {
    try {
      await footwearApi.withdraw(caseId, fid);
      setD(blank);
      setMsg("Declaration withdrawn.");
      onSaved();
    } catch (e) {
      setErr(errorText(e, "The declaration could not be withdrawn."));
    }
  };
  const linkCopy = async () => {
    const src = images.find((r) => r.ref.file_id === copyOf);
    if (!src) return;
    try {
      await dependenciesApi.declare(caseId, {
        derived: { ...row.ref, locator: { kind: "whole" } },
        source: { ...src.ref, locator: { kind: "whole" } },
        derived_kind: "copy",
        basis: "examiner_knowledge",
      });
      setMsg(`Linked as a format copy of ${copyOf}.`);
      onSaved();
    } catch (e) {
      setErr(errorText(e, "The copy link could not be declared."));
    }
  };

  if (copy) {
    return (
      <Panel title={`Declaration · ${fid}`} titleId="fw-decl-h" data-testid="footwear-declaration">
        <AvailabilityState kind="unavailable" title={`${fid} is a format copy of ${copy.source_file_id}.`} inline>
          {copy.basis === "identical_sha256" ? "Its bytes are identical to the original's." : "You declared it a copy (Connections lists the link)."} Declare and
          compare the original; a copy is not a second reference.
        </AvailabilityState>
      </Panel>
    );
  }

  const boxes: Box[] = [];
  if (d.region) boxes.push({ id: "imp", kind: "impression", ...d.region, label: "Impression" });
  const marks: Mark[] = [];
  if (d.scaleEnds) d.scaleEnds.forEach((p, i) => marks.push({ id: `s${i}`, kind: "point", at: p, label: i ? "S2" : "S1" }));
  if (pending) marks.push({ id: "p", kind: "pending", at: pending });
  const others = images.filter((r) => r.ref.file_id !== fid);

  return (
    <Panel
      title={`Declaration · ${fid}`}
      titleId="fw-decl-h"
      data-testid="footwear-declaration"
      help={
        <HelpTip title="Footwear declaration">
          Your statement of what this image is: a questioned impression or a known reference, with its lineage. A reference names its physical shoe and design.
          Format copies (a re-export of the same capture) are linked to their original instead of being declared again.
        </HelpTip>
      }
    >
      <div className={s.stack}>
        <DeclForm
          label="Footwear declaration"
          testId="footwear-decl-form"
          onSubmit={() => void save()}
          note="Roles, lineage, coverage and marks are your declarations. Nothing is detected in the image."
          actions={
            <>
              <Button type="submit" variant="primary" small>
                Save declaration
              </Button>
              {state && (
                <Button small variant="ghost" onClick={() => void withdraw()}>
                  Withdraw
                </Button>
              )}
              <Tally>{state ? `Declared ${state.declaration.role}` : "Not declared"}</Tally>
            </>
          }
        >
          <FieldGroup legend="Role and lineage">
            <Field label="Role">
              <select value={d.role} onChange={(e) => patch({ role: e.target.value as Role })}>
                <option value="">Not declared</option>
                <option value="questioned">Questioned impression</option>
                <option value="reference">Known reference</option>
              </select>
            </Field>
            <Field label={d.role === "reference" ? "Physical shoe" : "Scene item or lift"}>
              <input value={d.label} maxLength={60} onChange={(e) => patch({ label: e.target.value })} />
            </Field>
            <Field label="Outsole design" hint={d.role === "reference" ? "Required for a reference" : "Optional"}>
              <input value={d.design} maxLength={60} onChange={(e) => patch({ design: e.target.value })} />
            </Field>
            {d.role === "reference" && (
              <Field label="Size">
                <input value={d.size} maxLength={60} onChange={(e) => patch({ size: e.target.value })} />
              </Field>
            )}
            <Field label="Side">
              <select value={d.side} onChange={(e) => patch({ side: e.target.value as Draft["side"] })}>
                <option value="unknown">Not known</option>
                <option value="left">Left</option>
                <option value="right">Right</option>
              </select>
            </Field>
            <Field label="Impression method">
              <select value={d.method} onChange={(e) => patch({ method: e.target.value as Draft["method"] })}>
                {METHODS.map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="Capture">
              <select value={d.capture} onChange={(e) => patch({ capture: e.target.value as Draft["capture"] })}>
                {CAPTURES.map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </Field>
          </FieldGroup>
          <FieldGroup legend="Scale and coverage">
            <Field label="Scale in the image">
              <select value={d.scale} onChange={(e) => patch({ scale: e.target.value as Draft["scale"] })}>
                <option value="present">Present</option>
                <option value="absent">Absent</option>
              </select>
            </Field>
            <Field label="Scale length (mm)" hint={d.scaleEnds ? `Between S1 and S2` : "Mark two scale points on the image"}>
              <input type="number" min="0" step="any" value={d.scaleMm} disabled={d.scale === "absent"} onChange={(e) => patch({ scaleMm: e.target.value })} />
            </Field>
            <Field label="Outsole visible (%)" hint="Your estimate of the outsole shown">
              <input type="number" min="0" max="100" step="1" value={d.coverage} onChange={(e) => patch({ coverage: e.target.value })} />
            </Field>
            <Field label="Impression region" hint="Marked on the image; blank: the whole image">
              <span className={s.num} data-testid="footwear-region">
                {d.region ? rectText(d.region) : "Whole image"}
              </span>
            </Field>
          </FieldGroup>
        </DeclForm>
        <Note>{msg}</Note>
        <ErrorLine>{err}</ErrorLine>
        {img.status === "shown" && dims ? (
          <>
            <div className={s.controls} role="radiogroup" aria-label="Mark on the image">
              <label>
                <input type="radio" name={`fw-mark-${fid}`} checked={mode === "region"} onChange={() => (setMode("region"), setPending(null))} />
                Impression region (two corners)
              </label>
              <label>
                <input type="radio" name={`fw-mark-${fid}`} checked={mode === "scale"} onChange={() => (setMode("scale"), setPending(null))} />
                Scale endpoints
              </label>
              <Button small variant="ghost" onClick={() => patch({ region: null })}>
                Clear region
              </Button>
              <Button small variant="ghost" onClick={() => patch({ scaleEnds: null })}>
                Clear scale
              </Button>
              <Button small variant="ghost" onClick={() => setView(FIT)}>
                Fit
              </Button>
              {pending && <span>Click the second point.</span>}
            </div>
            <Viewer
              url={img.url}
              width={dims.width}
              height={dims.height}
              label={`${fid} image`}
              view={view}
              onView={setView}
              boxes={boxes}
              marks={marks}
              onPlace={place}
              testId="footwear-mark-viewer"
            />
            <p className={x.muted}>Original bytes, shown unchanged. Recorded in the case history.</p>
          </>
        ) : (
          <div className={s.controls}>
            <Button small variant="primary" onClick={() => void show()} disabled={img.status === "loading" || !dims}>
              {img.status === "loading" ? "Opening…" : "Show image to mark"}
            </Button>
            <span>Showing is recorded in the case history.</span>
            {img.status === "failed" && <ErrorLine>{img.message}</ErrorLine>}
          </div>
        )}
        {!state && others.length > 0 && (
          <div className={s.controls}>
            <label>
              Format copy of
              <select value={copyOf} onChange={(e) => setCopyOf(e.target.value)} aria-label="Original image">
                <option value="">Choose the original</option>
                {others.map((r) => (
                  <option key={r.ref.file_id} value={r.ref.file_id}>
                    {r.ref.file_id}
                  </option>
                ))}
              </select>
            </label>
            <Button small disabled={!copyOf} onClick={() => void linkCopy()}>
              Link as format copy
            </Button>
          </div>
        )}
      </div>
    </Panel>
  );
}

function scaleText(q: QualityRecord): string {
  if (!q.scale_present) return "Absent";
  if (!q.px_per_mm) return "Present, not marked";
  return `${num(q.px_per_mm, 2)} px/mm (${num(q.ppi, 0)} ppi), from your scale mark`;
}

function QualityPanel({ payload, fid }: { payload: FootwearPayload; fid: string }) {
  const st = payload.images.find((i) => i.declaration.image.file_id === fid);
  if (!st) return null;
  const q = st.quality;
  const m = payload.quality_method;
  return (
    <Panel
      title={`Image quality · ${fid}`}
      titleId="fw-quality-h"
      data-testid="footwear-quality"
      help={
        <HelpTip title="Image quality">
          Resolution comes from your scale mark only. Contrast ({m.contrast}) and blur ({m.sharpness}) are deterministic measures of revision {m.revision}; the limits
          (coverage {m.min_coverage_percent}%, contrast {m.min_contrast}, blur {m.min_sharpness}) are predeclared screening constants, not validated on casework.
          Within the limits never means the image suffices for a conclusion.
        </HelpTip>
      }
    >
      {st.state === "stale" || !q ? (
        <AvailabilityState kind="unavailable" title="This declaration names an exhibit that changed or left the case." inline>
          Declare the image again.
        </AvailabilityState>
      ) : (
        <div className={s.stack}>
          <Facts
            items={[
              ["State", <b key="st" data-testid="footwear-quality-state">{STATE[q.state] ?? q.state}</b>],
              ["Pixels", `${q.width} × ${q.height}`],
              ["Scale", scaleText(q)],
              ["Outsole visible", q.coverage_percent == null ? "Not marked" : `${q.coverage_percent}% (your estimate)`],
              ["Measured region", q.region_marked ? rectText(q.measures.region) : "Whole image (no region marked)"],
              [
                "Contrast",
                q.measures.status === "measured" ? num(q.measures.contrast, 4) : `Unavailable: ${MEASURES_REASON[q.measures.reason ?? ""] ?? q.measures.reason}`,
              ],
              ["Blur measure", q.measures.status === "measured" ? num(q.measures.sharpness, 4) : "Unavailable"],
              ["Method", q.method.revision],
            ]}
          />
          {q.flags.length > 0 && (
            <DataTable
              caption="Quality flags"
              columns={[{ id: "f", header: "Flag", cell: (f: string) => FLAG[f] ?? f }]}
              rows={[...q.flags]}
              rowKey={(f) => f}
            />
          )}
        </div>
      )}
    </Panel>
  );
}

// The panel is keyed by the note's declared_seq, so the refetch after a save remounts it; the
// confirmation therefore lives in FootwearTool, or the remount would erase it.
function GalleryPanel({ payload, saved, onSaved }: { payload: FootwearPayload; saved: string; onSaved: (msg: string) => void }) {
  const w = useWorkspace();
  const g = payload.gallery;
  const [designs, setDesigns] = useState((g.declared?.missing_designs ?? []).join("\n"));
  const [sizes, setSizes] = useState((g.declared?.missing_sizes ?? []).join("\n"));
  const [note, setNote] = useState(g.declared?.note ?? "");
  const [err, setErr] = useState("");
  const lines = (v: string) => v.split("\n").map((t) => t.trim()).filter(Boolean);
  const save = async () => {
    try {
      await footwearApi.gallery(w.caseData.case_id, { missing_designs: lines(designs), missing_sizes: lines(sizes), note });
      setErr("");
      onSaved("Gallery note saved.");
    } catch (e) {
      onSaved("");
      setErr(errorText(e, "The gallery note could not be saved."));
    }
  };
  type Ref = FootwearPayload["gallery"]["references"][number];
  const cols: Column<Ref>[] = [
    { id: "ex", header: "Exhibit", cell: (r) => r.file_id, sortValue: (r) => r.file_id, mono: true, width: "76px" },
    { id: "shoe", header: "Physical shoe", cell: (r) => r.physical_shoe, sortValue: (r) => r.physical_shoe },
    { id: "design", header: "Design", cell: (r) => r.design, sortValue: (r) => r.design },
    { id: "size", header: "Size", cell: (r) => r.size ?? "–", width: "80px" },
    { id: "side", header: "Side", cell: (r) => r.side, width: "80px" },
    { id: "copies", header: "Format copies", cell: (r) => (r.copies.length ? r.copies.join(", ") : "None"), width: "120px" },
  ];
  return (
    <Panel
      title="Reference gallery"
      titleId="fw-gallery-h"
      meta={`${g.references.length} references · ${g.n_physical_shoes} shoes`}
      data-testid="footwear-gallery"
      help={
        <HelpTip title="Reference gallery">
          The references you declared, and your note of which designs and sizes the gallery lacks. A shoe that is not here is not detected: the note is the
          gallery&apos;s stated limit.
        </HelpTip>
      }
    >
      <div className={s.stack}>
        <DataTable caption="Declared references" columns={cols} rows={[...g.references]} rowKey={(r) => r.file_id} empty={<span>No reference is declared.</span>} />
        <Facts
          items={[
            ["Designs present", g.designs.length ? g.designs.join(", ") : "None"],
            ["Sizes present", g.sizes.length ? g.sizes.join(", ") : "None"],
          ]}
        />
        <DeclForm
          label="Gallery completeness"
          testId="footwear-gallery-form"
          onSubmit={() => void save()}
          note={g.declared ? "Declared. Saving again replaces the note." : "Not declared yet: the gallery's limits are unstated."}
          actions={
            <Button type="submit" small variant="primary">
              Save gallery note
            </Button>
          }
        >
          <FieldGroup legend="What the gallery lacks">
            <Field label="Missing designs" hint="One per line">
              <textarea rows={3} value={designs} onChange={(e) => setDesigns(e.target.value)} className={x.input} style={{ height: "auto" }} />
            </Field>
            <Field label="Missing sizes" hint="One per line">
              <textarea rows={3} value={sizes} onChange={(e) => setSizes(e.target.value)} className={x.input} style={{ height: "auto" }} />
            </Field>
            <Field label="Note" wide>
              <textarea rows={2} maxLength={500} value={note} onChange={(e) => setNote(e.target.value)} className={x.input} style={{ height: "auto" }} />
            </Field>
          </FieldGroup>
        </DeclForm>
        <Note>{saved}</Note>
        <ErrorLine>{err}</ErrorLine>
      </div>
    </Panel>
  );
}

export function FootwearTool({ row, images, sources }: { row: ArtifactRow; images: ArtifactRow[]; sources: ArtifactSourceStatus[] }) {
  const w = useWorkspace();
  const caseId = w.caseData.case_id;
  const [n, setN] = useState(0);
  const [state, retry] = useLoad<CaseFootwear>(`footwear:${n}`, () => footwearApi.get(caseId), "The footwear review could not be read.");
  const data = shownData(state);
  const payload = data?.result.payload ?? null;
  const reload = () => setN((v) => v + 1);
  const [galleryMsg, setGalleryMsg] = useState("");
  const fid = row.ref.file_id;
  const mine = payload?.images.find((i) => i.declaration.image.file_id === fid && i.state === "active") ?? null;
  const references = useMemo(
    () => (payload?.images ?? []).filter((i) => i.state === "active" && i.declaration.role === "reference" && i.declaration.image.file_id !== fid),
    [payload, fid],
  );
  const chosen = references.find((r) => r.declaration.image.file_id === w.loc.params.fwr) ?? null;
  const refRow = chosen ? (images.find((r) => artifactParam(r.ref) === artifactParam(chosen.declaration.image)) ?? null) : null;
  const filename = (f: string) => sources.find((v) => v.file_id === f)?.filename ?? "";
  // A reference that left the selection's list clears the key.
  useEffect(() => {
    if (payload && w.loc.params.fwr && !chosen) w.go({ merge: { fwr: "" } });
  }, [payload, chosen, w]);

  return (
    <>
      <LoadState state={state} what="footwear review" onRetry={retry} />
      {payload && (
        <>
          {data && data.result.reasons.length > 0 && (
            <p className={x.muted} data-testid="footwear-reasons">
              {data.result.reasons.map((r) => REASON[r] ?? r).join(" ")}
            </p>
          )}
          <DeclarationPanel key={fid} row={row} payload={payload} images={images} onSaved={reload} />
          <QualityPanel payload={payload} fid={fid} />
          {mine?.declaration.role === "questioned" && (
            <Panel
              title={`Comparison · ${fid}`}
              titleId="fw-compare-h"
              data-testid="footwear-comparison"
              help={
                <HelpTip title="Side-by-side comparison">
                  One questioned image beside one reference you choose. Nothing is ranked or proposed: the list is every declared reference in exhibit order. Mark
                  corresponding points (the alignment is fitted from them only, with each pair&apos;s residual) and corresponding regions with your notes.
                </HelpTip>
              }
            >
              <div className={s.stack}>
                <div className={s.controls}>
                  <label>
                    Reference
                    <select value={chosen?.declaration.image.file_id ?? ""} onChange={(e) => w.go({ merge: { fwr: e.target.value } })} aria-label="Reference to compare">
                      <option value="">Choose a reference</option>
                      {references.map((r) => (
                        <option key={r.declaration.image.file_id} value={r.declaration.image.file_id}>
                          {r.declaration.image.file_id} {filename(r.declaration.image.file_id)}
                        </option>
                      ))}
                    </select>
                  </label>
                  {references.length === 0 && <span>Declare a reference image first.</span>}
                </div>
                {chosen && refRow && (
                  <Comparison
                    key={`${fid}:${chosen.declaration.image.file_id}`}
                    questioned={row}
                    reference={refRow}
                    saved={payload.comparisons.find((c) => c.comparison.questioned.file_id === fid && c.comparison.reference.file_id === chosen.declaration.image.file_id) ?? null}
                    onSaved={reload}
                  />
                )}
              </div>
            </Panel>
          )}
          <GalleryPanel
            key={`g:${payload.gallery.declared_seq ?? "none"}`}
            payload={payload}
            saved={galleryMsg}
            onSaved={(m) => {
              setGalleryMsg(m);
              if (m) reload();
            }}
          />
        </>
      )}
    </>
  );
}
