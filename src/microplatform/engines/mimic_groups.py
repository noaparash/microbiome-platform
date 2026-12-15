"""Three or more groups for miMic, step 1: an overview of every pair of groups (a platform
extension, not the authors' method).

For every taxonomy level present in the table (phylum to species), and for miMic's leaves:

- Kruskal-Wallis over all the groups, and Mann-Whitney for every pair of groups, on every taxon
  (the pairwise tests do not depend on the Kruskal-Wallis result);
- Benjamini-Hochberg FDR inside each level, separately for each pair (and for Kruskal-Wallis);
- which group of the pair is higher (by ranks, as miMic's blue and red).

The values tested are the ones miMic itself tests: a sample's value of a taxon in the image that
``samba.micro2matrix`` (the authors' code, unchanged) builds. An image value depends on that sample
and on the set of columns (a parent is the mean of its children), not on the other samples, so one
function, ``pair_image``, builds the image of a pair.

The "leaves" level repeats miMic's leaf test (same values, same test, same FDR family, and the same
removal of a significant leaf that has a significant leaf under it), so its numbers match miMic run
on that pair. The other levels are a per-level test: a plain test per level, not miMic's tree test.
"""

from __future__ import annotations

import contextlib
import tempfile
from dataclasses import dataclass, field
from itertools import combinations

import numpy as np
import pandas as pd
from scipy.stats import kruskal, mannwhitneyu
from statsmodels.stats.multitest import multipletests

from microplatform.core.errors import UserFacingError
from microplatform.engines.mimic import _quiet, drop_constant_features, load_mimic

LEAVES = "leaves"
# The rows of miMic's image (row 0 is the root). Kingdom is not part of the overview.
_ROWS = {2: "phylum", 3: "class", 4: "order", 5: "family", 6: "genus", 7: "species"}
LEVELS = (*_ROWS.values(), LEAVES)
BASIS_LEAVES = "miMic leaf test"
BASIS_PREVIEW = "per-level test"
ALPHA = 0.05
MIN_PER_GROUP = 3

NODE_COLUMNS = ["level", "taxon", "is_leaf", "kw_stat", "kw_p", "kw_q"]
PAIR_COLUMNS = ["level", "taxon", "group_a", "group_b", "p", "q", "higher_in", "significant", "basis"]
COUNT_COLUMNS = ["group_a", "group_b", "level", "tested", "significant", "higher_in_a", "higher_in_b", "alpha"]


@dataclass
class Image:
    """One image of miMic, read by taxon."""

    values: pd.DataFrame  # samples x nodes; the columns are (row, taxon)
    leaves: list[tuple[int, str]]  # the tree's leaves, as miMic's leaf test lists them
    dropped: list[str] = field(default_factory=list)  # constant features left out before the image


@dataclass
class GroupOverview:
    nodes: pd.DataFrame  # Kruskal-Wallis, one row per level and taxon
    pairs: pd.DataFrame  # Mann-Whitney, one row per level, taxon and pair of groups
    counts: pd.DataFrame  # significant taxa per pair and level, with their direction
    groups: dict[str, int]  # group name -> number of samples
    dropped: dict[tuple[str, str], list[str]]  # per pair: constant features left out
    notes: list[str]
    alpha: float


def _image(features: pd.DataFrame, dropped: list[str]) -> Image:
    """``samba.micro2matrix`` on these samples and features, read the way miMic reads it."""
    load_mimic()  # the same import order as the engine (PyTorch before Qt)
    import samba

    with _quiet(), tempfile.TemporaryDirectory() as unused:  # nothing is written with save=False
        arrays, names, ordered = samba.micro2matrix(features, unused, save=False)
    table = pd.DataFrame(names)

    first: dict[tuple[int, str], int] = {}
    for row in range(1, table.shape[0]):
        for column in range(table.shape[1]):
            name = table.iat[row, column]
            if name != "0.0" and name.strip():
                first.setdefault((row, name), column)
    values = pd.DataFrame({node: arrays[:, node[0], column] for node, column in first.items()},
                          index=ordered.index)

    # miMic's leaf list: the last entry of every column that is not '0.0', looked up at its first row.
    last = table.replace("0.0", pd.NA).apply(lambda column: column.dropna().iloc[-1])
    top: dict[str, int] = {}
    for row, name in first:  # filled row by row, so a name's first row is kept
        top.setdefault(name, row)
    leaves = sorted((top[name], name) for name in set(last) if name.strip())
    return Image(values.loc[features.index], leaves, dropped)


def pair_image(features: pd.DataFrame, labels: pd.Series, a: str, b: str,
               reference: pd.DataFrame | None = None) -> Image:
    """The image of the samples of groups ``a`` and ``b``, as miMic would build it for that pair.

    Features that are constant in the pair are left out first (``drop_constant_features``, with
    ``reference`` = the table over all samples), as before miMic. This is the only builder of a
    pair's image.
    """
    ids = labels.index[labels.isin([a, b])]
    kept, dropped = drop_constant_features(features.loc[ids], features if reference is None else reference)
    if kept.empty:
        return Image(pd.DataFrame(index=ids), [], dropped)
    return _image(kept, dropped)


def _families(image: Image) -> dict[str, list[tuple[int, str]]]:
    """The taxa tested together: one family per level present, and the leaves."""
    families = {level: [node for node in image.values.columns if node[0] == row] for row, level in _ROWS.items()}
    families = {level: nodes for level, nodes in families.items() if nodes}
    if image.leaves:
        families[LEAVES] = image.leaves
    return families


def _testable(values: pd.DataFrame) -> set:
    """The taxa whose value is not the same in every sample (a constant one has no p-value, and one
    missing p-value would spread through the whole FDR family)."""
    kept, _ = drop_constant_features(values)
    return set(kept.columns)


def _fdr(p: np.ndarray) -> np.ndarray:
    """Benjamini-Hochberg over the finite p-values; the others stay missing."""
    q = np.full(len(p), np.nan)
    finite = np.isfinite(p)
    if finite.any():
        q[finite] = multipletests(p[finite], method="fdr_bh")[1]
    return q


def kruskal_by_level(image: Image, labels: pd.Series) -> pd.DataFrame:
    """Kruskal-Wallis over all the groups for every taxon, with FDR inside each level."""
    values = image.values
    groups = labels.loc[values.index]
    masks = [(groups == name).to_numpy() for name in sorted(groups.unique(), key=_group_order)]
    testable = _testable(values)
    rows = []
    for level, nodes in _families(image).items():
        stats, p = [], []
        for node in nodes:
            x = values[node].to_numpy()
            result = kruskal(*[x[mask] for mask in masks]) if node in testable else (np.nan, np.nan)
            stats.append(float(result[0]))
            p.append(float(result[1]))
        q = _fdr(np.array(p))
        leaves = set(image.leaves)
        rows += [[level, node[1], node in leaves, s, pv, qv] for node, s, pv, qv in zip(nodes, stats, p, q)]
    return pd.DataFrame(rows, columns=NODE_COLUMNS)


def pairwise_by_level(image: Image, labels: pd.Series, a: str, b: str) -> pd.DataFrame:
    """Mann-Whitney between groups ``a`` and ``b`` for every taxon, with FDR inside each level."""
    values = image.values
    groups = labels.loc[values.index]
    in_a, in_b = (groups == a).to_numpy(), (groups == b).to_numpy()
    testable = _testable(values)
    rows = []
    for level, nodes in _families(image).items():
        p, higher = [], []
        for node in nodes:
            x = values[node].to_numpy()
            if node not in testable:
                p.append(np.nan)
                higher.append("")
                continue
            u_a, p_value = mannwhitneyu(x[in_a], x[in_b])
            p.append(float(p_value))
            # u_a counts the sample pairs where a is above b (ties count half).
            balance = u_a - in_a.sum() * in_b.sum() / 2
            higher.append(a if balance > 0 else b if balance < 0 else "")
        q = _fdr(np.array(p))
        basis = BASIS_LEAVES if level == LEAVES else BASIS_PREVIEW
        rows += [[level, node[1], a, b, pv, qv, h, False, basis] for node, pv, qv, h in zip(nodes, p, q, higher)]
    return pd.DataFrame(rows, columns=PAIR_COLUMNS)


def significant_mask(pairs: pd.DataFrame, alpha: float = ALPHA) -> pd.Series:
    """Which rows of the pairs table are significant at ``alpha``.

    At every level: q below ``alpha``. At the leaves, as miMic does, a significant leaf is then left
    out if another significant leaf of the same pair lies under it; this depends on ``alpha``, so
    it is worked out here each time. The names are compared as miMic compares them (as prefixes).
    """
    load_mimic()
    from mimic_da.miMic_test import create_list_of_names

    significant = (pairs["q"] < alpha).fillna(False).astype(bool)
    leaves = pairs[significant & (pairs["level"] == LEAVES)]
    for _, group in leaves.groupby(["group_a", "group_b"], sort=False):
        names = create_list_of_names(list(group["taxon"]))
        for row, name in zip(group.index, names):
            if any(other.startswith(name) for other in names if other != name):
                significant.loc[row] = False
    return significant


def count_significant(pairs: pd.DataFrame, alpha: float = ALPHA) -> pd.DataFrame:
    """Per pair and level: taxa tested, significant at ``alpha``, and how many are higher in each group."""
    table = pairs.assign(significant=significant_mask(pairs, alpha))
    rows = []
    for (a, b, level), group in table.groupby(["group_a", "group_b", "level"], sort=False):
        hits = group[group["significant"]]
        rows.append([a, b, level, int(group["p"].notna().sum()), len(hits),
                     int((hits["higher_in"] == a).sum()), int((hits["higher_in"] == b).sum()), alpha])
    return pd.DataFrame(rows, columns=COUNT_COLUMNS)


def wide_table(overview: GroupOverview) -> pd.DataFrame:
    """One row per level and taxon: Kruskal-Wallis, then p, q and the higher group of every pair."""
    table = overview.nodes.set_index(["level", "taxon"])
    for (a, b), group in overview.pairs.groupby(["group_a", "group_b"], sort=False):
        part = group.set_index(["level", "taxon"])[["p", "q", "higher_in"]]
        table = table.join(part.add_suffix(f" [{a} vs {b}]"), how="outer")
    return table.reset_index()


def group_name(value) -> str:
    """A group as it is named everywhere here: a number read from a file (3 or 3.0) is "3"."""
    if isinstance(value, (float, np.floating)) and float(value).is_integer():
        return str(int(value))
    return str(value)


def _group_order(name: str):
    try:
        return (0, float(name), name)
    except ValueError:
        return (1, 0.0, name)


def compared_groups(labels: pd.Series) -> list[str]:
    """The groups that are compared (at least ``MIN_PER_GROUP`` samples), in their order.

    ``labels``: one group name per labelled sample. Every pair of these groups is one pair of the
    overview.
    """
    sizes = labels.value_counts()
    return sorted(sizes.index[sizes >= MIN_PER_GROUP], key=_group_order)


def group_overview(features: pd.DataFrame, labels: pd.Series, alpha: float = ALPHA,
                   progress=None) -> GroupOverview:
    """The overview of every pair of groups.

    ``features`` is the preprocessed table (samples x features, ``Dataset.features``); ``labels`` is
    one group per sample (``Dataset.labels``). Samples without a label and groups with fewer than
    ``MIN_PER_GROUP`` samples are not tested. ``progress(done, total)`` is called after each pair.
    """
    labels = labels.dropna().map(group_name)
    labels = labels[labels.index.isin(features.index)]
    sizes = labels.value_counts()
    notes = []
    for name in sorted(sizes.index[sizes < MIN_PER_GROUP], key=_group_order):
        notes.append(f"Group '{name}' has fewer than {MIN_PER_GROUP} samples, so it was not compared.")
    names = compared_groups(labels)
    if len(names) < 2:
        raise UserFacingError(f"Comparing groups needs at least two groups of {MIN_PER_GROUP} samples or more.",
                              "Check the labels file.")
    labels = labels[labels.isin(names)]
    labels = labels.loc[features.index[features.index.isin(labels.index)]]  # in the table's order

    all_groups, constant = drop_constant_features(features.loc[labels.index], features)
    if all_groups.empty:
        raise UserFacingError("Every taxon has the same value in all the labelled samples, so there is "
                              "nothing to compare.", "Check that the right table was uploaded.")
    nodes = kruskal_by_level(_image(all_groups, constant), labels)

    parts, dropped = [], {}
    all_pairs = list(combinations(names, 2))
    for done, (a, b) in enumerate(all_pairs, 1):
        if progress:
            progress(done, len(all_pairs))
        image = pair_image(features, labels, a, b)
        dropped[a, b] = image.dropped
        if not image.leaves:
            notes.append(f"Every taxon has the same value in groups '{a}' and '{b}', so they were not compared.")
            continue
        parts.append(pairwise_by_level(image, labels, a, b))
    pairs = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=PAIR_COLUMNS)
    pairs["significant"] = significant_mask(pairs, alpha)
    return GroupOverview(nodes, pairs, count_significant(pairs, alpha),
                         {name: int(sizes[name]) for name in names}, dropped, notes, alpha)
