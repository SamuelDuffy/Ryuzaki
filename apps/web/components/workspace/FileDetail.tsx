"use client";

import { useRef, useState, type RefObject } from "react";
import type { ViewRecord } from "@/lib/api/client";
import type { FieldMapping, MappingProposalShown, MappingSource, ParsePreviewResponse } from "@/lib/api/types";
import { ROLES } from "@/lib/fieldMapping";
import {
  REGISTERS,
  roleOf,
  rulerMarks,
  rulerPos,
  usesRule,
  type Account,
  type CaseFile,
  type RegisterRule,
  type SideRef,
  type WsRules,
} from "@/lib/caseWorkspace";
import { AccountPreview } from "./AccountPreview";
import { FileDescription, type Described } from "./FileDescription";
import { FieldMappingPanel } from "./FieldMappingPanel";
import { REMOVED_TEXT_ID, RemovedText, type ChosenAccount } from "./RemovedText";
import { TagEditor } from "./FileTags";
import { useReader } from "@/components/reader/Reader";
import s from "./workspace.module.css";

export type Side = "known" | "questioned";

const same = (a: SideRef | null, fileId: string, account: string) =>
  a?.fileId === fileId && a.account === account;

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

/** The selected file: facts, tags, removed text, field mapping and its accounts. Keyed by file id,
 *  so its open/closed state starts fresh for each file. */
export function FileDetail({
  file,
  rules,
  headingRef,
  described,
  tags,
  allTags,
  onTags,
  upload,
  unmappedUpload,
  record,
  chosen,
  pair: { known, questioned },
  onPick,
  onApplyMapping,
}: {
  file: CaseFile;
  rules: WsRules;
  headingRef: RefObject<HTMLHeadingElement | null>;
  described: Record<string, Described>;
  tags: string[];
  allTags: string[];
  onTags: (next: string[], said: string) => void;
  upload: File | undefined;
  unmappedUpload: File | undefined;
  record: ViewRecord | undefined;
  chosen: ChosenAccount[];
  pair: { known: SideRef | null; questioned: SideRef | null };
  onPick: (side: Side, account: string) => void;
  onApplyMapping: (m: FieldMapping, src: MappingSource, p: ParsePreviewResponse, shown?: MappingProposalShown) => void;
}) {
  const [showSmall, setShowSmall] = useState(false);
  const [removedOpen, setRemovedOpen] = useState(false);
  const removedToggle = useRef<HTMLButtonElement>(null);
  const reg = REGISTERS[file.register];
  const reader = useReader();
  const rule = rules.byRegister[file.register];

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
          {upload && (
            <>
              {" "}
              <button
                type="button"
                className={s.inlineAction}
                aria-label={`Read ${a.name}’s messages`}
                onClick={() => {
                  const role = (qOn && "questioned") || (kOn && "known") || null;
                  reader.open([{ file: upload, fileId: file.id, speaker: a.name, role, caseId: record?.caseId }]);
                }}
              >
                Read
              </button>
            </>
          )}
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
          onClick={() => onPick("known", a.name)}
        >
          Known
        </button>
        <button
          type="button"
          className={s.pick}
          aria-pressed={qOn}
          aria-label={`Use ${a.name} as questioned writing`}
          disabled={small || !rule || a.messages < rule.minQuestioned}
          onClick={() => onPick("questioned", a.name)}
        >
          Questioned
        </button>
      </span>
    </li>
  );
};

  return (
      <section
        id="file-detail"
        aria-labelledby="detail-title"
        className={s.detail}
      >
        <div className={s.detailHead}>
          <span className={s.detailExhibit}>Exhibit {file.id}</span>
          <h2
            id="detail-title"
            ref={headingRef}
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
            <TagEditor fileId={file.id} tags={tags} known={allTags} onChange={onTags} />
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
          <dt>Compared</dt>
          <dd>
            <details className={s.more}>
              <summary>How this file is compared</summary>
              <p>{reg.calibration}</p>
              <p>{usesRule(file.register, rules)}</p>
            </details>
          </dd>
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
                  aria-expanded={removedOpen}
                  aria-controls={removedOpen ? REMOVED_TEXT_ID : undefined}
                  onClick={() => setRemovedOpen(!removedOpen)}
                >
                  {removedOpen ? "Hide removed text" : "Review removed text"}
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
        open={removedOpen}
        upload={upload}
        record={record}
        accounts={chosen}
        onClose={() => {
          setRemovedOpen(false);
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
          <FieldMappingPanel structure={file.structure} upload={unmappedUpload} onApprove={onApplyMapping} />
        )}
        {file.accounts.length > 0 && (
          <div className={s.accountsHead}>
            <h3 className={s.h3}>Accounts</h3>
            {rule ? (
              <details className={`${s.legend} ${s.more}`}>
                <summary>Bars show message counts</summary>
                {`Ticks mark ${rule.minQuestioned} to be questioned, then ${rule.minKnown} to be known, ${rule.maxKnown} used by default${rule.band ? ` and ${rule.band.minKnown} for large-sample calibration` : ""}.`}
              </details>
            ) : (
              <p className={s.legend}>Bars show message counts.</p>
            )}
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
            <AccountPreview file={file} upload={upload} record={record} />
          </div>
        )}
      </section>
  );
}
