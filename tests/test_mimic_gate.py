"""miMic's a-priori test ("gate") when it passes at species level only.

The authors' plot-mode table of the gate has no species row, so without the platform's addition such a run is
reported as "no link at any level". The cases are real: the authors' example with shuffled labels, with seeds
for which every level above species stays above 0.05 and species does not.
"""

import contextlib
import io

import numpy as np
import pandas as pd
import pytest

from microplatform.engines import mimic
from microplatform.engines.base import EngineResult
from microplatform.engines.mimic_contrast import Contrast
from tests import multigroup_data as md

SPECIES_ONLY_TREE = 41      # the gate passes at species only, and the tree test finds taxa
SPECIES_ONLY_NOTHING = 13   # the gate passes at species only, and nothing is found after it
NEVER = 1                   # the gate passes at no level


@pytest.fixture(scope="module")
def features():
    from MIPMLP import preprocess

    table = preprocess(pd.read_csv(md.EXAMPLE / "for_process.csv"), taxnomy_group="sub PCA")
    table.index = table.index.astype(str)
    return table


def shuffled(features, seed) -> pd.DataFrame:
    labels = md.load_example()[2].to_numpy()
    return pd.DataFrame({"Tag": np.random.default_rng(seed).permutation(labels)}, index=features.index)


def run(features, seed, tmp_path) -> EngineResult:
    return mimic.run_mimic(features, shuffled(features, seed), {"0": "0", "1": "1"}, "binary", 7, tmp_path)


def authors(features, seed, folder):
    """The authors' own two answers for the same data: plot-mode table and test-mode P."""
    _, anova = mimic.load_mimic()
    import samba

    tag = shuffled(features, seed)
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        out = samba.micro2matrix(features, str(folder), save=False)
        table = anova(out, str(folder), tag, mode="plot", eval="man", threshold_p=0.05)
        p = anova(out, str(folder), tag, mode="test", eval="man", threshold_p=0.05)
    return table, p


@pytest.fixture(scope="module")
def with_tree(features, tmp_path_factory):
    return run(features, SPECIES_ONLY_TREE, tmp_path_factory.mktemp("gate"))


def test_the_species_row_is_added_with_the_authors_value_and_nothing_else_changes(features, with_tree, tmp_path):
    theirs, p = authors(features, SPECIES_ONLY_TREE, tmp_path)
    # the authors' table: seven rows, none significant, although their test passed
    assert list(theirs.index) == [1, 2, 3, 4, 5, 6, 7] and not (theirs["nested-p"].astype(float) < 0.05).any()
    assert p < 0.05
    table = with_tree.tables["apriori_test"]
    assert list(table["level"]) == mimic._LEVELS
    assert list(table["significant"]) == [False] * 7 + [True]
    assert table["p"].iloc[-1] == p
    np.testing.assert_array_equal(table["p"].iloc[:7].to_numpy(), theirs["nested-p"].astype(float).to_numpy())
    assert with_tree.record["apriori_species_row"] == mimic.SPECIES_ROW_RECORD


def test_the_summary_says_the_gate_passed_at_species(with_tree):
    text = " ".join(with_tree.summary)
    assert "at the species level" in text and "found no link" not in text
    assert len(with_tree.tables["significant_taxa"]) == 2


@pytest.mark.parametrize("seed", [SPECIES_ONLY_NOTHING, NEVER])
def test_the_table_has_a_species_row_only_when_species_passed(features, tmp_path, seed):
    result = run(features, seed, tmp_path)
    passed = seed == SPECIES_ONLY_NOTHING
    table = result.tables["apriori_test"]
    assert ("Species" in set(table["level"])) == passed
    assert ("apriori_species_row" in result.record) == passed
    assert ("found no link" in " ".join(result.summary)) == (not passed)


def test_a_table_that_already_shows_a_passing_level_is_left_alone():
    levels = pd.DataFrame({"nested-p": [0.5, 0.01, 0.5, 0.5, 0.5, 0.5, 0.5]}, index=range(1, 8))

    def never(*args, **kwargs):
        raise AssertionError("the gate must not be run again")

    same, added = mimic._with_species_row(levels, never, (np.zeros((2, 8, 3)),), "x", None, "man", 0.05)
    assert same is levels and not added


def planned_line(start, gate_passed, tree, leaf) -> str:
    result = EngineResult(summary=[], record={"post_hoc_start": start}, tables={
        "significant_taxa": pd.DataFrame(index=range(tree)), "leaf_test_only": pd.DataFrame(index=range(leaf)),
        "apriori_test": pd.DataFrame({"significant": [False, gate_passed]})})
    return mimic._planned_line(Contrast(("A",), ("B",)), result)


@pytest.mark.parametrize("start", ["noAnova", "nosignificant"])
def test_the_planned_line_tells_a_failed_gate_from_an_empty_tree(start):
    failed = planned_line(start, False, 0, 3)
    assert "did not pass" in failed and "found 3 taxa" in failed
    empty = planned_line(start, True, 0, 3)
    assert "test passed, but its tree test found no significant taxa" in empty and "did not pass" not in empty
    assert "found 3 taxa" in empty


def test_the_planned_line_with_taxa_is_unchanged():
    assert planned_line("1", True, 4, 2).endswith("4 taxa by miMic's tree test; the leaf test alone found 2 more (listed separately).")
