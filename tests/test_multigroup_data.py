"""Checks of the test data for the multi-group miMic extension (tests/multigroup_data.py).

Step A of the plan: before any new package code, make sure the data sets the later checks
rely on really are what they claim to be, both as uploaded and after MIPMLP.
"""

import numpy as np
import pandas as pd
import pytest

from microplatform import workflows
from microplatform.core.inputs import sort_uploads
from tests import multigroup_data as md


@pytest.fixture(scope="module")
def example():
    return md.load_example()


@pytest.fixture(scope="module")
def groups(example):
    counts, _, _ = example
    return md.random_groups(counts.index)


# --- the builders, on the raw counts (fast) -------------------------------------------------

def test_the_example_is_the_authors_data(example):
    counts, taxonomy, tag = example
    assert counts.shape == (257, 263)
    assert len(taxonomy) == 263 and taxonomy.index.equals(counts.columns)
    assert tag.value_counts().to_dict() == {1: 137, 0: 120}
    assert list(tag.index) == list(counts.index)


def test_random_groups_are_three_balanced_groups_and_repeatable(example, groups):
    counts, _, _ = example
    assert sorted(groups.value_counts().to_list()) == [85, 86, 86]
    assert groups.index.equals(counts.index)
    pd.testing.assert_series_equal(groups, md.random_groups(counts.index))      # same seed, same groups
    assert not groups.equals(md.random_groups(counts.index, seed=md.SEED + 1))   # another seed differs


def test_random_groups_have_no_link_to_the_real_labels(example, groups):
    _, _, tag = example
    share_of_ones = pd.crosstab(groups, tag, normalize="index")[1]
    assert share_of_ones.between(0.40, 0.67).all()  # overall share is 137/257 = 0.53


def test_planting_multiplies_the_chosen_taxa_in_one_group_only(example, groups):
    counts, _, _ = example
    changed = md.planted(counts, groups)
    cols = md.columns_for(counts, md.PLANTED_TAXA)
    in_group = groups == md.PLANTED_GROUP
    np.testing.assert_array_equal(changed.loc[in_group, cols], counts.loc[in_group, cols] * md.PLANTED_FACTOR)
    pd.testing.assert_frame_equal(changed.loc[~in_group], counts.loc[~in_group])
    pd.testing.assert_frame_equal(changed.drop(columns=cols), counts.drop(columns=cols))


def test_only_in_group_taxa_are_zero_in_the_other_two_groups(example, groups):
    counts, _, _ = example
    changed = md.only_in_group(counts, groups)
    cols = md.columns_for(counts, md.ONLY_TAXA)
    others = groups != md.ONLY_GROUP
    assert (changed.loc[others, cols] == 0).all().all()
    assert ((changed.loc[~others, cols] > 0).sum() >= 30).all()  # common enough in their group to survive
    pd.testing.assert_frame_equal(changed.drop(columns=cols), counts.drop(columns=cols))


def test_planted_and_constant_taxa_do_not_overlap():
    assert not set(md.PLANTED_TAXA) & set(md.ONLY_TAXA)
    assert md.PLANTED_GROUP != md.ONLY_GROUP


def test_split_real_splits_the_authors_ones_in_two(example):
    _, _, tag = example
    split = md.split_real(tag)
    assert split.value_counts().to_dict() == {"A": 120, "B": 68, "C": 69}
    assert ((split == "A") == (tag == 0)).all()
    pd.testing.assert_series_equal(split, md.split_real(tag))  # same seed, same split


def test_relabelling_keeps_the_same_partition(groups):
    renamed = md.relabel(groups, {"A": 3, "B": 1, "C": 2})
    assert set(renamed) == {1, 2, 3}
    for old, new in {"A": 3, "B": 1, "C": 2}.items():
        assert (groups == old).equals(renamed == new)


# --- as a user would upload them, and after MIPMLP -----------------------------------------

def _upload(tmp_path, counts, taxonomy, labels):
    return workflows.start_run(tmp_path / "runs", sort_uploads(md.to_upload(counts, taxonomy, labels)))


def test_the_two_group_upload_holds_exactly_the_authors_numbers(tmp_path, example):
    """So the identity check (two groups = today's miMic) compares like with like."""
    counts, taxonomy, tag = example
    run = _upload(tmp_path, counts, taxonomy, tag)
    authors = workflows.start_run(tmp_path / "authors", sort_uploads(
        [(p.name, p.read_bytes()) for p in (md.EXAMPLE / "for_process.csv", md.EXAMPLE / "tag.csv")]))
    pd.testing.assert_frame_equal(run.counts(), authors.counts())
    assert workflows.describe(run).labels.kind == "binary"


@pytest.mark.parametrize("names", [("A", "B", "C"), (3, 1, 2)])
def test_three_groups_are_read_as_three_or_more_groups(tmp_path, example, names):
    counts, taxonomy, _ = example
    labels = md.random_groups(counts.index, names=names)
    run = _upload(tmp_path, counts, taxonomy, labels)
    assert workflows.describe(run).labels.kind == "categorical"


@pytest.fixture(scope="module")
def processed(tmp_path_factory, example, groups):
    """MIPMLP's table for the data set with both changes (planted in A, only-in-C taxa)."""
    counts, taxonomy, _ = example
    changed = md.only_in_group(md.planted(counts, groups), groups)
    root = tmp_path_factory.mktemp("processed")
    run = _upload(root, changed, taxonomy, groups)
    dataset, _ = workflows.build_dataset(run, cache_dir=root / "cache")
    return dataset


def _feature(features, species):
    """MIPMLP drops the rank prefixes and numbers the sub-PCA components: 's__bromii' -> ';bromii_0;'."""
    name = species.removeprefix("s__")
    hits = [c for c in features.columns if f";{name}_" in c]
    assert len(hits) == 1, f"{species}: expected one feature after MIPMLP, found {hits}"
    return features[hits[0]]


def test_after_mipmlp_each_planted_taxon_is_its_own_feature_and_higher_in_its_group(processed, groups):
    features = processed.features
    for species in md.PLANTED_TAXA:
        values = _feature(features, species)
        by_group = values.groupby(groups.loc[features.index]).median()
        assert by_group.idxmax() == md.PLANTED_GROUP, species


def test_after_mipmlp_only_in_group_taxa_are_constant_in_the_other_pair(processed, groups):
    features = processed.features
    others = groups.loc[features.index] != md.ONLY_GROUP
    for species in md.ONLY_TAXA:
        values = _feature(features, species)
        assert values[others].nunique() == 1, species      # constant inside the A-B pair
        assert values[~others].nunique() > 1, species       # but not in the pairs with C
