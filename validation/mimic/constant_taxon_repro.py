"""Reproduce finding 1 of FINDINGS-FOR-AUTHORS.md: one constant taxon silently breaks miMic's FDR.

Uses only the authors' package (mimic-da 1.0.1) and their example data
(tests/data/mimic_example: for_process.csv, tag.csv), exactly as their example_use.py does:
apply_mimic(mode="preprocess") and then apply_mimic(eval="man", save=True). The only change is
to the data. microplatform is imported once, for ``load_mimic``, which only imports miMic safely
(PyTorch before Qt; no screen on a server) and changes nothing in it.

    python validation/mimic/constant_taxon_repro.py <example folder> <output folder>

Prints, for each case, the taxa miMic's tree test finds (just_mimic.csv) and the taxa only the plain
leaf test finds (u_test_without_mimic.csv), with the constant column and without it.
"""

import contextlib
import json
import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.stats.multitest as smt
from scipy.stats import mannwhitneyu

from microplatform.engines.mimic import load_mimic

SPECIES = "s__bromii"   # Ruminococcus bromii: common in the example (81% of samples)
UNLABELLED_EVERY = 9    # case S2: every 9th sample has no label (29 of 257)


def the_mechanism():
    """The three facts behind it, on toy numbers."""
    p = mannwhitneyu([-1.0] * 5, [-1.0] * 6).pvalue
    corrected = smt.multipletests([0.001, 0.2, p], method="fdr_bh")[1]
    return {"mannwhitneyu_on_a_constant_taxon": repr(p),
            "multipletests_with_one_nan": [repr(x) for x in corrected],
            "nan < 0.05": bool(np.nan < 0.05), "nan >= 0.05": bool(np.nan >= 0.05)}


def run(apply_mimic, processed, tag, folder: Path) -> dict:
    """apply_mimic exactly as the authors' example: test mode, Mann-Whitney, threshold 0.05, save=True."""
    images = folder / "2D_images"
    images.mkdir(parents=True)
    with contextlib.chdir(folder), warnings.catch_warnings(), contextlib.redirect_stdout(sys.stderr):
        warnings.simplefilter("ignore")
        apply_mimic(str(images), tag, eval="man", threshold_p=0.05, processed=processed,
                    apply_samba=True, save=True)
    count = lambda name: len(pd.read_csv(images / name, index_col=0)) if (images / name).exists() else 0  # noqa: E731
    return {"tree test (just_mimic.csv)": count("just_mimic.csv"),
            "leaf test only (u_test_without_mimic.csv)": count("u_test_without_mimic.csv")}


def main(example: Path, out: Path):
    apply_mimic, _ = load_mimic()
    raw = pd.read_csv(example / "for_process.csv")
    tag = pd.read_csv(example / "tag.csv", index_col=0)
    column = next(c for c in raw.columns if c.endswith(";" + SPECIES))
    report = {"mechanism": the_mechanism()}

    def preprocess(data, name):
        folder = out / name / "preprocess"
        folder.mkdir(parents=True)
        with contextlib.chdir(folder), warnings.catch_warnings(), contextlib.redirect_stdout(sys.stderr):
            warnings.simplefilter("ignore")
            return apply_mimic(folder=str(folder), tag=tag, mode="preprocess", preprocess=True,
                               rawData=data, taxnomy_group="sub PCA")

    def feature_of(processed):
        return next(c for c in processed.columns if SPECIES.removeprefix("s__") in c)

    # S3: the authors' own preprocessed table, one column made constant.
    processed = preprocess(raw, "S3")
    feature = feature_of(processed)
    constant = processed.copy()
    constant[feature] = constant[feature].iloc[0]
    report["S3: one constant column in the processed table"] = {
        "with the constant column": run(apply_mimic, constant, tag, out / "S3" / "with"),
        "without that column": run(apply_mimic, constant.drop(columns=feature), tag, out / "S3" / "without"),
    }

    # S2: some samples have no label; the taxon is zero in every labelled sample, so preprocessing
    # (on all samples) keeps it, and it is constant in the samples miMic tests.
    labelled = tag.drop(raw["ID"].iloc[::UNLABELLED_EVERY])  # every 9th in the counts table's order
    zeroed = raw.copy()
    rows = zeroed.index[zeroed["ID"].isin(labelled.index)]
    zeroed.loc[rows, column] = 0
    processed = preprocess(zeroed, "S2").loc[labelled.index]
    feature = feature_of(processed)
    report["S2: zero in every labelled sample, some samples unlabelled"] = {
        "with the constant column": run(apply_mimic, processed, labelled, out / "S2" / "with"),
        "without that column": run(apply_mimic, processed.drop(columns=feature), labelled, out / "S2" / "without"),
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
