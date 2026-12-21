"use client";

// BT06: one questioned image beside one examiner-chosen reference. Both images open through the
// audited content route. Zoom and pan are synchronized (one shared view) unless the examiner
// unlinks them. Point pairs are placed as in the BT04 measure layer (a click on each image, in
// original pixels); regions are two corners on each image, then a note. "Save and align" stores
// the marks and fits a similarity or affine map from the pairs only; the overlay draws the
// reference through that map onto the questioned image. Any edit drops the shown alignment.
import { useState } from "react";
import { errorText } from "@/lib/api/client";
import type { ArtifactRow } from "@/lib/api/artifacts";
import { footwearApi, type Alignment, type FootwearComparison, type FootwearComparisonState, type Rect } from "@/lib/api/footwear";
import { useWorkspace } from "@/components/cases/workspace";
import { AvailabilityState, Button, DataTable, Facts, type Column } from "@/components/ui";
import { ErrorLine, Note, Tally, examClass as x } from "../../examine/ExamParts";
import { FIT, Viewer, type Box, type Mark, type Px, type View } from "./Viewer";
import { useShownImage } from "./useShownImage";
import { ALIGN_REASON } from "./words";
import s from "./footwear.module.css";

type Mode = "pan" | "pair" | "region";
type Pair = FootwearComparison["pairs"][number];
type Region = FootwearComparison["regions"][number];
type Side = "q" | "r";
type Pending = { q: Px[]; r: Px[] };

const rectOf = (a: Px, b: Px): Rect => ({ x0: Math.min(a.x, b.x), y0: Math.min(a.y, b.y), x1: Math.max(a.x, b.x), y1: Math.max(a.y, b.y) });
const rectText = (r: Rect) => `${r.x0},${r.y0} to ${r.x1},${r.y1}`;
const nextId = (prefix: string, used: string[]) => {
  let i = 1;
  while (used.includes(`${prefix}${i}`)) i += 1;
  return `${prefix}${i}`;
};

function AlignmentFacts({ a }: { a: Alignment }) {
  if (a.status !== "aligned")
    return (
      <AvailabilityState kind="insufficient" title="No alignment: the marks don't support the model." inline data-testid="footwear-alignment">
        {a.reasons.map((r) => ALIGN_REASON[r] ?? r).join("; ")}.
      </AvailabilityState>
    );
  return (
    <div data-testid="footwear-alignment">
      <Facts
        items={[
          ["Alignment", `${a.model === "similarity" ? "Similarity" : "Affine"} fit of your ${a.n_pairs} point pairs (${a.revision})`],
          ["Rotation", `${(a.rotation_deg ?? 0).toFixed(2)}°`],
          ["Scale (reference to questioned)", (a.scale ?? 0).toFixed(4)],
          ["Scale from the two scale marks", a.expected_scale == null ? "Not available (mark both scales)" : a.expected_scale.toFixed(4)],
          ["RMS residual", a.residual_dof ? `${(a.rms_px ?? 0).toFixed(2)} px (${a.residual_dof} redundant coordinates)` : "No redundancy: add pairs to check the fit"],
        ]}
      />
      <p className={x.muted}>A registration of your marks, not a match score and not a source attribution.</p>
    </div>
  );
}

export function Comparison({
  questioned,
  reference,
  saved,
  onSaved,
}: {
  questioned: ArtifactRow;
  reference: ArtifactRow;
  saved: FootwearComparisonState | null;
  onSaved: () => void;
}) {
  const w = useWorkspace();
  const caseId = w.caseData.case_id;
  const qid = questioned.ref.file_id;
  const rid = reference.ref.file_id;
  const [qImg, showQ] = useShownImage(caseId, questioned.ref);
  const [rImg, showR] = useShownImage(caseId, reference.ref);
  const [pairs, setPairs] = useState<Pair[]>(saved ? [...saved.comparison.pairs] : []);
  const [regions, setRegions] = useState<Region[]>(saved ? [...saved.comparison.regions] : []);
  const [model, setModel] = useState<FootwearComparison["model"]>(saved?.comparison.model ?? "similarity");
  const [alignment, setAlignment] = useState<Alignment | null>(saved?.alignment ?? null);
  const [mode, setMode] = useState<Mode>("pair");
  const [pending, setPending] = useState<Pending>({ q: [], r: [] });
  const [sync, setSync] = useState(true);
  const [views, setViews] = useState<{ q: View; r: View }>({ q: FIT, r: FIT });
  const [overlay, setOverlay] = useState(false);
  const [opacity, setOpacity] = useState(50);
  const [msg, setMsg] = useState("");
  const [err, setErr] = useState("");
  const qd = questioned.dimensions;
  const rd = reference.dimensions;

  const edited = () => {
    setAlignment(null);
    setOverlay(false);
    setMsg("");
  };
  const zoom = (f: number) =>
    setViews((v) => {
      const q = { ...v.q, k: Math.min(16, Math.max(0.5, v.q.k * f)) };
      return { q, r: sync ? q : { ...v.r, k: Math.min(16, Math.max(0.5, v.r.k * f)) } };
    });
  const setView = (side: Side) => (v: View) => setViews((cur) => (sync ? { q: v, r: v } : { ...cur, [side]: v }));

  const place = (side: Side) => (p: Px) => {
    if (mode === "pair") {
      const next = { ...pending, [side]: [p] };
      if (next.q.length && next.r.length) {
        setPairs((xs) => [...xs, { pair_id: nextId("p", xs.map((v) => v.pair_id)), questioned: next.q[0] as Px, reference: next.r[0] as Px }]);
        setPending({ q: [], r: [] });
        edited();
      } else setPending(next);
      return;
    }
    if (mode !== "region") return;
    const cur = pending[side];
    if (cur.length >= 2) return;
    const first = cur[0];
    if (first && first.x === p.x && first.y === p.y) return;
    const next = { ...pending, [side]: [...cur, p] };
    if (next.q.length === 2 && next.r.length === 2) {
      setRegions((xs) => [
        ...xs,
        {
          region_id: nextId("r", xs.map((v) => v.region_id)),
          questioned: rectOf(next.q[0] as Px, next.q[1] as Px),
          reference: rectOf(next.r[0] as Px, next.r[1] as Px),
          note: "",
        },
      ]);
      setPending({ q: [], r: [] });
      edited();
    } else setPending(next);
  };

  const save = async () => {
    setErr("");
    try {
      const res = await footwearApi.saveComparison(caseId, { questioned: questioned.ref, reference: reference.ref, model, pairs, regions });
      setAlignment(res.comparison.alignment ?? null);
      setMsg("Comparison saved. Recorded in the case history.");
      onSaved();
    } catch (e) {
      setErr(errorText(e, "The comparison could not be saved."));
    }
  };

  const marksFor = (side: Side): Mark[] => [
    ...pairs.map((p) => ({ id: p.pair_id, kind: "point" as const, at: side === "q" ? p.questioned : p.reference, label: p.pair_id })),
    ...pending[side].map((p, i) => ({ id: `n${i}`, kind: "pending" as const, at: p })),
  ];
  const boxesFor = (side: Side): Box[] => regions.map((r) => ({ id: r.region_id, kind: "region" as const, ...(side === "q" ? r.questioned : r.reference), label: r.region_id }));

  const residual = (id: string) => alignment?.residuals.find((v) => v.pair_id === id);
  const pairCols: Column<Pair>[] = [
    { id: "id", header: "Pair", cell: (p) => p.pair_id, mono: true, width: "64px" },
    { id: "q", header: `Questioned ${qid} (px)`, cell: (p) => `${p.questioned.x}, ${p.questioned.y}`, nowrap: true },
    { id: "r", header: `Reference ${rid} (px)`, cell: (p) => `${p.reference.x}, ${p.reference.y}`, nowrap: true },
    { id: "res", header: "Residual (px)", cell: (p) => (residual(p.pair_id) ? (residual(p.pair_id)?.distance ?? 0).toFixed(2) : "–"), align: "end", width: "110px" },
    {
      id: "rm",
      header: "",
      headerText: "Remove",
      cell: (p) => (
        <Button small variant="ghost" aria-label={`Remove ${p.pair_id}`} onClick={() => (setPairs((xs) => xs.filter((v) => v.pair_id !== p.pair_id)), edited())}>
          Remove
        </Button>
      ),
      width: "90px",
    },
  ];
  const regionCols: Column<Region>[] = [
    { id: "id", header: "Region", cell: (r) => r.region_id, mono: true, width: "64px" },
    { id: "q", header: `Questioned ${qid}`, cell: (r) => rectText(r.questioned), nowrap: true },
    { id: "r", header: `Reference ${rid}`, cell: (r) => rectText(r.reference), nowrap: true },
    {
      id: "note",
      header: "Your note",
      cell: (r) => (
        <input
          className={`${x.input} ${s.cellInput}`}
          aria-label={`${r.region_id} note`}
          maxLength={500}
          value={r.note}
          onChange={(e) => {
            const note = e.target.value;
            setRegions((xs) => xs.map((v) => (v.region_id === r.region_id ? { ...v, note } : v)));
            setMsg("");
          }}
        />
      ),
    },
    {
      id: "rm",
      header: "",
      headerText: "Remove",
      cell: (r) => (
        <Button small variant="ghost" aria-label={`Remove ${r.region_id}`} onClick={() => (setRegions((xs) => xs.filter((v) => v.region_id !== r.region_id)), edited())}>
          Remove
        </Button>
      ),
      width: "90px",
    },
  ];

  const bothShown = qImg.status === "shown" && rImg.status === "shown" && qd && rd;
  const m = alignment?.status === "aligned" ? alignment.matrix : null;
  const pairHint =
    pending.q.length || pending.r.length
      ? `Now click the corresponding point on the ${pending.q.length ? "reference" : "questioned image"}.`
      : "Click a point on one image, then the corresponding point on the other.";
  const hint: Record<Mode, string> = {
    pair: pairHint,
    region: "Click two corners on the questioned image and two on the reference.",
    pan: "Drag to pan; Ctrl or Alt with the wheel zooms.",
  };

  return (
    <div className={s.stack}>
      {!bothShown ? (
        <div className={s.controls}>
          <Button small variant="primary" onClick={() => void Promise.all([showQ(), showR()])} disabled={qImg.status === "loading" || rImg.status === "loading"}>
            Show both images
          </Button>
          <span>Showing each image is recorded in the case history.</span>
          {qImg.status === "failed" && <ErrorLine>{qImg.message}</ErrorLine>}
          {rImg.status === "failed" && <ErrorLine>{rImg.message}</ErrorLine>}
        </div>
      ) : (
        <>
          <div className={s.controls} role="radiogroup" aria-label="Click places">
            {(
              [
                ["pair", "Point pair"],
                ["region", "Region pair"],
                ["pan", "Pan only"],
              ] as [Mode, string][]
            ).map(([k, v]) => (
              <label key={k}>
                <input type="radio" name={`fw-mode-${qid}`} checked={mode === k} onChange={() => (setMode(k), setPending({ q: [], r: [] }))} />
                {v}
              </label>
            ))}
          </div>
          <div className={s.controls}>
            <label>
              <input type="checkbox" checked={sync} onChange={(e) => (setSync(e.target.checked), e.target.checked && setViews((v) => ({ q: v.q, r: v.q })))} />
              Synchronize zoom and pan
            </label>
            <Button small variant="ghost" onClick={() => zoom(1.25)}>
              Zoom in
            </Button>
            <Button small variant="ghost" onClick={() => zoom(0.8)}>
              Zoom out
            </Button>
            <Button small variant="ghost" onClick={() => setViews({ q: FIT, r: FIT })}>
              Fit
            </Button>
            <label>
              Model
              <select value={model} onChange={(e) => (setModel(e.target.value as FootwearComparison["model"]), edited())}>
                <option value="similarity">Similarity (rotation, scale, shift)</option>
                <option value="affine">Affine</option>
              </select>
            </label>
            <label>
              <input type="checkbox" checked={overlay} disabled={!m} onChange={(e) => setOverlay(e.target.checked)} />
              Overlay the aligned reference
            </label>
            {overlay && (
              <label>
                Opacity
                <input type="range" min="10" max="90" value={opacity} onChange={(e) => setOpacity(Number(e.target.value))} aria-label="Overlay opacity" />
              </label>
            )}
          </div>
          <p className={x.muted}>{hint[mode]}</p>
          <div className={s.pair}>
            <div className={s.side}>
              <h3 className={s.sideHead}>Questioned · {qid}</h3>
              <Viewer
                url={qImg.url}
                width={qd.width}
                height={qd.height}
                label={`Questioned ${qid}`}
                view={views.q}
                onView={setView("q")}
                marks={marksFor("q")}
                boxes={boxesFor("q")}
                onPlace={mode === "pan" ? undefined : place("q")}
                overlay={overlay && m ? { url: rImg.url, width: rd.width, height: rd.height, matrix: [...m], opacity: opacity / 100 } : null}
                testId="footwear-viewer-q"
              />
            </div>
            <div className={s.side}>
              <h3 className={s.sideHead}>Reference · {rid}</h3>
              <Viewer
                url={rImg.url}
                width={rd.width}
                height={rd.height}
                label={`Reference ${rid}`}
                view={views.r}
                onView={setView("r")}
                marks={marksFor("r")}
                boxes={boxesFor("r")}
                onPlace={mode === "pan" ? undefined : place("r")}
                testId="footwear-viewer-r"
              />
            </div>
          </div>
          <p className={x.muted}>Original bytes, shown unchanged.</p>
        </>
      )}
      <DataTable caption="Point pairs" columns={pairCols} rows={pairs} rowKey={(p) => p.pair_id} empty={<span>No point pairs marked.</span>} />
      <DataTable caption="Corresponding regions" columns={regionCols} rows={regions} rowKey={(r) => r.region_id} empty={<span>No regions marked.</span>} />
      <div className={s.controls}>
        <Button small variant="primary" onClick={() => void save()}>
          Save and align
        </Button>
        <Tally>
          {pairs.length} point pairs · {regions.length} regions
        </Tally>
      </div>
      <Note>{msg}</Note>
      <ErrorLine>{err}</ErrorLine>
      {alignment && <AlignmentFacts a={alignment} />}
    </div>
  );
}
