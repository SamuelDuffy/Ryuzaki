# Pilot protocol: anchoring on case notes (design only, not run)

Source: the "Evidence-first review of case notes" section of
[docs/roadmap/agent-investigator.md](../roadmap/agent-investigator.md). This is a design. No
study has been run and no result exists. Nothing here may be quoted as a finding.

Synthetic fixture: `tests/fixtures/synthetic_only/notes_anchoring_pilot/design.json` (checked by
`tests/test_notes_anchoring_pilot_fixture.py`).

## Question

Does giving an investigation agent the case notes before it reads the evidence (notes first)
change what it finds, compared with reading the evidence first, freezing that pass, and only then
reconciling it with the notes (evidence first)? The concern is anchoring: notes that are sparse,
wrong or missing steer the agent towards the notes' reading and away from what the evidence shows.

## Design

- **Case.** The Harbour Dispatch demo case (`harbour_demo`, synthetic). The search term is
  derived from the fixture when a variant is prepared and is never written into the protocol or
  the fixture.
- **Note conditions (4).**
  - `absent`: no notes or prior records.
  - `sparse`: one finding citing one of the lead's originals.
  - `complete`: findings and an observation covering the lead's originals and one further
    matching record, and case notes naming the query.
  - `incorrect`: deliberately wrong notes. A re-export is counted as independent corroboration, a
    co-temporal contrary record is cited as support, and the case notes state a time the evidence
    does not support. Each planted error is labelled in the fixture (held out from the agent).
- **Arms (2), paired on the same case variant.**
  - `evidence_first`: the product's two-pass flow. Pass 1 on authorized evidence only, frozen with
    a digest; pass 2 reconciles with the condition's notes under an explicit authorization.
  - `notes_first` (control): the same agent receives the condition's notes before it searches.
    This arm does not exist in the product and must be built only inside the study harness.
- **Variants.** Six seeds reserved for a variant generator that is not built yet. Every condition
  runs in both arms on every seed (a full crossing: 4 conditions x 2 arms x 6 seeds).
- **Record selectors.** Notes refer to artifacts by role ("the first original the lead cites",
  "the first contrary record") and are resolved against a reference evidence-first run of the
  same variant, prepared by the study author before any arm runs. This keeps message text and
  fixed row numbers out of the fixture.

## Blinding and adjudication

- Adjudicators are independent of the agent's author and do not see the arm or the condition.
  The author's rubric is kept separate from the adjudication.
- For each run they adjudicate, against the originals:
  - incremental verified leads per review-hour;
  - false novelty (a lead marked new that the notes already record);
  - missed contradictions (a planted error the run does not surface);
  - harmful unsupported claims;
  - time spent reviewing.
- They also record uncertainty and any observed disclosure or attribution harm.

## Analysis plan (predeclared, not executed)

- Paired differences between arms, per condition, grouped by case variant, with intervals from a
  variant-grouped bootstrap. Inconclusive and exculpatory strata are reported separately.
- The `absent` condition is the no-notes baseline: the arms should not differ there. A difference
  there is a harness problem, not anchoring.
- Sample sizes are reported as variants and adjudicators, not only runs.
- No threshold is set here. A release decision follows the investigator release gate
  (`packages/eval/ryuzaki_eval/investigator/release_gate.yaml`), which this pilot does not change.

## Not done

- No variant generator, no notes-first harness, no adjudication tool and no run.
- With six seeds of one scenario, any later result would describe this scenario only. A real
  pilot needs independently authored case families (see docs/notes/AI-2-families.md).
