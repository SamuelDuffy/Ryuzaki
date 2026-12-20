"use client";

// Keyboard shortcuts and their help overlay ("?"). Components register shortcuts with
// useShortcuts([...]) while mounted; the overlay lists every registered one by group, so the
// help is always what actually works on the current screen. Keys: a single key ("?", "[", "/")
// or a two-key sequence ("g e"). Shortcuts never fire while typing in a field.
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Icon } from "./Icon";
import { Kbd } from "./primitives";
import u from "./ui.module.css";

export type Shortcut = { keys: string; label: string; group: string; run: () => void };

type Ctx = { register: (list: Shortcut[]) => () => void; openHelp: () => void };
const ShortcutContext = createContext<Ctx | null>(null);

const typing = (t: EventTarget | null) => {
  const el = t as HTMLElement | null;
  if (!el) return false;
  const tag = el.tagName;
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || el.isContentEditable;
};

export function ShortcutProvider({ children }: { children: ReactNode }) {
  const lists = useRef(new Map<number, Shortcut[]>());
  const [version, setVersion] = useState(0);
  const [open, setOpen] = useState(false);
  const seq = useRef(0);
  const pending = useRef<{ key: string; at: number } | null>(null);
  const returnTo = useRef<HTMLElement | null>(null);

  const register = useCallback((list: Shortcut[]) => {
    const id = ++seq.current;
    lists.current.set(id, list);
    setVersion((v) => v + 1);
    return () => {
      lists.current.delete(id);
      setVersion((v) => v + 1);
    };
  }, []);

  const openHelp = useCallback(() => {
    returnTo.current = document.activeElement as HTMLElement | null;
    setOpen(true);
  }, []);
  const close = useCallback(() => {
    setOpen(false);
    returnTo.current?.focus();
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey || typing(e.target)) return;
      if (open) {
        if (e.key === "Escape") {
          e.preventDefault();
          close();
        }
        return;
      }
      if (e.key === "?") {
        e.preventDefault();
        openHelp();
        return;
      }
      const all = [...lists.current.values()].flat();
      const now = Date.now();
      const prev = pending.current && now - pending.current.at < 1200 ? pending.current.key : null;
      if (prev) {
        const hit = all.find((s) => s.keys === `${prev} ${e.key}`);
        pending.current = null;
        if (hit) {
          e.preventDefault();
          hit.run();
          return;
        }
      }
      if (all.some((s) => s.keys.startsWith(`${e.key} `))) {
        pending.current = { key: e.key, at: now };
        return;
      }
      const one = all.find((s) => s.keys === e.key);
      if (one) {
        e.preventDefault();
        one.run();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, close, openHelp]);

  const groups = useMemo(() => {
    void version;
    const m = new Map<string, Shortcut[]>();
    m.set("General", [{ keys: "?", label: "Show keyboard shortcuts", group: "General", run: openHelp }]);
    // The same key registered twice in a group (two mounted copies of one component) is listed
    // once; the first registration is the one a key press runs.
    for (const s of [...lists.current.values()].flat()) {
      const list = m.get(s.group) ?? [];
      if (!list.some((x) => x.keys === s.keys)) m.set(s.group, [...list, s]);
    }
    return [...m.entries()];
  }, [version, openHelp]);

  const value = useMemo(() => ({ register, openHelp }), [register, openHelp]);

  return (
    <ShortcutContext.Provider value={value}>
      {children}
      {open && (
        <div className={u.scrim} onMouseDown={(e) => e.target === e.currentTarget && close()}>
          <div className={u.dialog} role="dialog" aria-modal="true" aria-labelledby="kbd-title">
            <div className={u.dialogHead}>
              <Icon name="keyboard" />
              <h2 className={u.dialogTitle} id="kbd-title">
                Keyboard shortcuts
              </h2>
              <button type="button" className={`${u.btn} ${u.ghost} ${u.small} ${u.iconOnly}`} style={{ marginLeft: "auto" }} aria-label="Close" autoFocus onClick={close}>
                <Icon name="close" size={14} />
              </button>
            </div>
            <div className={u.dialogBody}>
              {groups.map(([g, list]) => (
                <section key={g} className={u.shortcutGroup} aria-label={g}>
                  <h3>{g}</h3>
                  {list.map((s) => (
                    <div key={`${g}-${s.keys}`} className={u.shortcutRow}>
                      <span>{s.label}</span>
                      <span className={u.keys}>
                        {s.keys.split(" ").map((k, i) => (
                          <span key={i} style={{ display: "contents" }}>
                            {i > 0 && "then"}
                            <Kbd>{k}</Kbd>
                          </span>
                        ))}
                      </span>
                    </div>
                  ))}
                </section>
              ))}
            </div>
          </div>
        </div>
      )}
    </ShortcutContext.Provider>
  );
}

/** Register shortcuts while the calling component is mounted. Pass a stable array (useMemo). */
export function useShortcuts(list: Shortcut[]) {
  const ctx = useContext(ShortcutContext);
  useEffect(() => (ctx ? ctx.register(list) : undefined), [ctx, list]);
}

export function useShortcutHelp() {
  return useContext(ShortcutContext)?.openHelp ?? (() => undefined);
}
