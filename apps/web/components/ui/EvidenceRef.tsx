"use client";

// A reference to one piece of evidence (an exhibit "E3", a message "E1.<rev>.12", an artifact
// "E7.<rev>.r12"), with "Copy reference" and, where an original exists, "Open original".
// References are ids only: never a label, a value or message text.
import Link from "next/link";
import { useState } from "react";
import { Icon } from "./Icon";
import { buttonClass } from "./primitives";
import u from "./ui.module.css";

export function EvidenceRef({
  value,
  label,
  openHref,
  onOpen,
  openLabel = "Open original",
  compact,
}: {
  /** The reference as stored (ids only). */
  value: string;
  /** Optional plain label shown after the reference (e.g. the file name). */
  label?: string;
  /** Where the original opens (an audited view). Omit when there is none. */
  openHref?: string;
  onOpen?: () => void;
  openLabel?: string;
  /** Icon-only actions (tables). */
  compact?: boolean;
}) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  };
  const small = { small: true, iconOnly: compact };
  return (
    <span className={u.ref}>
      <span className={u.refText} title={value}>
        {value}
      </span>
      {label && <span className={u.refLabel}>{label}</span>}
      <button
        type="button"
        className={buttonClass("ghost", small)}
        onClick={() => void copy()}
        aria-label={compact ? `Copy reference ${value}` : undefined}
        title="Copy reference"
      >
        <Icon name={copied ? "check" : "copy"} size={14} />
        {!compact && (copied ? "Copied" : "Copy reference")}
      </button>
      {openHref && (
        <Link href={openHref} className={buttonClass("ghost", small)} title={openLabel} aria-label={compact ? `${openLabel} ${value}` : undefined}>
          <Icon name="external" size={14} />
          {!compact && openLabel}
        </Link>
      )}
      {!openHref && onOpen && (
        <button type="button" className={buttonClass("ghost", small)} onClick={onOpen} title={openLabel} aria-label={compact ? `${openLabel} ${value}` : undefined}>
          <Icon name="external" size={14} />
          {!compact && openLabel}
        </button>
      )}
      <span className={u.srOnly} role="status" aria-live="polite">
        {copied ? `Reference ${value} copied` : ""}
      </span>
    </span>
  );
}
