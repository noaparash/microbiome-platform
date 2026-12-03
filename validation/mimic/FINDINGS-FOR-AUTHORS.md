# mimic-da 1.0.1: findings for the authors

Found while building the platform's adapter around miMic and checking it against the authors'
own code. In every case miMic was run unchanged (mimic-da 1.0.1, Python 3.13, SciPy, statsmodels
and pandas as in the platform's lock file). Earlier findings will be added here.

## 1. One constant taxon silently empties the leaf test (found 2026-12-03)

If one taxon has the same value in every sample miMic tests, the plain leaf test
(`u_test_without_mimic`) returns **no taxa at all**, with no error or warning.

**Cause.** Three facts together:

1. `scipy.stats.mannwhitneyu` (and `spearmanr`) returns a NaN p-value for a constant taxon.
2. `statsmodels` `multipletests(..., method="fdr_bh")` returns NaN for **every** p-value of a
   family that contains one NaN.
3. Every comparison with NaN is False: `NaN < 0.05` and `NaN >= 0.05` are both False.

In `calculate_all_imgs_tag_corr(mode="leaves")` the corrected leaf p-values are kept only if
`corrected_p_values_r[e] < threshold_p`, so every leaf is dropped. The tree path uses the same
corrections (sister correction, `correct_first`) with the opposite comparisons (`>= threshold_p`,
`> threshold_p`), so there a NaN would keep sisters that should be dropped. We did not see that
happen in the cases below (the tree results equal the reference), but nothing in the code prevents it.

**When it happens in practice.** A taxon can be constant in the tested samples although it is not
constant in the uploaded table:
- some samples have no label, and the taxon occurs only in those samples (preprocessing sees all
  samples, so the taxon is kept, but the test sees only the labelled ones);
- the table was preprocessed elsewhere and uploaded as it is;
- a subset of samples is tested (for example two of three groups).

A taxon that is zero in **every** sample is not a problem: MIPMLP removes it first.

**Reproduce it** with the authors' example data and only their package:
`python validation/mimic/constant_taxon_repro.py tests/data/mimic_example <output folder>`.
It runs `apply_mimic` exactly as `example_use.py` does (preprocess, then `eval="man"`,
`threshold_p=0.05`, `save=True`), with and without the constant column. The reference is the
same data without the column, i.e. "as if the column had never been there".

| Case | | Tree test (`just_mimic.csv`) | Leaf test only (`u_test_without_mimic.csv`) |
|---|---|---|---|
| S3: the example's own preprocessed table, the *Ruminococcus bromii* column made constant | with the column | 64 | **0** |
| | without it | 64 | 50 |
| S2: every 9th sample (counts-table order) without a label; *R. bromii* zero in every labelled sample | with the column | 89 | **0** |
| | without it | 89 | 19 |

**Suggested fix (for the authors to decide).** Skip constant taxa before testing (or drop NaN
p-values before `multipletests` and treat those taxa as not significant).

**What the platform does.** It leaves miMic unchanged and removes constant taxa in its adapter,
before calling miMic (`drop_constant_features` in `src/microplatform/engines/mimic.py`); the removed
names are recorded with the results. `tests/test_mimic_constant.py` checks that the platform's
result then equals the result without the column, exactly (same taxa, p-values and scores).
