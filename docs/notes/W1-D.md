# W1-D: Text baselines + encoder adapters

## What was built
- `textstyle_core.scoring.CharNgramTfidf`: char / char_wb TF-IDF, n-gram range
  configurable (default 2-5), `lowercase=False`, sublinear tf, L2 norm. `fit()`
  accepts only messages with `split == "train"` (anything else raises), one
  document per author by default. `score()` before fit raises `NotFittedError`.
  `vocab_hash` = SHA256 of the analyzer, n-gram range, ordered vocabulary and IDF.
  The score is the cosine of the corpus-level vectors, reported as
  `uncalibrated_similarity`; `raw_score=None` when one side has no in-vocab n-grams.
  `version` embeds the first 16 hex chars of the vocab hash.
- `textstyle_core.encoders.MockEncoder`: deterministic signed feature hashing of
  char trigrams (blake2b keyed by seed). For tests only, not a style model.
- `textstyle_core.encoders.pooling`: `mean_pool`, `median_pool`, `cosine`
  (None for zero vectors), `cosine_matrix` (window-to-window).
- `textstyle_core.scoring.EmbeddingCosineScorer(encoder, windower, pooling)`:
  window -> encode -> mean/median pool -> cosine; `window_similarities()` returns
  the window-to-window matrix. Windowing is injected because W1-B owns it.
- `LuarEncoder` and `StarEncoder`: lazy torch/transformers import, CPU by
  default, `torch.inference_mode()`, revision-pinned snapshots in `data/hf_cache/`.

## Pinned models
| Model | Revision | Weights SHA256 |
|---|---|---|
| rrivera1849/LUAR-MUD | f1db50251805ed69b43cf4f72ea2f0e231f36a1c | model.safetensors 443939bb2df7a31f73890e6013ae20021e1fffed47f6142fe813257e6501e63b |
| AIDA-UPM/star | e2a08d0b3cf2dc78548e131045faec351ac46b33 | pytorch_model.bin 5fa20a4f7f3117ca90d8e91bb439053a15ae46a99d1b500483244cc176ca36e8 (not downloaded) |

### LUAR-MUD remote-code files (read in full; NOT executed)
| File | SHA256 |
|---|---|
| model.py | 02a9778526e9119c4a083e0f440c419cf793f2cffa97b0041e556b9488a259fd |
| config.py | 3488d731d381aeef5b61e8590d67b9cfbcabd59413bfc8d8cb18b3480146ed84 |

- `config.py`: a `PretrainedConfig` subclass that stores five fields. It has no I/O.
- `model.py`: imports torch, einops and transformers, plus an unused `import os`.
  `create_transformer` builds the RoBERTa backbone with
  `AutoModel.from_config(...)` from the `backbone_config` embedded in config.json,
  so it downloads nothing. The forward pass does masked mean pooling per document,
  then self-attention across the episode's documents, max over the episode, then
  `Linear(768, 512)`. An optional memory-efficient attention path is disabled in
  config.json. The file has no network, filesystem, subprocess, eval/exec or
  pickle use. It needs `einops`, which is not in our `models` extra.

Other LUAR-MUD files (data only):
config.json 313ac767aa05043e5c7ad1eea0cb1d102e3e82a646eae14821817113ec5300a6,
backbone/config.json 0092633f7fd10d17a99996ef21d4fb0cd8640cf047a38c5f79d7cf0eb1957453,
tokenizer_config.json 4008a762b09edcbdd9b7583372e806ae65bf640ea419e34a6ba2b770e0e91a6b,
tokenizer.json 7b62d797c95d1563d3467f48daad0eca3e150f2d587e7e687b557c9ef1b25473,
vocab.json ed19656ea1707df69134c4af35c8ceda2cc9860bf2c3495026153a133670ab5e,
merges.txt 1ce1664773c50f3e0cc8842619a93edc4624525b728b188a9e0be33b7726adc5,
special_tokens_map.json 8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835,
README.md 71fb2029b521e899aba6e09b9f5b10a31ffdc789ff2798d99f045de54f84c48d.

AIDA-UPM/star has no remote code. Its files:
config.json c779cc2d31161c6f2c24e234c7a47014791da3b77449939a10c6a455c9b81ad6,
tokenizer_config.json f64a0b9cc0e15d4c5db67d76c8bdd6bfa414c68a4f355e90116b109fe0bde972,
tokenizer.json 1649e42e2e4cc707159be564b62216cd3c21a0225fad65b04bed94477dd79083,
special_tokens_map.json 06e405a36dfe4b9604f484f6a1e619af1a7f7d09e34a8555eb0b77b66318067f,
vocab.json / merges.txt are identical to LUAR's (standard RoBERTa BPE),
README.md 3461a6150831d8fbdef80675d0c50b37c95ceeae266927f739c530d7dc068f05.

## Decisions
- **LUAR without trust_remote_code.** `LuarEncoder` is a native port of
  `model.py`'s standard-attention forward pass. It uses a stock
  `transformers.RobertaModel` plus `nn.Linear`, and loads `model.safetensors`
  with `load_state_dict(strict=True)`. The snapshot allow-list never fetches
  `model.py` or `config.py`. A static check compared a randomly initialised
  RobertaModel from `backbone_config` with the safetensors header: all keys and
  shapes match, and `linear` is [512, 768] / [512]. That check loaded no weights,
  ran no inference and executed no remote code.
- **Episode shape.** One window is one LUAR episode, and each message is one
  document. Input shape is (B, E, L). LUAR has no episode padding mask, so windows
  are grouped by message count (`plan_episode_batches`). Documents are truncated
  and padded to 32 tokens, LUAR's training default.
- **STAR pooling.** The model card specifies `pooler_output` (dense + tanh on
  `<s>`) from a plain RobertaModel with the roberta-large tokenizer. It is not
  sentence-transformers mean pooling and is not normalised. The authors' training
  repo also defines a mean-pool + linear-head variant, so the card was followed.
  `StarEncoder` fails loudly if any pooler weight is missing, which would mean it
  was randomly initialised. A window is the messages joined with "\n" and
  truncated to 512 tokens. This is our convention: STAR was trained on single posts.
- STAR weights exist only as a pickle (`pytorch_model.bin`). transformers loads it
  with `torch.load(weights_only=True)`, but loading it still needs user approval.

## Human gate (pending)
No real model has been run. Before the first run, the user must approve:
- running the native LUAR port on the pinned weights:
  `uv run pytest -m slow tests/w1_d_encoders`;
- downloading and loading the STAR pickle weights.

## Known limits
- The char n-gram score is corpus-level, so `n_windows=0` in its ComponentScore.
- `CharNgramTfidf.fit` requires `Message.split == "train"`. Callers that track
  splits elsewhere must stamp messages first.
- sklearn is untyped. A narrow `# type: ignore[import-untyped]` is used because
  the root mypy config is owned elsewhere.
- Install the extras with `uv sync --all-packages --all-extras`. Plain
  `uv sync --all-extras` at the workspace root does not install textstyle-core's
  `models` extra.

## Gate outcome (2026-11-23)
- The user approved both models. LUAR ran through the native port; no remote code was executed.
  STAR's `pytorch_model.bin` was downloaded, its SHA256 matched
  `5fa20a4f7f3117ca90d8e91bb439053a15ae46a99d1b500483244cc176ca36e8`, and it was
  loaded with `weights_only=True`.
- Slow tests pass on CPU: `test_luar_real_model_shape_dtype_determinism` and the
  orchestrator-added `test_star_real_model_shape_dtype_determinism` (shape,
  float32, finite, batching-invariant).
- Installing the model extra takes `uv sync --all-packages --all-extras`.

## STAR pooling correction (2026-11-23)
- `pooler_output` (the model card's suggestion) was a random, untrained projection: the
  checkpoint's pooler is an HF random init (weight std 0.01997, bias all zeros), and
  roberta-large ships no pooler.
- The adapter now uses a masked mean of `last_hidden_state` (the authors' training-code
  pooling, minus the unexported Linear head) and joins messages with `"\n\n\n"`.
- The encoder name is now `star+masked-mean-v1`, so any embedding cache keyed on name +
  revision invalidates.
- Details: docs/references/star.md.

## LUAR episode cap (2026-11-23)
- LUAR was trained on 1–16 documents per episode and tested at 16 (luar.md). Windows with
  more than 16 messages are now split into ceil(n/16) balanced contiguous sub-episodes. Each
  is encoded, and the window embedding is the mean of the L2-normalised sub-episode embeddings.
- The encoder name is now `luar-mud+split16-meannorm-v1`.
- Tests:
  - `test_split_episode_balanced_and_capped` (fast)
  - `test_luar_long_window_equals_mean_of_sub_episodes` (slow; the 40-message window equals
    the mean of its 14/13/13 parts encoded separately)
