"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ChangeEvent } from "react";
import { ApiError, errorText, type ViewRecord } from "@/lib/api/client";
import type { FieldMapping, MappingProposalShown, MappingSource, ParsePreviewResponse } from "@/lib/api/types";
import { ROLES, mappingOf, setMapping } from "@/lib/fieldMapping";
import { clientFor } from "@/lib/mode";
import {
  CASE_TITLE,
  FILES,
  DEMO_RULES,
  REGISTERS,
  TECHNICAL_EMAIL,
  canDeclareTechnical,
  checkPair,
  fileFromPreview,
  findAccount,
  isUsableFile,
  needsMappingFile,
  roleOf,
  rulerMarks,
  rulerPos,
  rulesFromProfile,
  unreadableFile,
  usesRule,
  type Account,
  type CaseFile,
  type Check,
  type RegisterRule,
  type SideRef,
  type WsRules,
} from "@/lib/demo/caseWorkspace";
import { BASIS_TEXT, refKey, type AccountRef, type AliasLink } from "@/lib/aliases";
import { linkedAccounts, poolProblem, type PooledRef } from "@/lib/pooling";
import { AccountPreview } from "./AccountPreview";
import { AgentPanel } from "./AgentPanel";
import { Alternatives } from "./Alternatives";
import { FileDescription, useFileDescriptions } from "./FileDescription";
import { REVIEW_RUNNING, REVIEW_UNAVAILABLE, ReviewItems, reviewStatusText, usePlanReview } from "./ReviewWarnings";
import { reviewRequest } from "@/lib/review";
import { FieldMappingPanel } from "./FieldMappingPanel";
import { AliasPanel } from "./AliasPanel";
import { REMOVED_TEXT_ID, RemovedText, type ChosenAccount } from "./RemovedText";
import s from "./workspace.module.css";
import { CaseBar, nextExhibitNumber, useSavedCase } from "./CaseBar";
import { TagEditor, TagFilter, TileTags } from "./FileTags";
import { caseTags, hasTag, type FileTags } from "@/lib/tags";
import { CaseNotes, NOTES_TITLE_ID } from "./CaseNotes";

type Filter = "all" | "usable" | "attention";
type Side = "known" | "questioned";

function tileStatus(f: CaseFile, rules: WsRules): { text: string; ok: boolean } {
  if (f.structure) return { text: "Needs a field mapping", ok: false };
  if (f.origin === "upload" && f.problem)
    return { text: "Couldn’t be read", ok: false };
  if (f.register === "none")
    return { text: "Needs extracting before use", ok: false };
  const rule = rules.byRegister[f.register];
  if (!rule) return { text: "Can’t be compared: no calibration", ok: false };
  const usable = f.accounts.filter((a) => a.messages >= rule.minQuestioned).length;
  const total = f.accounts.length + (f.smallAccounts?.length ?? 0);
  if (total === 1)
    return {
      text: usable ? "1 account, usable" : "1 account, too short",
      ok: usable > 0,
    };
  if (usable === total)
    return { text: `All ${total} accounts usable`, ok: true };
  return { text: `${usable} of ${total} accounts usable`, ok: usable > 0 };
}

const same = (a: SideRef | null, fileId: string, account: string) =>
  a?.fileId === fileId && a.account === account;

function CheckDot({ tone }: { tone: Check["tone"] }) {
  return <span className={s[`dot_${tone}`]} aria-hidden="true" />;
}

function Slot({
  role,
  side,
  files,
}: {
  role: string;
  side: SideRef | null;
  files: CaseFile[];
}) {
  const x = findAccount(side, files);
  return (
    <span className={x ? `${s.slot} ${s.slotFilled}` : s.slot}>
      <span className={s.slotRole}>{role}</span>
      <span className={s.slotName}>{x ? x.account.name : "Not chosen"}</span>
      <span className={s.slotWhere}>
        {x ? `in ${x.file.id}, ${x.file.name}` : "Pick an account below"}
      </span>
    </span>
  );
}

function Ruler({ n, rule }: { n: number; rule: RegisterRule | undefined }) {
  const minQ = rule?.minQuestioned ?? 5;
  return (
    <span className={s.ruler} aria-hidden="true">
      <span className={s.rulerTrack} />
      <span
        className={
          n < minQ ? `${s.rulerFill} ${s.rulerFillLow}` : s.rulerFill
        }
        style={{ width: `${rulerPos(n).toFixed(1)}%` }}
      />
      {rulerMarks(rule).map((m) => (
        <span
          key={m}
          className={s.rulerMark}
          style={{ left: `${rulerPos(m).toFixed(1)}%` }}
        ></span>
      ))}
    </span>
  );
}

export function CaseWorkspace() {
  const [files, setFiles] = useState<CaseFile[]>(FILES);
  const [reading, setReading] = useState(0);
  const fileInput = useRef<HTMLInputElement>(null);
  const [selected, setSelected] = useState("E1");
  const [filter, setFilter] = useState<Filter>("all");
  const [known, setKnown] = useState<SideRef | null>(null);
  const [questioned, setQuestioned] = useState<SideRef | null>(null);
  const [status, setStatus] = useState("");
  const [showSmall, setShowSmall] = useState(false);
  /** The file whose removed text is open (F7a); another file shows it closed. */
  const [removedFor, setRemovedFor] = useState<string | null>(null);
  const removedToggle = useRef<HTMLButtonElement>(null);
  const detailHeading = useRef<HTMLHeadingElement>(null);
  const router = useRouter();
  /** Uploaded files by exhibit id, kept in this tab only so Compare can send them. */
  const uploads = useRef(new Map<string, File>());
  /** F7b: records files waiting for a field mapping (not in `uploads` until one is approved). */
  const unmapped = useRef(new Map<string, File>());
  const [rules, setRules] = useState<WsRules>(DEMO_RULES);
  const [comparing, setComparing] = useState(false);
  const [links, setLinks] = useState<AliasLink[]>([]);
  /** F10: the examiner's tags by exhibit id. Labels only: never sent to a comparison. */
  const [tags, setTags] = useState<FileTags>({});
  const [tagFilter, setTagFilter] = useState<string | null>(null);
  const [poolStatus, setPoolStatus] = useState("");
  const saved = useSavedCase({ uploads, known, questioned, links, setLinks, tags, setTags, rules, setFiles, setKnown, setQuestioned, setSelected });

  // Rules come from the deployed profile; the demo copy is used only if the service is off.
  useEffect(() => {
    const client = clientFor("live");
    let live = true;
    client
      .defaultProfile()
      .then((p) => (p === "mock" ? null : client.getRules(p)))
      .then((r) => {
        if (live && r) setRules(rulesFromProfile(r));
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, []);

  const described = useFileDescriptions(files, clientFor("live"));
  // W6: "technical email" is declared per comparison (never detected). It is cleared whenever
  // either side changes, so it is never carried over to a different comparison.
  const pairKey = known && questioned ? `${refKey(known)}|${refKey(questioned)}` : null;
  const [technicalFor, setTechnicalFor] = useState<string | null>(null);
  useEffect(() => setTechnicalFor(null), [pairKey]);
  const canTechnical = canDeclareTechnical(known, questioned, files, rules);
  const technical = canTechnical && technicalFor !== null && technicalFor === pairKey;
  const checks = checkPair(known, questioned, files, rules, technical ? "email_technical" : null);
  const reviewed = usePlanReview(
    reviewRequest(known, questioned, files, rules, links, { source: "question", caseId: saved.saved?.case_id }),
    clientFor("live"),
  );
  /** Viewing a stored file's text is recorded in the saved case's history. */
  const viewRecord = (fileId: string): ViewRecord | undefined =>
    saved.saved?.files.some((f) => f.file_id === fileId) ? { caseId: saved.saved.case_id, fileId } : undefined;
  /** The chosen questioned/known accounts in a file: its removed text defaults to them. */
  const chosenIn = (fileId: string): ChosenAccount[] =>
    [
      questioned?.fileId === fileId && { account: questioned.account, role: "questioned" as const },
      known?.fileId === fileId && { account: known.account, role: "known" as const },
    ].filter((c): c is ChosenAccount => !!c);
  // F6b: pooling linked accounts into a side is opt-in per comparison. It is kept as the key of
  // the account it was ticked for, and cleared whenever that side changes (another account,
  // Swap, Clear, an opened case), so it is never carried over to a different comparison.
  const [poolFor, setPoolFor] = useState<{ known: string | null; questioned: string | null }>({
    known: null,
    questioned: null,
  });
  const knownKey = known ? refKey(known) : null;
  const questionedKey = questioned ? refKey(questioned) : null;
  useEffect(() => setPoolFor((p) => (p.known === null ? p : { ...p, known: null })), [knownKey]);
  useEffect(() => setPoolFor((p) => (p.questioned === null ? p : { ...p, questioned: null })), [questionedKey]);
  const pooling = { known: !!known && poolFor.known === refKey(known), questioned: !!questioned && poolFor.questioned === refKey(questioned) };
  const linkedTo = { known: linkedAccounts(links, known), questioned: linkedAccounts(links, questioned) };
  const pooled = {
    known: pooling.known ? linkedTo.known : [],
    questioned: pooling.questioned ? linkedTo.questioned : [],
  };
  const unsendable = (ref: AccountRef): string | null => {
    const f = uploads.current.get(ref.fileId);
    if (!f) return "is in a demo file, which has no messages to send.";
    if (mappingOf(f)) return "is in a records file read with a field mapping, which can’t be included yet.";
    return null;
  };
  const poolProblems = {
    known: pooling.known ? poolProblem("known", pooled.known, questioned, pooled.questioned, unsendable) : null,
    questioned: pooling.questioned ? poolProblem("questioned", pooled.questioned, known, pooled.known, unsendable) : null,
  };
  const poolBlocked = !!(poolProblems.known || poolProblems.questioned);
  const problems = checks.filter((c) => c.tone === "problem").length;
  const ready = !!known && !!questioned && problems === 0 && !poolBlocked;
  const blockReason =
    !known || !questioned
      ? "Choose both sides to compare."
      : problems === 0
        ? "Fix the linked-accounts problem above, or untick it, to compare."
        : `Fix ${problems === 1 ? "the problem" : `the ${problems} problems`} above to compare.`;
  const poolEntries = (list: PooledRef[]) =>
    list.map((p) => ({
      file: uploads.current.get(p.ref.fileId) as File,
      speaker: p.ref.account,
      file_id: p.ref.fileId,
      link_basis: p.basis,
    }));

  const allTags = caseTags(tags, files.map((f) => f.id));
  const tagCounts = Object.fromEntries(
    allTags.map((t) => [t, files.filter((f) => hasTag(tags[f.id] ?? [], t)).length]),
  );
  // A filter on a tag that no file has any more shows every file again.
  const activeTag = tagFilter && allTags.find((t) => hasTag([t], tagFilter)) ? tagFilter : null;
  const visibleFor = (key: Filter, tag: string | null) =>
    files.filter(
      (f) =>
        (key === "all" || (key === "usable" ? isUsableFile(f, rules) : !isUsableFile(f, rules))) &&
        (!tag || hasTag(tags[f.id] ?? [], tag)),
    );
  const shown = visibleFor(filter, activeTag);
  const file = files.find((f) => f.id === selected) ?? files[0];
  const reg = REGISTERS[file.register];
  const rule = rules.byRegister[file.register];
  const filters: { key: Filter; label: string }[] = [
    { key: "all", label: `All ${files.length}` },
    { key: "usable", label: `Usable ${files.filter((f) => isUsableFile(f, rules)).length}` },
    {
      key: "attention",
      label: `Needs attention ${files.filter((f) => !isUsableFile(f, rules)).length}`,
    },
  ];

  /** Assign an account to a side. Pressing the active choice clears it; an account moves off the other side. */
  const pick = (side: Side, fileId: string, account: string) => {
    const mine = side === "known" ? known : questioned;
    const other = side === "known" ? questioned : known;
    const setMine = side === "known" ? setKnown : setQuestioned;
    const setOther = side === "known" ? setQuestioned : setKnown;
    if (same(mine, fileId, account)) {
      setMine(null);
      setStatus(`${account} removed from ${side} writing.`);
      return;
    }
    if (same(other, fileId, account)) setOther(null);
    setMine({ fileId, account });
    setStatus(`${account} set as ${side} writing.`);
  };

  const selectFile = (id: string) => {
    setSelected(id);
    setShowSmall(false);
    if (window.matchMedia("(max-width: 960px)").matches) {
      const reduce = window.matchMedia(
        "(prefers-reduced-motion: reduce)",
      ).matches;
      detailHeading.current?.scrollIntoView({
        behavior: reduce ? "auto" : "smooth",
        block: "start",
      });
      detailHeading.current?.focus({ preventScroll: true });
    }
  };

  const chooseFilter = (key: Filter) => {
    setFilter(key);
    const visible = visibleFor(key, activeTag);
    if (!visible.some((f) => f.id === selected) && visible[0])
      setSelected(visible[0].id);
  };

  const chooseTag = (tag: string | null) => {
    setTagFilter(tag);
    const visible = visibleFor(filter, tag);
    if (!visible.some((f) => f.id === selected) && visible[0]) setSelected(visible[0].id);
    const n = `${visible.length} file${visible.length === 1 ? "" : "s"}`;
    setPoolStatus(tag ? `Showing ${n} tagged ${tag}.` : `Showing ${n}, any tag.`);
  };

  /** Read each chosen file with the local API (counts only come back, never text). */
  const addFiles = async (e: ChangeEvent<HTMLInputElement>) => {
    const chosen = [...(e.target.files ?? [])];
    e.target.value = "";
    if (!chosen.length) return;
    setReading((n) => n + chosen.length);
    setStatus(
      `Reading ${chosen.length} file${chosen.length === 1 ? "" : "s"}…`,
    );
    let next = nextExhibitNumber(files);
    const added: CaseFile[] = [];
    for (const f of chosen) {
      const id = `E${++next}`;
      const now = new Date();
      try {
        const p = await clientFor("live").parsePreview(f);
        added.push(fileFromPreview(id, f.name, p, now, rules));
        uploads.current.set(id, f);
        saved.fileAdded(id, f);
      } catch (caught) {
        let err = caught;
        // F7b: a records file in an unrecognised layout waits for a field mapping.
        if (err instanceof ApiError && err.code === "needs_mapping") {
          try {
            added.push(needsMappingFile(id, f.name, f.size, await clientFor("live").fileStructure(f), now));
            unmapped.current.set(id, f);
            setReading((n) => n - 1);
            continue;
          } catch (e2) {
            err = e2;
          }
        }
        added.push(
          unreadableFile(
            id,
            f.name,
            f.size,
            errorText(
              err,
              "The Ryuzaki service could not be reached. Start it, then add the file again.",
            ),
            now,
          ),
        );
      }
      setReading((n) => n - 1);
    }
    setFiles((cur) => [...cur, ...added]);
    setFilter("all");
    setTagFilter(null);
    setSelected(added[0].id);
    setStatus(`Added ${added.map((a) => a.id).join(", ")}.`);
  };

  /** F7b: the examiner approved a previewed mapping, so the file becomes a normal card. */
  const applyMapping = (
    id: string,
    mapping: FieldMapping,
    source: MappingSource,
    p: ParsePreviewResponse,
    shown?: MappingProposalShown,
  ) => {
    const f = unmapped.current.get(id);
    const card = files.find((x) => x.id === id);
    if (!f || !card) return;
    setMapping(f, mapping, source, shown);
    unmapped.current.delete(id);
    uploads.current.set(id, f);
    setFiles((cur) => cur.map((x) => (x.id === id ? fileFromPreview(id, card.name, p, new Date(), rules) : x)));
    saved.fileAdded(id, f);
    setStatus(`${id} is read with the approved field mapping.`);
    detailHeading.current?.focus();
  };

  /** Run the validated pipeline on the two uploaded files and open its report. */
  const compare = async () => {
    const K = findAccount(known, files);
    const Q = findAccount(questioned, files);
    const fileK = K && uploads.current.get(K.file.id);
    const fileQ = Q && uploads.current.get(Q.file.id);
    if (!K || !Q || !fileK || !fileQ) {
      setStatus("Demo files have no messages to compare. Add real files to run a comparison.");
      return;
    }
    // Compare leaves the page: unsaved notes would be lost, so they are saved or discarded first.
    if (saved.notesDirty) {
      setStatus("Your case notes have unsaved changes. Save or discard them, then compare.");
      document.getElementById(NOTES_TITLE_ID)?.focus();
      return;
    }
    if (rules.source !== "profile") {
      setStatus("The Ryuzaki service isn’t running with a calibrated profile, so nothing can be compared yet.");
      return;
    }
    setComparing(true);
    setStatus("Comparing…");
    try {
      const job = await clientFor("live").createComparison({
        file_a: fileK,
        speaker_a: K.account.name,
        file_b: fileQ,
        speaker_b: Q.account.name,
        model_profile: rules.profile,
        case_id: saved.saved?.case_id,
        ...(technical ? { writing_register: "email_technical" as const } : {}),
        // The automatic checks shown for this pair, so the record ties them to the comparison.
        ...(reviewed.review
          ? { review_warning_ids: reviewed.review.warnings.map((w) => w.id), review_phrasing: reviewed.review.phrasing }
          : {}),
        // F6b: only when the examiner ticked "Include linked accounts" for that side.
        ...(pooled.known.length ? { pool_a: poolEntries(pooled.known) } : {}),
        ...(pooled.questioned.length ? { pool_b: poolEntries(pooled.questioned) } : {}),
      });
      const back = saved.saved ? `&case=${saved.saved.case_id}` : "";
      router.push(`/report/${encodeURIComponent(job.job_id)}?known=${K.file.id}&questioned=${Q.file.id}${back}`);
    } catch (err) {
      setStatus(errorText(err, "The comparison could not be run. Is the Ryuzaki service running?"));
      setComparing(false);
    }
  };

  const accountRow = (a: Account, small: boolean) => {
    const kOn = same(known, file.id, a.name);
    const qOn = same(questioned, file.id, a.name);
    return (
      <li key={a.name} className={s.account}>
        <span className={s.accountId}>
          <span className={s.accountName}>{a.name}</span>
          <span className={s.accountMeta}>
            <span className={s.num}>{a.messages.toLocaleString("en-GB")}</span>{" "}
            messages. {roleOf(a, rule)}.
          </span>
        </span>
        <Ruler n={a.messages} rule={rule} />
        <span className={s.picks}>
          <button
            type="button"
            className={s.pick}
            aria-pressed={kOn}
            aria-label={`Use ${a.name} as known writing`}
            disabled={small || !rule || a.messages < rule.minKnown}
            onClick={() => pick("known", file.id, a.name)}
          >
            Known
          </button>
          <button
            type="button"
            className={s.pick}
            aria-pressed={qOn}
            aria-label={`Use ${a.name} as questioned writing`}
            disabled={small || !rule || a.messages < rule.minQuestioned}
            onClick={() => pick("questioned", file.id, a.name)}
          >
            Questioned
          </button>
        </span>
      </li>
    );
  };

  return (
    <div className={s.root}>
      <header className={s.header}>
        <div className={s.headerLeft}>
          <span className={s.brand}>Ryuzaki</span>
          <h1 className={s.caseTitle}>{saved.saved?.name ?? CASE_TITLE}</h1>
          {!saved.saved && <span className={s.demoTag}>Synthetic demo case</span>}
        </div>
        <div className={s.headerRight}>
          <span className={s.localNote}>
            <svg
              aria-hidden="true"
              width="16"
              height="16"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <rect x="4" y="11" width="16" height="10" rx="2" />
              <path d="M8 11V7a4 4 0 0 1 8 0v4" />
            </svg>
            Files stay on this computer
          </span>
          <input
            ref={fileInput}
            type="file"
            multiple
            accept=".txt,.json,.mbox,.eml,.csv,.jsonl"
            hidden
            onChange={addFiles}
          />
          <button
            type="button"
            className={s.addFiles}
            onClick={() => fileInput.current?.click()}
            disabled={reading > 0}
          >
            <svg
              aria-hidden="true"
              width="16"
              height="16"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
            >
              <path d="M12 5v14M5 12h14" />
            </svg>
            {reading > 0 ? `Reading ${reading}…` : "Add files"}
          </button>
        </div>
      </header>
      <CaseBar c={saved} />

      <main id="main" className={s.body}>
        <section aria-labelledby="q-title" className={s.question}>
          <div className={s.questionHead}>
            <h2 id="q-title" className={s.questionLabel}>
              The question
            </h2>
            <span className={s.rulesSource}>
              {rules.source === "profile"
                ? `Rules from the deployed profile (${rules.version.split(":")[1] ?? rules.version})`
                : "Rules: built-in copy. Start the Ryuzaki service to compare."}
            </span>
          </div>
          <p className={s.sentence}>
            <span>Is the writing style of</span>
            <Slot role="Questioned writing" side={questioned} files={files} />
            <span>consistent with the writer of</span>
            <Slot role="Known writing" side={known} files={files} />
            <span>or with someone else?</span>
          </p>
          <p className={s.questionNote}>Ryuzaki compares writing style. It doesn’t identify who wrote something.</p>
          {(["known", "questioned"] as const).map((side) => {
            const ref = side === "known" ? known : questioned;
            if (!ref || !linkedTo[side].length) return null;
            const names = linkedTo[side]
              .map((p) => `${p.ref.account} in ${p.ref.fileId} (${p.basis ? `basis: ${BASIS_TEXT[p.basis]}` : "basis not recorded"})`)
              .join("; ");
            return (
              <div key={side} className={s.linkPool} data-testid={`pool-${side}`}>
                <label className={s.linkPoolLabel}>
                  <input
                    type="checkbox"
                    checked={pooling[side]}
                    aria-describedby={`pool-${side}-note`}
                    onChange={(e) => {
                      const on = e.target.checked;
                      setPoolFor((p) => ({ ...p, [side]: on ? refKey(ref) : null }));
                      setStatus(on ? `Linked accounts will be included in the ${side} writing.` : `Only ${ref.account} will be used as ${side} writing.`);
                    }}
                  />
                  <span>
                    <span className={s.linkPoolSide}>{side === "known" ? "Known writing" : "Questioned writing"}:</span> Include
                    linked accounts (your assumption)
                  </span>
                </label>
                <p id={`pool-${side}-note`} className={s.linkPoolNote}>
                  Adds {names} to {ref.account} as one sample. Ryuzaki treats them as one person only because you linked
                  them; it doesn’t check that they are.{" "}
                  {linkedTo[side].some((p) => p.basis === null || p.basis === "account_names")
                    ? "A link based only on similar names, or with no recorded basis, is a lead, not a reason to treat accounts as one person. "
                    : ""}
                  Pooled samples are not validated: the score was calibrated on single accounts, so a pooled side is
                  outside its calibrated conditions, however many messages it adds. Off by default for each comparison.
                </p>
                {poolProblems[side] && (
                  <p className={s.linkPoolProblem} role="alert">
                    {poolProblems[side]}
                  </p>
                )}
              </div>
            );
          })}
          {canTechnical && pairKey && (
            <div className={s.linkPool} data-testid="declare-technical">
              <label className={s.linkPoolLabel}>
                <input
                  type="checkbox"
                  checked={technical}
                  aria-describedby="declare-technical-note"
                  onChange={(e) => {
                    const on = e.target.checked;
                    setTechnicalFor(on ? pairKey : null);
                    setStatus(on ? "Both sides declared as technical email." : "Both sides treated as ordinary email.");
                  }}
                />
                <span>
                  Both sides are {TECHNICAL_EMAIL.label.toLowerCase()} ({TECHNICAL_EMAIL.examples}), stated by you
                </span>
              </label>
              <p id="declare-technical-note" className={s.linkPoolNote}>
                Uses its own calibration. {TECHNICAL_EMAIL.calibration} It needs at least{" "}
                {rules.technicalEmail?.minQuestioned} questioned messages for a conclusion. Ryuzaki can’t detect this kind of
                writing by itself, so it relies on your statement, and the report records it.
              </p>
            </div>
          )}
          <div className={s.checksRow}>
            <ul className={s.checks} aria-live="polite">
              {checks.map((c) => (
                <li
                  key={c.text}
                  className={
                    c.tone === "todo" ? `${s.check} ${s.checkMuted}` : s.check
                  }
                >
                  <CheckDot tone={c.tone} />
                  <span>
                    <span className={s.srOnly}>
                      {c.tone === "ok"
                        ? "Passes: "
                        : c.tone === "problem"
                          ? "Problem: "
                          : "To do: "}
                    </span>
                    {c.text}
                  </span>
                </li>
              ))}
              <Alternatives
                known={known}
                questioned={questioned}
                files={files}
                rules={rules}
                client={clientFor("live")}
                onPick={(side, ref) => pick(side, ref.fileId, ref.account)}
              />
              <ReviewItems review={reviewed.review} lead="Automatic check:" />
              {(reviewed.state === "running" || reviewed.state === "unavailable") && (
                <li className={`${s.check} ${s.checkMuted}`} aria-live="off" data-testid="review-state">
                  <CheckDot tone="todo" />
                  <span>{reviewed.state === "running" ? REVIEW_RUNNING : REVIEW_UNAVAILABLE}</span>
                </li>
              )}
              <li className={`${s.check} ${s.checkMuted}`}>
                <CheckDot tone="todo" />
                <span>The AI-text and topic checks run when you compare.</span>
              </li>
            </ul>
            <p className={s.srOnly} role="status">
              {reviewStatusText(reviewed)}
            </p>
            <div className={s.actions}>
              {!ready && <span className={s.blockReason}>{blockReason}</span>}
              <div className={s.actionButtons}>
                <button
                  type="button"
                  className={s.secondary}
                  disabled={!known && !questioned}
                  onClick={() => {
                    setKnown(questioned);
                    setQuestioned(known);
                    setStatus("Swapped the questioned and known writing.");
                  }}
                >
                  Swap
                </button>
                <button
                  type="button"
                  className={s.secondary}
                  disabled={!known && !questioned}
                  onClick={() => {
                    setKnown(null);
                    setQuestioned(null);
                    setStatus("Both sides cleared.");
                  }}
                >
                  Clear
                </button>
                <button
                  id="compare-button"
                  type="button"
                  className={s.primary}
                  disabled={!ready || comparing}
                  onClick={compare}
                >
                  {comparing ? "Comparing…" : "Compare"}
                </button>
              </div>
              <p className={s.footerNote} role="status">
                {status}
              </p>
            </div>
          </div>
        </section>

        <AgentPanel
          files={files}
          rules={rules}
          client={clientFor("live")}
          caseId={saved.saved?.case_id}
          links={links}
          onApprove={(k, q) => {
            setKnown(k);
            setQuestioned(q);
            saved.planApproved(k, q);
            setStatus(`Plan approved: ${q.account} questioned, ${k.account} known. Press Compare when ready.`);
          }}
        />

        <AliasPanel files={files} links={links} setLinks={setLinks} known={known} questioned={questioned} />

        <CaseNotes c={saved} />

        <div className={s.main}>
          <section aria-labelledby="pool-title" className={s.pool}>
            <div className={s.poolHead}>
              <h2 id="pool-title" className={s.h2}>
                Files in this case
              </h2>
              <div role="group" aria-label="Show files" className={s.filters}>
                {filters.map((fl) => (
                  <button
                    key={fl.key}
                    type="button"
                    className={s.filter}
                    aria-pressed={filter === fl.key}
                    onClick={() => chooseFilter(fl.key)}
                  >
                    {fl.label}
                  </button>
                ))}
              </div>
            </div>
            <TagFilter tags={allTags} counts={tagCounts} active={activeTag} onChoose={chooseTag} />
            <p className={s.srOnly} role="status">
              {poolStatus}
            </p>
            {shown.length === 0 && <p className={s.factNote}>No files match these filters.</p>}
            <div className={s.grid}>
              {shown.map((f) => {
                const st = tileStatus(f, rules);
                return (
                  <button
                    key={f.id}
                    type="button"
                    className={s.tile}
                    aria-pressed={f.id === selected}
                    aria-controls="file-detail"
                    onClick={() => selectFile(f.id)}
                  >
                    <span className={s.tileTop}>
                      <span className={s.exhibit}>
                        <span className={s.exhibitHole} aria-hidden="true" />
                        {f.id}
                      </span>
                      <span className={s.tileSize}>{f.size}</span>
                    </span>
                    <span className={s.tileName}>{f.name}</span>
                    <span className={s.tileDesc}>
                      {f.format}. {f.covers}.
                    </span>
                    <TileTags tags={tags[f.id] ?? []} />
                    <span className={st.ok ? s.statusOk : s.statusProblem}>
                      {st.text}
                    </span>
                  </button>
                );
              })}
            </div>
          </section>

          <section
            id="file-detail"
            aria-labelledby="detail-title"
            className={s.detail}
          >
            <div className={s.detailHead}>
              <span className={s.detailExhibit}>Exhibit {file.id}</span>
              <h2
                id="detail-title"
                ref={detailHeading}
                tabIndex={-1}
                className={s.detailName}
              >
                {file.name}
              </h2>
            </div>
            <dl className={s.facts}>
              <FileDescription file={file} described={described} />
              <dt>Tags</dt>
              <dd>
                <TagEditor
                  key={file.id}
                  fileId={file.id}
                  tags={tags[file.id] ?? []}
                  known={allTags}
                  onChange={(next, said) => {
                    setTags((cur) => ({ ...cur, [file.id]: next }));
                    setPoolStatus(said);
                  }}
                />
              </dd>
              <dt>Format</dt>
              <dd>{file.format}</dd>
              {file.mapping && (
                <>
                  <dt>Fields</dt>
                  <dd>
                    {ROLES.filter((r) => file.mapping?.[r.key])
                      .map((r) => `${r.label}: ${file.mapping?.[r.key]}`)
                      .join("; ")}
                  </dd>
                </>
              )}
              <dt>Kind of writing</dt>
              <dd>
                {reg.label}
                {file.origin === "upload" && file.register !== "none" ? (
                  <span className={s.factNote}>
                    {" "}
                    ({file.registerNote ?? "guessed from the format; checked when you compare"})
                  </span>
                ) : (
                  reg.examples && (
                    <span className={s.factNote}> (with {reg.examples})</span>
                  )
                )}
              </dd>
              <dt>Calibration</dt>
              <dd>{reg.calibration}</dd>
              <dt>Uses</dt>
              <dd>{usesRule(file.register, rules)}</dd>
              <dt>Covers</dt>
              <dd>{file.covers}</dd>
              <dt>Cleaning</dt>
              <dd>
                {file.cleaning}
                {file.register !== "none" && !file.problem && (
                  <>
                    {" "}
                    <button
                      type="button"
                      ref={removedToggle}
                      className={s.inlineAction}
                      aria-expanded={removedFor === file.id}
                      aria-controls={removedFor === file.id ? REMOVED_TEXT_ID : undefined}
                      onClick={() => setRemovedFor(removedFor === file.id ? null : file.id)}
                    >
                      {removedFor === file.id ? "Hide removed text" : "Review removed text"}
                    </button>
                  </>
                )}
              </dd>
              <dt>SHA-256</dt>
              <dd className={s.hash}>{file.sha256}</dd>
              <dt>Added</dt>
              <dd>{file.added}</dd>
            </dl>
            <RemovedText
              key={file.id}
              open={removedFor === file.id}
              upload={uploads.current.get(file.id)}
              client={clientFor("live")}
              record={viewRecord(file.id)}
              accounts={chosenIn(file.id)}
              onClose={() => {
                setRemovedFor(null);
                removedToggle.current?.focus();
              }}
            />
            {file.problem && (
              <div className={s.problem}>
                <strong>{file.problem.title}</strong>
                <p>{file.problem.text}</p>
                {file.problem.action && (
                  <button type="button" className={s.secondary}>
                    {file.problem.action}
                  </button>
                )}
              </div>
            )}
            {file.structure && (
              <FieldMappingPanel
                key={file.id}
                structure={file.structure}
                upload={unmapped.current.get(file.id)}
                client={clientFor("live")}
                onApprove={(m, src, p, shown) => applyMapping(file.id, m, src, p, shown)}
              />
            )}
            {file.accounts.length > 0 && (
              <div className={s.accountsHead}>
                <h3 className={s.h3}>Accounts</h3>
                <p className={s.legend}>
                  {rule
                    ? `Bars show message counts. Ticks mark ${rule.minQuestioned} to be questioned, then ${rule.minKnown} to be known, ${rule.maxKnown} used by default${rule.band ? ` and ${rule.band.minKnown} for large-sample calibration` : ""}.`
                    : "Bars show message counts."}
                </p>
                <ul className={s.accounts}>
                  {file.accounts.map((a) => accountRow(a, false))}
                  {showSmall &&
                    file.smallAccounts?.map((a) => accountRow(a, true))}
                </ul>
                {file.smallAccounts && (
                  <button
                    type="button"
                    className={s.inlineAction}
                    aria-expanded={showSmall}
                    onClick={() => setShowSmall(!showSmall)}
                  >
                    {showSmall
                      ? "Hide accounts with too few messages"
                      : `Show ${file.smallAccounts.length} accounts with fewer than ${rule?.minQuestioned ?? 5} messages`}
                  </button>
                )}
                <AccountPreview
                  key={file.id}
                  file={file}
                  upload={uploads.current.get(file.id)}
                  client={clientFor("live")}
                  record={viewRecord(file.id)}
                />
              </div>
            )}
          </section>
        </div>
      </main>
    </div>
  );
}
