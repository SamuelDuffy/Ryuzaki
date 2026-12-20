"use client";

// The message reader: a panel docked on the right with one tab per "book" (an account, or the
// whole chat of a file). It lives in the root layout, so it stays open while moving between the
// case pages and hides (keeping its tabs) on Research and About. Only saved-case tabs are
// remembered across reloads, in sessionStorage, as ids and positions: never message text.
import { Fragment, createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { usePathname } from "next/navigation";
import { ApiError, api, errorText, type ViewRecord } from "@/lib/api/client";
import { DriveBar, effectProps, useDrive, type BookDrive, type Effect } from "./drive";
import type { AccountMessages } from "@/lib/api/types";
import r from "./Reader.module.css";

type Source = { kind: "case"; caseId: string; fileId: string } | { kind: "local"; key: string };
type Scope = "account" | "chat";
export type Role = "questioned" | "known" | null;

export type Book = {
  id: string;
  source: Source;
  fileId: string;
  fileName: string;
  /** The account read; null = the whole chat with no account in focus. */
  speaker: string | null;
  role: Role;
  scope: Scope;
  query: string;
  /** The message (`index`) the reader was at: where it reopens. */
  anchor: number | null;
};

export type OpenRequest = {
  file: File;
  fileId: string;
  speaker: string | null;
  role?: Role;
  /** A saved case's file: remembered across reloads, and viewing is recorded in its history. */
  caseId?: string | null;
};

type Ctx = { open: (books: OpenRequest[], focus?: number) => void };
const ReaderContext = createContext<Ctx>({ open: () => undefined });
export const useReader = () => useContext(ReaderContext);

const STORE = "ryuzaki.reader.v1";
const PAGE = 50;
const HIDDEN_ON = ["/research", "/about", "/settings"];

const bookId = (s: Source, speaker: string | null) =>
  `${s.kind === "case" ? `${s.caseId}/${s.fileId}` : s.key}#${speaker ?? "*"}`;

type Saved = { books: Book[]; active: string | null; open: boolean };

function load(): Saved | null {
  try {
    const raw = window.sessionStorage.getItem(STORE);
    if (!raw) return null;
    const s = JSON.parse(raw) as Saved;
    return Array.isArray(s.books) ? s : null;
  } catch {
    return null;
  }
}

function save(s: Saved) {
  try {
    // Only saved-case books can be reopened after a reload; the rest live in memory.
    const books = s.books.filter((b) => b.source.kind === "case");
    const active = books.some((b) => b.id === s.active) ? s.active : (books[0]?.id ?? null);
    window.sessionStorage.setItem(STORE, JSON.stringify({ books, active, open: s.open && books.length > 0 }));
  } catch {
    /* storage off: the reader still works for this page */
  }
}

export function ReaderProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<Saved>({ books: [], active: null, open: false });
  const files = useRef(new Map<string, File>());
  const opener = useRef<HTMLElement | null>(null);
  const restored = useRef(false);
  const pathname = usePathname();
  const hidden = HIDDEN_ON.some((p) => pathname.startsWith(p));
  const visible = state.open && state.books.length > 0 && !hidden;

  useEffect(() => {
    const s = load();
    if (s) setState(s);
    restored.current = true;
  }, []);
  useEffect(() => {
    if (restored.current) save(state);
  }, [state]);
  useEffect(() => {
    document.documentElement.dataset.reader = visible ? "open" : "closed";
  }, [visible]);

  const open = useCallback((reqs: OpenRequest[], focus = 0) => {
    opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const made = reqs.map((q): Book => {
      const source: Source = q.caseId
        ? { kind: "case", caseId: q.caseId, fileId: q.fileId }
        : { kind: "local", key: `${q.fileId}:${q.file.name}:${q.file.size}:${q.file.lastModified}` };
      files.current.set(fileKey(source), q.file);
      return {
        id: bookId(source, q.speaker),
        source,
        fileId: q.fileId,
        fileName: q.file.name,
        speaker: q.speaker,
        role: q.role ?? null,
        scope: q.speaker ? "account" : "chat",
        query: "",
        anchor: null,
      };
    });
    setState((s) => {
      const books = [...s.books];
      for (const b of made) {
        const i = books.findIndex((x) => x.id === b.id);
        if (i < 0) books.push(b);
        else books[i] = { ...books[i], role: b.role ?? books[i]?.role ?? null } as Book;
      }
      return { books, active: made[focus]?.id ?? s.active, open: true };
    });
  }, []);

  const update = useCallback((id: string, change: Partial<Book>) => {
    setState((s) => ({ ...s, books: s.books.map((b) => (b.id === id ? { ...b, ...change } : b)) }));
  }, []);

  const closeBook = (id: string) =>
    setState((s) => {
      const i = s.books.findIndex((b) => b.id === id);
      const books = s.books.filter((b) => b.id !== id);
      const active = s.active === id ? (books[Math.min(i, books.length - 1)]?.id ?? null) : s.active;
      return { books, active, open: books.length > 0 && s.open };
    });

  const close = () => {
    setState((s) => ({ ...s, open: false }));
    opener.current?.focus();
  };

  const value = useMemo(() => ({ open }), [open]);
  return (
    <ReaderContext.Provider value={value}>
      {children}
      {visible && (
        <ReaderPanel
          state={state}
          files={files.current}
          onSelect={(id) => setState((s) => ({ ...s, active: id }))}
          onCloseBook={closeBook}
          onClose={close}
          onUpdate={update}
        />
      )}
    </ReaderContext.Provider>
  );
}

const fileKey = (s: Source) => (s.kind === "case" ? `${s.caseId}/${s.fileId}` : s.key);

function ReaderPanel({
  state,
  files,
  onSelect,
  onCloseBook,
  onClose,
  onUpdate,
}: {
  state: Saved;
  files: Map<string, File>;
  onSelect: (id: string) => void;
  onCloseBook: (id: string) => void;
  onClose: () => void;
  onUpdate: (id: string, change: Partial<Book>) => void;
}) {
  const panel = useRef<HTMLElement>(null);
  const drive = useDrive(state.books, (b) => fileFor(b, files), readError);
  // Books shown at least once stay mounted (hidden), so switching back keeps their place.
  const [seen, setSeen] = useState<string[]>([]);
  const active = state.books.find((b) => b.id === state.active) ?? state.books[0];
  useEffect(() => {
    if (active && !seen.includes(active.id)) setSeen((s) => [...s, active.id]);
  }, [active, seen]);
  // Focus moves into the reader without drawing a ring; Tab reaches the tabs next.
  useEffect(() => {
    panel.current?.focus({ preventScroll: true });
  }, []);
  return (
    <aside
      ref={panel}
      className={r.panel}
      aria-label="Message reader"
      tabIndex={-1}
      onKeyDown={(e) => {
        if (e.key === "Escape") onClose();
        // Inside the reader, find means the reader's search (it covers the whole chat, not
        // only the messages loaded so far). Elsewhere the browser's own find is untouched.
        if (e.key.toLowerCase() === "f" && (e.metaKey || e.ctrlKey)) {
          const box = panel.current?.querySelector<HTMLInputElement>("section:not([hidden]) input[type='search']");
          if (box) {
            e.preventDefault();
            box.focus();
            box.select();
          }
        }
      }}
    >
      <div className={r.bar}>
        <div className={r.tabs} role="tablist" aria-label="Open accounts">
          {state.books.map((b) => (
            <span key={b.id} className={r.tabWrap}>
              <button
                type="button"
                role="tab"
                id={`tab-${b.id}`}
                aria-selected={b.id === active?.id}
                aria-controls={`book-${b.id}`}
                className={r.tab}
                onClick={() => onSelect(b.id)}
              >
                {b.role && <i className={b.role === "questioned" ? r.dotQ : r.dotK} aria-hidden="true" />}
                <span className={r.tabName}>{b.speaker ?? b.fileName}</span>
              </button>
              <button
                type="button"
                className={r.tabClose}
                aria-label={`Close ${b.speaker ?? b.fileName}`}
                onClick={() => onCloseBook(b.id)}
              >
                <Cross />
              </button>
            </span>
          ))}
        </div>
        <button type="button" className={r.close} aria-label="Close the reader" onClick={onClose}>
          <Cross />
        </button>
      </div>
      {state.books
        .filter((b) => seen.includes(b.id) || b.id === active?.id)
        .map((b) => (
          <BookView
            key={`${b.id}:${b.scope}`}
            book={b}
            files={files}
            hidden={b.id !== active?.id}
            onUpdate={onUpdate}
            drive={drive.forBook(b)}
          />
        ))}
    </aside>
  );
}

function Cross() {
  return (
    <svg aria-hidden="true" width="14" height="14" viewBox="0 0 14 14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round">
      <path d="M3 3l8 8M11 3l-8 8" />
    </svg>
  );
}

/** The File for a book: in memory, or a saved case's stored copy (with its field mapping). */
async function fileFor(book: Book, files: Map<string, File>): Promise<File> {
  const key = fileKey(book.source);
  const cached = files.get(key);
  if (cached) return cached;
  if (book.source.kind !== "case") throw new Error("This file is no longer open. Add it again to read it.");
  const c = await api.getCase(book.source.caseId);
  const f = c.files.find((x) => x.file_id === book.fileId);
  if (!f) throw new Error("This file is no longer in the case.");
  const file = await api.getCaseFileContent(book.source.caseId, f);
  files.set(key, file);
  return file;
}

const readError = (e: unknown): string => {
  if (e instanceof ApiError) return errorText(e, "Couldn’t read this file.");
  return e instanceof Error ? e.message : "Couldn’t read this file. Is the Ryuzaki service running?";
};

type Msg = AccountMessages["messages"][number];
type Loaded = { messages: Msg[]; first: number; next: number; total: number; matching: number };

const dayOf = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", year: "numeric" }) : null;
const timeOf = (iso: string | null | undefined) =>
  iso ? new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }) : "";

function Highlight({ text, query }: { text: string; query: string }) {
  const q = query.trim();
  if (!q) return <>{text}</>;
  const parts = text.split(new RegExp(`(${q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})`, "gi"));
  return (
    <>
      {parts.map((p, i) => (i % 2 === 1 ? <mark key={i}>{p}</mark> : p))}
    </>
  );
}

function countText(data: Loaded | null, query: string): string {
  if (!data) return "";
  const total = data.total.toLocaleString("en-GB");
  return query ? `${data.matching.toLocaleString("en-GB")} of ${total} match` : `${total} messages`;
}

function BookHead({
  book,
  query,
  onQuery,
  count,
  onScope,
}: {
  book: Book;
  query: string;
  onQuery: (q: string) => void;
  count: string;
  onScope: (s: Scope) => void;
}) {
  return (
    <header className={r.head}>
      <p className={r.eyebrow}>
        {book.fileId} · {book.fileName}
      </p>
      <h2 className={r.title}>{book.scope === "account" && book.speaker ? book.speaker : "Whole chat"}</h2>
      {book.speaker && (
        <div className={r.scope} role="group" aria-label="Show">
          <button type="button" aria-pressed={book.scope === "account"} onClick={() => onScope("account")}>
            This account
          </button>
          <button type="button" aria-pressed={book.scope === "chat"} onClick={() => onScope("chat")}>
            Whole chat
          </button>
        </div>
      )}
      <div className={r.searchRow}>
        <input
          type="search"
          className={r.search}
          placeholder="Search these messages"
          aria-label="Search these messages"
          value={query}
          onChange={(e) => onQuery(e.target.value)}
        />
        <span className={r.count} aria-live="polite">
          {count}
        </span>
      </div>
    </header>
  );
}

function Message({
  m,
  book,
  flash,
  onOpen,
  effect,
}: {
  m: Msg;
  book: Book;
  flash: boolean;
  onOpen: (() => void) | null;
  effect?: Effect;
}) {
  // In the whole chat, the account in focus reads normally and everyone else is muted.
  const own = book.scope === "account" || !book.speaker || m.speaker === book.speaker;
  const fx = effectProps(effect);
  const { style, title } = fx;
  const inner = (
    <>
      <time className={r.time} dateTime={m.timestamp_utc ?? undefined}>
        {timeOf(m.timestamp_utc)}
      </time>
      <span className={r.body}>
        {book.scope === "chat" && <span className={m.speaker === book.speaker ? r.who : r.whoOther}>{m.speaker}</span>}
        <span className={r.text}>
          <Highlight text={m.text} query={book.query} />
          {m.truncated && <span className={r.cut}> … (shortened)</span>}
        </span>
        {title && <span className={r.srOnly}>{title}</span>}
      </span>
    </>
  );
  const cls = [r.msg, own ? "" : r.other, flash ? r.flash : "", fx.cls].join(" ");
  // A search result opens in its place in the conversation.
  if (onOpen)
    return (
      <button type="button" className={`${cls} ${r.hit}`} onClick={onOpen} title="Show in context" style={style}>
        {inner}
      </button>
    );
  return (
    <article className={cls} style={style} title={title}>
      {inner}
    </article>
  );
}

function BookView({
  book,
  files,
  hidden,
  onUpdate,
  drive,
}: {
  book: Book;
  files: Map<string, File>;
  hidden: boolean;
  onUpdate: (id: string, change: Partial<Book>) => void;
  drive: BookDrive | null;
}) {
  const [query, setQuery] = useState(book.query);
  const [data, setData] = useState<Loaded | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const list = useRef<HTMLDivElement>(null);
  const scrollTimer = useRef<number | undefined>(undefined);
  const top = useRef<HTMLDivElement>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const speaker = book.scope === "account" ? book.speaker : null;
  // Bumped to reopen at `book.anchor` when that message isn't loaded (see goTo).
  const [reload, setReload] = useState(0);
  const record: ViewRecord | undefined =
    book.source.kind === "case" ? { caseId: book.source.caseId, fileId: book.fileId } : undefined;

  const fetchPage = useCallback(
    async (page: { offset: number; startAt?: number }) => {
      const file = await fileFor(book, files);
      return api.accountMessages(file, speaker, { ...page, limit: PAGE, query: book.query }, record);
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps -- the book's identity, view and search
    [book.id, book.scope, book.query, reload],
  );

  // First page: at the remembered message, else the start.
  useEffect(() => {
    const ac = new AbortController();
    setData(null);
    setError(null);
    fetchPage(book.anchor && !book.query ? { offset: 0, startAt: book.anchor } : { offset: 0 })
      .then((res) => {
        if (ac.signal.aborted) return;
        setData({ messages: res.messages, first: res.offset, next: res.offset + res.messages.length, total: res.n_messages, matching: res.n_matching });
      })
      .catch((e: unknown) => !ac.signal.aborted && setError(readError(e)));
    return () => ac.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reload on a new view or search only
  }, [fetchPage]);

  // Search: applied after a short pause, from the top.
  useEffect(() => {
    if (query === book.query) return;
    const t = window.setTimeout(() => onUpdate(book.id, { query, anchor: null }), 300);
    return () => window.clearTimeout(t);
  }, [query, book.id, book.query, onUpdate]);

  const more = useCallback(
    async (dir: "up" | "down") => {
      if (!data || busy) return;
      if (dir === "down" && data.next >= data.matching) return;
      if (dir === "up" && data.first <= 0) return;
      setBusy(true);
      try {
        const offset = dir === "down" ? data.next : Math.max(0, data.first - PAGE);
        const res = await fetchPage({ offset });
        const box = list.current;
        const before = box ? box.scrollHeight - box.scrollTop : 0;
        setData((d) => {
          if (!d) return d;
          if (dir === "down") return { ...d, messages: [...d.messages, ...res.messages], next: res.offset + res.messages.length };
          const fresh = res.messages.filter((m) => m.index < (d.messages[0]?.index ?? Infinity));
          return { ...d, messages: [...fresh, ...d.messages], first: res.offset };
        });
        // Loading earlier messages keeps the one being read where it was.
        if (dir === "up" && box) requestAnimationFrame(() => (box.scrollTop = box.scrollHeight - before));
      } catch (e) {
        setError(errorText(e, "Couldn’t load more messages."));
      } finally {
        setBusy(false);
      }
    },
    [data, busy, fetchPage],
  );

  useEffect(() => {
    const box = list.current;
    if (!box || hidden) return;
    const io = new IntersectionObserver(
      (entries) => {
        for (const e of entries) if (e.isIntersecting) void more(e.target === top.current ? "up" : "down");
      },
      { root: box, rootMargin: "300px 0px" },
    );
    if (top.current) io.observe(top.current);
    if (bottom.current) io.observe(bottom.current);
    return () => io.disconnect();
  }, [more, hidden]);

  /** The first message whose top is in view: where the reader is. */
  const atMessage = (): number | null => {
    const box = list.current;
    if (!box) return null;
    const limit = box.getBoundingClientRect().top + 8;
    for (const el of box.querySelectorAll<HTMLElement>("[data-index]"))
      if (el.getBoundingClientRect().bottom > limit) return Number(el.dataset.index);
    return null;
  };

  // Open a search result in context: clear the search, reopen at that message, mark it briefly.
  const [flash, setFlash] = useState<number | null>(null);
  const jump = (index: number) => {
    setQuery("");
    setFlash(index);
    onUpdate(book.id, { query: "", anchor: index });
  };  /** Show one message: scrolled to when loaded, else the view reopens at it. */
  const goTo = (index: number) => {
    if (!book.query && data?.messages.some((m) => m.index === index)) return setFlash(index);
    jump(index);
    setReload((n) => n + 1);
  };

  useEffect(() => {
    if (flash === null || !data) return;
    const el = list.current?.querySelector<HTMLElement>(`[data-index="${flash}"]`);
    if (!el) return;
    el.scrollIntoView({ block: "center" });
    const t = window.setTimeout(() => setFlash(null), 1800);
    return () => window.clearTimeout(t);
  }, [flash, data]);

  const switchScope = (scope: Scope) => {
    if (scope === book.scope) return;
    onUpdate(book.id, { scope, anchor: atMessage(), query: "" });
  };

  let lastDay: string | null = null;
  return (
    <section
      id={`book-${book.id}`}
      role="tabpanel"
      aria-labelledby={`tab-${book.id}`}
      className={r.book}
      hidden={hidden}
    >
      <BookHead book={book} query={query} onQuery={setQuery} count={countText(data, book.query)} onScope={switchScope} />
      {drive && <DriveBar drive={drive} onJump={goTo} />}
      <div
        ref={list}
        className={r.list}
        tabIndex={0}
        aria-label="Messages"
        onScroll={() => {
          // Remember where the reader is, once scrolling settles (not while searching).
          window.clearTimeout(scrollTimer.current);
          scrollTimer.current = window.setTimeout(() => {
            const at = atMessage();
            if (at !== book.anchor && !book.query) onUpdate(book.id, { anchor: at });
          }, 400);
        }}
      >
        <div ref={top} />
        {error && <p className={r.note}>{error}</p>}
        {!data && !error && <p className={r.note}>Reading…</p>}
        {data && data.matching === 0 && <p className={r.note}>{book.query ? "No messages match." : "No usable messages."}</p>}
        {data?.messages.map((m) => {
          const day = dayOf(m.timestamp_utc);
          const divider = day && day !== lastDay ? day : null;
          lastDay = day ?? lastDay;
          // The day heading sits in the list itself, so it stays pinned while its day scrolls.
          return (
            <Fragment key={m.index}>
              {divider && <p className={r.day}>{divider}</p>}
              <div data-index={m.index}>
                <Message
                  m={m}
                  book={book}
                  flash={m.index === flash}
                  onOpen={book.query ? () => jump(m.index) : null}
                  effect={drive?.effects?.get(m.index)}
                />
              </div>
            </Fragment>
          );
        })}
        {busy && <p className={r.note}>Loading…</p>}
        <div ref={bottom} />
      </div>
      <p className={r.foot}>Shown here only, never saved.{book.source.kind === "case" ? " Reading is noted in the case history." : ""}</p>
    </section>
  );
}

