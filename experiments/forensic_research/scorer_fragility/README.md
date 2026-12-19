# Production scorer removal smoke

Two committed synthetic Harbour pairs ran through the real API LUAR pipeline with the local model-card bundle profile-luar-1668bbdc and cached pinned weights. The output records bundle and fixture SHA-256 digests. The known side retained 70 eligible messages. Each questioned side contributed 40 messages at baseline. Prefix, suffix and evenly spaced removal arms retained 25, 20, 10, 5 or 4 messages in source order, with the forum register declared to exercise the same pipeline under each arm.

| Synthetic truth | Full 40 log10 LR | Retain 25 | Retain 20 | Retain ≤10 |
| --- | ---: | --- | --- | --- |
| Same writer | +3.105 | Withheld on all arms | Withheld on all arms | Withheld on all arms |
| Different writer | −6.899 | −6.451 to −5.839 | −5.607 to −5.264 | Withheld on all arms |

All 32 comparisons returned INCONCLUSIVE. The eight comparisons returning numeric LRs reported missing coverage metadata. The remaining 24 reported insufficient input. The contrast between frequency of score availability on the two example pairs captures pipeline behavior under this particular synthetic geometry. The two pairs share a known side and supply no population error rate, validated coverage or operational decision threshold. Runtime emitted a Transformers checkpoint/model-type warning and completed scoring with the pinned encoder.

```sh
HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 OMP_NUM_THREADS=4 \
  .venv/bin/python -m experiments.forensic_research.scorer_fragility.run
.venv/bin/python -m pytest -q experiments/forensic_research/scorer_fragility/test_run.py
```

[Aggregate results and bundle provenance](results.json)
