"""A taxon that is constant in every sample miMic tests is left out first (engines/mimic.py,
``drop_constant_features``).

Found 2026-12-03 (multi-group plan, the user's addition A): a constant taxon gives a NaN p-value,
and one NaN in ``multipletests`` silently makes the whole family NaN. On the authors' example
(two groups) through today's path, the leaf test lost every taxon, with no error:
- S2, 29 samples without a label and one taxon zero in every labelled sample: leaf test 0 instead
  of 19 (tree 89 either way);
- S3, an already-processed table with one constant column: leaf test 0 instead of 50 (tree 64).
The reference for the fix is "as if the column had never been there": the same upload without it.
(The tree's sister correction compares with the same NaN, so it could keep sisters it should drop;
that did not happen in these cases: the tree results equal the reference.)
"""

import pandas as pd
import pytest

from microplatform import workflows
from microplatform.core.inputs import sort_uploads
from microplatform.engines.mimic import drop_constant_features
from tests import multigroup_data as md

SPECIES = "s__bromii"
UNLABELLED_EVERY = 9  # every 9th sample has no label (29 of 257)


# --- the rule itself ------------------------------------------------------------------------

def test_only_columns_with_a_single_value_are_dropped():
    table = pd.DataFrame({"a": [1.0, 1.0, 1.0], "b": [1.0, 2.0, 1.0], "c": [-1.0, -1.0, -1.0],
                          "d": [0.0, 0.0, 1e-12]})
    kept, dropped = drop_constant_features(table)
    assert dropped == ["a", "c"]
    assert list(kept.columns) == ["b", "d"]          # a tiny difference still varies
    pd.testing.assert_frame_equal(kept, table[["b", "d"]])


def test_nothing_is_dropped_when_every_column_varies():
    table = pd.DataFrame({"a": [1.0, 2.0], "b": [3.0, 4.0]})
    kept, dropped = drop_constant_features(table)
    assert dropped == [] and kept.equals(table)


def test_the_authors_example_has_no_constant_taxon(tmp_path):
    """So the reproduction test (tests/test_reproduction.py) runs exactly as before."""
    files = [(p.name, p.read_bytes()) for p in (md.EXAMPLE / "for_process.csv", md.EXAMPLE / "tag.csv")]
    run = workflows.start_run(tmp_path / "runs", sort_uploads(files))
    dataset, _ = workflows.build_dataset(run, cache_dir=tmp_path / "cache")
    assert drop_constant_features(dataset.features.loc[dataset.labels.index])[1] == []


# --- S2 and S3 through the engine, against "as if the column were not there" ---------------

def _run(root, name, files, as_is=False):
    run = workflows.start_run(root / name, sort_uploads(files))
    if as_is:
        workflows.set_preprocessing(run, "as_is")
    workflows.run_goal(run, "differ", cache_dir=root / "cache")
    assert run.status == "done", run.meta().get("error")
    return run


def _results(run):
    both = pd.concat([run.table("significant_taxa"), run.table("leaf_test_only")], ignore_index=True)
    return run.engine_record(), both.sort_values("taxon").reset_index(drop=True)


@pytest.fixture(scope="module")
def s2(tmp_path_factory):
    """29 samples without a label; one common taxon zero in every labelled sample (MIPMLP keeps it,
    because the unlabelled samples have it, so miMic receives it constant)."""
    root = tmp_path_factory.mktemp("s2")
    counts, taxonomy, tag = md.two_groups()
    col = md.columns_for(counts, (SPECIES,))[0]
    labels = tag.drop(counts.index[::UNLABELLED_EVERY])
    zeroed = counts.copy()
    zeroed.loc[labels.index, col] = 0
    fixed = _run(root, "with", md.to_upload(zeroed, taxonomy, labels))
    without = _run(root, "without", md.to_upload(zeroed.drop(columns=col), taxonomy.drop(col), labels))
    return _results(fixed), _results(without)


@pytest.fixture(scope="module")
def s3(tmp_path_factory):
    """An already-processed table (MIPMLP's own output) uploaded as it is, one column constant."""
    root = tmp_path_factory.mktemp("s3")
    files = [(p.name, p.read_bytes()) for p in (md.EXAMPLE / "for_process.csv", md.EXAMPLE / "tag.csv")]
    base = workflows.start_run(root / "base", sort_uploads(files))
    features = workflows.build_dataset(base, cache_dir=root / "cache")[0].features
    col = next(c for c in features.columns if ";" + SPECIES.removeprefix("s__") + "_" in c)
    constant = features.copy()
    constant[col] = -1.0
    tag = ("tag.csv", (md.EXAMPLE / "tag.csv").read_bytes())

    def upload(table):
        return [("processed.csv", table.rename_axis("ID").to_csv().encode()), tag]

    fixed = _run(root, "with", upload(constant), as_is=True)
    without = _run(root, "without", upload(constant.drop(columns=col)), as_is=True)
    return _results(fixed), _results(without)


@pytest.mark.slow
@pytest.mark.parametrize("case", ["s2", "s3"])
def test_the_result_is_exactly_as_if_the_constant_column_were_not_there(case, request):
    (record, found), (record_without, found_without) = request.getfixturevalue(case)
    assert record["record"]["post_hoc_start"] == record_without["record"]["post_hoc_start"]
    assert list(found["taxon"]) == list(found_without["taxon"])
    assert list(found["found_by"]) == list(found_without["found_by"])
    pd.testing.assert_series_equal(found["p"], found_without["p"], check_exact=True)
    pd.testing.assert_series_equal(found["statistic"], found_without["statistic"], check_exact=True)
    assert len(found_without) > 0 and (found["found_by"] == "leaf test only").any()  # the leaf test works


@pytest.mark.slow
@pytest.mark.parametrize("case", ["s2", "s3"])
def test_the_left_out_taxon_is_recorded_and_said_in_the_summary(case, request):
    (record, _), (record_without, _) = request.getfixturevalue(case)
    removed = record["record"]["constant_taxa_removed"]
    assert len(removed) == 1 and "bromii" in removed[0]
    assert record_without["record"]["constant_taxa_removed"] == []
    assert any("1 taxon has the same value in every sample tested" in line for line in record["summary"])
    assert not any("same value in every sample" in line for line in record_without["summary"])
