"use client";

// T02: the comparison specification the bench will score, shown before Compare. It pins the
// ordered sources (with their content hashes and field mappings), the declared kind of writing,
// the model and the selection rules. The examiner confirms it; an edit needs a new one; a spec
// whose evidence went missing or changed is blocked with the reason. Nothing here is a score.
import { useState } from "react";
import type {
  ComparisonReport,
  ComparisonSpecResponse,
  EvidenceQuality,
  SpecProblem,
  SpecSource,
} from "@/lib/api/types";
import { EvidenceIssueList, NO_ISSUES } from "./PairOptions";
import b from "./ComparisonBench.module.css";

const KIND: Record<string, string> = {
  irc: "Group chat",
  sms: "Text messages",
  forum: "Forum posts",
  email: "Business email",
  email_technical: "Technical email",
  essay: "Essays",
  wiki_article: "Wiki articles",
  wiki_talk: "Wiki talk pages",
};

function Source({ src }: { src: SpecSource }) {
  const m = src.mapping;
  return (
    <>
      <b>{src.account}</b> · {src.file_id} · <code title={src.sha256}>sha256 {src.sha256.slice(0, 12)}…</code>
      {m && (
        <span className={b.specMuted}>
          {" "}
          · read with the saved mapping (account ← {m.speaker}, text ← {m.text})
        </span>
      )}
    </>
  );
}

export type SpecState =
  | { kind: "loading" }
  | { kind: "error"; text: string }
  | { kind: "loaded"; value: ComparisonSpecResponse };

export function SpecPanel({
  state,
  edited,
  confirmed,
  saving,
  onConfirm,
  onSaveNew,
}: {
  state: SpecState;
  edited: boolean;
  confirmed: boolean;
  saving: boolean;
  onConfirm: (v: boolean) => void;
  onSaveNew: () => void;
}) {
  if (state.kind === "loading")
    return (
      <section className={b.spec} aria-label="Comparison specification">
        <p className={b.specMuted}>Pinning the comparison specification…</p>
      </section>
    );
  if (state.kind === "error")
    return (
      <section className={b.spec} aria-label="Comparison specification">
        <p className={b.err}>{state.text}</p>
      </section>
    );
  const { spec, check } = state.value;
  const [first, ...pooled] = spec.known;
  return (
    <section className={b.spec} aria-label="Comparison specification">
      <header className={b.specHead}>
        <h2>Comparison specification</h2>
        <code title={spec.spec_sha256}>{spec.spec_id.slice(0, 8)}</code>
      </header>
      {spec.screening && (
        <p className={b.specNote}>
          Picked from an exploratory Cross-compare screen of {spec.screening.n_pairs.toLocaleString()}{" "}
          {spec.screening.n_pairs === 1 ? "pair" : "pairs"}. Screening many candidates raises the chance that a stranger
          looks alike: this comparison is the test, the screen was not.
        </p>
      )}
      <dl className={b.specList}>
        <dt>Questioned</dt>
        <dd>
          <Source src={spec.questioned} />
        </dd>
        <dt>Known</dt>
        <dd>
          {first && <Source src={first} />}
          {pooled.map((s) => (
            <div key={`${s.file_id}:${s.account}`}>
              + <Source src={s} /> <span className={b.specMuted}>(pooled: your assumption of one person)</span>
            </div>
          ))}
        </dd>
        <dt>Kind of writing</dt>
        <dd>{spec.declared_register ? `${KIND[spec.declared_register] ?? spec.declared_register} (declared)` : "Detected automatically"}</dd>
        <dt>Model</dt>
        <dd>
          {spec.model_profile} · {spec.model_version}
          {spec.is_mock && <span className={b.specMuted}> (mock: no decisions)</span>}
        </dd>
        <dt>Selection</dt>
        <dd className={b.specMuted}>
          exact account names · {spec.selection.known_side === "pooled_union_dedup" ? "known accounts pooled, repeats dropped" : "one known account"} ·{" "}
          {spec.selection.parser_version}
        </dd>
        <SpecEvidence q={spec.evidence_quality} />
      </dl>
      <SpecAction
        {...{ edited, saving, onSaveNew, confirmed, onConfirm }}
        problems={check.status === "blocked" ? check.problems : null}
        notComparable={notComparable(spec.evidence_quality)}
      />
    </section>
  );
}

const notComparable = (q: EvidenceQuality | null | undefined) => !!q?.issues.some((i) => i.effect === "not_comparable");

/** T07: the evidence checks pinned in the spec (none for a spec made before them). Confirming
 *  the spec is the examiner's review of them. */
function SpecEvidence({ q }: { q: EvidenceQuality | null | undefined }) {
  if (!q) return null;
  return (
    <>
      <dt>Evidence checks</dt>
      <dd data-testid="spec-evidence">
        {q.issues.length ? <EvidenceIssueList issues={q.issues} look="ds" /> : <span className={b.specMuted}>{NO_ISSUES}</span>}
        <p className={b.specMuted}>{q.limits}</p>
      </dd>
    </>
  );
}

/** Below the spec: save a new one after an edit, the reasons it is blocked, or the confirmation. */
function SpecAction(props: {
  edited: boolean;
  saving: boolean;
  onSaveNew: () => void;
  problems: SpecProblem[] | null;
  notComparable: boolean;
  confirmed: boolean;
  onConfirm: (v: boolean) => void;
}) {
  if (props.edited)
    return (
      <div className={b.specAction}>
        <p className={b.assume}>You changed the accounts. This specification no longer describes them: save a new one to compare.</p>
        <button type="button" className={b.linkBtn} disabled={props.saving} onClick={props.onSaveNew}>
          {props.saving ? "Saving…" : "Save as a new specification"}
        </button>
      </div>
    );
  if (props.problems)
    return (
      <div className={b.specAction} data-testid="spec-blocked">
        <p className={b.err}>This specification can’t be scored as it stands:</p>
        <ul className={b.specProblems}>
          {props.problems.map((p, i) => (
            <li key={i}>
              {p.file_id ? `${p.file_id}: ` : ""}
              {p.message}
            </li>
          ))}
        </ul>
      </div>
    );
  if (props.notComparable)
    return (
      <div className={b.specAction} data-testid="spec-not-comparable">
        <p className={b.err}>The two sides are largely the same text, so this specification can’t be compared.</p>
      </div>
    );
  return (
    <label className={b.specConfirm}>
      <input type="checkbox" checked={props.confirmed} onChange={(e) => props.onConfirm(e.target.checked)} />
      I have checked this specification and its evidence checks
    </label>
  );
}

type GenreCheck = NonNullable<NonNullable<ComparisonReport["eligibility"]>["genre_check"]>;

/** T03: the automatic check reliably disagrees with the spec's declared kind of writing. The
 *  examiner confirms the declaration to score it; the confirmation is recorded with the run. */
export function GenreConfirm({
  check,
  disabled,
  onConfirm,
}: {
  check: GenreCheck | null;
  /** The spec is no longer confirmed, ready and unedited (T02): no rerun until it is again. */
  disabled: boolean;
  onConfirm: (genre: string) => void;
}) {
  const [ticked, setTicked] = useState(false);
  const declared = check?.declared;
  if (!declared) return null;
  const kind = (g: string) => KIND[g] ?? g;
  return (
    <div className={b.specAction} data-testid="genre-confirm">
      <p className={b.assume}>
        Declared as {kind(declared)}, but the automatic check reads both sides as {kind(check.detected_questioned)}.
      </p>
      <label className={b.specConfirm}>
        <input type="checkbox" checked={ticked} onChange={(e) => setTicked(e.target.checked)} />I confirm this is{" "}
        {kind(declared)}
      </label>
      <button type="button" className={b.linkBtn} disabled={!ticked || disabled} onClick={() => onConfirm(declared)}>
        Compare again with the declaration confirmed
      </button>
    </div>
  );
}
