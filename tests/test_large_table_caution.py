"""The warning before miMic runs on a table with very many bacteria (router/goals.py).

It is shown in the Plan step, before Run, and by ``mp.analyze``; it changes nothing about the run.
"""

import dataclasses
import io
import json
import re

import pytest

import microplatform as mp
from microplatform import workflows
from microplatform.examples import EXAMPLE_COUNTS, EXAMPLE_TAGS
from microplatform.router import goals
from microplatform.web import create_app

COUNTS = frozenset({"counts", "labels"})
THRESHOLD = goals.LARGE_TABLE_TAXA["differ"]


def option(options, goal_id):
    return next(o for o in options if o.goal.id == goal_id)


def test_the_warning_appears_at_the_threshold_and_not_below_it():
    below = goals.goal_options(COUNTS, "binary", THRESHOLD - 1)
    at = goals.goal_options(COUNTS, "binary", THRESHOLD)
    assert option(below, "differ").caution == ""
    caution = option(at, "differ").caution
    assert f"{THRESHOLD:,} bacteria" in caution and "a long time" in caution and "about 23 minutes" in caution
    assert "background" in caution and "close this page" in caution
    assert "higher taxonomy level" in caution


def test_only_miMic_is_warned_and_nothing_else_about_the_options_changes():
    plain = goals.goal_options(COUNTS, "binary", 10)
    huge = goals.goal_options(COUNTS, "binary", 60_000)
    assert [o.goal.id for o in huge if o.caution] == ["differ"]
    assert [dataclasses.replace(o, caution="") for o in huge] == plain  # enabled, reasons, order: the same
    assert goals.recommend(huge, None) == goals.recommend(plain, None)
    assert goals.goal_options(COUNTS, "binary") == plain  # no count given: no warning


def test_a_disabled_task_carries_no_warning():
    options = goals.goal_options(frozenset({"counts"}), None, 60_000)  # no labels: miMic is off
    assert option(options, "differ").caution == "" and not option(options, "differ").enabled


def test_the_package_version_says_it_runs_in_the_session():
    text = goals.large_table_caution("differ", 60_000, background=False)
    assert "in this session" in text and "close this page" not in text


def test_the_unknown_or_missing_count_gives_no_warning():
    assert goals.large_table_caution("preprocess", 10**9) == ""
    assert goals.large_table_caution("differ", None) == ""


@pytest.fixture
def client(tmp_path):
    app = create_app({"TESTING": True, "JOBS": "inline", "RUNS_DIR": tmp_path / "runs", "CACHE_DIR": tmp_path / "cache"})
    return app.test_client()


def plan_page(client):
    data = {"files": [(io.BytesIO(EXAMPLE_COUNTS.read_bytes()), "counts.csv"),
                      (io.BytesIO(EXAMPLE_TAGS.read_bytes()), "tag.csv")]}
    response = client.post("/upload", data=data, content_type="multipart/form-data")
    return client.get(response.headers["Location"]).get_data(as_text=True)


def test_the_plan_page_shows_the_warning_above_the_threshold_only(client, monkeypatch):
    monkeypatch.setitem(goals.LARGE_TABLE_TAXA, "differ", 263)  # the example has 263 taxa
    page = plan_page(client)
    assert "Long analysis." in page and "Your table has 263 bacteria" in page
    assert page.index('id="run-form"') < page.index("Long analysis.") < page.index("</form>")  # in the form, before its button
    monkeypatch.setitem(goals.LARGE_TABLE_TAXA, "differ", 264)
    assert "Long analysis." not in plan_page(client)


def test_the_warning_does_not_change_the_run(tmp_path, monkeypatch):
    plain = mp.analyze(EXAMPLE_COUNTS, EXAMPLE_TAGS, "differ", tmp_path / "plain", tmp_path / "cache")
    monkeypatch.setitem(goals.LARGE_TABLE_TAXA, "differ", 100)
    with pytest.warns(UserWarning, match="Your table has 263 bacteria") as seen:
        warned = mp.analyze(EXAMPLE_COUNTS, EXAMPLE_TAGS, "differ", tmp_path / "warned", tmp_path / "cache")
    assert len([w for w in seen if "Your table has" in str(w.message)]) == 1
    assert "in this session" in str(seen[0].message)
    assert warned.engine["summary"] == plain.engine["summary"]
    for name in ("significant_taxa", "leaf_test_only", "apriori_test"):
        assert (warned.run.tables_dir / f"{name}.csv").read_bytes() == (plain.run.tables_dir / f"{name}.csv").read_bytes()


def test_the_package_is_quiet_below_the_threshold_and_for_other_tasks(tmp_path, monkeypatch, recwarn):
    mp.analyze(EXAMPLE_COUNTS, goal="preprocess", out_dir=tmp_path / "a", cache_dir=tmp_path / "cache")
    monkeypatch.setitem(goals.LARGE_TABLE_TAXA, "differ", 100)
    mp.analyze(EXAMPLE_COUNTS, goal="preprocess", out_dir=tmp_path / "b", cache_dir=tmp_path / "cache")
    assert not [w for w in recwarn if "Your table has" in str(w.message)]
