"use client";

// FilterBar: the row above a list (a text filter, the module's own filter controls, the count and
// a Reset when anything is active). SelectionBar: replaces nothing; it appears above the list when
// rows are selected, with the count, the contextual actions for that selection, and Clear.
import type { ReactNode } from "react";
import { Icon } from "./Icon";
import { Button } from "./primitives";
import u from "./ui.module.css";

export function FilterBar({
  query,
  onQuery,
  placeholder = "Filter",
  queryLabel = "Filter the list",
  children,
  count,
  active,
  onReset,
}: {
  query?: string;
  onQuery?: (q: string) => void;
  placeholder?: string;
  queryLabel?: string;
  children?: ReactNode;
  /** e.g. "12 of 40 cases". */
  count?: ReactNode;
  active?: boolean;
  onReset?: () => void;
}) {
  return (
    <div className={u.filterBar} role="search" aria-label={queryLabel}>
      {onQuery && (
        <span className={u.filterSearch}>
          <Icon name="search" size={14} />
          <input type="search" className={u.input} value={query ?? ""} placeholder={placeholder} aria-label={queryLabel} onChange={(e) => onQuery(e.target.value)} />
        </span>
      )}
      {children}
      <span className={u.filterSpacer} />
      {count && (
        <span className={u.filterCount} aria-live="polite">
          {count}
        </span>
      )}
      {active && onReset && (
        <Button variant="ghost" small icon="reset" onClick={onReset}>
          Reset
        </Button>
      )}
    </div>
  );
}

export function SelectionBar({ count, noun = "item", children, onClear }: { count: number; noun?: string; children?: ReactNode; onClear: () => void }) {
  if (!count) return null;
  return (
    <div className={u.selBar} role="region" aria-label="Selection">
      <span className={u.selCount}>
        {count} {noun}
        {count === 1 ? "" : "s"} selected
      </span>
      {children}
      <span className={u.filterSpacer} />
      <Button variant="ghost" small icon="close" onClick={onClear}>
        Clear selection
      </Button>
    </div>
  );
}
