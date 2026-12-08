# mimic-da 1.0.1: findings for the authors

Found while building the platform's adapter around miMic and checking it against the authors'
own code. Every full miMic run was made with the package unchanged (mimic-da 1.0.1, Python 3.13,
SciPy 1.18.1, statsmodels and pandas as in the platform's lock file). mimic-da does not require a
particular SciPy version, and what a constant taxon does depends on it. Further findings will be
added here.

## 1. One constant taxon silently empties the leaf test (found 2026-12-03)

If one taxon has the same value in every sample miMic tests, the plain leaf test
(`u_test_without_mimic`) returns **no taxa at all**, with no error or warning.

**Cause.** Three facts together:

1. `scipy.stats.mannwhitneyu` (and `spearmanr`) returns a NaN p-value for a constant taxon.
2. `statsmodels` `multipletests(..., method="fdr_bh")` returns NaN for **every** p-value of a
   family that contains one NaN.
3. Every comparison with NaN is False: `NaN < 0.05` and `NaN >= 0.05` are both False.

**SciPy version.** For the Mann-Whitney test this starts with SciPy 1.18.0. In every version we
tested from 1.7.3 to 1.17.1 the same constant taxon gets p = 1.0 from the same call, so no NaN
reaches the correction (1.6.3: see finding 2).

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

**Reproduce it** with the authors' example data and only their package. In a Python 3.13
environment (`pip install mimic-da==1.0.1 scipy==1.18.1 "pandas<3" legacy-cgi six`), run the attached
script on the `example_data` folder of the miMic repository:
`python constant_taxon_repro.py <miMic repository>/example_data <new output folder>`.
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

## 2. A Mann-Whitney test that raises is counted as the most significant result (found 2026-12-07)

In `calc_unique_corr` (`eval="man"`) a bare `except:` sets `p = 0` when `mannwhitneyu` raises, for
any reason:

```python
try:
    scc, p = mannwhitneyu(otu0, otu1)
except:
    scc, p = 0, 0
scc = U1 - (len(otu0) * len(otu1)) / 2 + 0.5   # scc is overwritten, so only p = 0 remains
```

Both the tree test and the leaf test use this function. A p of 0 does not stop the tree descent
(`p >= threshold_p` is False) and stays 0 after the FDR correction, with no message.

**When it raises, for a taxon with the same value in every sample** (this call and its `except`
branch, run on their own):

| SciPy | Result of the call above |
|---|---|
| 1.6.3 | `ValueError: All numbers are identical in mannwhitneyu`, so **p = 0** |
| 1.7.3, 1.9.3, 1.11.4, 1.13.1, 1.14.1, 1.15.3, 1.16.3, 1.17.1 | p = 1.0 |
| 1.18.0, 1.18.1 | p = NaN (finding 1) |

So with SciPy 1.6.3 a taxon that never changes would look like the strongest result. We checked the
call, not a full miMic run on that version. mimic-da does not require a particular SciPy version.
With SciPy 1.18.1, non-numeric values also raise (and give p = 0).

**Suggested fix (for the authors to decide).** Catch only the expected error, give that taxon p = 1
(or NaN, handled as in finding 1) and print a warning.
