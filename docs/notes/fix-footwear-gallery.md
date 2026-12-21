# Fix: footwear gallery note save race

**Symptom.** `e2e/case-footwear.spec.ts` intermittently failed at
`expect(gallery).toContainText("Gallery note saved")` (PR #113, PR #117).

**Cause.** `GalleryPanel` is keyed by `payload.gallery.declared_seq`. A save set the
confirmation in the panel's own state, then refetched the footwear review; the refetch returns
a new `declared_seq`, the key changes, and React remounts the panel with an empty message. The
confirmation was only visible while the refetch was in flight, so the test passed only when
Playwright polled inside that window. There is no API, revision or 409 problem: the save
succeeds every time.

**Fix.** The confirmation now lives in `FootwearTool` (the parent) and is passed into the panel,
so the remount keeps it; a failed save clears it. The key stays, so the form fields still reset
from the saved note.

**Regression.** The spec now waits until the refetched payload has rendered
("Declared. Saving again replaces the note.") before asserting the confirmation. Against the
old code it failed 3 of 3; with the fix `--repeat-each=20 --workers=3` passed 20 of 20.

**Limits.** On a heavily loaded machine the live API can take longer than Playwright's 180 s
`webServer` timeout to fit the smoke profile; that is separate from this bug and not changed here.
