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

Why 1.18 differs: since SciPy 1.18.0, the continuity correction in mannwhitneyu follows the sign of U − mu
(sign(0) = 0; this holds for the default two-sided alternative, which miMic uses). When all values are tied, U
− mu = 0 and the tie-corrected standard deviation is 0, so z = 0/0 = NaN. Up to 1.17 the correction always
subtracted 0.5, giving −0.5/0 = −inf and p = 1.

In `calculate_all_imgs_tag_corr(mode="leaves")` the corrected leaf p-values are kept only if
`corrected_p_values_r[e] < threshold_p`, so every leaf is dropped. The tree path uses the same
corrections (sister correction, `correct_first`) with the opposite comparisons (`>= threshold_p`,
`> threshold_p`), so there a NaN would keep sisters that should be dropped. We did not see that
happen in the cases below (the tree results equal the reference), but nothing in the code prevents it.

**When it happens in practice.** A taxon can reach the test as a constant in three ways:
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
scc = U1 - (len(otu0) * len(otu1)) / 2 + 0.5   # (our note) scc is overwritten, so only p = 0 remains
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

**What we measured** (MIPMLP 1.2.19, scikit-learn 1.9.1, the miMic example data, 257 samples):

- Every 9th sample was given no label, and one phylum (or class, order, family, genus, species) was set to
  zero in every labelled sample. The unlabelled samples still contain it, so preprocessing keeps it, but it is
  absent from every sample miMic tests. We built 618 such cases (each taxon at each level from phylum to
  species, for the unlabelled-samples situation and for a pair of groups of a three-group split). In 14 of them
  the feature carried noise: 2 to 19 distinct values, largest minus smallest between 4e-16 and 4.7e-14 on values
  of magnitude 0.3 to 5.3 (at most 2.6e-15 of the feature's largest absolute value).
- The rows that went in were identical in all 14 (one distinct row). With `taxnomy_group="mean"` the same
  groups come out exact (one distinct value).
- The noise comes from the PCA of a group in `SubPCAByTaxonomy.fit` (`apply_pca`: `PCA(n_components=n)` and
  `fit_transform`, with `svd_solver` left at its default, "auto"). We recorded the solver scikit-learn chose
  (`pca._fit_svd_solver`) for the group in each case. The PCA is fitted on all 257 samples (one component in all
  14 cases), so with scikit-learn 1.9.1's "auto" policy the solver depends on the number of columns in the
  group: up to 1,000 columns and at least 10 times as many samples as columns gives `covariance_eigh` (here, up
  to 25 columns); more columns gives `full` (here, 27 or more).
  - `full` (groups of 27 to 92 columns): all 9 cases had noise, 9 to 19 distinct values, up to 4.7e-14. No
    case with this solver was exact.
  - `covariance_eigh` (groups of 6 to 22 columns): 5 of the 606 cases had noise, and each had exactly one
    sample that differed, by 4.4e-16 or 8.9e-16. It was the same sample in all five: `a498`, the last row of the
    table. We did not find the reason, and could not reproduce it with random numbers in a stand-alone PCA. The
    difference is in the last row of the matrix, whichever sample that is, probably because the matrix product
    treats the last row separately (257 = 256 + 1). We checked this on the exact matrix passed to the PCA in
    four of the five cases, passed as MIPMLP does (a DataFrame, after its first fit): the same PCA alone gave
    the same values as the run; with the sample moved to the first row, with the row order reversed, or with any
    one sample removed (four tried, including `a498`; 256 rows), the labelled samples got identical values. The
    "last row" explanation itself was not tested.
  - No PCA ran for 3 of the cases.
  - At species level every group in these cases is a single column (`covariance_eigh`), and none of the 164
    cases there had noise. Whether noise appears therefore depends on the size of the group against the number
    of samples, and on the taxonomy level; with a different table it can appear at species level.
  - In a stand-alone test with random numbers (rows of one value in most of the samples), scikit-learn's
    `full` and `randomized` solvers also returned differing rows.
- The pattern depends on the number of threads: for the Firmicutes case below, 19 distinct values with 1
  thread and 18 with 16. The size of the noise did not change.

The 14 cases (samples = rows the PCA was fitted on; columns = the group's columns in the PCA; "unlabelled" =
the situation with every 9th sample unlabelled and the group zero in all labelled samples, "pair" = the group
zero in the samples of two of three groups):

| Level | Group | Situation | Samples | Columns | Solver | Distinct values | Largest minus smallest |
|---|---|---|---|---|---|---|---|
| phylum | Actinobacteria | unlabelled | 257 | 9 | covariance_eigh | 2 | 4.4e-16 |
| phylum | Bacteroidetes | pair | 257 | 27 | full | 9 | 1.8e-14 |
| phylum | Firmicutes | unlabelled | 257 | 66 | full | 19 | 4.7e-14 |
| phylum | Firmicutes | pair | 257 | 92 | full | 15 | 4.4e-14 |
| class | Bacteroidia | pair | 257 | 27 | full | 9 | 1.8e-14 |
| class | Bacilli | unlabelled | 257 | 6 | covariance_eigh | 2 | 4.4e-16 |
| class | Clostridia | unlabelled | 257 | 51 | full | 14 | 9.1e-15 |
| class | Clostridia | pair | 257 | 66 | full | 9 | 7.1e-15 |
| order | Bacteroidales | pair | 257 | 27 | full | 9 | 1.8e-14 |
| order | Clostridiales | unlabelled | 257 | 51 | full | 14 | 9.1e-15 |
| order | Clostridiales | pair | 257 | 66 | full | 9 | 7.1e-15 |
| family | Bacteroidaceae | unlabelled | 257 | 8 | covariance_eigh | 2 | 4.4e-16 |
| family | Lachnospiraceae | unlabelled | 257 | 22 | covariance_eigh | 2 | 8.9e-16 |
| genus | Bacteroides | unlabelled | 257 | 8 | covariance_eigh | 2 | 4.4e-16 |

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
environment (`pip install MIPMLP==1.2.19 scikit-learn==1.9.1 mimic-da==1.0.1 "pandas<3" legacy-cgi six`), run
the attached script on the
`example_data` folder of the miMic repository:
`python near_constant_repro.py <miMic repository>/example_data <new output folder>`.
It sets the phylum Firmicutes to zero in every labelled sample, preprocesses at phylum level, prints the
distinct values of the feature, and runs `apply_mimic` (`eval="man"`, `threshold_p=0.05`, `save=True`) with
and without it. On our machine: 18 or 19 distinct values (16 or 1 thread), a spread of 4.7e-14; miMic's tree
test finds 11 taxa with the feature, including Firmicutes, and 10 without it.

**Suggested fix (for the authors to decide).** In miMic: before testing, skip a taxon whose values over the
tested samples differ by no more than rounding error relative to its size, in the same place as the suggestion
in finding 1. A fix inside MIPMLP is harder: MIPMLP already passes on a group that is constant in all its
samples (`subpca_by_taxonomy.py`), but here the group is constant only in the samples miMic tests, which MIPMLP
cannot know, and in our measurements no solver gave identical rows identical values in every case.

**What the platform does.** It leaves both packages unchanged and, before calling miMic, also removes a taxon
whose spread over the tested samples is at most 1e-11 times its largest absolute value over all samples
(`drop_constant_features` and `CONSTANT_TOLERANCE` in `src/microplatform/engines/mimic.py`). The noise
measured here is at most about 3e-15 of that value, and the smallest realistic real difference (one read out
of ten million, after the log) is about 6e-9 of the same value (about 4e-8 in absolute terms). The removed
names are recorded with the results.
`tests/test_mimic_constant.py` checks that the platform's result then equals the result without the column,
exactly. On the example data, in seven states built from it (the authors' own labels; three random groups A,
B, C,
for all samples and for each pair; the same with six common taxa multiplied by 10 in group A; with four taxa
set to zero outside group C; with both changes; every 9th sample unlabelled with *Ruminococcus bromii* zero
in the labelled samples; the same with the phylum Verrucomicrobia), at every taxonomy level from phylum to
species, every feature that is not exactly constant varies by at least 1e-2 in absolute value over the tested
samples, so the tolerance changes nothing there.
