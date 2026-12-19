# Harbour Dispatch demonstration case

A synthetic, four-week case that exercises every implemented case module together. Every
account, message and file is invented (`tests/fixtures/synthetic_only/harbour_demo/`, made by
`scripts/make_harbour_demo.py`). It is separate from the pinned `harbour_dispatch` fixture.

## Run it locally

```bash
# terminal 1: the API with a scratch case directory (case routes need no model or dataset)
TEXTSTYLE_CASES_DIR=/tmp/harbour-demo-cases uv run uvicorn textstyle_api.main:app
# terminal 2: create the case through the API; prints the case id
uv run python scripts/seed_demo_case.py            # --api http://127.0.0.1:8000 by default
```

Browse the API at `http://127.0.0.1:8000/docs`, or call it with `curl`. The web app
(`cd apps/web && NEXT_PUBLIC_API_BASE_URL=http://localhost:8000 npm run dev`) opens a case at
`/case/<case_id>`, with one tab per module below. The same data and ground truth drive
`tests/w1_g_api/test_harbour_demo.py` (API) and `apps/web/e2e/case-integration.spec.ts` (web).

## What is in the case

| Exhibit | Format | Shows |
|---|---|---|
| E1 | Discord JSON, group channel | 4 accounts over four weeks, explicit offsets across the US spring-forward (2026-03-08), replies: 44 resolved, 1 ambiguous (two messages share a native id), 1 with a parent not in the export; 2 zoneless, 2 missing, 1 unreadable time |
| E2 | Telegram JSON, direct chat | 2 accounts, zoneless times (assumed), 20 native replies |
| E3 | mbox email | 14 messages from 3 senders, offsets across UK summer time (2026-03-29), one without a Date, In-Reply-To resolved and missing |
| E4 | WhatsApp text | 2 accounts, zoneless times, no reply ids, no conversation kind |
| E5 | CSV with the approved mapping | explicit, assumed, missing and unreadable times, a media placeholder |
| E6 | Discord JSON, group channel | 194 `dispatch-lead` messages with a planted style shift (windows 0-14 vs 15-23), America/New_York offsets over the DST change |

Three invented passages (P1-P3) are posted exactly or lightly edited in three or four
exhibits by different accounts; `expected.json` lists where, and the Reuse module finds every
place (step 7).

## Walkthrough (API paths are under `/v1/cases/{id}`)

1. **Evidence events** `GET /evidence/events`: 473 metadata rows, no text. Filter by
   `file_id`, see timestamp status (explicit, assumed, unknown with a reason), reply status
   and the media rows excluded from scoring. `POST /evidence/message-view` is the only way to
   read one message, and it is recorded.
2. **Timeline** `GET /timeline?granularity=day&tz=America/New_York`: daily buckets; the day of
   2026-03-08 is 23 hours long. `GET /timeline/records` lists the records behind a bucket and
   the undated ones. Assumed times count only with `include_assumed=true`.
3. **Heatmap** `GET /timeline/heatmap?file_id=E1&tz=America/New_York`: weekday by local hour.
   Filter one `account_ref`: the desk skews to the morning, the watch to the evening.
4. **Event windows** `GET /timeline/event?event=2026-03-08T07:00:00+00:00&duration_seconds=604800`:
   counts one week before and after the clock change. The event is an annotation, not a cause.
5. **Latency** `GET /timeline/latency`: E6 is measured, E1 is withheld (its undated rows),
   E2 is withheld until `include_assumed=true`. Change of speaker in a group is not a reply.
6. **Communications** `GET /communications?focus=<account_ref>&edge_type=direct&edge_type=reply&edge_type=co_post`
   with `/communications/accounts` to pick a focus, `/edges` for the table and
   `/edges/{edge_id}/records` for the evidence. E1 `harbour-desk` has reply and co-posting
   edges to the three other accounts; E2 `pilot-line` has direct edges; E4 and E5 report why
   nothing is inferred.
7. **Reuse** `GET /reuse` (algorithmic candidate): verified exact and near-copy pairs with
   UTF-16 spans and no text. P1 is E1 row 119, E3 row 4 and E5 row 6; the edited copies of P2 and
   P3 pair with their originals as near copies. Filter `account_ref` to a passage's accounts to
   stay under the 500-pair list cap (the demo's stock phrases repeat often).
8. **Style change** `GET /style-change?account_ref=<dispatch-lead>&start=...&reference_end=...&end=...`
   (values in `expected.json`, `stream`): a scan of 24 windows localizes a region around the
   planted boundary.
9. **Export** `POST /exports` with `coverage`, `timeline` and `message` items: canonical JSON
   without message text, recorded in `GET /history`.

## Experimental, and what not to conclude

- **Style change is exploratory.** `claim_enabled` is false and the outcome is `abstain`
  (`null_not_calibrated`): the localized region is a candidate to look at, not a finding.
- Timeline, heatmap, event windows and latency are descriptive counts of parsed records.
  Assumed (zoneless) times are read as UTC and are excluded unless the examiner opts in.
- Communications edges are observed facts of these exhibits only, not relationships between
  real people. Unsupported formats say so instead of guessing.
- No similarity, probability or authorship result is produced by this demo.
