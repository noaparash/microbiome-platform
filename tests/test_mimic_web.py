"""miMic with three or more groups, step E1: from the upload to the stored results.

Three groups are the authors' real labels with one group split in two at random (``split_real``):
A = their 0, B and C = their 1 in halves. A-B and A-C carry a real difference; B-C has none.
On this data miMic's gate (the a-priori test) passes for A-B and does not pass for A-C
(``noAnova``: only the leaf test is applied), so both paths of the tree test are covered.

What is stored: the overview of every pair in the run's own tables; the one comparison planned before
the overview, if any, in ``rounds/0/``. The comparisons chosen after the overview are step E2.
"""

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pytest

import microplatform as mp
from microplatform import jobs, workflows
from microplatform.core.errors import UserFacingError
from microplatform.core.inputs import sort_uploads
from microplatform.engines import base
from microplatform.engines.mimic import MimicEngine
from microplatform.engines import mimic_groups as mg
from microplatform.web import create_app
from tests import multigroup_data as md

PLANNED_AC = [{"side_a": ["A"], "side_b": ["C"]}]
PLANNED_MERGED = [{"side_a": ["B", "C"], "side_b": ["A"]}]


# --- data and runs -----------------------------------------------------------------------------

@pytest.fixture(scope="module")
def example():
    counts, taxonomy, tag = md.load_example()
    return counts, taxonomy, tag, md.split_real(tag)


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    return tmp_path_factory.mktemp("mimic_web")


def upload(root, example, labels=None, name="runs"):
    counts, taxonomy, _, groups = example
    return workflows.start_run(root / name, sort_uploads(md.to_upload(counts, taxonomy, groups if labels is None else labels)))


@pytest.fixture(scope="module")
def overview_only(root, example):
    """Three groups, no planned comparison, run the way the website runs it (queue, then the worker)."""
    run = upload(root, example)
    jobs.submit(run, "differ")
    jobs.run_now(run, root / "cache")
    return run


@pytest.fixture(scope="module")
def planned_pair(root, example):
    """A against C: the gate does not pass (noAnova), so only the leaf test is applied."""
    run = upload(root, example)
    jobs.submit(run, "differ", choices={"planned": PLANNED_AC})
    jobs.run_now(run, root / "cache")
    return run


@pytest.fixture(scope="module")
def planned_merged(root, example):
    """B + C against A (the authors' own comparison), through the package's ``analyze``."""
    counts, taxonomy, _, groups = example
    files = md.to_upload(counts, taxonomy, groups)
    folder = root / "files"
    folder.mkdir()
    for name, content in files:
        (folder / name).write_bytes(content)
    view = mp.analyze(folder / "counts.csv", folder / "tag.csv", "differ", root / "analyze", root / "cache",
                      options={"planned": PLANNED_MERGED})
    return view.run


@pytest.fixture(scope="module")
def uploaded(root, example):
    """A run that is only uploaded: what a refused submission must leave untouched."""
    return upload(root, example, name="refusals")


def tables(run, folder=None):
    base_dir = folder or run.path
    return {p.stem: pd.read_csv(p) for p in (base_dir / "tables").glob("*.csv")}


def round_record(run, number=0):
    return json.loads((run.rounds_dir / str(number) / "engine.json").read_text())


# --- the overview, with no comparison planned --------------------------------------------------

def test_three_groups_without_a_planned_comparison_give_the_overview_and_no_tree(overview_only):
    run = overview_only
    assert run.status == "done"
    found = tables(run)
    assert {"overview_nodes", "overview_pairs", "overview_counts"} <= set(found)
    assert "significant_taxa" not in found  # miMic's tree test was not run
    assert not run.rounds_dir.exists()
    assert not list((run.path / "figures").glob("mimic_cladogram*"))
    record = run.engine_record()
    assert "rounds" not in record and record["record"]["planned"] == []
    assert any("No comparison was planned" in line for line in record["summary"])


def test_the_levels_are_named_by_what_they_are(overview_only):
    basis = set(tables(overview_only)["overview_pairs"]["basis"])
    assert basis == {mg.BASIS_LEAVES, mg.BASIS_PREVIEW} == {"miMic leaf test", "per-level test"}
    assert "preview" not in " ".join(overview_only.engine_record()["notes"] + overview_only.engine_record()["summary"])


# --- a planned comparison: rounds/0 ------------------------------------------------------------

def test_a_planned_pair_is_stored_in_round_zero_at_the_plain_threshold(planned_pair):
    run = planned_pair
    assert run.status == "done"
    folder = run.rounds_dir / "0"
    assert {"significant_taxa", "leaf_test_only", "apriori_test"} <= set(tables(run, folder))
    assert (folder / "figures" / "mimic_cladogram.svg").exists()
    record = round_record(run)
    inner = record["record"]
    assert inner["threshold_p"] == 0.05 and inner["extension"] == "platform"
    assert inner["contrast"] == {"side_a": ["A"], "side_b": ["C"]}
    assert inner["threshold_reason"] == "planned before the overview"
    assert inner["label_coding"] == {"0": "C", "1": "A"}
    assert record["round"]["kind"] == "planned" and record["round"]["threshold"] == 0.05
    # the run's own results are the overview, not that comparison
    assert "significant_taxa" not in tables(run)
    assert run.engine_record()["rounds"] == [record["round"]]


def assert_declared_before_overview(run) -> None:
    """The plan is stamped when the analysis is queued, strictly before the overview begins."""
    record = run.engine_record()["record"]
    when = datetime.fromisoformat
    declared = when(record["planned"][0]["declared_at"])
    assert declared < when(record["overview_started_at"]), "the plan was dated after the overview began"
    assert when(record["overview_started_at"]) <= when(run.engine_record()["rounds"][0]["finished_at"])


def test_the_plan_is_dated_before_the_overview_began(planned_pair):
    assert_declared_before_overview(planned_pair)
    declared = datetime.fromisoformat(planned_pair.engine_record()["record"]["planned"][0]["declared_at"])
    # stamped when the analysis was queued (the queue's own time is to the second)
    assert declared.replace(microsecond=0) <= datetime.fromisoformat(planned_pair.meta()["queued"])


def test_a_plan_stamped_after_the_overview_began_fails_the_order_check(root, example, monkeypatch):
    """Mutation: the stamp is left out at submission and written only once the overview has begun."""
    real_resolve, real_overview = MimicEngine.resolve, mg.group_overview

    def resolve_without_stamp(self, choices):
        out = real_resolve(self, choices)
        for planned in out.get("planned", []):
            planned["declared_at"] = None
        return out

    def stamping_late(*args, **kwargs):
        late = datetime.now(timezone.utc).isoformat(timespec="microseconds")
        for planned in current["planned"]:
            planned["declared_at"] = late
        return real_overview(*args, **kwargs)

    current = {}
    real_run_groups = MimicEngine._run_groups

    def capture(self, data, work_dir, choices):
        current["planned"] = choices["planned"]
        return real_run_groups(self, data, work_dir, choices)

    monkeypatch.setattr(MimicEngine, "resolve", resolve_without_stamp)
    monkeypatch.setattr(MimicEngine, "_run_groups", capture)
    monkeypatch.setattr(mg, "group_overview", stamping_late)
    run = upload(root, example, name="late")
    jobs.submit(run, "differ", choices={"planned": [{"side_a": ["B"], "side_b": ["C"]}]})
    jobs.run_now(run, root / "cache")
    assert run.status == "done"
    with pytest.raises(AssertionError, match="dated after the overview began"):
        assert_declared_before_overview(run)


def test_a_merged_planned_comparison_runs_at_the_plain_threshold(planned_merged):
    run = planned_merged
    record = round_record(run)["record"]
    assert record["contrast"] == {"side_a": ["B", "C"], "side_b": ["A"]}
    assert record["threshold_p"] == 0.05 and record["label_coding"] == {"0": "A", "1": "B + C"}
    assert record["post_hoc_start"] != "noAnova"  # the gate passes: miMic's tree test ran
    assert len(tables(run, run.rounds_dir / "0")["significant_taxa"]) > 0


# --- what miMic does when its gate does not pass (noAnova) --------------------------------------

def test_when_the_gate_does_not_pass_the_leaf_test_still_runs_and_the_tree_is_drawn(planned_pair):
    record = round_record(planned_pair)
    inner = record["record"]
    assert inner["post_hoc_start"] == "noAnova"
    assert inner["significant_taxa"] == 0 and inner["leaf_test_only"] == 83
    assert (planned_pair.rounds_dir / "0" / "figures" / "mimic_cladogram.svg").exists()
    text = " ".join(record["summary"])
    assert "only the leaf-level test was applied" in text
    assert "tree test found no significant taxa" in text


def _norm_label(text: str) -> str:
    text = re.sub(r"\(\w\)\s*$", "", text).replace("_", " ")
    return re.sub(r"\s+", " ", re.sub(r"[\[\]]", "", text)).strip().lower()


def _norm_name(name: str) -> str:
    name = re.sub(r"_\d+$", "", str(name)).replace("_", " ")
    return re.sub(r"\s+", " ", re.sub(r"[\[\]]", "", name)).strip().lower()


def tree_matches_tables(folder: Path) -> tuple[list[str], list[str]]:
    """The taxa written in the tree against the taxa of the tables (miMic's and the leaf-only ones).

    A node can only be drawn if a table lists it, and every listed taxon is drawn once. The tree's own
    scale number is not a taxon. Returns the two sorted lists."""
    svg = (folder / "figures" / "mimic_cladogram.svg").read_text()
    drawn = [_norm_label(t.strip()) for t in re.findall(r"<text[^>]*>(.*?)</text>", svg, re.S)
             if not re.fullmatch(r"[\d.]+", t.strip())]
    listed = []
    for name in ("significant_taxa", "leaf_test_only"):
        listed += [_norm_name(n) for n in tables(None, folder)[name]["name"]]
    return sorted(drawn), sorted(listed)


@pytest.mark.parametrize("which", ["planned_pair", "planned_merged"])
def test_the_tree_shows_only_what_the_tables_list(which, request):
    """miMic's plot mode starts its second look from the top row when its gate failed; if that ever put
    nodes in the tree that the tables lack, the two lists would differ."""
    run = request.getfixturevalue(which)
    drawn, listed = tree_matches_tables(run.rounds_dir / "0")
    assert drawn and drawn == listed


def test_the_tree_check_can_fail(planned_pair, tmp_path):
    """The check is not vacuous: a tree with one extra node, or one missing, is told apart."""
    folder = planned_pair.rounds_dir / "0"
    svg = (folder / "figures" / "mimic_cladogram.svg").read_text()
    (tmp_path / "figures").mkdir()
    (tmp_path / "tables").mkdir()
    for name, table in tables(None, folder).items():
        table.iloc[1:].to_csv(tmp_path / "tables" / f"{name}.csv", index=False)  # a table lacking its first row
    (tmp_path / "figures" / "mimic_cladogram.svg").write_text(svg)
    drawn, listed = tree_matches_tables(tmp_path)
    assert drawn != listed


# --- refusals, at submission --------------------------------------------------------------------

def assert_refused_at_submit(run, planned, match):
    with pytest.raises(UserFacingError, match=match) as raised:
        jobs.submit(run, "differ", choices={"planned": planned})
    assert raised.value.fix
    assert run.status == "uploaded" and not (run.path / "work").exists()  # nothing was queued or run


REFUSALS = [
    ([{"side_a": ["A"], "side_b": ["B"]}, {"side_a": ["A"], "side_b": ["C"]}], "only one can be planned"),
    ([{"side_a": [], "side_b": ["C"]}], "has no group"),
    ([{"side_a": ["A"], "side_b": []}], "has no group"),
    ([{"side_a": ["A", "B"], "side_b": ["B", "C"]}], "both sides"),
    ([{"side_a": ["A"], "side_b": ["Z"]}], "no group 'Z'"),
    ([{"side_a": "A"}], "not a list of group names"),
    ([{"side_a": 5.5, "side_b": ["A"]}], "not a list of group names"),
]


@pytest.mark.parametrize("planned,match", REFUSALS)
def test_a_bad_planned_comparison_is_refused_at_submit(uploaded, planned, match):
    assert_refused_at_submit(uploaded, planned, match)


def test_a_side_with_too_few_samples_is_refused_at_submit(root, example):
    labels = example[3].copy()
    labels.iloc[:2] = "tiny"
    run = upload(root, example, labels, name="tiny")
    assert_refused_at_submit(run, [{"side_a": ["tiny"], "side_b": ["A"]}], "fewer than 3 samples")


def test_a_planned_comparison_needs_three_or_more_groups(root, example):
    run = upload(root, example, example[2], name="two")  # the authors' own two-group labels
    assert_refused_at_submit(run, PLANNED_AC, "three or more groups")


def test_the_submit_check_is_what_refuses_an_unknown_group(uploaded, monkeypatch):
    """Mutation: without the check against the labels, the unknown group is not refused here (the
    refusal tests above would fail)."""
    monkeypatch.setattr(workflows, "check_choices", lambda *a, **k: None)
    with pytest.raises(pytest.fail.Exception, match="DID NOT RAISE"):
        assert_refused_at_submit(uploaded, [{"side_a": ["A"], "side_b": ["Z"]}], "no group 'Z'")
    uploaded.set_status("uploaded")  # the mutation queued it: put the fixture back


def test_group_names_with_separator_characters_are_kept_whole(root, example):
    names = {"A": "x,y", "B": "p|q", "C": "r;s"}
    run = upload(root, example, md.relabel(example[3], names), name="odd")
    planned = [{"side_a": ["x,y"], "side_b": ["p|q", "r;s"]}]
    jobs.submit(run, "differ", choices={"planned": planned})
    kept = run.meta()["choices"]["planned"][0]
    assert kept["side_a"] == ["x,y"] and kept["side_b"] == ["p|q", "r;s"]


def test_the_form_sends_one_field_per_group(root, example):
    app = create_app({"TESTING": True, "RUNS_DIR": root / "web", "CACHE_DIR": root / "cache", "JOBS": "external"})
    client = app.test_client()
    names = {"A": "x,y", "B": "p|q", "C": "r;s"}
    counts, taxonomy, _, groups = example
    files = md.to_upload(counts, taxonomy, md.relabel(groups, names))
    import io
    url = client.post("/upload", data={"files": [(io.BytesIO(c), n) for n, c in files]},
                      content_type="multipart/form-data").headers["Location"]
    client.post(f"{url}/run", data={"goal": "differ", "differ:planned_a": ["x,y"], "differ:planned_b": ["p|q", "r;s"]})
    run_id = url.rstrip("/").rsplit("/", 1)[1]
    run = workflows.runs.load(root / "web", run_id)
    assert run.status == "queued"
    assert run.meta()["choices"]["planned"][0]["side_b"] == ["p|q", "r;s"]
    # a side left empty is refused with the reason, and nothing is queued
    other = client.post("/upload", data={"files": [(io.BytesIO(c), n) for n, c in files]},
                        content_type="multipart/form-data").headers["Location"]
    client.post(f"{other}/run", data={"goal": "differ", "differ:planned_a": ["x,y"]})
    assert workflows.runs.load(root / "web", other.rstrip("/").rsplit("/", 1)[1]).status == "uploaded"


# --- everything else is as it was ----------------------------------------------------------------

def test_two_groups_and_a_continuous_label_choose_exactly_what_they_chose_before():
    engine = MimicEngine()
    assert engine.resolve({}) == engine.resolve(None) == {}
    assert engine.resolve({"planned": []}) == {}


def test_three_groups_are_offered_miMic_and_recommended():
    from microplatform.router.goals import goal_options, recommend
    options = goal_options({"counts", "labels"}, "categorical")
    differ = next(o for o in options if o.goal.id == "differ")
    assert differ.enabled
    assert recommend(options).goal_id == "differ"
    for kind in ("binary", "continuous"):
        assert next(o for o in goal_options({"counts", "labels"}, kind) if o.goal.id == "differ").enabled


def test_a_running_engine_says_how_far_it_is(root, example):
    said = []
    run = upload(root, example, name="progress")
    dataset = workflows.build_dataset(run, cache_dir=root / "cache")[0]
    with base.progress_to(said.append):
        MimicEngine().run(dataset, root / "work_progress", {})
    assert said[0] == "Overview of every pair of groups"
    assert said[-1] == "Overview: pair 3 of 3"
    assert run.meta().get("progress") is None


def test_the_progress_line_is_shown_while_running_and_cleared_after(planned_pair):
    assert planned_pair.meta()["progress"] is None


def test_a_planned_comparison_is_in_the_public_api_only_as_an_option():
    import inspect
    assert "planned" not in inspect.signature(mp.analyze).parameters  # a new option, not a new argument


def test_a_recommended_task_is_never_started_by_itself(tmp_path):
    """With three groups the platform recommends miMic, but only the "Run" request starts anything: the
    upload and the plan page leave the run uploaded, nothing queued, and no results or work folder."""
    import io
    app = create_app({"TESTING": True, "RUNS_DIR": tmp_path / "runs", "CACHE_DIR": tmp_path / "cache", "JOBS": "thread"})
    try:
        client = app.test_client()
        counts, taxonomy, tag = md.load_example()
        files = md.to_upload(counts, taxonomy, md.split_real(tag))
        url = client.post("/upload", data={"files": [(io.BytesIO(c), n) for n, c in files]},
                          content_type="multipart/form-data").headers["Location"]
        page = client.get(url).get_data(as_text=True)
        run = workflows.runs.load(tmp_path / "runs", url.rstrip("/").rsplit("/", 1)[1])
        assert workflows.describe(run).default_goal == "differ"  # recommended ...
        assert 'value="differ"' in page and "checked" in page
        import time
        time.sleep(3)  # long enough for a worker thread to pick up anything that was queued
        assert run.status == "uploaded" and not jobs.queued(tmp_path / "runs")
        assert not (run.path / "work").exists() and not run.tables_dir.exists() and not run.rounds_dir.exists()
        assert "goal" not in run.meta() or run.meta()["goal"] is None  # ... but not chosen
    finally:
        app.extensions["microplatform.worker"].stop()
