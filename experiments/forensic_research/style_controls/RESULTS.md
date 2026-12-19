# Style change under synthetic nuisance controls

Neither prespecified feature variant met the pilot gate of reducing nuisance alerts while losing at most 10 percentage points of abrupt-switch sensitivity at both lengths. The reduced scanner lost 8 points at 32 windows and 12 at 64. The nuisance contrast lost 16 and 41 points. Calibration used 200 independent stable histories per length and view. Each cell below contains 100 matched evaluation histories.

| Scenario | 32 full | 32 reduced | 32 contrast | 64 full | 64 reduced | 64 contrast |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Abrupt writer switch | 85 | 77 | 69 | 82 | 70 | 41 |
| Writer switch aligned with register | 46 | 40 | 7 | 27 | 23 | 6 |
| Same-writer stable or schedule, each | 9 | 9 | 7 | 8 | 9 | 6 |
| Same-writer topic | 17 | 9 | 7 | 13 | 9 | 6 |
| Same-writer register | 46 | 40 | 7 | 27 | 23 | 6 |
| Same-writer formatting | 40 | 9 | 7 | 24 | 9 | 6 |
| Same-writer asymmetric register | 26 | 42 | 7 | 16 | 24 | 7 |

For primary switches at 32 windows, the full, reduced and contrast scanners gave localized results within two windows on 84, 75 and 64 histories, with one, one and three detected-but-unlocalized cases. At 64 windows, the corresponding within-two counts were 80, 69 and 39, with one detected-but-unlocalized case each. At length 64, the reduced scanner lost 14 full-scanner flags and gained two. The contrast lost 42 and gained one. Per-cell Wilson intervals, paired counts and cutoffs are in [results.json](results.json).

The synthetic projection knew the nuisance geometry in advance. It reduced alerts from the modeled confounds, while the simple reduction increased false alerts for an asymmetric register shift. The register-aligned writer switch is observationally identical to the modeled register change. Suppressing the latter also suppresses the former, so the results support recording contextual evidence and evaluating sensitivity by shift geometry before any real-source use. The experiment uses normalized simulated features and makes no production performance claim.

```bash
.venv/bin/python -m experiments.forensic_research.style_controls.control
.venv/bin/python -m pytest -q experiments/forensic_research/style_controls
.venv/bin/ruff check experiments/forensic_research/style_controls
.venv/bin/ruff format --check experiments/forensic_research/style_controls
```
