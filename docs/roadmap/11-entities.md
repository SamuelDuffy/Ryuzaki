# Optional 11 — Case-local entities

## First slice

Highlight candidate mentions in a selected case and let an examiner explicitly link or correct them. Begin with deterministic structured mentions such as email addresses and a small set of synthetic annotated examples. Keep extraction offline and case-bound. Treat names and account handles as mention strings with provenance. People and account ownership remain examiner assertions.

1. Reuse `MessageRef`, `EvidenceScope`, view digests, and half-open Unicode code-point offsets from [foundation](01-foundation.md). Record candidate type, source view, extractor version, and selection scope. Keep extracted values on the restricted case display path. Use plain text, avoid sending message text to external services, and mark a span unresolved when the current view no longer matches.
2. Add a list and evidence highlighter to the existing saved Case View. Allow confirm, retype, adjust span, dismiss, link, and unlink. Store user corrections separately from the extractor result with their source references and review history. Use explicit examiner-reviewed links only. Shared labels and fuzzy string similarity do not create identity links. Integrate reviewed links into a graph only with their assertion type and corresponding audit trail.
3. Apply evidence expiry and deletion to derived mentions, review links, and indexes. Default exports should include selected refs and method provenance without copied text. Require an explicit authorized selection before exporting sensitive values. Keep extraction and review local to each case.

## Acceptance

Freeze a held-out synthetic annotation set with repeated names for different people, identical handles in unrelated namespaces, Unicode combining characters and emoji, malformed identifiers, and quoted references. Measure exact-span precision and recall, type accuracy, and false merges for reviewed links with a stated denominator. Report counts and uncertainty where sample size permits. Test source selection, Unicode highlighting, corrections and undo, reopening, isolation across cases, and deletion of ref-dependent entities. Add more entity categories only where their span quality and reviewer workload have been measured.
