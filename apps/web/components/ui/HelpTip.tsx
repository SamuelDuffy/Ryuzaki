"use client";

// Contextual help for a function: a small "?" button that opens a short explanation beside it.
// Escape or a click outside closes it and returns focus to the button. Every substantial
// function gets one; the text says what the function does, what it does not conclude, and
// where its inputs come from. Children are phrasing content (it may sit inside a <p>).
import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Icon } from "./Icon";
import u from "./ui.module.css";

export function HelpTip({ title, children, align = "start" }: { title: string; children: ReactNode; align?: "start" | "end" }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  const btn = useRef<HTMLButtonElement>(null);
  const box = useRef<HTMLSpanElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!box.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        setOpen(false);
        btn.current?.focus();
      }
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey, true);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey, true);
    };
  }, [open]);

  return (
    <span className={u.help} ref={box}>
      <button
        ref={btn}
        type="button"
        className={u.helpBtn}
        aria-label={`Help: ${title}`}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen((x) => !x)}
      >
        <Icon name="help" size={15} />
      </button>
      {open && (
        <span id={id} role="note" className={u.helpPop} data-align={align}>
          <strong>{title}</strong>
          <span className={u.helpText}>{children}</span>
        </span>
      )}
    </span>
  );
}
