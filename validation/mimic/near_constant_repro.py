"""Reproduce finding 3 of FINDINGS-FOR-AUTHORS.md: rounding noise from MIPMLP's sub-PCA reaches miMic's tests.

Uses only the authors' packages (MIPMLP 1.2.19, mimic-da 1.0.1) and their example data (the example_data
folder of the miMic repository: for_process.csv, tag.csv). The only change is to the data: every 9th sample
gets no label (as in constant_taxon_repro.py, case S2), and the phylum Firmicutes is set to zero in every
labelled sample. The unlabelled samples still contain it, so preprocessing (which sees all samples) keeps it,
but it is absent from every sample miMic tests.

    python near_constant_repro.py <example_data folder> <output folder>

Prints, as JSON:
1. what MIPMLP's sub-PCA returns for that phylum in the labelled samples (the rows that went in are
   identical), and what grouping by "mean" returns;
2. miMic's tree test (just_mimic.csv) and leaf-only test (u_test_without_mimic.csv) on the processed table,
   with that column and without it, and whether the phylum is among the taxa found.

The number of distinct values, and so the exact result, can depend on the number of threads (set
OMP_NUM_THREADS / MKL_NUM_THREADS / OPENBLAS_NUM_THREADS before starting to compare). The phylum level is
used because apply_mimic's own preprocessing is fixed at species level; the processed table is passed to
apply_mimic exactly as the authors' interface allows (processed=...).
"""

import contextlib
import json
import os
import sys
import warnings
from pathlib import Path

import pandas as pd

PHYLUM = "p__Firmicutes"
LEVEL = 2               # MIPMLP's taxonomy_level: 1 = kingdom, 2 = phylum
UNLABELLED_EVERY = 9    # every 9th sample has no label (29 of 257)


def load_mimic():
    """miMic's apply_mimic. miMic's module calls matplotlib.use('Qt5Agg') when imported, which
    matplotlib refuses on a server without a screen; only then is that call ignored."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import MIPMLP  # noqa: F401  (PyTorch before Qt, needed on Windows)
    import matplotlib

    use = matplotlib.use

    def use_unless_headless(backend, *args, **kwargs):
        try:
            use(backend, *args, **kwargs)
        except ImportError as exc:
            if "headless" not in str(exc):
                raise

    matplotlib.use = use_unless_headless
    try:
        from mimic_da import apply_mimic
    finally:
        matplotlib.use = use
    return apply_mimic


def run(apply_mimic, processed, tag, folder: Path) -> dict:
    """apply_mimic as the authors' example: test mode, Mann-Whitney, threshold 0.05, save=True."""
    images = folder / "2D_images"
    images.mkdir(parents=True)
    with contextlib.chdir(folder), warnings.catch_warnings(), contextlib.redirect_stdout(sys.stderr):
        warnings.simplefilter("ignore")
        apply_mimic(str(images), tag, eval="man", threshold_p=0.05, processed=processed,
                    apply_samba=True, save=True)

    def found(name):
        path = images / name
        return list(pd.read_csv(path, index_col=0).index) if path.exists() else []

    tree, leaf = found("just_mimic.csv"), found("u_test_without_mimic.csv")
    return {"tree test (just_mimic.csv)": len(tree),
            "leaf test only (u_test_without_mimic.csv)": len(leaf),
            "the phylum is among the taxa found": any(PHYLUM.removeprefix("p__") in str(t) for t in tree + leaf)}


def main(example: Path, out: Path):
    apply_mimic = load_mimic()
    import MIPMLP

    raw = pd.read_csv(example / "for_process.csv")
    tag = pd.read_csv(example / "tag.csv", index_col=0)
    labelled = tag.drop(raw["ID"].iloc[::UNLABELLED_EVERY])
    columns = [c for c in raw.columns if PHYLUM in c]
    zeroed = raw.copy()
    zeroed.loc[zeroed["ID"].isin(labelled.index), columns] = 0

    def preprocess(group):
        with warnings.catch_warnings(), contextlib.redirect_stdout(sys.stderr):
            warnings.simplefilter("ignore")
            return MIPMLP.preprocess(zeroed, taxonomy_level=LEVEL, taxnomy_group=group).loc[labelled.index]

    processed = preprocess("sub PCA")
    feature = next(c for c in processed.columns if PHYLUM.removeprefix("p__") in c)
    values = processed[feature]
    by_mean = preprocess("mean")
    mean_values = by_mean[next(c for c in by_mean.columns if PHYLUM.removeprefix("p__") in c)]
    report = {
        "threads": {k: os.environ.get(k) for k in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS")},
        "input": f"{len(columns)} columns of {PHYLUM}, zero in all {len(labelled)} labelled samples",
        "sub-PCA output in those samples": {
            "feature": feature, "distinct values": int(values.nunique()),
            "largest minus smallest": float(values.max() - values.min()), "typical value": float(values.median())},
        'grouping by "mean" in those samples': {"distinct values": int(mean_values.nunique())},
        "miMic with the column": run(apply_mimic, processed, labelled, out / "with"),
        "miMic without the column": run(apply_mimic, processed.drop(columns=feature), labelled, out / "without"),
    }
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
