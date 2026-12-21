"use client";

// The Evidence "Map" view (RP08): the selection's location points from POST /locations, drawn on
// a local plane around their centre with inline SVG (no map tiles, no network beyond the local
// API), and the same points as a table. Each point is drawn with what its source states: an
// accuracy circle to scale when an accuracy radius is stated, a hollow square when it is not.
// Points that can't be plotted (absent, incomplete, unreadable or out-of-range coordinates) are
// listed in the table with the reason. Nothing is snapped, rounded, interpolated or inferred; the
// written values are shown as written. Every point is an artifact ref: picking one selects its
// record (or image) in the shared selection, so the detail pane opens the source.
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { ApiError, errorText } from "@/lib/api/client";
import { artifactParam, type ArtifactRef } from "@/lib/api/artifacts";
import { locationsApi, type CaseLocations, type LocationPoint } from "@/lib/api/locations";
import { scopeBounds, zoneName, type CaseScope } from "@/lib/caseScope";
import type { CaseRadioLookup } from "@/lib/api/radioReference";
import { ReferenceLookup, referenceAreas, type ReferenceArea } from "./ReferenceLookup";
import v from "./caseView.module.css";
import e from "./evidence.module.css";
import l from "./locations.module.css";
import mo from "./modules.module.css";

const W = 640;
const H = 360;
const PAD = 28;
const M_PER_DEG_LAT = 110_574;
const M_PER_DEG_LON = 111_320;

type State = { kind: "loading" } | { kind: "ready"; data: CaseLocations } | { kind: "stale" } | { kind: "error"; message: string };

const COORD: Record<LocationPoint["coordinate_status"], string> = {
  read: "plotted",
  absent: "not plotted: no coordinates in the source",
  incomplete: "not plotted: only one coordinate written",
  unreadable: "not plotted: coordinates unreadable",
  out_of_range: "not plotted: coordinates out of range",
};
const TIME: Record<LocationPoint["time_status"], string> = {
  explicit_offset: "offset stated",
  utc_by_format: "GPS time, UTC by the EXIF standard",
  no_offset: "no offset",
  absent: "no time in the source",
  unreadable: "time unreadable",
};
/** The full reading of a time status, on hover (the cell keeps the short form). */
const TIME_LONG: Partial<Record<LocationPoint["time_status"], string>> = {
  no_offset: "No offset stated: read as UTC (assumed), counted only with assumed times.",
};
/** A time as written may break after its date and before its offset, never mid-number. */
function written(t: string): ReactNode {
  const m = /^(\d{4}-\d{2}-\d{2}[T ])(\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)(.*)$/.exec(t);
  if (!m) return t;
  return (
    <>
      {m[1]}
      <wbr />
      {m[2]}
      <wbr />
      {m[3]}
    </>
  );
}
const CONVERSION: Record<string, string> = {
  decimal_from_dms: "decimal degrees converted from degrees, minutes, seconds",
  utc_from_offset: "UTC computed from the stated offset",
  utc_from_gps_stamp: "UTC read from the GPS date and time stamps",
};

export const pointKey = (r: ArtifactRef) => artifactParam(r);
const itemText = (p: LocationPoint) => (p.ref.locator.kind === "record" ? `record ${p.ref.locator.record_index}` : "image");
const markKey = (p: LocationPoint) => `${p.ref.file_id}:${p.ref.locator.kind === "record" ? `r${p.ref.locator.record_index}` : "i"}`;

function accuracyText(p: LocationPoint): string {
  if (p.accuracy_status === "stated") return `± ${p.accuracy_m?.toLocaleString("en-GB")} m`;
  return p.accuracy_status === "unreadable" ? "unreadable" : "not stated";
}

function sourceText(p: LocationPoint): string {
  if (p.source_basis === "exif_gps_ifd") return "EXIF GPS";
  return p.coordinate_source ? `${p.coordinate_source} (as written)` : "not stated";
}

function fmtSeconds(utc: string, tz: string): string {
  return new Intl.DateTimeFormat("en-GB", {
    day: "numeric",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
    timeZone: tz,
  }).format(new Date(utc));
}

/** A round scale-bar length (1, 2 or 5 × 10^n metres) near a quarter of the plot width. */
function scaleBar(mPerPx: number): { m: number; px: number } {
  const target = (W - 2 * PAD) * 0.25 * mPerPx;
  const p = 10 ** Math.floor(Math.log10(target));
  const m =
    [1, 2, 5, 10]
      .map((k) => k * p)
      .filter((x) => x <= target)
      .at(-1) ?? p;
  return { m, px: m / mPerPx };
}

type Plotted = { p: LocationPoint; lat: number; lon: number };
type PlaneT = { ps: Plotted[]; areas: ReferenceArea[]; x: (lon: number) => number; y: (lat: number) => number; mPerPx: number };

/** The local plane: metres east and north of the plotted points' centre, scaled to fit their
 *  centres (circles larger than the extent run past the edge and are clipped). */
function plane(points: LocationPoint[], areas: ReferenceArea[] = []): PlaneT | null {
  const ps: Plotted[] = [];
  for (const p of points) if (p.coordinate_status === "read" && p.lat != null && p.lon != null) ps.push({ p, lat: p.lat, lon: p.lon });
  if (!ps.length && !areas.length) return null;
  // Reference areas' centres widen the extent too, so the device points and the areas they are
  // compared with share one plane (an area larger than the extent runs past the edge, clipped).
  const lats = [...ps.map((q) => q.lat), ...areas.map((a) => a.lat)];
  const lons = [...ps.map((q) => q.lon), ...areas.map((a) => a.lon)];
  const lat0 = (Math.min(...lats) + Math.max(...lats)) / 2;
  const lon0 = (Math.min(...lons) + Math.max(...lons)) / 2;
  const k = Math.cos((lat0 * Math.PI) / 180);
  const east = (lon: number) => (lon - lon0) * M_PER_DEG_LON * k;
  const north = (lat: number) => (lat - lat0) * M_PER_DEG_LAT;
  const spanE = Math.max(...lons.map(east)) - Math.min(...lons.map(east));
  const spanN = Math.max(...lats.map(north)) - Math.min(...lats.map(north));
  // At least 20 m across, so one point (or points metres apart) gets a readable scale.
  const mPerPx = Math.max(spanE / (W - 2 * PAD), spanN / (H - 2 * PAD), 20 / (W - 2 * PAD));
  return { ps, areas, x: (lon) => W / 2 + east(lon) / mPerPx, y: (lat) => H / 2 - north(lat) / mPerPx, mPerPx };
}

function Plane({ pl, selectedKey, onPick }: { pl: PlaneT; selectedKey: string | null; onPick: (ref: ArtifactRef) => void }) {
  const bar = scaleBar(pl.mPerPx);
  const notStated = pl.ps.filter((q) => q.p.accuracy_status !== "stated").length;
  const datums = new Map<string, number>();
  for (const { p } of pl.ps) datums.set(p.datum ?? "not stated", (datums.get(p.datum ?? "not stated") ?? 0) + 1);
  return (
    <figure className={l.figure}>
      <svg
        viewBox={`0 0 ${W} ${H}`}
        className={l.plane}
        role="img"
        aria-label={`${pl.ps.length} plotted location points${pl.areas.length ? ` and ${pl.areas.length} reference areas` : ""} on a local plane in metres. The tables below list every point and lookup.`}
        data-testid="location-plane"
      >
        <defs>
          <clipPath id="loc-clip">
            <rect x={0} y={0} width={W} height={H} />
          </clipPath>
        </defs>
        <rect x={0} y={0} width={W} height={H} className={l.ground} />
        <g clipPath="url(#loc-clip)">
          {/* Reference areas (gap 10): where the offline reference places a tower or access
              point, within its stated precision. An outline only: no centre mark, never a
              device position. */}
          {pl.areas.map((a) => (
            <circle
              key={`a-${a.id}`}
              cx={pl.x(a.lon)}
              cy={pl.y(a.lat)}
              r={a.radiusM / pl.mPerPx}
              className={a.on ? `${l.area} ${l.areaOn}` : l.area}
              data-area={a.id}
              data-radius-m={a.radiusM}
              data-conflicting={a.conflicting || undefined}
              data-on={a.on || undefined}
            >
              <title>{`Reference area ${a.id} for ${a.key}, ± ${a.radiusM.toLocaleString("en-GB")} m${a.conflicting ? ", conflicting records" : ""}. Not a device position.`}</title>
            </circle>
          ))}
          {pl.ps.map(({ p, lat, lon }) =>
            p.accuracy_status === "stated" && p.accuracy_m ? (
              <circle
                key={`c-${p.artifact_id}`}
                cx={pl.x(lon)}
                cy={pl.y(lat)}
                r={p.accuracy_m / pl.mPerPx}
                className={pointKey(p.ref) === selectedKey ? `${l.radius} ${l.radiusOn}` : l.radius}
                data-radius-m={p.accuracy_m}
              />
            ) : null,
          )}
          {pl.ps.map(({ p, lat, lon }) => {
            const on = pointKey(p.ref) === selectedKey;
            const cx = pl.x(lon);
            const cy = pl.y(lat);
            return (
              <g
                key={p.artifact_id}
                className={on ? `${l.mark} ${l.markOn}` : l.mark}
                data-point={markKey(p)}
                data-accuracy={p.accuracy_status}
                aria-selected={on}
                onClick={() => onPick(p.ref)}
              >
                <title>{`${p.ref.file_id} ${itemText(p)}, accuracy ${accuracyText(p)}`}</title>
                {p.accuracy_status === "stated" ? (
                  <circle cx={cx} cy={cy} r={on ? 5 : 3.5} className={l.dot} />
                ) : (
                  <rect x={cx - 4.5} y={cy - 4.5} width={9} height={9} className={l.hollow} />
                )}
                {/* A wider invisible target for the pointer. */}
                <circle cx={cx} cy={cy} r={6} className={l.hit} />
              </g>
            );
          })}
        </g>
        <g className={l.scale} transform={`translate(${PAD}, ${H - 14})`}>
          <line x1={0} x2={bar.px} y1={0} y2={0} />
          <line x1={0} x2={0} y1={-4} y2={4} />
          <line x1={bar.px} x2={bar.px} y1={-4} y2={4} />
          <text x={bar.px + 6} y={4} data-testid="location-scale">
            {bar.m.toLocaleString("en-GB")} m
          </text>
        </g>
        <text x={W - PAD} y={20} textAnchor="end" className={l.north}>
          N ↑
        </text>
      </svg>
      <figcaption className={l.caption}>
        <span>
          <svg width="14" height="14" aria-hidden="true">
            <circle cx="7" cy="7" r="6" className={l.radius} />
            <circle cx="7" cy="7" r="2.5" className={l.dotKey} />
          </svg>
          Stated accuracy radius, to scale
        </span>
        <span>
          <svg width="14" height="14" aria-hidden="true">
            <rect x="2.5" y="2.5" width="9" height="9" className={l.hollow} />
          </svg>
          Accuracy not stated ({notStated})
        </span>
        {pl.areas.length > 0 && (
          <span data-testid="reference-area-key">
            <svg width="14" height="14" aria-hidden="true">
              <circle cx="7" cy="7" r="6" className={l.area} />
            </svg>
            Reference area of a tower or access point, its stated precision to scale (not a device position)
          </span>
        )}
        <span data-testid="location-datums">
          Datum: {[...datums].map(([d, n]) => `${d} (${n})`).join(", ")}. All points are drawn on one local plane around their centre in metres, without datum
          conversion. No map tiles: nothing is fetched.
        </span>
      </figcaption>
    </figure>
  );
}

export function LocationView({
  caseId,
  scope,
  snapshotId,
  epoch,
  selectedKey,
  onPick,
  recordExhibits = [],
}: {
  caseId: string;
  scope: CaseScope;
  /** The snapshot the Evidence list was read from: the points must come from the same one. */
  snapshotId: string;
  epoch: number;
  selectedKey: string | null;
  onPick: (ref: ArtifactRef) => void;
  /** Record exhibits whose tower or BSSID keys can be looked up in the offline reference. */
  recordExhibits?: { file_id: string; label: string }[];
}) {
  const [state, setState] = useState<State>({ kind: "loading" });
  const [lookup, setLookup] = useState<CaseRadioLookup | null>(null);
  // A lookup read on another snapshot is not shown (the exhibits changed).
  const current = lookup?.result.snapshot_id === snapshotId ? lookup : null;
  const fileKey = scope.fileIds.join(",");
  const accountKey = scope.accountRefs.join(",");
  const kindKey = scope.kinds.join(",");

  useEffect(() => {
    // A late answer for an earlier scope is dropped (`live`).
    const run = { live: true };
    setState({ kind: "loading" });
    locationsApi
      .read(caseId, {
        file_ids: scope.fileIds,
        account_refs: scope.accountRefs,
        kinds: scope.kinds,
        ...scopeBounds(scope),
        undated: "include",
        snapshot_id: snapshotId,
      })
      .then((data) => run.live && setState({ kind: "ready", data }))
      .catch((err: unknown) => {
        if (!run.live) return;
        if (err instanceof ApiError && err.code === "snapshot_changed") return setState({ kind: "stale" });
        setState({ kind: "error", message: errorText(err, "The location points could not be read.") });
      });
    return () => {
      run.live = false;
    };
    // The scope's values, not its identity, decide a new read.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [caseId, fileKey, accountKey, kindKey, scope.from, scope.to, scope.tz, snapshotId, epoch]);

  const data = state.kind === "ready" ? state.data : null;
  const areas = useMemo(() => referenceAreas(current, selectedKey), [current, selectedKey]);
  const pl = useMemo(() => plane(data?.result.payload.points ?? [], areas), [data, areas]);

  if (state.kind === "loading") return <p className={e.state}>Reading the location points…</p>;
  if (state.kind === "stale")
    return (
      <p className={e.state} data-state="stale" role="alert">
        The exhibits changed since the list was read. Read the current exhibits first.
      </p>
    );
  if (state.kind === "error")
    return (
      <p className={e.state} data-state="error" role="alert">
        {state.message}
      </p>
    );

  const payload = state.data.result.payload;
  const points = payload.points;
  const plotted = pl?.ps.length ?? 0;
  const noGps = payload.exhibits.filter((x) => x.location === "absent_in_source");
  const unreadable = payload.exhibits.filter((x) => x.state !== "readable");
  const sel = points.find((p) => pointKey(p.ref) === selectedKey) ?? null;

  return (
    <div className={l.wrap} data-testid="location-view">
      <div className={mo.evHead}>
        <h3 id="loc-h">Location points</h3>
        <span className={mo.muted} data-testid="location-summary">
          {points.length} {points.length === 1 ? "point" : "points"} · {plotted} plotted · {points.length - plotted} not plotted
          {payload.n_outside_dates ? ` · ${payload.n_outside_dates} outside the dates` : ""}
        </span>
      </div>
      {unreadable.length > 0 && (
        <p className={e.partial} data-state="partial" role="alert">
          {unreadable.map((x) => x.file_id).join(", ")} can’t be read now. Showing the other exhibits only.
        </p>
      )}
      {points.length === 0 && (
        <p className={mo.muted} data-state="empty">
          No location points in this selection.
        </p>
      )}
      {pl && <Plane pl={pl} selectedKey={selectedKey} onPick={onPick} />}
      {sel && (
        <p className={mo.muted} data-testid="location-selected">
          Selected: <span className={v.ex}>{sel.ref.file_id}</span> {itemText(sel)} · {COORD[sel.coordinate_status]} · accuracy {accuracyText(sel)} · source{" "}
          {sourceText(sel)} · datum {sel.datum ?? "not stated"}
        </p>
      )}
      {points.length > 0 && <PointTable points={points} tz={scope.tz} selectedKey={selectedKey} onPick={onPick} />}
      {noGps.length > 0 && <p className={mo.muted}>{noGps.map((x) => x.file_id).join(", ")}: image with no GPS location in its metadata.</p>}
      <ReferenceLookup
        caseId={caseId}
        snapshotId={snapshotId}
        recordExhibits={recordExhibits}
        selectedKey={selectedKey}
        data={current}
        onData={setLookup}
        onPick={onPick}
      />
    </div>
  );
}

function PointTable({
  points,
  tz,
  selectedKey,
  onPick,
}: {
  points: LocationPoint[];
  tz: string;
  selectedKey: string | null;
  onPick: (ref: ArtifactRef) => void;
}) {
  const at = Math.max(
    0,
    points.findIndex((p) => pointKey(p.ref) === selectedKey),
  );
  const move = (i: number) => {
    const p = points[Math.max(0, Math.min(points.length - 1, i))];
    if (!p) return;
    onPick(p.ref);
    requestAnimationFrame(() => document.querySelector<HTMLElement>(`[data-point-row="${pointKey(p.ref)}"]`)?.focus());
  };
  return (
    <div className={l.scroll}>
      <table className={l.table} aria-label="Location points">
        <thead>
          <tr>
            <th scope="col">Item</th>
            <th scope="col">Time ({zoneName(tz)})</th>
            <th scope="col">Latitude, longitude (as written)</th>
            <th scope="col">Accuracy</th>
            <th scope="col">Source · datum</th>
            <th scope="col">Notes</th>
          </tr>
        </thead>
        <tbody>
          {points.map((p, i) => {
            const on = pointKey(p.ref) === selectedKey;
            const notes = [
              p.coordinate_status === "read" ? null : COORD[p.coordinate_status],
              p.conflict ? "same id, other coordinates" : null,
              ...p.conversions.map((c) => CONVERSION[c] ?? c),
            ].filter((x): x is string => !!x);
            return (
              <tr
                key={p.artifact_id}
                data-point-row={pointKey(p.ref)}
                data-point={markKey(p)}
                data-coordinate={p.coordinate_status}
                aria-selected={on}
                tabIndex={i === at ? 0 : -1}
                className={l.row}
                onClick={() => onPick(p.ref)}
                onKeyDown={(k) => {
                  const to = {
                    ArrowDown: i + 1,
                    ArrowUp: i - 1,
                    Home: 0,
                    End: points.length - 1,
                  }[k.key];
                  if (to !== undefined) {
                    k.preventDefault();
                    move(to);
                  } else if (k.key === "Enter" || k.key === " ") {
                    k.preventDefault();
                    onPick(p.ref);
                  }
                }}
              >
                <td className={l.item}>
                  <span className={v.ex}>{p.ref.file_id}</span> <span className={mo.small}>{itemText(p)}</span>
                  {p.native_id && <div className={mo.small}>id {p.native_id}</div>}
                </td>
                <td>
                  {/* One rule with the table and the Timeline: the point's placed time. */}
                  <span className={l.placed}>{p.timestamp.utc ? fmtSeconds(p.timestamp.utc, tz) : "no UTC time"}</span>
                  {p.timestamp.utc && p.timestamp.status === "assumed" && " (assumed)"}
                  <div className={`${mo.small} ${l.written}`} title={TIME_LONG[p.time_status]}>
                    {p.time_written && (
                      <>
                        {written(p.time_written)}
                        {" · "}
                      </>
                    )}
                    {TIME[p.time_status]}
                  </div>
                </td>
                <td className={l.coord}>
                  {p.lat_written ?? "–"}, {p.lon_written ?? "–"}
                </td>
                <td data-testid="accuracy">
                  {accuracyText(p)}
                  {p.accuracy_status === "unreadable" && p.accuracy_written && <div className={mo.small}>written {p.accuracy_written}</div>}
                </td>
                <td>
                  {sourceText(p)}
                  <div className={mo.small}>datum {p.datum ?? "not stated"}</div>
                </td>
                <td className={l.notes}>{notes.join("; ") || "–"}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
