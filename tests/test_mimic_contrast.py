"""miMic on one chosen comparison of groups (engines/mimic_contrast.py).

Three data sets, all built from the miMic authors' example (tests/multigroup_data.py):

- split: the authors' real labels, their 1 split in two (A, B, C). miMic's tree test runs on A-B,
  only its leaf test finds something on A-C, and B-C (two random halves of one group) has nothing.
- planted: three random groups with taxa planted in A and taxa kept only in C.
- the authors' own two groups, for the identity checks.

miMic's leaf results on a comparison must be those of step 1 (engines/mimic_groups.py, itself
checked against miMic in test_mimic_groups.py) at the same threshold.
"""

from __future__ import annotations

import dataclasses
import re

import numpy as np
import pandas as pd
import pytest

from microplatform import workflows
from microplatform.core.contract import LABEL_COLUMN
from microplatform.core.errors import UserFacingError
from microplatform.core.inputs import sort_uploads
from microplatform.engines import mimic_contrast as mc
from microplatform.engines import mimic_groups as mg
from microplatform.engines.labels import native_tag
from microplatform.engines.mimic import LEAF_ONLY, MimicEngine, load_mimic
from tests import multigroup_data as md

PAIRS = [("A", "B"), ("A", "C"), ("B", "C")]
STRICT = 0.0167
# Significant leaves per pair (A-B, A-C, B-C).
EXPECTED = {"split": {0.05: (85, 83, 0), STRICT: (63, 62, 0)},
            "planted": {0.05: (5, 9, 4), STRICT: (5, 8, 4)}}
EXTRA_KEYS = ("extension", "contrast", "threshold_reason")


def _at(value: float) -> mc.Threshold:
    return mc.Threshold(value, "set by the test")


# --- data --------------------------------------------------------------------------------------

@pytest.fixture(scope="module")
def example():
    return md.load_example()


@pytest.fixture(scope="module")
def dataset(tmp_path_factory, example):
    """The contract's ``Dataset`` for a counts table and labels, through the real upload path."""
    root = tmp_path_factory.mktemp("mimic_contrast")
    _, taxonomy, _ = example

    def build(counts, labels):
        run = workflows.start_run(root / "runs", sort_uploads(md.to_upload(counts, taxonomy, labels)))
        return workflows.build_dataset(run, cache_dir=root / "cache")[0]

    return build


@pytest.fixture(scope="module")
def authors(dataset, example):
    counts, _, tag = example
    return dataset(counts, tag)


@pytest.fixture(scope="module")
def split(dataset, example):
    counts, _, tag = example
    return dataset(counts, md.split_real(tag))


@pytest.fixture(scope="module")
def planted_groups(example):
    return md.random_groups(example[0].index)


@pytest.fixture(scope="module")
def planted(dataset, example, planted_groups):
    changed = md.only_in_group(md.planted(example[0], planted_groups), planted_groups)
    return dataset(changed, planted_groups)


@pytest.fixture(scope="module")
def overviews(split, planted):
    return {"split": mg.group_overview(split.features, split.labels),
            "planted": mg.group_overview(planted.features, planted.labels)}


@pytest.fixture(scope="module")
def run_of(tmp_path_factory, split, planted):
    """One run per (data set, side A, side B, threshold), kept for the tests that share it."""
    data = {"split": split, "planted": planted}
    done = {}

    def run(name, a, b, threshold: mc.Threshold):
        key = (name, a, b, threshold)
        if key not in done:
            done[key] = mc.run_contrast(data[name], mc.Contrast(a, b), threshold, tmp_path_factory.mktemp("work"))
        return done[key]

    return run


# --- what a result says ------------------------------------------------------------------------

def _renamed(names) -> list[str]:
    load_mimic()
    from mimic_da.miMic_test import create_list_of_names

    return create_list_of_names(list(names))


def _found(result) -> pd.DataFrame:
    return pd.concat([result.tables["significant_taxa"], result.tables["leaf_test_only"]], ignore_index=True)


def _leaf_hits(result) -> pd.DataFrame:
    """miMic's leaf test in an engine result: the leaves only it found, and those the tree test found too."""
    found = _found(result)
    return found[found["found_by"].isin([LEAF_ONLY, "tree path and leaf test"])].set_index("taxon")


def assert_step2_matches_step1(result, overview, a, b, alpha) -> int:
    pairs = overview.pairs
    mine = pairs[(pairs["level"] == mg.LEAVES) & (pairs["group_a"] == a) & (pairs["group_b"] == b)]
    significant = mine[mg.significant_mask(pairs, alpha).loc[mine.index]]
    expected = significant.set_index(pd.Index(_renamed(significant["taxon"])))
    got = _leaf_hits(result)
    assert set(got.index) == set(expected.index), "not the same significant leaves"
    counts = mg.count_significant(pairs, alpha)
    row = counts[(counts["level"] == mg.LEAVES) & (counts["group_a"] == a) & (counts["group_b"] == b)].iloc[0]
    assert len(got) == row["significant"]
    assert (got["direction"] == f"higher in '{a}'").sum() == row["higher_in_a"]
    for name, hit in got.iterrows():
        assert hit["direction"] == f"higher in '{expected.loc[name, 'higher_in']}'", name
        if hit["found_by"] == LEAF_ONLY:  # for a leaf the tree test found too, miMic reports the tree's p
            assert hit["p"] == pytest.approx(expected.loc[name, "q"], rel=0, abs=1e-12), name
    return len(got)


def assert_side_a_is_blue(result, contrast: mc.Contrast) -> None:
    """miMic draws a positive score blue: that must be what is higher in side A."""
    found = _found(result)
    assert len(found)
    in_a = found["direction"] == f"higher in '{contrast.name_a}'"
    assert ((found["statistic"] > 0) == in_a).all(), "side A is not the blue side"
    assert (found.loc[~in_a, "direction"] == f"higher in '{contrast.name_b}'").all()
    assert result.record["label_coding"] == {"0": contrast.name_b, "1": contrast.name_a}


def assert_same_result(mine, theirs, reason: str) -> None:
    """Everything an engine result holds, except the reason of the threshold written after it."""
    def text(value):
        return value.replace(f", {reason}", "") if isinstance(value, str) else value

    assert [text(line) for line in mine.summary] == theirs.summary
    assert list(mine.tables) == list(theirs.tables)
    for name in theirs.tables:
        pd.testing.assert_frame_equal(mine.tables[name], theirs.tables[name], check_exact=True)
    assert {k: v for k, v in mine.record.items() if k not in EXTRA_KEYS} == theirs.record
    assert (mine.notes, mine.highlight, mine.figure_note) == (theirs.notes, theirs.highlight, theirs.figure_note)
    for kind in ("figures", "rendered"):
        assert len(getattr(mine, kind)) == len(getattr(theirs, kind)) > 0
        for one, other in zip(getattr(mine, kind), getattr(theirs, kind)):
            for field in dataclasses.fields(other):
                x, y = getattr(one, field.name), getattr(other, field.name)
                if isinstance(y, pd.DataFrame):
                    pd.testing.assert_frame_equal(x, y, check_exact=True)
                elif field.name in ("svg", "png"):
                    assert x.read_bytes() == y.read_bytes(), field.name  # byte for byte
                elif field.name == "originals":
                    assert [(f, p.read_bytes()) for f, p in x] == [(f, p.read_bytes()) for f, p in y]
                else:
                    assert text(x) == y, field.name


# --- the existing path -------------------------------------------------------------------------

def test_two_groups_as_a_comparison_give_exactly_the_existing_run(authors, tmp_path):
    threshold = mc.contrast_threshold([mc.Contrast("1", "0")], authors.labels, planned=True)
    mine = mc.run_contrast(authors, mc.Contrast("1", "0"), threshold, tmp_path / "comparison")
    theirs = MimicEngine().run(authors, tmp_path / "existing")
    assert theirs.record["post_hoc_start"] == "1" and theirs.rendered
    assert_same_result(mine, theirs, mc.PLANNED)


def test_two_merged_groups_against_one_give_the_authors_comparison(authors, split, tmp_path):
    """B + C (the authors' 1) against A (their 0): every number of the authors' own run."""
    contrast = mc.Contrast(("B", "C"), "A")
    threshold = mc.contrast_threshold([contrast], split.labels, planned=True)
    mine = mc.run_contrast(split, contrast, threshold, tmp_path / "comparison")

    # The existing path on the same two groups, under the same names: identical in everything.
    named = authors.labels.map({0: "A", 1: "B + C"}).rename(LABEL_COLUMN)
    assert_same_result(mine, MimicEngine().run(dataclasses.replace(authors, labels=named), tmp_path / "named"),
                       mc.PLANNED)

    # And against the authors' own labels (0/1): the same taxa, p, scores, directions and tree.
    original = MimicEngine().run(authors, tmp_path / "original")
    names = {"higher in 'B + C'": "higher in '1'", "higher in 'A'": "higher in '0'"}
    for table in ("significant_taxa", "leaf_test_only"):
        renamed = mine.tables[table].assign(direction=mine.tables[table]["direction"].map(names))
        pd.testing.assert_frame_equal(renamed, original.tables[table], check_exact=True)
    pd.testing.assert_frame_equal(mine.tables["apriori_test"], original.tables["apriori_test"], check_exact=True)
    assert mine.rendered[0].svg.read_bytes() == original.rendered[0].svg.read_bytes()


# --- the match to step 1 -----------------------------------------------------------------------

@pytest.mark.parametrize("name", ["split", "planted"])
@pytest.mark.parametrize("alpha", [0.05, STRICT])
def test_leaves_match_step_one_on_every_pair(run_of, overviews, name, alpha):
    counts = tuple(assert_step2_matches_step1(run_of(name, a, b, _at(alpha)), overviews[name], a, b, alpha)
                   for a, b in PAIRS)
    print(f"{name} at {alpha}: {counts}")
    assert counts == EXPECTED[name][alpha]


def test_the_split_data_reach_all_three_states_of_mimic(run_of):
    states = {(a, b): run_of("split", a, b, _at(0.05)).record["post_hoc_start"] for a, b in PAIRS}
    assert states == {("A", "B"): "1", ("A", "C"): "noAnova", ("B", "C"): "nosignificant"}
    tree = run_of("split", "A", "B", _at(0.05))
    assert tree.record["significant_taxa"] and tree.rendered  # the tree test's result and its cladogram
    leaves_only = run_of("split", "A", "C", _at(0.05))
    assert leaves_only.record["significant_taxa"] == 0 and leaves_only.record["leaf_test_only"] == 83


@pytest.mark.parametrize("alpha", [0.05, STRICT])
def test_two_random_halves_of_one_group_give_no_significant_leaves(run_of, overviews, alpha):
    result = run_of("split", "B", "C", _at(alpha))
    assert _found(result).empty
    counts = mg.count_significant(overviews["split"].pairs, alpha)
    row = counts[(counts["level"] == mg.LEAVES) & (counts["group_a"] == "B") & (counts["group_b"] == "C")]
    assert row["significant"].tolist() == [0]


def test_the_image_is_the_one_step_one_builds(split, tmp_path, monkeypatch):
    load_mimic()
    import samba

    build, built = samba.micro2matrix, []

    def recording(table, folder, save):
        out = build(table, folder, save=save)
        built.append((table.copy(), out))
        return out

    monkeypatch.setattr(samba, "micro2matrix", recording)
    mc.run_contrast(split, mc.Contrast("A", "C"), _at(0.05), tmp_path)
    mg.pair_image(split.features, split.labels, "A", "C")
    assert len(built) == 2
    (table, (arrays, names, ordered)), (other_table, (other_arrays, other_names, other_ordered)) = built
    pd.testing.assert_frame_equal(table, other_table, check_exact=True)
    np.testing.assert_array_equal(arrays, other_arrays)
    np.testing.assert_array_equal(names, other_names)
    pd.testing.assert_frame_equal(ordered, other_ordered, check_exact=True)


# --- the sides ---------------------------------------------------------------------------------

def _markers(result) -> tuple[int, int]:
    """Blue and red markers in miMic's cladogram."""
    svg = result.rendered[0].svg.read_text()
    return tuple(len(re.findall(f'fill="{colour}"', svg)) for colour in ("#0000ff", "#ff0000"))


def test_swapping_the_sides_keeps_the_taxa_and_swaps_the_colours(run_of):
    one, other = run_of("split", "A", "B", _at(0.05)), run_of("split", "B", "A", _at(0.05))
    assert_side_a_is_blue(one, mc.Contrast("A", "B"))
    assert_side_a_is_blue(other, mc.Contrast("B", "A"))
    for name in ("significant_taxa", "leaf_test_only"):
        a, b = (r.tables[name].set_index("taxon").sort_index() for r in (one, other))
        pd.testing.assert_frame_equal(a[["p", "direction", "found_by"]], b[["p", "direction", "found_by"]],
                                      check_exact=False, rtol=1e-12, atol=0)
        # miMic's score is centred half a pair off, so the swapped score is 1 - score, not -score.
        np.testing.assert_allclose(b["statistic"], 1 - a["statistic"], rtol=0, atol=1e-9)
    blue, red = _markers(one)
    assert blue and red and _markers(other) == (red, blue)


def test_group_names_read_as_numbers_match_names_chosen_as_text(dataset, example, planted_groups, planted,
                                                               overviews, tmp_path):
    changed = md.only_in_group(md.planted(example[0], planted_groups), planted_groups)
    data = dataset(changed, md.relabel(planted_groups, {"A": 3, "B": 1, "C": 2}))
    assert pd.api.types.is_numeric_dtype(data.labels)
    contrast = mc.Contrast("3", "1")  # the planted A against B
    assert contrast == mc.Contrast((3,), 1.0)
    result = mc.run_contrast(data, contrast, _at(0.05), tmp_path)
    assert_side_a_is_blue(result, contrast)
    reference = mc.run_contrast(planted, mc.Contrast("A", "B"), _at(0.05), tmp_path / "letters")
    a, b = _found(result), _found(reference)
    pd.testing.assert_frame_equal(a[["taxon", "statistic", "p"]], b[["taxon", "statistic", "p"]])
    assert len(a) == EXPECTED["planted"][0.05][0]


# --- refusals and thresholds -------------------------------------------------------------------

@pytest.mark.parametrize("sides, message", [
    (((), "A"), "has no group"),
    (("A", ()), "has no group"),
    ((("A", "B"), "B"), "both sides"),
    (("A", "Z"), "no group 'Z'"),
    (("A", "D"), "fewer than 3 samples"),
])
def test_a_wrong_comparison_is_refused(split, tmp_path, sides, message):
    labels = split.labels.copy()
    labels.iloc[:2] = "D"
    with pytest.raises(UserFacingError, match=message) as error:
        mc.run_contrast(dataclasses.replace(split, labels=labels), mc.Contrast(*sides), _at(0.05), tmp_path)
    assert error.value.fix


def test_a_small_group_is_fine_inside_a_large_enough_side(split):
    labels = split.labels.copy()
    labels.iloc[:2] = "D"
    tag, coding = mc.contrast_tag(labels, mc.Contrast(("A", "D"), "B"))
    assert coding == {"0": "B", "1": "A + D"}
    assert len(tag) == labels.isin(["A", "B", "D"]).sum() and set(tag[LABEL_COLUMN]) == {0, 1}
    assert tag.index.equals(labels.index[labels.isin(["A", "B", "D"])])  # in the table's order


def test_comparisons_need_group_labels(split, tmp_path):
    for data, message in ((dataclasses.replace(split, labels=None, label_kind=None), "needs a labels file"),
                          (dataclasses.replace(split, label_kind="continuous"), "names groups")):
        with pytest.raises(UserFacingError, match=message):
            mc.run_contrast(data, mc.Contrast("A", "B"), _at(0.05), tmp_path)


def test_the_threshold(split):
    ab, ac, bc = (mc.Contrast(*pair) for pair in PAIRS)
    merged = mc.Contrast("A", ("B", "C"))
    assert mc.contrast_threshold([ab], split.labels, planned=True) == mc.Threshold(0.05, mc.PLANNED)
    assert mc.contrast_threshold([ab, merged], split.labels, planned=True).value == 0.05
    for chosen, k in (([ab], 1), ([ab, bc], 2), ([ab, ac, bc], 3)):
        threshold = mc.contrast_threshold(chosen, split.labels, planned=False)
        assert threshold.value == 0.05 * (k / 3)
        assert threshold.reason == f"chosen after the overview: {k} of 3 pairs"
    assert mc.contrast_threshold([ab, ac, bc], split.labels, planned=False).value == 0.05

    eight = md.random_groups(split.labels.index, names=tuple("ABCDEFGH"))
    for k in (1, 5):
        chosen = [mc.Contrast("A", other) for other in "BCDEF"[:k]]
        assert mc.contrast_threshold(chosen, eight, planned=False).value == 0.05 * (k / 28)


@pytest.mark.parametrize("chosen, planned, message", [
    ([("A", "B"), ("A", "B")], True, "chosen twice"),
    ([("A", "B"), ("B", "A")], True, "chosen twice"),
    ([("A", "B"), ("B", "A")], False, "chosen twice"),
    ([("A", ("B", "C"))], False, "planned before"),
    ([("A", "B"), (("A", "B"), "C")], False, "planned before"),
    ([("A", "Z")], False, "no group 'Z'"),
    ([], False, "No comparison"),
])
def test_a_wrong_choice_is_refused(split, chosen, planned, message):
    with pytest.raises(UserFacingError, match=message):
        mc.contrast_threshold([mc.Contrast(*sides) for sides in chosen], split.labels, planned=planned)


def test_the_number_of_pairs_is_the_overviews(authors):
    labels = md.random_groups(authors.features.index)
    labels.iloc[:2] = "D"  # too small to be compared
    overview = mg.group_overview(authors.features, labels)
    threshold = mc.contrast_threshold([mc.Contrast("A", "B")], labels, planned=False)
    assert len(overview.dropped) == 3
    assert threshold.reason.endswith(f"1 of {len(overview.dropped)} pairs")


# --- what is written ---------------------------------------------------------------------------

def test_the_record_and_texts_carry_the_exact_threshold_and_the_coding(run_of, split, overviews):
    threshold = mc.contrast_threshold([mc.Contrast("A", "B")], split.labels, planned=False)
    result = run_of("split", "A", "B", threshold)
    record = result.record
    assert record["threshold_p"] == 0.05 * (1 / 3) and record["threshold_p"] != STRICT
    assert record["label_coding"] == {"0": "B", "1": "A"}
    assert record["extension"] == "platform"
    assert record["contrast"] == {"side_a": ["A"], "side_b": ["B"]}
    assert record["threshold_reason"] == "chosen after the overview: 1 of 3 pairs"
    shown = "p < 0.0167, chosen after the overview: 1 of 3 pairs"
    assert any(shown in line for line in result.summary)
    assert shown in result.figures[0].caption and shown in result.rendered[0].caption
    apriori = result.tables["apriori_test"]
    assert (apriori["significant"] == (apriori["p"] < threshold.value)).all()
    assert_step2_matches_step1(result, overviews["split"], "A", "B", threshold.value)


# --- the checks catch a wrong step two ---------------------------------------------------------

def test_the_match_check_catches_an_ignored_threshold(split, overviews, tmp_path, monkeypatch):
    real = mc.run_mimic
    monkeypatch.setattr(mc, "run_mimic", lambda *args, **kwargs: real(*args, **{**kwargs, "threshold": 0.05}))
    result = mc.run_contrast(split, mc.Contrast("A", "B"), _at(STRICT), tmp_path)
    with pytest.raises(AssertionError, match="not the same significant leaves"):
        assert_step2_matches_step1(result, overviews["split"], "A", "B", STRICT)


def test_the_side_check_catches_the_sorted_order_coding(split, tmp_path, monkeypatch):
    def sorted_coding(labels, contrast):
        chosen = labels[labels.isin(contrast.side_a + contrast.side_b)]
        return native_tag(chosen, "binary")

    monkeypatch.setattr(mc, "contrast_tag", sorted_coding)
    result = mc.run_contrast(split, mc.Contrast("A", "B"), _at(0.05), tmp_path)
    with pytest.raises(AssertionError, match="side A is not the blue side"):
        assert_side_a_is_blue(result, mc.Contrast("A", "B"))
