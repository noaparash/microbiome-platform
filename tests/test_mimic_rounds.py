"""miMic with three or more groups, step E2: pairs chosen after the overview, one round at a time.

A round is miMic on pairs picked from the overview, stored in ``rounds/<n>/`` of the same run. It must
change nothing else: the run stays done, its overview, its planned comparison (round 0) and its choices are
the bytes they were, and nothing is preprocessed again. The number of a round and the check that its pairs were
not compared before are settled when it is submitted.
"""

import io
import json
import threading
from pathlib import Path

import pytest

import microplatform as mp
from microplatform import jobs, rounds, workflows
from microplatform.core.errors import UserFacingError
from microplatform.core.inputs import InputError, sort_uploads
from microplatform.engines import mimic_contrast as mc
from microplatform.web import create_app
from tests import multigroup_data as md

ALPHA = 0.05
PAIR = lambda a, b: {"side_a": [a], "side_b": [b]}  # noqa: E731


@pytest.fixture(scope="module")
def example():
    counts, taxonomy, tag = md.load_example()
    return counts, taxonomy, tag, md.split_real(tag)


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    return tmp_path_factory.mktemp("mimic_rounds")


@pytest.fixture(scope="module")
def make_run(root, example):
    """A finished three-group run (the overview, and a planned comparison if asked for)."""
    count = [0]

    def make(planned=None, labels=None, name="runs"):
        count[0] += 1
        counts, taxonomy, _, groups = example
        files = md.to_upload(counts, taxonomy, groups if labels is None else labels)
        run = workflows.start_run(root / name, sort_uploads(files))
        jobs.submit(run, "differ", choices={"planned": [planned]} if planned else None)
        jobs.run_now(run, root / "cache")
        assert run.status == "done", run.meta().get("error")
        return run

    return make


def files_of(run, skip=()):
    """Every file of the run that a round must not touch, with its bytes."""
    found = {}
    for path in sorted(run.path.rglob("*")):
        rel = path.relative_to(run.path).as_posix()
        if path.is_file() and not rel.startswith(("work/", "rounds/")) and rel not in skip and not rel.endswith(".lock"):
            found[rel] = path.read_bytes()
    for path in sorted(run.rounds_dir.rglob("*")) if run.rounds_dir.exists() else []:
        rel = path.relative_to(run.path).as_posix()
        if path.is_file() and rel.split("/")[1] == "0" and not rel.endswith(".lock"):
            found[rel] = path.read_bytes()  # round 0 (the planned comparison) is part of the run
    return found


def overview_of(run) -> dict:
    """The run's engine.json without its list of rounds."""
    return {k: v for k, v in run.engine_record().items() if k != "rounds"}


def round_files(run, number) -> dict:
    folder = run.rounds_dir / str(number)
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*"))
            if p.is_file() and not p.name.endswith(".lock")}


def assert_untouched(run, before: dict, record_before: dict, meta_before: dict) -> None:
    """The run is exactly as it was: status, choices, overview tables and figures, round 0, engine.json (but its list)."""
    assert run.status == "done"
    meta = run.meta()
    assert meta["choices"] == meta_before["choices"] and meta["goal"] == meta_before["goal"]
    assert files_of(run, skip=("meta.json", "engine.json")) == {k: v for k, v in before.items()
                                                                if k not in ("meta.json", "engine.json")}
    assert overview_of(run) == record_before


def threshold_of(k, m):
    return ALPHA * (k / m)


# --- the scenario: planned B-C, then A-B, then A-C ---------------------------------------------

@pytest.fixture(scope="module")
def scenario(make_run, root):
    run = make_run(planned=PAIR("B", "C"))
    before = files_of(run)
    snapshot = {"files": before, "record": overview_of(run), "meta": run.meta()}
    cache = root / "cache"
    workflows.run_goal(run, "differ", cache, {"chosen": [PAIR("A", "B")]})
    after_one = {"files": files_of(run), "record": overview_of(run), "meta": run.meta(), "round1": round_files(run, 1)}
    workflows.run_goal(run, "differ", cache, {"chosen": [PAIR("A", "C")]})
    return run, snapshot, after_one


def test_one_pair_of_three_is_tested_at_a_third_of_the_level(scenario):
    run, _, _ = scenario
    entry = next(e for e in rounds.rounds_of(run) if e["round"] == 1)
    assert entry["status"] == "done" and entry["kind"] == "after_overview"
    assert (entry["k"], entry["m"]) == (1, 3)
    assert entry["threshold"] == threshold_of(1, 3) and entry["threshold_reason"] == "chosen after the overview: 1 of 3 pairs"
    assert entry["pairs"] == [PAIR("A", "B")]
    assert entry["submitted_at"] <= entry["started_at"] <= entry["finished_at"]
    inner = json.loads((run.rounds_dir / "1" / "1" / "engine.json").read_text())
    assert inner["record"]["threshold_p"] == threshold_of(1, 3)  # the exact value, not 0.0167
    assert inner["record"]["extension"] == "platform" and inner["record"]["label_coding"] == {"0": "B", "1": "A"}
    assert (run.rounds_dir / "1" / "1" / "figures" / "mimic_cladogram.svg").exists()
    assert (run.rounds_dir / "1" / "1" / "tables" / "significant_taxa.csv").exists()


def test_a_second_round_with_another_pair_has_its_own_number_and_level(scenario):
    run, _, _ = scenario
    entries = {e["round"]: e for e in rounds.rounds_of(run)}
    assert set(entries) == {0, 1, 2}
    assert entries[2]["pairs"] == [PAIR("A", "C")] and (entries[2]["k"], entries[2]["m"]) == (1, 3)
    assert entries[2]["threshold"] == threshold_of(1, 3) and entries[2]["status"] == "done"
    assert (run.rounds_dir / "2" / "1" / "tables" / "leaf_test_only.csv").exists()


def test_after_round_two_everything_before_it_is_the_same_bytes(scenario):
    run, before, after_one = scenario
    assert_untouched(run, before["files"], before["record"], before["meta"])
    assert round_files(run, 1) == after_one["round1"]  # round 1 is not changed by round 2
    assert run.meta()["choices"]["planned"][0]["side_a"] == ["B"]  # the plan is still in the run's choices
    assert run.engine_record()["summary"] == before["record"]["summary"]
    assert run.engine_record()["record"] == before["record"]["record"]


def test_rounds_are_listed_in_the_main_record_with_their_planned_round(scenario):
    run, _, _ = scenario
    listed = run.engine_record()["rounds"]
    assert [e["round"] for e in listed] == [0, 1, 2]
    assert listed[0]["kind"] == "planned" and listed[0]["status"] == "done"
    assert rounds.read_round(run, 1) == next(e for e in listed if e["round"] == 1)


# --- refusals, at submission --------------------------------------------------------------------

def refused(run, chosen, match):
    before = rounds.rounds_of(run)
    with pytest.raises(UserFacingError, match=match) as raised:
        jobs.submit_round(run, chosen)
    assert raised.value.fix
    assert rounds.rounds_of(run) == before  # nothing was added or queued
    return raised.value


def test_a_pair_that_was_compared_is_refused_with_where_its_results_are(scenario):
    run, _, _ = scenario
    error = refused(run, [PAIR("A", "B")], "already compared, in round 1")
    assert "rounds/1/1/" in error.fix
    refused(run, [PAIR("B", "A")], "already compared, in round 1")  # the other order is the same pair
    assert "rounds/2/1/" in refused(run, [PAIR("C", "A")], "round 2").fix


def test_the_planned_pair_counts_too_in_either_order(scenario):
    run, _, _ = scenario
    assert "rounds/0/" in refused(run, [PAIR("B", "C")], "already compared, in round 0").fix
    refused(run, [PAIR("C", "B")], "already compared, in round 0")


@pytest.fixture(scope="module")
def plain(make_run):
    """A finished run with no planned comparison and no round: for refusals and what is queued."""
    return make_run()


@pytest.mark.parametrize("chosen,match", [
    ([], "No comparison was chosen"),
    ([PAIR("A", "B"), PAIR("B", "A")], "chosen twice"),
    ([{"side_a": ["A", "B"], "side_b": ["C"]}], "Several groups on one side"),
    ([PAIR("A", "Z")], "no group 'Z'"),
    ([PAIR("A", "A")], "both sides"),
    ([{"side_a": [], "side_b": ["B"]}], "has no group"),
    ([PAIR("A", "B"), "x"], "must be a list of pairs"),
    ("A,B", "must be a list of pairs"),
])
def test_each_bad_choice_is_refused_before_anything_is_queued(plain, chosen, match):
    refused(plain, chosen, match)


def test_labels_with_two_groups_have_no_rounds(root, tmp_path):
    from microplatform.examples import EXAMPLE_COUNTS, EXAMPLE_TAGS
    run = workflows.start_run(tmp_path / "runs", sort_uploads([(EXAMPLE_COUNTS.name, EXAMPLE_COUNTS.read_bytes()),
                                                               (EXAMPLE_TAGS.name, EXAMPLE_TAGS.read_bytes())]))
    jobs.submit(run, "differ")
    jobs.run_now(run, root / "cache")
    assert run.status == "done"
    assert "rounds" not in run.engine_record()  # as before: no such key for two groups
    with pytest.raises(UserFacingError, match="three or more groups"):
        workflows.run_goal(run, "differ", None, {"chosen": [PAIR("0", "1")]})
    assert not run.rounds_dir.exists()


def test_chosen_pairs_go_on_their_own(plain):
    with pytest.raises(UserFacingError, match="on their own"):
        workflows.run_goal(plain, "differ", None, {"chosen": [PAIR("A", "B")], "planned": []})
    with pytest.raises(UserFacingError, match="on their own"):
        workflows.run_goal(plain, "group", None, {"chosen": [PAIR("A", "B")]})


def test_the_run_must_be_finished(root):
    counts, taxonomy, tag = md.load_example()
    run = workflows.start_run(root / "unfinished", sort_uploads(md.to_upload(counts, taxonomy, md.split_real(tag))))
    with pytest.raises(UserFacingError, match="once the overview"):
        jobs.submit_round(run, [PAIR("A", "B")])


# --- a round that is only queued already counts; failures; the same moment -----------------------

def test_a_queued_round_already_counts_as_comparing_its_pair(make_run):
    run = make_run()
    number = jobs.submit_round(run, [PAIR("A", "B")])
    assert number == 1 and rounds.read_round(run, 1)["status"] == "queued"
    assert run.status == "done"  # the run itself does not change
    refused(run, [PAIR("B", "A")], "already compared, in round 1 \\(status: queued\\)")
    assert jobs.queued_rounds(run.path.parent) == [(run, 1)]


def test_a_failing_round_leaves_the_run_done_and_its_overview_whole(make_run, root, monkeypatch):
    run = make_run()
    before = {"files": files_of(run), "record": overview_of(run), "meta": run.meta()}

    def broken(*args, **kwargs):
        raise UserFacingError("miMic could not compare these two groups.", "Choose another pair.")

    monkeypatch.setattr(rounds, "run_contrast", broken)
    with pytest.raises(UserFacingError, match="could not compare"):
        workflows.run_goal(run, "differ", root / "cache", {"chosen": [PAIR("A", "B")]})
    info = rounds.read_round(run, 1)
    assert info["status"] == "failed" and info["error"] == {"message": "miMic could not compare these two groups.",
                                                          "fix": "Choose another pair."}
    assert info["finished_at"] and run.engine_record()["rounds"][0]["status"] == "failed"
    assert_untouched(run, before["files"], before["record"], before["meta"])
    # a failed pair was not compared: it can be chosen again, in a round of its own
    monkeypatch.undo()
    assert jobs.submit_round(run, [PAIR("A", "B")]) == 2


def test_a_bug_in_a_round_is_kept_apart_and_told_plainly(make_run, root, monkeypatch):
    run = make_run()
    monkeypatch.setattr(rounds, "run_contrast", lambda *a, **k: 1 / 0)
    with pytest.raises(UserFacingError, match="Something went wrong on our side"):
        workflows.run_goal(run, "differ", root / "cache", {"chosen": [PAIR("A", "B")]})
    assert (run.rounds_dir / "1" / "error.log").exists() and run.status == "done"


def test_two_submissions_at_the_same_moment_get_two_numbers_and_both_are_listed(make_run):
    run = make_run()
    numbers, errors = [], []
    barrier = threading.Barrier(2)

    def go(pair):
        barrier.wait()
        try:
            numbers.append(jobs.submit_round(run, [pair]))
        except Exception as exc:  # pragma: no cover - the test says what failed
            errors.append(exc)

    threads = [threading.Thread(target=go, args=(PAIR(a, b),)) for a, b in (("A", "B"), ("A", "C"))]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors and sorted(numbers) == [1, 2]
    assert sorted(e["round"] for e in rounds.rounds_of(run)) == [1, 2]
    # and when both rounds report at nearly the same time (two worker processes, or one finishing as the other
    # starts), both stay in the run's list. miMic itself is not run here: a process runs one analysis at a time
    # (it changes its working folder), so what is tested is the shared engine.json they both write.
    def report(number):
        for step in range(40):
            info = rounds.read_round(run, number)
            info.update(status="running", progress=f"step {step}")
            rounds._save_info(run, info)
        info = rounds.read_round(run, number)
        info.update(status="done", progress=None)
        rounds._save_info(run, info)

    reporters = [threading.Thread(target=report, args=(n,)) for n in (1, 2)]
    [t.start() for t in reporters]
    [t.join() for t in reporters]
    listed = rounds.rounds_of(run)
    assert [(e["round"], e["status"]) for e in listed] == [(1, "done"), (2, "done")]
    assert json.loads(run.engine_file.read_text())["rounds"] == listed


def test_the_same_pair_submitted_at_the_same_moment_is_taken_once(make_run):
    run = make_run()
    results = []
    barrier = threading.Barrier(2)

    def go():
        barrier.wait()
        try:
            results.append(jobs.submit_round(run, [PAIR("A", "B")]))
        except UserFacingError as exc:
            results.append(exc)

    threads = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(type(r).__name__ for r in results) == ["UserFacingError", "int"] or \
        sorted(type(r).__name__ for r in results) == ["InputError", "int"]
    assert [e["round"] for e in rounds.rounds_of(run)] == [1]


def test_several_pairs_chosen_together_share_a_level_of_k_over_m(make_run, root):
    run = make_run()
    workflows.run_goal(run, "differ", root / "cache", {"chosen": [PAIR("A", "B"), PAIR("A", "C")]})
    entry = rounds.read_round(run, 1)
    assert (entry["k"], entry["m"]) == (2, 3) and entry["threshold"] == threshold_of(2, 3)
    for index in (1, 2):
        assert (run.rounds_dir / "1" / str(index) / "engine.json").exists()
    levels = {json.loads((run.rounds_dir / "1" / str(i) / "engine.json").read_text())["record"]["threshold_p"] for i in (1, 2)}
    assert levels == {threshold_of(2, 3)}
    # the pair that is left can be tested alone later, at its own level
    assert jobs.submit_round(run, [PAIR("B", "C")]) == 2
    assert rounds.read_round(run, 2)["threshold"] == threshold_of(1, 3)


def test_a_run_cannot_be_run_again_while_a_round_is_going(make_run):
    run = make_run()
    jobs.submit_round(run, [PAIR("A", "B")])
    with pytest.raises(UserFacingError, match="still running"):
        jobs.submit(run, "differ")
    assert (run.rounds_dir / "1").exists()  # nothing was cleared


# --- through the website and the worker -------------------------------------------------------------

def test_the_website_and_the_package_give_the_same_round(scenario, root, example):
    run_api, _, _ = scenario
    counts, taxonomy, _, groups = example
    app = create_app({"TESTING": True, "RUNS_DIR": root / "web", "CACHE_DIR": root / "cache", "JOBS": "inline"})
    client = app.test_client()
    files = md.to_upload(counts, taxonomy, groups)
    url = client.post("/upload", data={"files": [(io.BytesIO(c), n) for n, c in files]},
                      content_type="multipart/form-data").headers["Location"]
    client.post(f"{url}/run", data={"goal": "differ", "differ:planned_a": ["B"], "differ:planned_b": ["C"]})
    run_id = url.rstrip("/").rsplit("/", 1)[1]
    run_web = workflows.runs.load(root / "web", run_id)
    assert run_web.status == "done"
    client.post(f"{url}/contrast", data={"side_a": ["A"], "side_b": ["B"]})
    assert rounds.read_round(run_web, 1)["status"] == "done"
    same = ("tables/significant_taxa.csv", "tables/leaf_test_only.csv", "tables/apriori_test.csv")
    for name in same:
        assert (run_web.rounds_dir / "1" / "1" / name).read_bytes() == (run_api.rounds_dir / "1" / "1" / name).read_bytes()
    a, b = rounds.read_round(run_web, 1), rounds.read_round(run_api, 1)
    assert {k: a[k] for k in ("k", "m", "pairs", "threshold", "threshold_reason", "status")} == \
        {k: b[k] for k in ("k", "m", "pairs", "threshold", "threshold_reason", "status")}
    # the same refusal through the website: nothing new is queued
    client.post(f"{url}/contrast", data={"side_a": ["B"], "side_b": ["A"]})
    assert [e["round"] for e in rounds.rounds_of(run_web)] == [0, 1]


def test_group_names_with_separators_go_through_the_form_and_the_worker(make_run, root, example):
    names = {"A": "x,y", "B": "p|q", "C": "r;s"}
    run = make_run(labels=md.relabel(example[3], names), name="web")  # in the website's folder
    app = create_app({"TESTING": True, "RUNS_DIR": root / "web", "CACHE_DIR": root / "cache", "JOBS": "external"})
    client = app.test_client()
    client.post(f"/runs/{run.id}/contrast", data={"side_a": ["x,y"], "side_b": ["p|q", "r;s"]})  # lists of unequal length
    assert rounds.rounds_of(run) == []
    client.post(f"/runs/{run.id}/contrast", data={"side_a": ["x,y"], "side_b": ["p|q"]})
    queued = rounds.read_round(run, 1)
    assert queued["status"] == "queued" and queued["pairs"] == [{"side_a": ["x,y"], "side_b": ["p|q"]}]
    assert jobs.Worker(root / "web", root / "cache").run_once() is not None  # the worker takes the round
    done = rounds.read_round(run, 1)
    assert done["status"] == "done" and run.status == "done"
    inner = json.loads((run.rounds_dir / "1" / "1" / "engine.json").read_text())["record"]
    assert inner["contrast"] == {"side_a": ["x,y"], "side_b": ["p|q"]} and inner["label_coding"] == {"0": "p|q", "1": "x,y"}


def test_a_round_that_was_running_when_its_process_died_is_marked_interrupted(make_run, root):
    run = make_run()
    number = jobs.submit_round(run, [PAIR("A", "B")])
    info = rounds.read_round(run, number)
    info.update(status="running")
    rounds._save_info(run, info)  # as a worker that then died leaves it: running, and no lock any more
    assert jobs.recover_stale_rounds(run.path.parent) == 1
    after = rounds.read_round(run, number)
    assert after["status"] == "failed" and "interrupted" in after["error"]["message"] and run.status == "done"


def test_a_round_is_taken_by_one_worker_only(make_run):
    run = make_run()
    number = jobs.submit_round(run, [PAIR("A", "B")])
    assert jobs.claim_round(run, number, "one") and not jobs.claim_round(run, number, "two")


# --- mutations: each of these must fail the test it is meant to be caught by -----------------------

def test_mutation_a_round_that_goes_through_clear_results_is_caught(make_run, root, monkeypatch):
    run = make_run(planned=PAIR("B", "C"))
    before = {"files": files_of(run), "record": overview_of(run), "meta": run.meta()}
    real = rounds.submit_round

    def through_the_normal_path(run_, chosen):
        run_.clear_results()  # what jobs.submit does for a new run
        return real(run_, chosen)

    monkeypatch.setattr(rounds, "submit_round", through_the_normal_path)
    with pytest.raises(UserFacingError):  # clear_results also removed the overview: the round has nothing to stand on
        workflows.run_goal(run, "differ", root / "cache", {"chosen": [PAIR("A", "B")]})
    with pytest.raises(AssertionError):
        assert_untouched(run, before["files"], before["record"], before["meta"])


def test_mutation_without_the_compared_check_the_planned_pair_is_taken_again(make_run, monkeypatch):
    run = make_run(planned=PAIR("B", "C"))
    refused(run, [PAIR("C", "B")], "already compared, in round 0")  # as it is
    monkeypatch.setattr(rounds, "_compared", lambda entry: [])
    with pytest.raises(pytest.fail.Exception, match="DID NOT RAISE"):
        refused(run, [PAIR("C", "B")], "already compared, in round 0")


def test_mutation_the_planned_level_for_a_chosen_pair_is_caught(make_run, monkeypatch):
    run = make_run()
    monkeypatch.setattr(rounds, "contrast_threshold",
                        lambda chosen, labels, planned: mc.contrast_threshold(chosen, labels, planned=True))
    number = jobs.submit_round(run, [PAIR("A", "B")])
    with pytest.raises(AssertionError):
        assert rounds.read_round(run, number)["threshold"] == threshold_of(1, 3)


# --- one layout for every round, rounds that fail half-way, and a run that is run again -------------

def run_again(run, root, planned=None):
    jobs.submit(run, "differ", choices={"planned": [planned]} if planned else None)
    jobs.run_now(run, root / "cache")
    assert run.status == "done", run.meta().get("error")


def test_the_planned_round_is_laid_out_like_every_other_round(make_run, root):
    run = make_run(planned=PAIR("B", "C"))
    number = jobs.submit_round(run, [PAIR("A", "B")])
    jobs.run_round_now(run, number, root / "cache")
    for n in (0, number):
        folder = run.rounds_dir / str(n)
        assert (folder / "round.json").exists() and (folder / "1" / "engine.json").exists()
        assert (folder / "1" / "tables").is_dir() and (folder / "1" / "figures").is_dir()
        info = json.loads((folder / "round.json").read_text())
        assert {"round", "kind", "status", "pairs", "completed", "threshold", "threshold_reason", "finished_at"} <= set(info)
        assert info["round"] == n and info["status"] == "done" and info["completed"] == [1]
        assert [e for e in run.engine_record()["rounds"] if e["round"] == n] == [info]
        inner = json.loads((folder / "1" / "engine.json").read_text())["round"]
        assert inner["pair"] == info["pairs"][0] and inner["index"] == 1


def break_on_the_second_pair(monkeypatch):
    real, calls = rounds.run_contrast, []

    def second_fails(*args, **kwargs):
        calls.append(1)
        if len(calls) == 2:
            raise UserFacingError("miMic could not compare these two groups.", "Choose another pair.")
        return real(*args, **kwargs)

    monkeypatch.setattr(rounds, "run_contrast", second_fails)


def test_in_a_round_that_failed_half_way_a_pair_with_a_saved_result_counts_as_compared(make_run, root, monkeypatch):
    """Its result can be read on the site and in the files, so choosing it again would be a second look at it.
    The pair without a result can be chosen again."""
    run = make_run()
    break_on_the_second_pair(monkeypatch)
    with pytest.raises(UserFacingError, match="could not compare"):
        workflows.run_goal(run, "differ", root / "cache", {"chosen": [PAIR("A", "B"), PAIR("A", "C")]})
    info = rounds.read_round(run, 1)
    assert info["status"] == "failed" and info["completed"] == [1] and run.status == "done"
    assert (run.rounds_dir / "1" / "1" / "engine.json").exists()  # readable
    assert not (run.rounds_dir / "1" / "2" / "engine.json").exists()
    assert "rounds/1/1/" in refused(run, [PAIR("B", "A")], r"already compared, in round 1 \(status: failed\)").fix
    monkeypatch.undo()
    assert jobs.submit_round(run, [PAIR("A", "C")]) == 2  # no result: can be chosen again


def test_mutation_failed_rounds_that_count_for_nothing_or_for_everything_are_caught(make_run, root, monkeypatch):
    run = make_run()
    break_on_the_second_pair(monkeypatch)
    with pytest.raises(UserFacingError):
        workflows.run_goal(run, "differ", root / "cache", {"chosen": [PAIR("A", "B"), PAIR("A", "C")]})
    real = rounds._compared
    # (a) a failed round counts for nothing, as before: the pair with a result is taken again
    monkeypatch.setattr(rounds, "_compared", lambda e: [] if e.get("status") == "failed" else real(e))
    with pytest.raises(pytest.fail.Exception, match="DID NOT RAISE"):
        refused(run, [PAIR("A", "B")], "already compared")
    # (b) every pair of a failed round counts: the pair without a result is refused too
    monkeypatch.setattr(rounds, "_compared", lambda e: real({**e, "status": "done"}))
    with pytest.raises(UserFacingError, match="already compared"):
        jobs.submit_round(run, [PAIR("A", "C")])


def test_the_run_remembers_its_first_overview_and_what_was_compared(make_run, root):
    run = make_run(planned=PAIR("B", "C"))
    h = rounds.history(run)
    assert h["first_overview_at"] and h["planned"][0]["side_a"] == ["B"]
    assert [(c["round"], c["side_a"], c["side_b"]) for c in h["compared"]] == [(0, ["B"], ["C"])]
    number = jobs.submit_round(run, [PAIR("A", "B")])
    jobs.run_round_now(run, number, root / "cache")
    after = rounds.history(run)
    assert [c["round"] for c in after["compared"]] == [0, 1] and after["compared"][1]["threshold"] == threshold_of(1, 3)
    run.clear_results()
    assert rounds.history(run) == after  # what the run remembers is not a result


@pytest.fixture(scope="module")
def run_again_scenario(make_run, root):
    """A run with the plan B-C and a round A-B, which is then run again with the same plan."""
    run = make_run(planned=PAIR("B", "C"))
    jobs.run_round_now(run, jobs.submit_round(run, [PAIR("A", "B")]), root / "cache")
    before = rounds.history(run)
    run_again(run, root, planned=PAIR("B", "C"))
    return run, before


def test_running_again_with_the_same_plan_is_allowed_and_keeps_the_original_time(run_again_scenario):
    run, before = run_again_scenario
    planned = run.engine_record()["record"]["planned"][0]
    assert planned["declared_at"] == before["planned"][0]["declared_at"]
    assert planned["declared_by"] == before["planned"][0]["declared_by"]
    assert rounds.history(run)["first_overview_at"] == before["first_overview_at"]
    assert [e["round"] for e in rounds_of(run)] == [0] and not (run.rounds_dir / "1").exists()  # round 1's result went


def rounds_of(run):
    return rounds.rounds_of(run)


def test_after_running_again_a_pair_that_was_compared_is_still_compared(run_again_scenario):
    run, _ = run_again_scenario
    error = refused(run, [PAIR("A", "B")], "removed when the analysis was run again")
    assert "round 1" in error.message
    refused(run, [PAIR("C", "B")], "already compared, in round 0")  # the planned pair is back in round 0


@pytest.mark.parametrize("planned", [PAIR("A", "B"), PAIR("C", "B")])
def test_running_again_with_another_or_swapped_plan_is_refused(run_again_scenario, planned):
    run, _ = run_again_scenario
    before = {"files": files_of(run), "meta": run.meta()}
    with pytest.raises(InputError, match="cannot be planned in advance now") as caught:
        jobs.submit(run, "differ", choices={"planned": [planned]})
    assert "choose the pair from the overview" in caught.value.fix.lower() or "Choose the pair from the overview" in caught.value.fix
    assert files_of(run) == before["files"] and run.meta() == before["meta"]  # nothing was cleared or queued
    with pytest.raises(InputError, match="cannot be planned in advance now"):  # the package follows the same rule
        workflows.run_goal(run, "differ", choices={"planned": [planned]})
    assert files_of(run) == before["files"]


def test_a_run_planned_with_nothing_cannot_gain_a_plan_after_its_overview(make_run):
    run = make_run()
    with pytest.raises(InputError, match="cannot be planned in advance now") as caught:
        jobs.submit(run, "differ", choices={"planned": [PAIR("A", "B")]})
    assert "no comparison planned before its overview" in caught.value.fix


def test_running_the_whole_analysis_again_follows_the_same_rules_and_leaves_no_stale_rounds(make_run, root):
    run = make_run(planned=PAIR("B", "C"))
    number = jobs.submit_round(run, [PAIR("A", "B")])
    with pytest.raises(InputError, match="still running"):  # the package, not only the website
        workflows.run_goal(run, "differ", root / "cache")
    jobs.run_round_now(run, number, root / "cache")
    workflows.run_goal(run, "differ", root / "cache", {"planned": [PAIR("B", "C")]})
    assert sorted(p.name for p in run.rounds_dir.iterdir()) == ["0"]  # no rounds/1 without an entry
    assert [e["round"] for e in rounds_of(run)] == [0]


def test_mutation_without_the_history_a_compared_pair_can_be_chosen_after_running_again(run_again_scenario, monkeypatch):
    run, _ = run_again_scenario
    monkeypatch.setattr(rounds, "_already_compared_before", lambda run_, key: None)
    with pytest.raises(pytest.fail.Exception, match="DID NOT RAISE"):
        refused(run, [PAIR("A", "B")], "removed when the analysis was run again")


def test_mutation_without_the_stored_time_a_new_plan_gets_through(make_run, monkeypatch):
    run = make_run(planned=PAIR("B", "C"))
    with pytest.raises(InputError, match="cannot be planned in advance now"):  # as it is
        jobs.submit(run, "differ", choices={"planned": [PAIR("A", "B")]})
    monkeypatch.setattr(rounds, "history", lambda run_: {})
    with pytest.raises(pytest.fail.Exception, match="DID NOT RAISE"):
        with pytest.raises(InputError, match="cannot be planned in advance now"):
            jobs.submit(run, "differ", choices={"planned": [PAIR("A", "B")]})
