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

## 3. MIPMLP's sub-PCA turns identical rows into slightly different ones, and miMic's tests rank the difference (found 2026-12-08)

When a group of taxa is absent from every sample that miMic tests, the rows that go into MIPMLP's
sub-PCA for that group are identical (all zero, so identical after the log). The feature that comes
out is not: its values differ in the last digits. miMic then sees a feature that is not constant,
and its rank-based tests (`mannwhitneyu`, `spearmanr`) rank the rounding noise as if it were data.

**What we measured** (MIPMLP 1.2.19, scikit-learn 1.9.1, the miMic example data):

- Every 9th sample was given no label, and one phylum (or class, order, family, genus) was set to zero in
  every labelled sample. The unlabelled samples still contain it, so preprocessing keeps it, but it is
  absent from every sample miMic tests. We built 618 such cases (each taxon at each level from phylum to
  species, for the unlabelled-samples situation and for a pair of groups of a three-group split). In 14
  of them the feature carried noise: 2 to 19 distinct values, largest minus smallest between 4e-16 and
  4.7e-14 on values of magnitude 0.3 to 5.3 (at most 2.6e-15 of the feature's largest absolute value).
  None at species level, where a group is mostly a single column.
- The rows that went in were identical in all 14 (one distinct row). With `taxnomy_group="mean"` the same
  groups come out exact (one distinct value).
- The noise comes from `PCA.fit_transform` in `SubPCAByTaxonomy.fit`. In a stand-alone test with
  scikit-learn's PCA on identical rows, the `full` and `randomized` solvers returned differing rows, while
  `covariance_eigh` (chosen when there are many more samples than columns, and for a single column)
  returned identical ones.
- The pattern depends on the number of threads: for the Firmicutes case below, 19 distinct values with 1
  thread and 18 with 16. The size of the noise did not change.

**What it does in miMic.** For the 14 cases we ran miMic (tree test and leaf test, Mann-Whitney) on the
processed table as it is, and on the same table without the noisy feature, 20 runs in all (the cases for a
pair of groups were run with the example's real labels and with random labels). In 6 of the 20 the group
that is absent from every tested sample was **among the taxa found**, with p-values of the order of 0.001
to 0.03; without the feature it is not found. In one run the a-priori test changed from not significant to
significant when the feature was removed (the tree test then found 6 taxa instead of 0). In 7 runs the taxa
found were the same, and the p-values of the taxa kept changed by 2% to 14%, because the images and the
number of tests differ. In the 6 runs with random labels nothing was found either way (or miMic stopped with
the same message in both).

**Reproduce it** with only the authors' packages (MIPMLP, mimic-da) and their example data. In a Python 3.13
environment (`pip install mimic-da==1.0.1 "pandas<3" legacy-cgi six`), run the attached script on the
`example_data` folder of the miMic repository:
`python near_constant_repro.py <miMic repository>/example_data <new output folder>`.
It sets the phylum Firmicutes to zero in every labelled sample, preprocesses at phylum level, prints the
distinct values of the feature, and runs `apply_mimic` (`eval="man"`, `threshold_p=0.05`, `save=True`) with
and without it. On our machine: 18 or 19 distinct values (16 or 1 thread), a spread of 4.7e-14; miMic's tree
test finds 11 taxa with the feature, including Firmicutes, and 10 without it.

**Suggested fix (for the authors to decide).** Either in MIPMLP: compute a group's components in a way that
gives identical rows identical values (we did not test which, for example `transform` instead of
`fit_transform`), or pass the group on unchanged when it is constant in the fitted samples; or in miMic: skip
a taxon whose values differ by no more than rounding error before testing, as suggested in finding 1 for an
exactly constant taxon.

**What the platform does.** It leaves both packages unchanged and, before calling miMic, also removes a taxon
whose spread over the tested samples is at most 1e-11 times its largest absolute value over all samples
(`drop_constant_features` and `CONSTANT_TOLERANCE` in `src/microplatform/engines/mimic.py`). The noise
measured here is at most about 3e-15 of that value, and the smallest realistic real difference (one read out
of ten million, after the log) is about 6e-9. The removed names are recorded with the results.
`tests/test_mimic_constant.py` checks that the platform's result then equals the result without the column,
exactly. In the example data and the six states we built from it (every level from phylum to species; all samples
and each pair of groups), every feature that is not exactly constant varies by at least 1e-2 in absolute
value, so the tolerance changes nothing there.
