"""Test data for the multi-group miMic extension (platform extension, not the authors' code).

Every data set is built in code from the miMic authors' example (tests/data/mimic_example:
257 samples x 263 ASVs of raw counts, binary labels), with fixed seeds, so nothing large is
stored and every case can be rebuilt exactly:

- ``two_groups``: the authors' own labels. For the identity check: with exactly two groups the
  extension must give exactly today's miMic result.
- ``random_groups``: three groups drawn at random, so no taxon has a real link to them. For the
  shuffled-labels check: almost nothing should come out significant.
- ``planted``: the random groups, with chosen taxa multiplied in one group (``PLANTED_GROUP``).
  With three groups, a change in one group shows in the two pairs that contain it (A-B, A-C) and
  not in the third (B-C); the direction is "higher in A".
- ``only_in_group``: chosen taxa set to zero outside one group, so they are constant inside the
  pair of the two other groups. For the constant-taxa rule (the user's finding: a constant taxon
  makes ``mannwhitneyu`` return NaN, and one NaN in miMic's leaf FDR erases every leaf).
- ``split_real``: three groups from the authors' own labels (their 1 split in two), for miMic's
  tree test on a chosen comparison: it passes on A-B, and finds nothing on B-C.
- ``relabel``: the same groups under other names, for the renaming check.

``to_upload`` writes any of them as the files a user would upload (the authors' layout).
"""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pandas as pd

from microplatform.core.contract import ID_COLUMN, LABEL_COLUMN, TAXONOMY_ROW

EXAMPLE = Path(__file__).parent / "data" / "mimic_example"
GROUPS = ("A", "B", "C")
SEED = 0

# Common named species (each its own lineage, so MIPMLP keeps them as separate features; present
# in 68-96% of samples): multiplied in PLANTED_GROUP by PLANTED_FACTOR. A zero stays zero, so the
# change is weaker for the two that are absent more often (tests/test_mimic_groups.py).
PLANTED_GROUP = "A"
PLANTED_FACTOR = 10
PLANTED_TAXA = (
    "s__adolescentis",   # Bifidobacterium
    "s__aerofaciens",    # Collinsella
    "s__uniformis",      # Bacteroides
    "s__prausnitzii",    # Faecalibacterium
    "s__coli",           # Escherichia
    "s__muciniphila",    # Akkermansia
)
# Other common named species: kept only in ONLY_GROUP, zero elsewhere, so they are constant
# in the pair of the two other groups.
ONLY_GROUP = "C"
ONLY_TAXA = (
    "s__bromii",            # Ruminococcus
    "s__formicigenerans",   # Dorea
    "s__faecis",            # Roseburia
    "s__obeum",             # Blautia
)


def load_example() -> tuple[pd.DataFrame, pd.Series, pd.Series]:
    """The authors' example: counts (samples x ASVs, index = sample ID), taxonomy, labels."""
    raw = pd.read_csv(EXAMPLE / "for_process.csv", dtype=str)
    raw = raw.set_index(raw.columns[0])
    taxonomy = raw.loc[TAXONOMY_ROW]
    counts = raw.drop(index=TAXONOMY_ROW).astype(float)
    counts.index.name = ID_COLUMN
    tag = pd.read_csv(EXAMPLE / "tag.csv", index_col=0)[LABEL_COLUMN]
    tag.index = tag.index.astype(str)
    tag.index.name = ID_COLUMN
    return counts, taxonomy, tag.loc[counts.index]


def columns_for(counts: pd.DataFrame, species: tuple[str, ...]) -> list[str]:
    """The one column whose lineage ends in each species name (fails loudly if not exactly one)."""
    found = []
    for name in species:
        hits = [c for c in counts.columns if c.endswith(";" + name)]
        assert len(hits) == 1, f"{name}: expected one column, found {len(hits)}"
        found.append(hits[0])
    return found


def two_groups() -> tuple[pd.DataFrame, pd.Series, pd.Series]:
    return load_example()


def random_groups(ids: pd.Index, names: tuple[str, ...] = GROUPS, seed: int = SEED) -> pd.Series:
    """Groups of (almost) equal size, assigned at random: no real link to any taxon."""
    rng = np.random.default_rng(seed)
    values = np.resize(np.array(names, dtype=object), len(ids))
    rng.shuffle(values)
    return pd.Series(values, index=ids, name=LABEL_COLUMN)


def planted(counts: pd.DataFrame, groups: pd.Series, group: str = PLANTED_GROUP,
            species: tuple[str, ...] = PLANTED_TAXA, factor: int = PLANTED_FACTOR) -> pd.DataFrame:
    """A copy of ``counts`` with the chosen taxa multiplied by ``factor`` in ``group`` only."""
    out = counts.copy()
    rows = groups.index[groups == group]
    out.loc[rows, columns_for(counts, species)] *= factor
    return out


def only_in_group(counts: pd.DataFrame, groups: pd.Series, group: str = ONLY_GROUP,
                  species: tuple[str, ...] = ONLY_TAXA) -> pd.DataFrame:
    """A copy of ``counts`` with the chosen taxa set to zero outside ``group``."""
    out = counts.copy()
    rows = groups.index[groups != group]
    out.loc[rows, columns_for(counts, species)] = 0
    return out


def split_real(tag: pd.Series, seed: int = SEED) -> pd.Series:
    """Three groups from the authors' real labels: A = their 0, and their 1 split at random into
    two halves, B and C. So A-B and A-C carry a real difference and B-C has none, and "B + C" against
    "A" is exactly the authors' own comparison."""
    ones = tag.index[tag == 1].to_numpy().copy()
    np.random.default_rng(seed).shuffle(ones)
    out = pd.Series(np.where(tag == 0, "A", "B"), index=tag.index, name=LABEL_COLUMN, dtype=object)
    out.loc[ones[len(ones) // 2:]] = "C"
    return out


def relabel(groups: pd.Series, mapping: dict) -> pd.Series:
    """The same grouping under other names (e.g. {"A": 3, "B": 1, "C": 2})."""
    return groups.map(mapping).rename(groups.name)


def to_upload(counts: pd.DataFrame, taxonomy: pd.Series, labels: pd.Series) -> list[tuple[str, bytes]]:
    """The two files a user would upload, in the authors' layout (counts with a taxonomy row)."""
    values = counts.astype("int64") if (counts % 1 == 0).all().all() else counts
    table = pd.concat([values.astype(object), taxonomy.to_frame(TAXONOMY_ROW).T])
    table.index.name = ID_COLUMN
    counts_csv = io.StringIO()
    table.to_csv(counts_csv)
    tag_csv = io.StringIO()
    labels.rename(LABEL_COLUMN).rename_axis(ID_COLUMN).to_csv(tag_csv)
    return [("counts.csv", counts_csv.getvalue().encode()), ("tag.csv", tag_csv.getvalue().encode())]
