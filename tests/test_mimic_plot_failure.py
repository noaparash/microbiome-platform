"""When miMic's drawing code fails, the test results are kept and shown.

The failure is simulated by replacing one of the authors' drawing functions with one that raises, so the
authors' test (the results) runs as it is and only the drawing breaks. An error in the test itself must
still fail the run.
"""

import io
import json
import logging
import zipfile

import pytest

from microplatform import jobs, workflows
from microplatform.core.inputs import sort_uploads
from microplatform.core.preprocessing import CANONICAL
from microplatform.engines.labels import native_tag
from microplatform.engines.mimic import load_mimic, run_mimic
from microplatform.reports.bundle import build_bundle
from microplatform.web import create_app
from tests import multigroup_data as md

load_mimic()  # before miMic's module is imported (no screen)

import ete3  # noqa: E402
import mimic_da.miMic_test as mt  # noqa: E402

TREE, RP_SP = "tree (cladogram)", "real-vs-shuffled figure"
ONLY_TREE = ("miMic's tree (cladogram) was not drawn, because miMic's own code failed while drawing. The test "
             "results are complete: the findings and the tables are not affected.")
BOTH = ("miMic's tree (cladogram) and real-vs-shuffled figure were not drawn, because miMic's own code failed "
        "while drawing. The test results are complete: the findings and the tables are not affected.")
TABLES = ("significant_taxa", "leaf_test_only", "apriori_test")


def broken(*args, **kwargs):
    raise IndexError("list index out of range")


def finish(run, root, choices=None):
    jobs.submit(run, "differ", choices=choices or {})
    jobs.run_now(run, root / "cache")
    return run


def record(run) -> dict:
    return json.loads(run.engine_file.read_text(encoding="utf-8"))


def figure_names(folder) -> set[str]:
    return {p.name for p in folder.glob("mimic_*")}


def tables(folder) -> dict[str, bytes]:
    return {name: (folder / f"{name}.csv").read_bytes() for name in TABLES}


@pytest.fixture(scope="module")
def root(tmp_path_factory):
    return tmp_path_factory.mktemp("plot_failure")


@pytest.fixture(scope="module")
def normal(root):
    return finish(workflows.start_example_run(root / "normal"), root)


def test_a_normal_run_has_no_failure_and_no_message(normal):
    saved = record(normal)
    assert normal.status == "done" and saved["notes"] == [] and "plot_failure" not in saved["record"]
    assert {"mimic_cladogram.svg", "mimic_cladogram.png", "mimic_rp_sp_original.svg"} <= figure_names(normal.figures_dir)


def test_a_failed_tree_keeps_the_results_and_says_so(normal, root, monkeypatch, caplog):
    monkeypatch.setattr(mt, "creare_tree_view", broken)
    with caplog.at_level(logging.ERROR):
        run = finish(workflows.start_example_run(root / "tree"), root)
    assert run.status == "done"
    saved = record(run)
    assert saved["notes"] == [ONLY_TREE]
    assert saved["summary"] == record(normal)["summary"]
    assert tables(run.tables_dir) == tables(normal.tables_dir)
    failure = saved["record"]["plot_failure"]
    assert failure["error"] == "IndexError" and failure["raised_in"] == "broken"
    assert failure["function"] == "calculate_all_imgs_tag_corr" and failure["not_drawn"] == [TREE]
    assert saved["record"]["authors_plots"].startswith("not drawn (miMic's drawing code failed")
    names = figure_names(run.figures_dir)
    assert not any(n.startswith("mimic_cladogram") for n in names)
    assert {"mimic_rp_sp.png", "mimic_rp_sp_original.png", "mimic_rp_sp_original.svg",
            "mimic_significant_taxa.png"} <= names
    logged = [r for r in caplog.records if r.name == "microplatform.engines.mimic" and r.exc_info]
    assert len(logged) == 1 and logged[0].exc_info[0] is IndexError
    # the authors' module is left as it was
    assert mt.creare_tree_view is broken

    app = create_app({"TESTING": True, "JOBS": "inline", "RUNS_DIR": run.path.parent})
    page = app.test_client().get(f"/runs/{run.id}").get_data(as_text=True).replace("&#39;", "'")
    assert ONLY_TREE in page
    with zipfile.ZipFile(io.BytesIO(build_bundle(run))) as archive:
        report = archive.read("report.html").decode().replace("&#x27;", "'")
        assert ONLY_TREE in report and ONLY_TREE in archive.read("README.txt").decode()
        assert not any("cladogram" in n for n in archive.namelist())


@pytest.mark.parametrize("name, kept, note", [
    ("calculate_rsp", {"mimic_rp_sp_original.png", "mimic_rp_sp_original.svg"}, ONLY_TREE),  # after RP/SP
    ("plot_rp_sp_anova_p", set(), ONLY_TREE),  # the numbers are in hand, miMic's own drawing is not
])
def test_what_was_drawn_before_the_failure_is_kept(root, monkeypatch, name, kept, note):
    monkeypatch.setattr(mt, name, broken)
    run = finish(workflows.start_example_run(root / name), root)
    assert run.status == "done" and record(run)["notes"] == [note]
    names = figure_names(run.figures_dir)
    assert {n for n in names if n.startswith("mimic_rp_sp_original")} == kept
    assert "mimic_significant_taxa.png" in names and not any(n.startswith("mimic_cladogram") for n in names)


def test_a_failure_before_any_figure_keeps_the_results(normal, root, monkeypatch):
    original = mt.calculate_all_imgs_tag_corr

    def fails_when_drawing(*args, **kwargs):
        if kwargs.get("shuffle"):  # the shuffled-labels runs, made only while drawing
            broken()
        return original(*args, **kwargs)

    monkeypatch.setattr(mt, "calculate_all_imgs_tag_corr", fails_when_drawing)
    run = finish(workflows.start_example_run(root / "nothing_drawn"), root)
    assert run.status == "done" and record(run)["notes"] == [BOTH]
    assert tables(run.tables_dir) == tables(normal.tables_dir)
    names = figure_names(run.figures_dir)
    assert "mimic_significant_taxa.png" in names
    assert not any(n.startswith(("mimic_cladogram", "mimic_rp_sp")) for n in names)


def test_a_tree_drawn_before_the_failure_is_kept_without_a_message(root, monkeypatch):
    render = ete3.TreeNode.render

    def no_pdf(self, file_name, *args, **kwargs):
        if str(file_name).endswith(".pdf"):
            raise RuntimeError("no pdf")
        return render(self, file_name, *args, **kwargs)

    monkeypatch.setattr(ete3.TreeNode, "render", no_pdf)
    run = finish(workflows.start_example_run(root / "pdf"), root)
    saved = record(run)
    assert run.status == "done" and saved["notes"] == []
    assert saved["record"]["plot_failure"]["not_drawn"] == [] and saved["record"]["plot_failure"]["error"] == "RuntimeError"
    assert {"mimic_cladogram.svg", "mimic_cladogram.png"} <= figure_names(run.figures_dir)


@pytest.mark.parametrize("name", ["apply_nested_anova", "calculate_all_imgs_tag_corr"])
def test_an_error_in_the_test_itself_still_fails_the_run(root, monkeypatch, name):
    monkeypatch.setattr(mt, name, broken)
    run = finish(workflows.start_example_run(root / f"test_{name}"), root)
    assert run.status == "failed" and not run.engine_file.exists()


def test_an_error_in_the_a_priori_table_still_fails_the_run(root, monkeypatch):
    """That table is one of the results (miMic computes it with mode="plot", but nothing is drawn there)."""
    original = mt.apply_nested_anova

    def fails_for_the_table(*args, **kwargs):
        if kwargs.get("mode") == "plot":
            broken()
        return original(*args, **kwargs)

    monkeypatch.setattr(mt, "apply_nested_anova", fails_for_the_table)
    run = finish(workflows.start_example_run(root / "table"), root)
    assert run.status == "failed" and not run.engine_file.exists()


def test_every_comparison_of_three_groups_keeps_its_results(root, monkeypatch):
    counts, taxonomy, tag = md.load_example()
    groups = md.split_real(tag)
    monkeypatch.setattr(mt, "creare_tree_view", broken)
    run = workflows.start_run(root / "three", sort_uploads(md.to_upload(counts, taxonomy, groups)))
    finish(run, root, {"planned": [{"side_a": ["A"], "side_b": ["B"]}]})
    jobs.submit_round(run, [{"side_a": ["A"], "side_b": ["C"]}])
    assert jobs.Worker(run.path.parent, root / "cache").run_once() is not None

    assert run.status == "done"
    for number in (0, 1):
        folder = run.rounds_dir / str(number)
        assert json.loads((folder / "round.json").read_text())["status"] == "done"
        saved = json.loads((folder / "1" / "engine.json").read_text())
        assert saved["notes"][-1] == ONLY_TREE and saved["record"]["plot_failure"]["not_drawn"] == [TREE]
        assert (folder / "1" / "tables" / "significant_taxa.csv").exists()

    app = create_app({"TESTING": True, "JOBS": "inline", "RUNS_DIR": run.path.parent})
    page = app.test_client().get(f"/runs/{run.id}").get_data(as_text=True).replace("&#39;", "'")
    assert page.count(ONLY_TREE) >= 2 and "Blue: higher in" not in page
    with zipfile.ZipFile(io.BytesIO(build_bundle(run))) as archive:
        texts = [archive.read(n).decode() for n in archive.namelist() if n.endswith("comparison.txt")]
        assert len(texts) == 2
        assert all(ONLY_TREE in t and "The pictures are in this folder" in t and "the tables are in 0_tables/" in t for t in texts)
        assert archive.read("report.html").decode().replace("&#x27;", "'").count(ONLY_TREE) >= 2


def test_a_real_drawing_failure_on_a_two_bacteria_table(normal, root):
    """No simulation: on a table with very few bacteria the authors' drawing code raises IndexError itself
    (mimic-da 1.0.1), after the test has its results."""
    data = workflows.build_dataset(workflows.start_example_run(root / "few"), CANONICAL, root / "cache")[0]
    two = [c for c in data.features.columns if "Streptococcus_0" in c or "Coprobacillus_0" in c]
    assert len(two) == 2
    tag, coding = native_tag(data.labels, data.label_kind)
    result = run_mimic(data.features[two], tag, coding, data.label_kind, 7, root / "few_work")
    assert len(result.tables["significant_taxa"]) == 2 and result.notes == [BOTH]
    assert result.record["plot_failure"]["error"] == "IndexError" and result.rendered == []
