"use client";

// The selected item beside ANY section's view (Timeline, Connections, Analysis drilldowns,
// Findings). The shell mounts it once (ModuleHost); it reads the shared selection (`m` message
// ref or `x` artifact key) from the case location, reads that one row's metadata
// (GET /artifacts?item=…), and shows the same ItemInspector as Evidence. It is the inspector's
// fallback content: a module that puts its own content in the inspector (Evidence, Overview)
// always wins. Closing it clears the selection and returns focus; collapsing keeps it.
//
// A module may also render it as its own content with an `extra` section of facts only it knows
// (the Timeline's placement of the record). It then wins over the shell's copy, which stays
// unmounted (no second read of the row, no second set of shortcuts).
import { useCallback, type ReactNode } from "react";
import { useInspectorState } from "@/components/ui";
import { parseRef } from "@/lib/evidenceView";
import { useWorkspace } from "@/components/cases/workspace";
import { ItemInspector } from "./ItemInspector";
import { itemKeyOfMessage, useItemPivot, useOpenedMessage, useSelectedRow } from "./useItem";
import s from "./item.module.css";

export function SelectionInspector({ own, extra }: { own?: boolean; extra?: ReactNode } = {}) {
  const covered = useInspectorState().covered;
  if (!own && covered) return null;
  return <Selected own={!!own} extra={extra} />;
}

function Selected({ own, extra }: { own: boolean; extra?: ReactNode }) {
  const w = useWorkspace();
  const caseId = w.caseData.case_id;
  const message = parseRef(w.loc.params.m);
  const wanted = message ? null : (w.loc.params.x ?? null);
  const key = message ? itemKeyOfMessage(message) : wanted;
  const state = useSelectedRow(caseId, key, w.epoch);
  const { opened, open } = useOpenedMessage(caseId, message);
  const pivot = useItemPivot(message, wanted);
  const close = useCallback(() => w.go({ merge: { m: undefined, x: undefined } }), [w]);
  if (!key) return null;
  const ready = state.kind === "ready" && state.key === key ? state : null;
  const row = ready?.row ?? null;
  let status: ReactNode = null;
  if (state.kind === "failed")
    status = (
      <p className={s.warn} role="alert">
        {state.message}
      </p>
    );
  else if (!ready)
    status = (
      <p className={s.hint} role="status">
        Reading the selected item…
      </p>
    );
  else if (!row)
    status = (
      <p className={s.hint} data-state="not-listed">
        This item is not in the case now, or the review session withholds it.
      </p>
    );
  return (
    <ItemInspector
      fallback={!own}
      extra={extra}
      caseId={caseId}
      files={w.caseData.files}
      sources={ready?.sources ?? []}
      tz={w.loc.scope.tz}
      message={message}
      row={row}
      wanted={wanted}
      outside={false}
      opened={opened}
      openSignal={0}
      onOpen={() => void open()}
      onPivot={pivot}
      onClose={close}
      status={status}
      onFindMatches={
        message
          ? () => w.go({ tab: "reuse", merge: { rr: "1", ra: `${message.fileId}.${message.rowIndex}`, rp: undefined } }, true)
          : undefined
      }
    />
  );
}
