"use client";

// Small shared primitives: Button, Panel, ViewHeader, Facts, StatusLabel, Kbd, LiveRegion.
// Build every screen from these and the larger components in components/ui (DataTable,
// FilterBar, SelectionBar, Inspector, SplitPane, EvidenceRef, Timestamp, AvailabilityState,
// ExperimentalNotice, HelpTip, ShortcutOverlay).
import Link from "next/link";
import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";
import { Icon, type IconName } from "./Icon";
import u from "./ui.module.css";

export type ButtonVariant = "secondary" | "primary" | "ghost" | "danger";

export function buttonClass(variant: ButtonVariant = "secondary", opts: { small?: boolean; iconOnly?: boolean } = {}) {
  return [u.btn, variant !== "secondary" && u[variant], opts.small && u.small, opts.iconOnly && u.iconOnly].filter(Boolean).join(" ");
}

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: ButtonVariant;
  small?: boolean;
  icon?: IconName;
  /** Icon-only button: `children` is omitted and `label` is the accessible name and tooltip. */
  label?: string;
};

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "secondary", small, icon, label, children, className, type = "button", ...rest },
  ref,
) {
  const iconOnly = !children && !!label;
  return (
    <button
      ref={ref}
      type={type}
      className={`${buttonClass(variant, { small, iconOnly })}${className ? ` ${className}` : ""}`}
      aria-label={iconOnly ? label : rest["aria-label"]}
      title={iconOnly ? label : rest.title}
      {...rest}
    >
      {icon && <Icon name={icon} size={small ? 14 : 16} />}
      {children}
    </button>
  );
});

export function ButtonLink({
  href,
  variant = "secondary",
  small,
  icon,
  children,
  ...rest
}: { href: string; variant?: ButtonVariant; small?: boolean; icon?: IconName; children: ReactNode } & Omit<
  React.AnchorHTMLAttributes<HTMLAnchorElement>,
  "href"
>) {
  return (
    <Link href={href} className={buttonClass(variant, { small })} {...rest}>
      {icon && <Icon name={icon} size={small ? 14 : 16} />}
      {children}
    </Link>
  );
}

/** A white panel with an optional header row (title, meta, actions). `flush` drops the body
 *  padding (a table fills the panel). */
export function Panel({
  title,
  titleId,
  meta,
  actions,
  help,
  flush,
  children,
  as: Tag = "section",
  className,
  ...rest
}: {
  title?: ReactNode;
  titleId?: string;
  meta?: ReactNode;
  actions?: ReactNode;
  help?: ReactNode;
  flush?: boolean;
  children?: ReactNode;
  as?: "section" | "div";
  className?: string;
} & React.HTMLAttributes<HTMLElement>) {
  return (
    <Tag className={`${u.panel}${className ? ` ${className}` : ""}`} aria-labelledby={title && titleId ? titleId : undefined} {...rest}>
      {(title || actions) && (
        <div className={u.panelHead}>
          {title && (
            <h2 className={u.panelTitle} id={titleId}>
              {title}
            </h2>
          )}
          {help}
          {meta && <span className={u.panelMeta}>{meta}</span>}
          {actions && <div className={u.panelActions}>{actions}</div>}
        </div>
      )}
      {children !== undefined && <div className={flush ? u.panelFlush : u.panelBody}>{children}</div>}
    </Tag>
  );
}

/** The heading row at the top of a module's workspace: title, one-line description, help and
 *  actions. Not a hero: 16px title. */
export function ViewHeader({
  title,
  description,
  help,
  status,
  actions,
  id,
  level = 1,
}: {
  title: ReactNode;
  description?: ReactNode;
  help?: ReactNode;
  status?: ReactNode;
  actions?: ReactNode;
  id?: string;
  /** 2 inside a case, where the case name in the header is the page's one h1. */
  level?: 1 | 2;
}) {
  const H = level === 2 ? "h2" : "h1";
  return (
    <header className={u.viewHead}>
      <div>
        <div className={u.viewTitleRow}>
          <H className={u.viewTitle} id={id}>
            {title}
          </H>
          {status}
          {help}
        </div>
        {description && <p className={u.viewDesc}>{description}</p>}
      </div>
      {actions && <div className={u.viewActions}>{actions}</div>}
    </header>
  );
}

export function Facts({ items, className }: { items: [ReactNode, ReactNode][]; className?: string }) {
  return (
    <dl className={`${u.facts}${className ? ` ${className}` : ""}`}>
      {items.map(([k, v], i) => (
        <div key={i} style={{ display: "contents" }}>
          <dt>{k}</dt>
          <dd>{v}</dd>
        </div>
      ))}
    </dl>
  );
}

export type ValidationStatus = "validated" | "descriptive" | "experimental";
const STATUS_TEXT: Record<ValidationStatus, string> = {
  validated: "Validated",
  descriptive: "Descriptive",
  experimental: "Experimental",
};
const STATUS_ICON: Record<ValidationStatus, IconName> = {
  validated: "validated",
  descriptive: "descriptive",
  experimental: "experimental",
};

/** One status label (never a chip cloud): validated, descriptive or experimental. */
export function StatusLabel({ status }: { status: ValidationStatus }) {
  return (
    <span className={u.status} data-status={status}>
      <Icon name={STATUS_ICON[status]} size={13} />
      {STATUS_TEXT[status]}
    </span>
  );
}

export function Kbd({ children }: { children: ReactNode }) {
  return <kbd className={u.kbd}>{children}</kbd>;
}

export function LiveRegion({ children }: { children: ReactNode }) {
  return (
    <p className={u.srOnly} role="status" aria-live="polite">
      {children}
    </p>
  );
}

export const uiClass = u;
