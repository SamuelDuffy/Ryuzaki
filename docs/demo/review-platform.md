# Review platform walkthrough (RP01-RP05)

An examiner's walk through one case, start to finish: intake, search, audited views, review,
history and deletion. Everything is synthetic (`tests/fixtures/synthetic_only/`): the
Harbour Dispatch case `harbour_demo` (E1-E6) plus `harbour_mixed` (E7 gate-camera PNG, E8 door-controller
log, E9 an unsupported file, E10 a dispatch chat, and an OCR sidecar for E7). The same flow runs
as `apps/web/e2e/harbour-review-demo.spec.ts`, which reads every search term, span and time
from the fixture files. With `WAVE3_GALLERY=<folder>` it saves one screenshot per step.

## Run it

```bash
# terminal 1: a local API with a scratch case directory
TEXTSTYLE_CASES_DIR=/tmp/harbour-review-cases uv run uvicorn textstyle_api.main:app
# terminal 2: E1-E10 in one go (the demo below adds E7-E10 by hand instead)
uv run python scripts/seed_demo_case.py --mixed
```

Open `/case/<case_id>` in the web app. To follow the demo from step 1, seed without `--mixed`.

## Steps

1. **Intake.** In Evidence choose "Add an exhibit" and pick the gate-camera PNG and
   `contacts-truncated.json` together. One row per file shows its type, the first 12 characters of
   its SHA-256, its state and the reason. The image is "added as E7". The truncated file is
   "failed: invalid JSON" with Retry and Add unread; it never becomes an exhibit. Then add the unsupported
   file and the chat: "added as E9" and "added as E10". (The door log, E8, carries a device
   declaration and is added through the API; the queue has no declaration form yet.) Approve the OCR
   sidecar for E7 from the image's derivative route. The manifest lists every exhibit with
   its digest.
2. **Search.** In the header box type the phrase from the fixture (a quoted three-word phrase).
   The Evidence table shows exactly the hits in three places: a chat message (E10), a note field of
   a door record (E8) and the OCR text of the image (E7). The facets count the hits by
   source: original text, original field, OCR derivative. The breadcrumb reads "3 matches in 3 items".
   The URL holds only an opaque search id, never the words.
3. **Open the chat hit.** "Show matches in context" opens the message through the audited view: the
   matched words are marked, and the opening is written to the case history first.
4. **Open the image hit.** The detail says the match is in an OCR derivative, not the original pixels,
   names the OCR engine, and lists the matched word numbers. "Show image" draws the matched words' region
   over the unchanged image.
5. **Open the door record.** The detail shows the matched field and the device time exactly as the
   device wrote it, labelled "device time as written, not placed on the UTC clock".
6. **Pivot to Timeline.** Untick the exhibits without hits, then open the Timeline tab: the same exhibit
   scope is in the URL and the tab says the search applies to Evidence. Back returns to the same
   Evidence view, with the search, the scope and the results.
7. **Review.** Click the first row and Shift-click the last: "3 selected". Reviewed marks all three
   ("3 of 3 marked reviewed"), Bookmark keeps each with its breadcrumb ("Found by search, result N").
   On the image's detail, choose "This region", give a rectangle and add a note; the note shows the
   region on a plan of the image.
8. **Reload.** The address holds the exhibits, the search id and the operation id. After a reload the
   box shows the query again, the same three results, the selection ("Reopened the selection of an
   earlier review"), the Reviewed marks, the bookmark and the note.
9. **Case history.** In the saved-case bar (Workspace) open "Case history": the intake batches and
   the failed file (by id and code, never a file name), the audited views, "Searched the case (query
   <12-character hash>, 19 characters): 3 matches", "Marked reviewed: 3 of 3 items", "Bookmarked" and "Added a review note".
   None of the words searched for, no note text and no file name appear.
10. **Delete.** "Delete case" then "Delete for good": the case directory goes, including the search
    index (`index/search.sqlite`) and the review database (`review/review.sqlite`).
    The case, its search routes and its review routes answer 404.

## What this shows and does not show

It shows that every number on screen (hit counts, sizes, digests) comes from the case's own files
and that nothing the examiner typed or found is kept outside the case. OCR text is a derivative the
examiner approved; it is never the original. The demo makes no claim about authorship.
