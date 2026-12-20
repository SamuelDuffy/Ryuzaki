"use client";

// AvailabilityState: a module, input or result that cannot be shown, and why, with the one
// recovery action that applies. ExperimentalNotice: the outlined EXPERIMENTAL treatment with
// the unmet-gate sentence, kept visually apart from validated analysis.
import Link from "next/link";
import type { ReactNode } from "react";
import { Icon } from "./Icon";
import { buttonClass } from "./primitives";
import u from "./ui.module.css";

export type AvailabilityKind = "unavailable" | "insufficient" | "empty" | "error" | "loading";

const ICON = { unavailable: "lock", insufficient: "info", empty: "info", error: "warning", loading: "history" } as const;

const ROLE: Partial<Record<AvailabilityKind, "alert" | "status">> = { error: "alert", loading: "status" };

export type RecoveryAction = { label: string; href: string } | { label: string; onClick: () => void };

export function AvailabilityState({
  kind,
  title,
  children,
  action,
  inline,
  ...rest
}: {
  kind: AvailabilityKind;
  title: ReactNode;
  children?: ReactNode;
  action?: RecoveryAction;
  /** No box: for a state inside a panel that already has one. */
  inline?: boolean;
} & React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={`${u.avail}${inline ? ` ${u.availInline}` : ""}`}
      data-kind={kind}
      role={ROLE[kind]}
      {...rest}
    >
      <p className={u.availTitle}>
        <Icon name={ICON[kind]} size={15} />
        {title}
      </p>
      {children && <div className={u.availBody}>{children}</div>}
      {action &&
        ("href" in action ? (
          <Link href={action.href} className={buttonClass("secondary", { small: true })}>
            {action.label}
          </Link>
        ) : (
          <button type="button" className={buttonClass("secondary", { small: true })} onClick={action.onClick}>
            {action.label}
          </button>
        ))}
    </div>
  );
}

/** Agent interpretation withheld until the reviewer's reveal (AI-3 originals first). While
 *  `revealed` is false the interpretation is NOT rendered at all (not hidden with CSS, not in
 *  the DOM, not in a title or aria-label): only the item's id, status and the count of cited
 *  originals. Pass the prose as a render function so it is never evaluated before the reveal.
 *  Any agent interpretation shown outside the review pane must go through this. */
export function WithheldInterpretation({
  revealed,
  id,
  status,
  citedOriginals,
  openedOriginals,
  children,
  action,
}: {
  revealed: boolean;
  id: string;
  status: ReactNode;
  citedOriginals: number;
  openedOriginals?: number;
  children: () => ReactNode;
  action?: RecoveryAction;
}) {
  if (revealed) return <>{children()}</>;
  const left = openedOriginals == null ? null : Math.max(0, citedOriginals - openedOriginals);
  return (
    <div className={u.withheld} data-withheld="true">
      <span className={u.refText}>{id}</span>
      <span className={u.withheldStatus}>{status}</span>
      <span className={u.withheldNote}>
        <Icon name="blind" size={13} />
        Interpretation withheld until the review reveals it · {citedOriginals} cited original{citedOriginals === 1 ? "" : "s"}
        {left != null && left > 0 ? `, ${left} still to open` : ""}
      </span>
      {action &&
        ("href" in action ? (
          <Link href={action.href} className={buttonClass("ghost", { small: true })}>
            {action.label}
          </Link>
        ) : (
          <button type="button" className={buttonClass("ghost", { small: true })} onClick={action.onClick}>
            {action.label}
          </button>
        ))}
    </div>
  );
}

/** EXPERIMENTAL, outlined, with the gate the method has not met. `gate` is one sentence. */
export function ExperimentalNotice({ gate, children, ...rest }: { gate: string; children?: ReactNode } & React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div className={u.experimental} data-experimental="true" {...rest}>
      <span className={u.experimentalLabel}>
        <Icon name="experimental" size={13} />
        Experimental
      </span>
      <span>{gate}</span>
      {children && <p>{children}</p>}
    </div>
  );
}
