"use client";

// BT04 (experimental): the declared points as labelled tables, one item per row. Controls take
// their known plane coordinates; lengths their plane declaration; checks their known length.
import type { PlaneMembership } from "@/lib/api/measure";
import a from "./artifacts.module.css";
import m from "./modules.module.css";
import s from "./measure.module.css";

export type Px = { x: number; y: number };
export type Control = { id: string; at: Px; x: string; y: string };
export type Segment = { id: string; start: Px; end: Px };
export type Length = Segment & { membership: PlaneMembership };
export type Check = Segment & { known: string; tolerance: string };

type Edit<T> = (id: string, patch: Partial<T>) => void;

function Remove({ id, onRemove }: { id: string; onRemove: (id: string) => void }) {
  return (
    <td>
      <button type="button" className={a.pivot} aria-label={`Remove ${id}`} onClick={() => onRemove(id)}>
        Remove
      </button>
    </td>
  );
}

function NumberInput({ label, value, onChange, min }: { label: string; value: string; onChange: (v: string) => void; min?: string }) {
  return <input className={s.num} type="number" step="any" min={min} aria-label={label} value={value} onChange={(x) => onChange(x.target.value)} />;
}

export function ControlsTable({ controls, unit, onEdit, onRemove }: { controls: Control[]; unit: string; onEdit: Edit<Control>; onRemove: (id: string) => void }) {
  return (
    <table className={a.cells} aria-label="Control points">
      <thead>
        <tr>
          <th scope="col">Point (pixel)</th>
          <th scope="col">X ({unit})</th>
          <th scope="col">Y ({unit})</th>
          <th scope="col">
            <span className={m.srOnly}>Remove</span>
          </th>
        </tr>
      </thead>
      <tbody>
        {controls.map((c) => (
          <tr key={c.id}>
            <th scope="row">
              {c.id}
              <span className={s.px}>
                {c.at.x}, {c.at.y}
              </span>
            </th>
            <td>
              <NumberInput label={`${c.id} X`} value={c.x} onChange={(v) => onEdit(c.id, { x: v })} />
            </td>
            <td>
              <NumberInput label={`${c.id} Y`} value={c.y} onChange={(v) => onEdit(c.id, { y: v })} />
            </td>
            <Remove id={c.id} onRemove={onRemove} />
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export function SegmentsTable({
  lengths,
  checks,
  onLength,
  onCheck,
  onRemove,
}: {
  lengths: Length[];
  checks: Check[];
  onLength: Edit<Length>;
  onCheck: Edit<Check>;
  onRemove: (id: string) => void;
}) {
  return (
    <table className={a.cells} aria-label="Lengths and checks">
      <thead>
        <tr>
          <th scope="col">Item</th>
          <th scope="col">Declaration</th>
          <th scope="col">
            <span className={m.srOnly}>Remove</span>
          </th>
        </tr>
      </thead>
      <tbody>
        {lengths.map((l) => (
          <tr key={l.id}>
            <th scope="row">{l.id}</th>
            <td>
              <select aria-label={`${l.id} plane`} value={l.membership} onChange={(x) => onLength(l.id, { membership: x.target.value as PlaneMembership })}>
                <option value="unknown">Plane not declared</option>
                <option value="on_plane">On the plane</option>
                <option value="off_plane">Off the plane</option>
              </select>
            </td>
            <Remove id={l.id} onRemove={onRemove} />
          </tr>
        ))}
        {checks.map((c) => (
          <tr key={c.id}>
            <th scope="row">{c.id}</th>
            <td>
              <span className={s.inline}>
                Known
                <NumberInput label={`${c.id} known length`} min="0" value={c.known} onChange={(v) => onCheck(c.id, { known: v })} />±
                <NumberInput label={`${c.id} tolerance`} min="0" value={c.tolerance} onChange={(v) => onCheck(c.id, { tolerance: v })} />
              </span>
            </td>
            <Remove id={c.id} onRemove={onRemove} />
          </tr>
        ))}
      </tbody>
    </table>
  );
}
