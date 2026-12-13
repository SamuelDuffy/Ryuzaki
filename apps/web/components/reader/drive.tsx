"use client";

import { useCallback, useEffect, useMemo, useState, type CSSProperties } from "react";
import { ApiError, api, errorText, type MessageExplanation } from "@/lib/api/client";
import type { Book } from "./Reader";
import r from "./Reader.module.css";

// --- What drives the result (I3) --------------------------------------------------------------
// Opened from a comparison (one questioned and one known account open), the examiner can ask
// which messages move the likelihood ratio: leave-one-message-out on the model's own scoring
// pass (POST /v1/explain/messages). Positions and numbers only; tints are relative to the
// strongest message of the pair. Kept in memory only.

export type Effect = { value: number; weight: number };
type DriveStatus = "loading" | "ready" | "error";

export type BookDrive = {
  on: boolean;
  status: DriveStatus | null;
  error: string | null;
  data: MessageExplanation | null;
  /** This side's scored messages, `index` -> effect; null until there is an explanation. */
  effects: Map<number, Effect> | null;
  /** This side's scored messages, strongest first. */
  strongest: number[];
  onToggle: () => void;
};

/** Tint class, strength and label for a scored message (empty for the rest). */
export function effectProps(effect: Effect | undefined): { cls: string; style?: CSSProperties; title?: string } {
  if (!effect) return { cls: "" };
  return {
    cls: effect.value > 0 ? (r.toSame ?? "") : (r.toDiff ?? ""),
    style: { "--w": effect.weight.toFixed(3) } as CSSProperties,
    title: effectLabel(effect.value),
  };
}

const effectLabel = (v: number) =>
  `${v > 0 ? "Toward the same writer" : "Toward a different writer"} (${v > 0 ? "+" : "−"}${Math.abs(v).toFixed(2)} log10 LR)`;

export function useDrive(books: Book[], load: (b: Book) => Promise<File>, failed: (e: unknown) => string) {
  const pair = useMemo(() => {
    const q = books.filter((b) => b.role === "questioned" && b.speaker);
    const k = books.filter((b) => b.role === "known" && b.speaker);
    return q.length === 1 && k.length === 1 && q[0] && k[0] ? { known: k[0], questioned: q[0] } : null;
  }, [books]);
  const key = pair ? `${pair.known.id}|${pair.questioned.id}` : null;
  const [st, setSt] = useState<{ key: string; on: boolean; status: DriveStatus; data: MessageExplanation | null; error: string | null } | null>(null);
  const current = st && st.key === key ? st : null;

  const fetchFor = useCallback(
    (k: string, p: { known: Book; questioned: Book }) => {
      setSt({ key: k, on: true, status: "loading", data: null, error: null });
      const ks = p.known.source;
      const qs = p.questioned.source;
      const record =
        ks.kind === "case" && qs.kind === "case" && ks.caseId === qs.caseId
          ? { caseId: ks.caseId, knownFileId: p.known.fileId, questionedFileId: p.questioned.fileId }
          : undefined;
      Promise.all([load(p.known), load(p.questioned)])
        .then(([kf, qf]) =>
          api.explainMessages(
            { known: kf, knownSpeaker: p.known.speaker ?? "", questioned: qf, questionedSpeaker: p.questioned.speaker ?? "" },
            record,
          ),
        )
        .then((data) => setSt((s) => (s && s.key === k ? { ...s, status: "ready", data } : s)))
        .catch((e: unknown) =>
          setSt((s) =>
            s && s.key === k
              ? { ...s, status: "error", error: e instanceof ApiError ? errorText(e, "Couldn’t work this out.") : failed(e) }
              : s,
          ),
        );
    },
    [load, failed],
  );

  const toggle = useCallback(() => {
    if (!pair || !key) return;
    if (!current || current.status === "error") return fetchFor(key, pair);
    setSt({ ...current, on: !current.on });
  }, [pair, key, current, fetchFor]);

  const sides = useMemo(() => {
    const data = current?.status === "ready" ? current.data : null;
    if (!data || data.status !== "available") return null;
    const all = [...data.known, ...data.questioned];
    const max = Math.max(1e-9, ...all.map((c) => Math.abs(c.contribution)));
    const build = (list: MessageExplanation["known"]) => ({
      effects: new Map(list.map((c) => [c.index, { value: c.contribution, weight: Math.abs(c.contribution) / max }])),
      strongest: [...list].sort((a, b) => Math.abs(b.contribution) - Math.abs(a.contribution)).map((c) => c.index),
    });
    return { known: build(data.known), questioned: build(data.questioned) };
  }, [current]);

  const forBook = (b: Book): BookDrive | null => {
    if (!pair || (b.id !== pair.known.id && b.id !== pair.questioned.id)) return null;
    const side = sides?.[b.id === pair.known.id ? "known" : "questioned"];
    const on = current?.on ?? false;
    return {
      on,
      status: current?.status ?? null,
      error: current?.error ?? null,
      data: current?.data ?? null,
      effects: on && side ? side.effects : null,
      strongest: side?.strongest ?? [],
      onToggle: toggle,
    };
  };
  return { forBook };
}

const UNAVAILABLE: Record<string, string> = {
  not_supported_by_profile: "This model can’t show it.",
  multiple_windows: "Not available for samples this size.",
};

export function DriveBar({ drive, onJump }: { drive: BookDrive; onJump: (index: number) => void }) {
  const ready = drive.on && drive.status === "ready" && drive.data?.status === "available";
  return (
    <div className={r.drive}>
      <div className={r.driveTop}>
        <button type="button" role="switch" aria-checked={drive.on} className={r.switch} onClick={drive.onToggle}>
          <span className={r.track} aria-hidden="true">
            <span className={r.knob} />
          </span>
          Show what drives the result
        </button>
        {ready && <Stepper order={drive.strongest} reset={drive.data} onJump={onJump} />}
      </div>
      {drive.on && <DriveBody drive={drive} />}
    </div>
  );
}

function DriveBody({ drive }: { drive: BookDrive }) {
  const d = drive.data;
  if (drive.status === "loading") return <p className={r.driveNote}>Working it out…</p>;
  if (drive.status === "error") return <p className={r.driveNote}>{drive.error}</p>;
  if (!d) return null;
  if (d.status !== "available")
    return <p className={r.driveNote}>{UNAVAILABLE[d.reason ?? ""] ?? "Nothing to show: this comparison has no likelihood ratio."}</p>;
  return (
    <>
      {d.rests_on_two && (
        <p className={r.warn} role="note">
          This result rests on two messages.
        </p>
      )}
      <p className={r.legendRow}>
        <span className={r.legend}>
          <i className={r.swSame} aria-hidden="true" />
          Toward same writer
        </span>
        <span className={r.legend}>
          <i className={r.swDiff} aria-hidden="true" />
          Toward different
        </span>
        <span className={r.driveFine}>Effect on this score, not proof of who wrote it.</span>
      </p>
    </>
  );
}

/** Steps through this side's scored messages, strongest first, opening each in place. */
function Stepper({ order, reset, onJump }: { order: number[]; reset: unknown; onJump: (index: number) => void }) {
  const [at, setAt] = useState(-1);
  const n = order.length;
  useEffect(() => setAt(-1), [reset]);
  if (n === 0) return null;
  const go = (i: number) => {
    const next = ((i % n) + n) % n;
    setAt(next);
    const idx = order[next];
    if (idx !== undefined) onJump(idx);
  };
  return (
    <span className={r.stepper} role="group" aria-label="Strongest messages">
      <button type="button" aria-label="Previous strongest" onClick={() => go(at < 0 ? n - 1 : at - 1)}>
        <Chevron flip />
      </button>
      <button type="button" className={r.stepLabel} onClick={() => go(Math.max(at, 0))}>
        Strongest{at >= 0 ? ` ${at + 1}/${n}` : ""}
      </button>
      <button type="button" aria-label="Next strongest" onClick={() => go(at + 1)}>
        <Chevron />
      </button>
    </span>
  );
}

function Chevron({ flip = false }: { flip?: boolean }) {
  return (
    <svg aria-hidden="true" width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" style={flip ? { transform: "scaleX(-1)" } : undefined}>
      <path d="M4.5 2.5L8 6l-3.5 3.5" />
    </svg>
  );
}
