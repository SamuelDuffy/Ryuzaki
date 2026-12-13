# Optional 08 — Conversation reconstruction

## First slice

Reconcile two overlapping exports from the same proven conversation within a saved case. Show a partial chronology with observed sources, explicit replies, and unresolved records. Start with one native-ID format and synthetic variants before extending to formats with no stable IDs. Reuse the [foundation](01-foundation.md), [timeline](02-timeline.md), and [relationships](05-relationships.md) evidence refs and coverage states.

1. Use the importer-native message and reply IDs retained by [`RawMessage`](../../packages/core/textstyle_core/ingest/parsers.py) where the namespace is grounded by adapter metadata. Compare payload and timestamp agreement before combining occurrences. Preserve every exhibit ref, and expose conflicts if the same native ID has incompatible contents or timestamps. Keep repeated content without proven IDs as an unresolved possible duplicate. Use explicit examiner decisions with provenance for any manually resolved occurrence.
2. Use trustworthy observed time or known chronology constraints to order records. Expose overlapping intervals, unknown dates, conflicting source ordering, and unresolved reply targets. If a reply target is absent, record the unresolved reference and originating exhibit. Keep absent message text and invented events out of the result.
3. Add reconstruction as a scoped Case View with expandable source occurrences, a filter for conflicts and missing targets, and deterministic export of refs and chronology constraints. Continue to show timeline counts for original observations separately from a reviewed reconstructed sequence.

## Acceptance

Build a held-out synthetic thread set by withholding entire source threads from development and corrupting export copies through truncation, overlap, shuffled rows, missing timestamps, reused ID strings in another namespace, and incompatible records under a shared ID. Freeze corruption parameters and evaluation rules first. Measure duplicate precision and recall, false merges, reply resolution precision, correct ordering among comparable pairs, coverage of unresolved items, and interval containment when ground truth is available. Require zero fabricated events in the reference fixtures and show at least one ambiguous and one conflicting occurrence in a browser test. Keep unresolved evidence visible even when labels or normalized text match.
