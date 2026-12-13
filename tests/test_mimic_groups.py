"""Step 1 of miMic for three or more groups (engines/mimic_groups.py): the overview of every pair.

The reference is miMic itself, run on one pair at a time through the authors' ``apply_mimic``: its
leaf results are the union of ``u_test_without_mimic.pkl`` and ``miMic&Utest.pkl`` (the first
alone leaves out the leaves that the tree test found too). The data are those of
tests/multigroup_data.py.

The planted taxa. Six species are multiplied by 10 in group A. Four of them must be significant in
A-B and A-C; for Escherichia coli and Akkermansia muciniphila only the direction is required. The
reason is in the data: a zero stays zero when multiplied, and these two are absent more often, more
so in the random group A. Share of samples where the species is present (A / B / C):

    adolescentis .88/.87/.84   aerofaciens .94/.91/.93   uniformis .81/.91/.86
    prausnitzii  .95/.97/.95   coli        .71/.76/.79   muciniphila .63/.76/.67

Among the samples where they are present, the two differ clearly between A and the other groups
(p between 1e-9 and 1e-6); over all samples p is 0.01 (coli) and 0.02 to 0.06 (muciniphila), which
does not pass the FDR correction. ``test_why_two_planted_taxa_are_weak`` checks these statements.

Criteria fixed before the first run: the match to miMic is exact (same taxa tested, same
significant taxa, q within 1e-12, same direction); with random groups at most 0.10 of the families
(a seed, a pair and a level) may hold a significant taxon.
"""

from __future__ import annotations

import contextlib
from itertools import combinations

import numpy as np
import pandas as pd
import pytest
from scipy.stats import mannwhitneyu

from microplatform import workflows
from microplatform.core.contract import LABEL_COLUMN
from microplatform.core.errors import UserFacingError
from microplatform.core.inputs import sort_uploads
from microplatform.core.preprocessing import CANONICAL
from microplatform.engines import mimic_groups as mg
from microplatform.engines.mimic import _quiet, drop_constant_features, load_mimic
from tests import multigroup_data as md

PAIRS = list(combinations(md.GROUPS, 2))
STRICT = 0.0167  # about 0.05 / 3 pairs
# Significant leaves per pair (A-B, A-C, B-C) on the data with both changes.
EXPECTED_LEAVES = {0.05: (5, 9, 4), STRICT: (5, 8, 4)}
FOUR = md.PLANTED_TAXA[:4]
WEAK = ("s__coli", "s__muciniphila")
SHUFFLE_SEEDS = range(10)
MAX_SHARE_WITH_HITS = 0.10


# --- data -------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def example():
    return md.load_example()


@pytest.fixture(scope="module")
def groups(example):
    return md.random_groups(example[0].index)


@pytest.fixture(scope="module")
def changed(example, groups):
    """Counts with taxa planted in A and taxa kept only in C."""
    return md.only_in_group(md.planted(example[0], groups), groups)


@pytest.fixture(scope="module")
def preprocessed(tmp_path_factory, example):
    """MIPMLP's table (``Dataset.features``) of a counts table, at a taxonomy level."""
    root = tmp_path_factory.mktemp("mimic_groups")
    _, taxonomy, tag = example

    def build(counts: pd.DataFrame, level: int = CANONICAL.taxonomy_level) -> pd.DataFrame:
        run = workflows.start_run(root / "runs", sort_uploads(md.to_upload(counts, taxonomy, tag)))
        settings = CANONICAL.with_changes(taxonomy_level=level)
        return workflows.build_dataset(run, settings=settings, cache_dir=root / "cache")[0].features

    return build


@pytest.fixture(scope="module")
def planted_features(preprocessed, changed):
    return preprocessed(changed)


@pytest.fixture(scope="module")
def original_features(preprocessed, example):
    return preprocessed(example[0])


@pytest.fixture(scope="module")
def overview(planted_features, groups):
    return mg.group_overview(planted_features, groups)


# --- miMic itself, on one pair ----------------------------------------------------------------

def _renamed(names) -> list[str]:
    load_mimic()
    from mimic_da.miMic_test import create_list_of_names

    return create_list_of_names(list(names))


def _pair_tag(labels: pd.Series, a: str, b: str) -> pd.DataFrame:
    ids = labels.index[labels.isin([a, b])]
    return (labels.loc[ids] == b).astype(int).to_frame(LABEL_COLUMN)


def authors_leaves(features, labels, a, b, alpha, folder, full_run=True) -> dict:
    """miMic on the pair (``a`` coded 0, ``b`` coded 1): the taxa its leaf test tests, those it
    finds, their q-values and the higher group."""
    apply_mimic, _ = load_mimic()
    import samba
    from mimic_da import miMic_test

    tag = _pair_tag(labels, a, b)
    kept, _ = drop_constant_features(features.loc[tag.index], features)
    folder.mkdir(parents=True, exist_ok=True)
    with contextlib.chdir(folder), _quiet():
        if full_run:
            _, images = apply_mimic(str(folder), tag.copy(), eval="man", sis="fdr_bh", correct_first=True,
                                    threshold_p=alpha, processed=kept, apply_samba=True, save=False)
        else:  # a phylum-level table is too shallow for miMic's tree test
            images = samba.micro2matrix(kept, str(folder), save=False)
        leaf = miMic_test.calculate_all_imgs_tag_corr(
            images, str(folder), tag.copy(), 0, eval="man", sis="fdr_bh", correct_first=True, mode="leaves",
            threshold_p=alpha, shuffle=False).dropna()

    last = pd.DataFrame(images[1]).replace("0.0", pd.NA).apply(lambda column: column.dropna().iloc[-1])
    tested = set(_renamed(name for name in set(last) if name.strip()))
    leaf.index = _renamed(leaf.index)
    if full_run:
        found = set()
        for name in ("u_test_without_mimic.pkl", "miMic&Utest.pkl"):
            if (folder / name).exists():
                found |= set(pd.read_pickle(folder / name).index)
    else:
        found = {name for name in leaf.index if not any(o.startswith(name) for o in leaf.index if o != name)}
    return {"tested": tested, "found": found,
            "q": {name: float(leaf.loc[name, "p"]) for name in found},
            "higher": {name: b if leaf.loc[name, "scc"] > 0 else a for name in found}}


def assert_matches(pairs: pd.DataFrame, a: str, b: str, reference: dict, alpha: float) -> None:
    """Step 1's leaves of one pair against miMic's: the count goes through ``count_significant``."""
    mine = pairs[(pairs["level"] == mg.LEAVES) & (pairs["group_a"] == a) & (pairs["group_b"] == b)]
    names = pd.Series(_renamed(mine["taxon"]), index=mine.index)
    assert set(names) == reference["tested"], "not the same taxa tested"
    mask = mg.significant_mask(pairs, alpha).loc[mine.index]
    assert set(names[mask]) == reference["found"], "not the same significant taxa"
    counts = mg.count_significant(pairs, alpha)
    row = counts[(counts["level"] == mg.LEAVES) & (counts["group_a"] == a) & (counts["group_b"] == b)].iloc[0]
    assert row["significant"] == len(reference["found"])
    assert row["higher_in_b"] == sum(group == b for group in reference["higher"].values())
    for index, name in names[mask].items():
        assert mine.loc[index, "q"] == pytest.approx(reference["q"][name], rel=0, abs=1e-12), name
        assert mine.loc[index, "higher_in"] == reference["higher"][name], name


# --- the match to miMic -----------------------------------------------------------------------

@pytest.mark.parametrize("alpha", [0.05, STRICT])
def test_leaves_match_mimic_on_every_pair(overview, planted_features, groups, tmp_path, alpha):
    found = []
    for a, b in PAIRS:
        reference = authors_leaves(planted_features, groups, a, b, alpha, tmp_path / f"{a}{b}")
        assert_matches(overview.pairs, a, b, reference, alpha)
        found.append(len(reference["found"]))
    assert tuple(found) == EXPECTED_LEAVES[alpha]


def test_with_two_groups_the_leaves_are_mimics_leaf_path(original_features, example, tmp_path):
    labels = example[2].astype(str)
    result = mg.group_overview(original_features, labels)
    reference = authors_leaves(original_features, labels, "0", "1", 0.05, tmp_path)
    assert_matches(result.pairs, "0", "1", reference, 0.05)
    # The tree test finds some of these leaves too, so u_test_without_mimic alone is not all of them.
    both = set(pd.read_pickle(tmp_path / "miMic&Utest.pkl").index)
    assert both and len(pd.read_pickle(tmp_path / "u_test_without_mimic.pkl")) < len(reference["found"])


def _bh_of_the_nominally_significant_only(p):
    """A wrong FDR family: only the taxa with a raw p below 0.05."""
    from statsmodels.stats.multitest import multipletests

    q = np.array(p, dtype=float)
    low = q < 0.05
    if low.any():
        q[low] = multipletests(q[low], method="fdr_bh")[1]
    return q


@pytest.mark.parametrize("mutation", ["fdr_family", "constant_taxa_kept"])
def test_the_match_check_catches_a_wrong_step_one(planted_features, groups, tmp_path, monkeypatch, mutation):
    reference = authors_leaves(planted_features, groups, "A", "B", 0.05, tmp_path)
    assert_matches(mg.group_overview(planted_features, groups).pairs, "A", "B", reference, 0.05)
    if mutation == "fdr_family":
        monkeypatch.setattr(mg, "_fdr", _bh_of_the_nominally_significant_only)
    else:
        monkeypatch.setattr(mg, "drop_constant_features", lambda features, reference=None: (features, []))
    with pytest.raises(AssertionError):
        assert_matches(mg.group_overview(planted_features, groups).pairs, "A", "B", reference, 0.05)


def test_dropping_a_leaf_with_a_significant_descendant_depends_on_the_threshold():
    taxa = ["Bacteria;Firmicutes;Clostridia", "Bacteria;Firmicutes;Clostridia;Clostridiales"]
    pairs = pd.DataFrame({"level": mg.LEAVES, "taxon": taxa, "group_a": "A", "group_b": "B",
                          "p": [0.001, 0.002], "q": [0.01, 0.03], "higher_in": "A"})
    assert list(mg.significant_mask(pairs, 0.05)) == [False, True]   # the leaf under it is significant
    assert list(mg.significant_mask(pairs, STRICT)) == [True, False]  # it is not, so the leaf above counts
    for alpha in (0.05, STRICT):
        assert mg.count_significant(pairs, alpha)["significant"].tolist() == [1]


# --- random, planted and constant taxa --------------------------------------------------------

def test_random_groups_give_almost_nothing(original_features):
    pair_families, kw_families = [], []
    for seed in SHUFFLE_SEEDS:
        labels = md.random_groups(original_features.index, seed=seed)
        result = mg.group_overview(original_features, labels)
        pair_families += list(result.counts["significant"] > 0)
        kw_families += list(result.nodes.groupby("level")["kw_q"].min() < 0.05)
    assert len(pair_families) == len(SHUFFLE_SEEDS) * len(PAIRS) * len(mg.LEVELS)
    print(f"families with a significant taxon: pairs {sum(pair_families)}/{len(pair_families)}, "
          f"Kruskal-Wallis {sum(kw_families)}/{len(kw_families)}")
    assert np.mean(pair_families) <= MAX_SHARE_WITH_HITS
    assert np.mean(kw_families) <= MAX_SHARE_WITH_HITS


def _species_rows(pairs: pd.DataFrame, species: str) -> pd.DataFrame:
    """The rows of one species (MIPMLP writes 's__coli' as '...;coli_0;'), at species and leaves."""
    end = pairs["taxon"].str.rstrip(";").str.split(";").str[-1]
    rows = pairs[end.str.fullmatch(species.removeprefix("s__") + r"_\d+") & pairs["level"].isin(["species", mg.LEAVES])]
    assert len(rows), species
    return rows


def _pair(rows: pd.DataFrame, a: str, b: str, level: str = mg.LEAVES) -> pd.Series:
    hit = rows[(rows["group_a"] == a) & (rows["group_b"] == b) & (rows["level"] == level)]
    assert len(hit) == 1
    return hit.iloc[0]


def test_planted_taxa_are_found_in_the_right_pairs(overview):
    for species in FOUR:
        rows = _species_rows(overview.pairs, species)
        for a, b in (("A", "B"), ("A", "C")):
            row = _pair(rows, a, b)
            assert row["significant"] and row["higher_in"] == "A", (species, a, b)
        in_bc = rows[(rows["group_a"] == "B") & (rows["group_b"] == "C")]
        assert set(in_bc["level"]) == {"species", mg.LEAVES} and not in_bc["significant"].any(), species
    for species in md.PLANTED_TAXA:
        rows = _species_rows(overview.pairs, species)
        for a, b in (("A", "B"), ("A", "C")):
            assert _pair(rows, a, b)["higher_in"] == "A", (species, a, b)


def test_why_two_planted_taxa_are_weak(example, changed, groups):
    counts = example[0]
    for species in WEAK:
        column = md.columns_for(counts, (species,))[0]
        x, before = changed[column], counts[column]
        for other in "BC":
            a, b = x[groups == "A"], x[groups == other]
            assert (before[groups == "A"] > 0).mean() < (before[groups == other] > 0).mean()
            assert mannwhitneyu(a[a > 0], b[b > 0]).pvalue < 1e-5   # clear where the species is present
            assert mannwhitneyu(a, b).pvalue > 0.005                # weak once the zeros are counted


def test_taxa_constant_in_a_pair_are_not_counted_there(overview, planted_features, groups):
    only = [c for species in md.ONLY_TAXA for c in planted_features.columns
            if f";{species.removeprefix('s__')}_" in c]
    assert len(only) >= len(md.ONLY_TAXA)
    assert set(only) <= set(overview.dropped["A", "B"])
    assert not set(only) & set(overview.dropped["A", "C"]) and not set(only) & set(overview.dropped["B", "C"])

    def of_pair(pairs, a, b):
        return pairs[(pairs["group_a"] == a) & (pairs["group_b"] == b)].reset_index(drop=True)

    # A-B is exactly the run on a table that never had those columns.
    without = mg.group_overview(planted_features.drop(columns=only), groups)
    pd.testing.assert_frame_equal(of_pair(overview.pairs, "A", "B"), of_pair(without.pairs, "A", "B"))
    for species in md.ONLY_TAXA:
        rows = _species_rows(overview.pairs, species)
        assert rows[(rows["group_a"] == "A") & (rows["group_b"] == "B")].empty
        for a, b in (("A", "C"), ("B", "C")):
            row = _pair(rows, a, b)
            assert row["significant"] and row["higher_in"] == "C", (species, a, b)


def test_renaming_the_groups_changes_only_the_names(overview, planted_features, groups):
    mapping = {"A": 3, "B": 1, "C": 2}
    renamed = mg.group_overview(planted_features, md.relabel(groups, mapping))
    assert list(renamed.groups) == ["1", "2", "3"]
    back = {str(new): old for old, new in mapping.items()}

    def normalise(pairs, names):
        table = pairs.assign(
            pair=[" ".join(sorted((names.get(a, a), names.get(b, b)))) for a, b in
                  zip(pairs["group_a"], pairs["group_b"])],
            higher_in=pairs["higher_in"].map(lambda g: names.get(g, g)))
        return (table.drop(columns=["group_a", "group_b"])
                .sort_values(["pair", "level", "taxon"]).reset_index(drop=True))

    pd.testing.assert_frame_equal(normalise(renamed.pairs, back), normalise(overview.pairs, {}),
                                  check_exact=False, rtol=1e-12, atol=0)
    pd.testing.assert_frame_equal(renamed.nodes, overview.nodes, check_exact=False, rtol=1e-10, atol=0)


# --- coarser tables, the tables themselves and edge cases ------------------------------------

@pytest.mark.parametrize("level, ranks", [(6, ["phylum", "class", "order", "family", "genus"]), (2, ["phylum"])])
def test_a_coarser_table_gets_its_own_levels_and_the_leaves(preprocessed, changed, groups, tmp_path, level, ranks):
    features = preprocessed(changed, level)
    result = mg.group_overview(features, groups)
    assert list(dict.fromkeys(result.pairs["level"])) == [*ranks, mg.LEAVES]
    assert list(dict.fromkeys(result.nodes["level"])) == [*ranks, mg.LEAVES]
    for a, b in PAIRS:
        reference = authors_leaves(features, groups, a, b, 0.05, tmp_path / f"{a}{b}", full_run=level > 2)
        assert_matches(result.pairs, a, b, reference, 0.05)


def test_the_tables(overview):
    assert list(overview.nodes.columns) == mg.NODE_COLUMNS
    assert list(overview.pairs.columns) == mg.PAIR_COLUMNS
    assert list(overview.counts.columns) == mg.COUNT_COLUMNS
    assert overview.groups == {"A": 86, "B": 86, "C": 85}
    assert len(overview.counts) == len(PAIRS) * len(mg.LEVELS)
    counts = overview.counts
    assert (counts["higher_in_a"] + counts["higher_in_b"] == counts["significant"]).all()
    basis = overview.pairs.groupby("level")["basis"].unique()
    assert all(basis[level].tolist() == [mg.BASIS_PREVIEW] for level in mg.LEVELS[:-1])
    assert basis[mg.LEAVES].tolist() == [mg.BASIS_LEAVES]
    wide = mg.wide_table(overview)
    assert len(wide) == len(overview.nodes) and "q [A vs B]" in wide.columns


def test_a_constant_taxon_does_not_erase_its_family():
    values = pd.DataFrame({(2, "x"): [1.0, 1.0, 1.0, 1.0, 1.0, 1.0],
                           (2, "y"): [1.0, 2.0, 3.0, 10.0, 11.0, 12.0]}, index=list("abcdef"))
    labels = pd.Series(["A"] * 3 + ["B"] * 3, index=values.index)
    result = mg.pairwise_by_level(mg.Image(values, []), labels, "A", "B")
    assert result["q"].isna().tolist() == [True, False]
    assert mg.kruskal_by_level(mg.Image(values, []), labels)["kw_q"].isna().tolist() == [True, False]


def test_a_very_small_group_is_left_out_with_a_note(original_features):
    labels = md.random_groups(original_features.index)
    labels.iloc[:2] = "D"
    labels.iloc[2] = np.nan
    result = mg.group_overview(original_features, labels)
    assert list(result.groups) == ["A", "B", "C"] and sum(result.groups.values()) == len(labels) - 3
    assert any("'D'" in note for note in result.notes)
    with pytest.raises(UserFacingError):
        mg.group_overview(original_features, labels.where(labels == "A"))
