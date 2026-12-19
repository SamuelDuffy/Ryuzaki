# Adjacent-sentence boundary pilot

The model reached exact boundary F1 **.3403** on 32,430 transitions in 2,568 held-out PAN 2025 training documents. The all-boundary comparator reached .3307. On the hard slice, the comparator led .2955 to .2789.

| Slice | Transitions | Model F1 | All-boundary F1 | Model accuracy | All-boundary accuracy | No-boundary accuracy |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Pooled | 32,430 | .3403 | .3307 | .2956 | .1981 | .8019 |
| Easy | 10,060 | .3705 | .3469 | .2882 | .2098 | .7902 |
| Medium | 12,266 | .3655 | .3456 | .3520 | .2089 | .7911 |
| Hard | 10,104 | .2789 | .2955 | .2344 | .1734 | .8266 |

The no-boundary comparator scored zero F1 on each slice. The F1-tuned logistic rule predicted many positives, as reflected in its low accuracy relative to the no-boundary rule. Fit and threshold selection used 7,481 and 2,544 separate documents. One alignment failure and six short documents were excluded. Writer overlap and original source overlap are unknown. This pilot measures held-out sentence classification within a benchmark training release. Paragraph and chat inference are outside that evidence.

From the repository root, with the public PAN 2025 v4 archive available locally:

```sh
OPENBLAS_NUM_THREADS=1 .venv/bin/python -m experiments.forensic_research.pan_next.run /private/tmp/ryuzaki-pan25.zip
.venv/bin/python -m pytest -q experiments/forensic_research/pan_next/test_run.py
.venv/bin/ruff check experiments/forensic_research/pan_next
.venv/bin/ruff format --check experiments/forensic_research/pan_next
```

The fixed feature set, split and selection rule are in [the frozen protocol](PROTOCOL.md). Counts, cutoff and archive checksum are in [the aggregate results](results.json).
