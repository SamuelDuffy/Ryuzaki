# Message reader

## Built
- `components/reader/Reader.tsx`: a panel on the right, mounted in the root layout so it stays
  open across the case pages (bench, case page, workspace, cross-compare, report) and hides,
  keeping its tabs, on Research and About. Docked at 1180px and wider (the page makes room,
  `globals.css`), over the page below that. Esc or the close button closes it.
- One tab per book: an account ("This account" / "Whole chat" switch) or a file's whole chat.
  Tabs keep their own scroll, loaded pages and search. In the whole chat the account in focus
  is named in blue and everyone else is muted. Messages sit in a time gutter under pinned day
  headings; search matches are highlighted. Scrolling loads 50 at a time in either direction.
- Openers: bench account cards ("Read" opens both chosen sides, questioned first, the clicked
  one in front), bench evidence pool files (whole chat), workspace account rows.
- API `POST /v1/account-messages`: one account (or the whole file without `speaker`), paged
  (`offset`, `limit` <= 100), `query` filters the whole view, `start_at` (a message `index`)
  keeps the place when switching view. Each message carries its index in the file, speaker and
  position in its account; text is cut at 4,000 characters.

## Decisions
- Tabs rather than several panels: two or three panels side by side leave no room at normal
  widths; a split (two accounts side by side) can be added later as a wider mode if flipping
  between tabs isn't enough.
- Same text rules as the account preview: never logged or kept, `Cache-Control: no-store`, and
  for a saved case's file the viewing is recorded (`content_viewed`, kind `account_messages` or
  the new `chat_messages`, with how many were shown) before any text is returned.
- Remembered across reloads only for saved-case files, in sessionStorage, as ids, view, search
  and the message index: never text. Tabs on local (unsaved) files last while you move around
  the app, not across a reload.

## Known limits
- Every page loaded from a saved case's file is a separate `content_viewed` entry.
- No split view yet. Long files are read whole on each request (the API parses the upload each
  time), which is fine for chat exports of the sizes Ryuzaki accepts.
