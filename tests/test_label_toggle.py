"""The results page's "Show the figures for: All samples | Split by label" and what the ZIP and report keep of it."""

import io
import json
import re
import zipfile

import numpy as np
import pandas as pd
import pytest

from microplatform import jobs, workflows
from microplatform.core.inputs import sort_uploads
from microplatform.core.preprocessing import CANONICAL
from microplatform.reports import figures, overview
from microplatform.reports.layout import POOLED_FOLDER
from microplatform.web import create_app
from tests import multigroup_data as md

SWITCH = re.compile(r'\s*<nav class="level-switch" id="samples".*?</nav>', re.S)
POOLED_NAMES = {"composition_pie_all", "alpha_diversity_all", "beta_pcoa_all"}


def _make(root, cache, labels):
    counts, taxonomy, tag = md.load_example()
    files = md.to_upload(counts, taxonomy, labels(tag) if labels else tag)
    if labels is None:
        files = files[:1]
    run = workflows.start_run(root / "runs", sort_uploads(files))
    jobs.submit(run, "preprocess")
    jobs.run_now(run, cache)
    return run


@pytest.fixture(scope="module")
def cache(tmp_path_factory):
    return tmp_path_factory.mktemp("cache")


@pytest.fixture(scope="module")
def made(tmp_path_factory, cache):
    root = tmp_path_factory.mktemp("toggle")
    rng = np.random.default_rng(1)
    return {
        "binary": _make(root / "binary", cache, lambda tag: tag),
        "three": _make(root / "three", cache, md.split_real),
        "none": _make(root / "none", cache, None),
        "continuous": _make(root / "continuous", cache, lambda tag: pd.Series(rng.random(len(tag)), index=tag.index, name=tag.name)),
        "one": _make(root / "one", cache, lambda tag: pd.Series(1, index=tag.index, name=tag.name)),
    }


def _client(run):
    return create_app({"TESTING": True, "JOBS": "inline", "RUNS_DIR": run.path.parent,
                       "CACHE_DIR": run.path.parent / "cache"}).test_client()


def _page(run, query=""):
    return _client(run).get(f"/runs/{run.id}{query}").get_data(as_text=True)


def _names(run):
    return {f.name for f in figures.load_manifest(run.figures_dir)}


def _zip(run):
    with zipfile.ZipFile(io.BytesIO(workflows.build_bundle(run))) as zf:
        return {i.filename: zf.read(i.filename) for i in zf.infolist()}


def _without_pooled(run):
    """The run as one made before the switch existed: no all-samples figures in the manifest or the folder."""
    kept = []
    for fig in figures.load_manifest(run.figures_dir):
        if fig.view:
            for name in fig.files.values():
                (run.figures_dir / name).unlink(missing_ok=True)
        else:
            kept.append(fig)
    from dataclasses import asdict
    (run.figures_dir / "figures.json").write_text(json.dumps([asdict(f) for f in kept], indent=2), encoding="utf-8")


def _same(a: pd.DataFrame, b: pd.DataFrame):
    pd.testing.assert_frame_equal(a.reset_index(drop=True), b.reset_index(drop=True))


# --- 1. All samples is the path of a run without labels ----------------------------------------------------

def test_all_samples_figures_are_what_a_run_without_labels_draws():
    counts, _, tag = md.load_example()
    pooled = {f.name: f for f in overview.pooled_figures(counts, CANONICAL)}
    plain = {f.name: f for f in overview.overview_figures(counts, CANONICAL, None, None)
             + overview.composition_levels(counts, None, None)}
    assert pooled and all(f.view == "all" and f.name.endswith("_all") for f in pooled.values())
    assert {"composition_pie_all", "alpha_diversity_all", "beta_pcoa_all", "composition_pie_class_all"} <= set(pooled)
    for name, fig in pooled.items():
        twin = plain[name.removesuffix("_all")]
        _same(fig.data, twin.data)  # the alpha numbers, the PCoA coordinates and the pie shares
        assert (fig.title, fig.caption, fig.kind) == (twin.title, twin.caption, twin.kind)
        assert fig.stats is None  # no group tests
    split = {f.name: f for f in overview.overview_figures(counts, CANONICAL, tag, "binary")}
    assert split["beta_pcoa"].stats is not None and split["alpha_diversity"].stats is not None  # the split ones have them


def test_only_the_figures_that_are_split_by_label_are_drawn_again(made):
    names = _names(made["binary"])
    assert POOLED_NAMES <= names
    assert {n.removesuffix("_all") for n in names if n.endswith("_all")} <= {
        "composition_pie", "alpha_diversity", "beta_pcoa", *(f"composition_pie_{r}" for r in
                                                              ("class", "order", "family", "genus", "species"))}
    assert {"composition_bars_species", "taxa_per_sample", "taxa_prevalence"} <= names
    assert not {"composition_bars_species_all", "taxa_per_sample_all", "taxa_prevalence_all"} & names


# --- 3. when the switch is shown, and what its links keep ---------------------------------------------------

@pytest.mark.parametrize("case,shown", [("binary", True), ("three", True), ("none", False),
                                        ("continuous", False), ("one", False)])
def test_the_switch_is_shown_only_when_the_split_figures_differ(made, case, shown):
    run = made[case]
    assert bool(SWITCH.search(_page(run))) is shown
    assert bool(SWITCH.search(_page(run, "?samples=all"))) is shown
    assert any(n.endswith("_all") for n in _names(run)) is shown


def test_three_groups_have_their_own_all_samples_figures(made):
    page = _page(made["three"], "?samples=all")
    assert "Here all samples are shown together" in " ".join(page.split())
    alpha = re.search(r'id="fig-alpha_diversity_all"', page)
    assert alpha


def test_the_switch_keeps_the_other_choices_and_they_keep_the_switch(made):
    run = made["binary"]
    taxon = "&taxon_level=genus&taxon=Bacteroides"
    split = SWITCH.search(_page(run, f"?composition=class{taxon}")).group(0)
    assert '<strong aria-current="true">Split by label</strong>' in split
    link = re.search(r'href="([^"]+)">All samples', split).group(1).replace("&amp;", "&")
    assert {p.split("=")[0]: p.split("=")[1].split("#")[0] for p in link.split("?")[1].split("&")} == {
        "samples": "all", "composition": "class", "taxon_level": "genus", "taxon": "Bacteroides"}
    pooled_page = _page(run, f"?samples=all&composition=class{taxon}")
    pooled_switch = SWITCH.search(pooled_page).group(0)
    assert '<strong aria-current="true">All samples</strong>' in pooled_switch
    back = re.search(r'href="([^"]+)">Split by label', pooled_switch).group(1).replace("&amp;", "&")
    assert "samples=" not in back and "composition=class" in back and "taxon=Bacteroides" in back
    # the level links and the taxon form carry the choice
    levels = re.search(r'<nav class="level-switch" id="composition".*?</nav>', pooled_page, re.S).group(0)
    assert all("samples=all" in h for h in re.findall(r'href="([^"]+)"', levels))
    assert '<input type="hidden" name="samples" value="all">' in pooled_page
    assert 'name="samples"' not in _page(run, f"?composition=class{taxon}")  # the split page has no such input
    assert "samples=" not in re.search(r'<nav class="level-switch" id="composition".*?</nav>',
                                       _page(run, "?composition=class"), re.S).group(0)


def test_the_all_samples_view_shows_the_pooled_figures_and_a_pooled_taxon_without_a_box(made):
    run = made["binary"]
    split_ids = re.findall(r'id="fig-([A-Za-z0-9_]+)"', _page(run, "?taxon_level=genus&taxon=Bacteroides"))
    pooled_ids = re.findall(r'id="fig-([A-Za-z0-9_]+)"', _page(run, "?samples=all&taxon_level=genus&taxon=Bacteroides"))
    assert any(i.endswith("_groups") for i in split_ids) and not any(i.endswith("_groups") for i in pooled_ids)
    assert {i.removesuffix("_all") for i in pooled_ids if i.endswith("_all")} == {"composition_pie_species", "alpha_diversity", "beta_pcoa"}
    assert (run.taxa_dir).is_dir() and any(p.name.endswith("_all") for p in run.taxa_dir.iterdir())
    assert not any("box" in i for i in pooled_ids)


def test_an_unknown_value_of_the_parameter_or_an_old_run_shows_the_split_view(made):
    run = made["binary"]
    assert _page(run, "?samples=nonsense") == _page(run)
    none = made["none"]
    assert _page(none, "?samples=all") == _page(none)


# --- 2. the default view is what it was --------------------------------------------------------------------

def test_a_page_without_the_switch_has_no_trace_of_it(made):
    for case in ("none", "continuous", "one"):
        page = _page(made[case])
        assert "Show the figures for" not in page and 'id="samples"' not in page and "samples=all" not in page


def test_the_default_page_is_the_old_page_apart_from_the_switch(made, tmp_path):
    run = made["binary"]
    with_switch = _page(run)
    old = tmp_path / "old"
    import shutil
    shutil.copytree(run.path, old / run.path.name)
    from microplatform import runs
    clone = runs.load(old, run.id)
    _without_pooled(clone)
    assert not SWITCH.search(_page(clone))
    squeezed = lambda html: re.sub(r"\s+", " ", html)  # the switch's own line breaks aside, nothing else differs
    assert squeezed(SWITCH.sub("", with_switch)) == squeezed(_page(clone))


def test_a_run_made_before_the_switch_builds_a_zip_and_a_page(made, tmp_path):
    import shutil
    from microplatform import runs
    shutil.copytree(made["binary"].path, tmp_path / made["binary"].path.name)
    clone = runs.load(tmp_path, made["binary"].id)
    _without_pooled(clone)
    files = _zip(clone)
    assert files and not any(POOLED_FOLDER in n for n in files)
    assert "all_samples" not in files["README.txt"].decode()
    assert b'id="smp"' not in files["report.html"]


# --- 4. the ZIP ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("case", ["binary", "three"])
def test_the_zip_only_adds_the_all_samples_files(made, case, tmp_path):
    import shutil
    from microplatform import runs
    run = made[case]
    new = _zip(run)
    shutil.copytree(run.path, tmp_path / run.path.name)
    clone = runs.load(tmp_path, run.id)
    _without_pooled(clone)
    old = _zip(clone)
    added = set(new) - set(old)
    assert added and all(f"/{POOLED_FOLDER}/" in n for n in added)
    assert set(old) <= set(new)  # nothing lost
    for name, data in old.items():
        if name not in ("README.txt", "report.html"):
            assert new[name] == data, name  # nothing changed
    assert {n for n in added if n.startswith("3_description/")} >= {
        f"3_description/{POOLED_FOLDER}/alpha_diversity.png", f"3_description/{POOLED_FOLDER}/beta_pcoa.png",
        f"3_description/{POOLED_FOLDER}/composition_pie_1_phylum.png"}
    assert {n for n in added if n.startswith("9_more/")} >= {
        f"9_more/3_description/{POOLED_FOLDER}/alpha_diversity.{ext}" for ext in ("svg", "html", "csv")}
    assert not any(n.endswith("_tests.csv") for n in added)
    readme = new["README.txt"].decode()
    assert readme.count("all_samples") == 1 and "all_samples" not in old["README.txt"].decode()
    assert all(".html" not in n or b"plotly" in new[n] for n in added)


def test_without_labels_there_is_nothing_to_add(made):
    files = _zip(made["none"])
    assert not any(POOLED_FOLDER in n for n in files)
    assert "all_samples" not in files["README.txt"].decode()
    for case in ("continuous", "one"):
        assert not any(POOLED_FOLDER in n for n in _zip(made[case]))


# --- 5. report.html ------------------------------------------------------------------------------------------

def test_the_report_holds_both_views_and_the_switch(made):
    report = _zip(made["binary"])["report.html"].decode()
    assert 'id="smp"' in report and "Show the figures for:" in report
    assert report.count('data-view="split"') == report.count('data-view="all"') > 3
    assert 'data-view="all" hidden' in report
    assert report.count("<img ") >= 2 * 3
    assert "https://" not in re.sub(r"https://(?:doi|www\.)[^\"' <]+", "", report).replace("http://www.w3.org", "")  # offline
    plain = _zip(made["none"])["report.html"].decode()
    assert 'id="smp"' not in plain and 'class="vw"' not in plain and 'getElementById("smp")' not in plain
