"use client";

import { SiteNav } from "@/components/site/SiteNav";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type ChangeEvent } from "react";
import { ApiError, errorText, type ViewRecord } from "@/lib/api/client";
import type { FieldMapping, MappingProposalShown, MappingSource, PairInput, ParsePreviewResponse } from "@/lib/api/types";
import { mappingOf, setMapping } from "@/lib/fieldMapping";
import { api } from "@/lib/api/client";
import {
  CASE_TITLE,
  FILES,
  DEMO_RULES,
  checkPair,
  fileFromPreview,
  findAccount,
  needsMappingFile,
  rulesFromProfile,
  unreadableFile,
  type CaseFile,
  type Check,
  type SideRef,
  type WsRules,
} from "@/lib/caseWorkspace";
import { refKey, type AccountRef, type AliasLink } from "@/lib/aliases";
import type { PooledRef } from "@/lib/pooling";
import { CheckItem } from "./CheckItem";
import { FileGrid } from "./FileGrid";
import { EvidenceChecks, PairOptions, useEvidenceChecks, usePairOptions, type EvidenceChecksState } from "./PairOptions";
import { AgentPanel } from "./AgentPanel";
import { Alternatives } from "./Alternatives";
import { useFileDescriptions } from "./FileDescription";
import { FileDetail, type Side } from "./FileDetail";
import { REVIEW_RUNNING, REVIEW_UNAVAILABLE, ReviewItems, reviewStatusText, usePlanReview } from "./ReviewWarnings";
import { reviewRequest } from "@/lib/review";
import { AliasPanel } from "./AliasPanel";
import type { ChosenAccount } from "./RemovedText";
import s from "./workspace.module.css";
import { CaseBar, nextExhibitNumber, useSavedCase } from "./CaseBar";
import { caseTags, type FileTags } from "@/lib/tags";
import { CaseNotes, NOTES_TITLE_ID } from "./CaseNotes";

const same = (a: SideRef | null, fileId: string, account: string) =>
  a?.fileId === fileId && a.account === account;

function blockText(bothChosen: boolean, problems: number): string {
  if (!bothChosen) return "Choose both sides to compare.";
  if (problems === 0) return "Fix the linked-accounts problem above, or untick it, to compare.";
  return `Fix ${problems === 1 ? "the problem" : `the ${problems} problems`} above to compare.`;
}

function evidenceBlockText(e: EvidenceChecksState): string {
  if (e.state?.kind === "running") return "Checking the evidence…";
  if (e.notComparable) return "The two sides are largely the same text.";
  return "Review the evidence checks above to compare.";
}

const UNREACHABLE ="The Ryuzaki service could not be reached. Start it, then add the file again.";

/** Read one chosen file with the local API (counts only come back, never text). `store` says
 *  where the File is kept: ready to compare, waiting for a field mapping (F7b), or nowhere. */
async function readUpload(
  f: File,
  id: string,
  rules: WsRules,
): Promise<{ card: CaseFile; store: "uploads" | "unmapped" | null }> {
  const u = { id, name: f.name, size: f.size, addedAt: new Date() };
  try {
    return { card: fileFromPreview(u, await api.parsePreview(f), rules), store: "uploads" };
  } catch (err) {
    if (!(err instanceof ApiError && err.code === "needs_mapping"))
      return { card: unreadableFile(u, errorText(err, UNREACHABLE)), store: null };
  }
  try {
    return { card: needsMappingFile(u, await api.fileStructure(f)), store: "unmapped" };
  } catch (err) {
    return { card: unreadableFile(u, errorText(err, UNREACHABLE)), store: null };
  }
}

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


export function CaseWorkspace() {
  const [files, setFiles] = useState<CaseFile[]>(FILES);
  const [reading, setReading] = useState(0);
  const fileInput = useRef<HTMLInputElement>(null);
  const [selected, setSelected] = useState("E1");
  const [known, setKnown] = useState<SideRef | null>(null);
  const [questioned, setQuestioned] = useState<SideRef | null>(null);
  const [status, setStatus] = useState("");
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
  /** Bumped to reset the file grid's filters (after files are added). */
  const [gridKey, setGridKey] = useState(0);
  const [poolStatus, setPoolStatus] = useState("");
  const saved = useSavedCase({ uploads, known, questioned, links, setLinks, tags, setTags, rules, setFiles, setKnown, setQuestioned, setSelected });

  // Rules come from the deployed profile; the demo copy is used only if the service is off.
  useEffect(() => {
    const ac = new AbortController();
    api
      .defaultProfile()
      .then((p) => (p === "mock" ? null : api.getRules(p)))
      .then((r) => {
        if (!ac.signal.aborted && r) setRules(rulesFromProfile(r));
      })
      .catch(() => undefined);
    return () => ac.abort();
  }, []);

  const described = useFileDescriptions(files);
  const reviewed = usePlanReview(
    reviewRequest({ known, questioned }, { files, rules }, links, { source: "question", caseId: saved.saved?.case_id }),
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
  const unsendable = (ref: AccountRef): string | null => {
    const f = uploads.current.get(ref.fileId);
    if (!f) return "is in a demo file, which has no messages to send.";
    if (mappingOf(f)) return "is in a records file read with a field mapping, which can’t be included yet.";
    return null;
  };
  const o = usePairOptions({ known, questioned }, { files, rules }, links, unsendable);
  const technical = o.technical;
  const checks = checkPair({ known, questioned }, { files, rules }, technical);
  const problems = checks.filter((c) => c.tone === "problem").length;
  const poolEntries = (list: PooledRef[]) =>
    list.flatMap((p) => {
      const file = uploads.current.get(p.ref.fileId);
      return file ? [{ file, speaker: p.ref.account, file_id: p.ref.fileId, link_basis: p.basis }] : [];
    });
  // T07: the evidence checks of exactly what Compare would send (uploaded files only).
  const evidenceKey =
    known && questioned && problems === 0 && !o.blocked
      ? [known, questioned, ...o.pooled.known.map((p) => p.ref), "|", ...o.pooled.questioned.map((p) => p.ref)]
          .map((r) => (typeof r === "string" ? r : refKey(r)))
          .join("\u0002")
      : null;
  const evidence = useEvidenceChecks(evidenceKey, (): PairInput | null => {
    const K = findAccount(known, files);
    const Q = findAccount(questioned, files);
    const fileK = K && uploads.current.get(K.file.id);
    const fileQ = Q && uploads.current.get(Q.file.id);
    if (!K || !Q || !fileK || !fileQ) return null;
    return {
      file_a: fileK,
      speaker_a: K.account.name,
      file_b: fileQ,
      speaker_b: Q.account.name,
      ...(o.pooled.known.length ? { pool_a: poolEntries(o.pooled.known) } : {}),
      ...(o.pooled.questioned.length ? { pool_b: poolEntries(o.pooled.questioned) } : {}),
    };
  });
  const ready = !!known && !!questioned && problems === 0 && !o.blocked && !evidence.blocked;
  const blockReason = evidenceKey && evidence.blocked ? evidenceBlockText(evidence) : blockText(!!known && !!questioned, problems);

  const allTags = caseTags(tags, files.map((f) => f.id));
  const file = files.find((f) => f.id === selected) ?? files[0];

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

  const selectFile = (id: string, scroll: boolean) => {
    setSelected(id);
    if (!scroll || !window.matchMedia("(max-width: 960px)").matches) return;
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    detailHeading.current?.scrollIntoView({ behavior: reduce ? "auto" : "smooth", block: "start" });
    detailHeading.current?.focus({ preventScroll: true });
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
      const { card, store } = await readUpload(f, id, rules);
      added.push(card);
      if (store === "uploads") {
        uploads.current.set(id, f);
        saved.fileAdded(id, f);
      }
      if (store === "unmapped") unmapped.current.set(id, f);
      setReading((n) => n - 1);
    }
    setFiles((cur) => [...cur, ...added]);
    setGridKey((k) => k + 1);
    if (added[0]) setSelected(added[0].id);
    setStatus(`Added ${added.map((a) => a.id).join(", ")}.`);
  };

  /** F7b: the examiner approved a previewed mapping, so the file becomes a normal card. */
  const applyMapping = (id: string) => (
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
    setFiles((cur) => cur.map((x) => (x.id === id ? fileFromPreview({ id, name: card.name, addedAt: new Date() }, p, rules) : x)));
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
      const job = await api.createComparison({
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
        // T07: the evidence checks the examiner reviewed (recorded with the comparison).
        ...(evidence.review() ? { evidence_review: evidence.review() } : {}),
        // F6b: only when the examiner ticked "Include linked accounts" for that side.
        ...(o.pooled.known.length ? { pool_a: poolEntries(o.pooled.known) } : {}),
        ...(o.pooled.questioned.length ? { pool_b: poolEntries(o.pooled.questioned) } : {}),
      });
      const back = saved.saved ? `&case=${saved.saved.case_id}` : "";
      router.push(`/report/${encodeURIComponent(job.job_id)}?known=${K.file.id}&questioned=${Q.file.id}${back}`);
    } catch (err) {
      setStatus(errorText(err, "The comparison could not be run. Is the Ryuzaki service running?"));
      setComparing(false);
    }
  };


  return (
    <div className={s.root}>
      <SiteNav />
      <header className={s.header}>
        <div className={s.headerLeft}>
          <h1 className={s.caseTitle}>{saved.saved?.name ?? CASE_TITLE}</h1>
          {!saved.saved && <span className={s.demoTag}>Synthetic demo case</span>}
        </div>
        <div className={s.headerRight}>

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
          <PairOptions
            pair={{ known, questioned }}
            o={o}
            minTechnical={rules.technicalEmail?.minQuestioned}
            onStatus={setStatus}
          />
          <EvidenceChecks e={evidence} onStatus={setStatus} />
          <div className={s.checksRow}>
            <ul className={s.checks} aria-live="polite">
              {checks
                .filter((c) => c.tone !== "todo" || known || questioned)
                .map((c) => (
                  <CheckItem key={c.text} c={c} />
                ))}
              <Alternatives
                known={known}
                questioned={questioned}
                files={files}
                rules={rules}
                onPick={(side, ref) => pick(side, ref.fileId, ref.account)}
              />
              <ReviewItems review={reviewed.review} lead="Automatic check:" />
              {(reviewed.state === "running" || reviewed.state === "unavailable") && (
                <li className={`${s.check} ${s.checkMuted}`} aria-live="off" data-testid="review-state">
                  <CheckDot tone="todo" />
                  <span>{reviewed.state === "running" ? REVIEW_RUNNING : REVIEW_UNAVAILABLE}</span>
                </li>
              )}
              {(known || questioned) && (
                <li className={`${s.check} ${s.checkMuted}`}>
                  <CheckDot tone="todo" />
                  <span>The AI-text and topic checks run when you compare.</span>
                </li>
              )}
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
          <FileGrid
            key={gridKey}
            files={files}
            rules={rules}
            tags={tags}
            selected={selected}
            onSelect={selectFile}
            status={poolStatus}
            onStatus={setPoolStatus}
          />

          {file && (
            <FileDetail
              key={file.id}
              file={file}
              rules={rules}
              headingRef={detailHeading}
              described={described}
              tags={tags[file.id] ?? []}
              allTags={allTags}
              onTags={(next, said) => {
                setTags((cur) => ({ ...cur, [file.id]: next }));
                setPoolStatus(said);
              }}
              upload={uploads.current.get(file.id)}
              unmappedUpload={unmapped.current.get(file.id)}
              record={viewRecord(file.id)}
              chosen={chosenIn(file.id)}
              pair={{ known, questioned }}
              onPick={(side, account) => pick(side, file.id, account)}
              onApplyMapping={applyMapping(file.id)}
            />
          )}
        </div>
      </main>
    </div>
  );
}
