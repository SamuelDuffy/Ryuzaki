# Robustness pilots

The synthetic copy fixture crossed the diagnostic cutoff after deleting eight copied records. Similarity fell from 0.80 to 0.00. Length-matched random deletion moved similarity by 0.228 on average and crossed the cutoff in 9 of 32 draws. The same-author synthetic comparison stayed at 1.0 across perturbations. The accommodation fixture produced partner-minus-nonpartner contrasts of +1.25 for injected uptake, −0.50 for nonpartner drift, and 0.00 after excluding quoted repeats. The uptake case crossed the arbitrary different-writer false support cutoff. These fixtures check mechanisms under deliberately exaggerated conditions.

The public pilot parsed 391,294 posts and admitted 327,230 across 122,203 threads. Among 530 author-disjoint, same-thread quartets, the mean partner-minus-control change was +0.00175 with a two-sided sign-flip tail of 0.492. Removing length gave +0.00106 (0.562). Exclamation alone gave 0.00000 (1.000). These comparisons gave no clear evidence of immediate movement toward the parent relative to the matched nonpartner in this sample. The sign-flip tails depend on exchangeability of the matched reference labels. Third-party and parent posts can differ in recency and content despite the matching constraints.

Zero dyads passed the public exact-copy fragility design. Aggregate shifts in the secondary public pilot use a fixed four-message questioned side from two threads and a separate known-side thread.

| Public comparison | Pairs | Influence removal | Length-matched control | Whole-thread removals | Length-matched controls |
| --- | ---: | ---: | ---: | ---: | ---: |
| Same account | 100 | 0.01804 | 0.02462 | 0.02219–0.02272 | 0.02149–0.02243 |
| Different accounts | 100 | 0.01941 | 0.02775 | 0.02551–0.02688 | 0.02450–0.02464 |

The ranges show the two whole-thread deletion results separately. Exclamation alone changed the influence comparison to 0.020 versus 0.015 for same accounts and 0.030 versus 0.015 for different accounts. The strongest individual deletions can move the score in opposite directions and partly cancel as a set. These are descriptive pilot effects on registry-feature similarity. Account labels serve as reference labels, with no independent confirmation of human authorship. The study supplies no production calibration, population error rate, or causal evidence. Public copy sensitivity still needs a source with enough independently supported repeat passages. The public accommodation matching uses a common thread as a proxy for related topic and punctuation-line exclusion as a proxy for labeled quotation, with possible residual topic or quotation effects.

## Reproduce

Run from the repository root. The public asset is the Cornell Wikipedia Talk Pages Corpus by Danescu-Niculescu-Mizil, Lee, Pang and Kleinberg (WWW 2012), licensed CC BY-SA 4.0. The archive used has SHA-256 `9995d3b885338e9332496193a0b7b01453174c2d6008ec88634ad7cb884f8f41`. [Corpus documentation](https://convokit.cornell.edu/documentation/wiki.html)

```bash
curl -fL -o /private/tmp/ryuzaki-wiki-corpus.zip https://zissou.infosci.cornell.edu/convokit/datasets/wiki-corpus/wiki-corpus.zip
.venv/bin/python experiments/forensic_research/robustness/diagnostic.py
.venv/bin/python experiments/forensic_research/robustness/public_pilot.py /private/tmp/ryuzaki-wiki-corpus.zip
.venv/bin/python experiments/forensic_research/robustness/secondary.py /private/tmp/ryuzaki-wiki-corpus.zip
.venv/bin/python -m pytest -q experiments/forensic_research/robustness
.venv/bin/ruff check experiments/forensic_research/robustness
.venv/bin/ruff format --check experiments/forensic_research/robustness
```
