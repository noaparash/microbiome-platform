"""The results ZIP: where every file goes, and that none is lost or doubled (reports/layout.py, bundle.py)."""

import html
import io
import re
import zipfile
from pathlib import Path

import pytest

from microplatform import jobs, workflows
from microplatform.core.inputs import sort_uploads
from microplatform.reports import bundle, layout as lay
from microplatform.reports.layout import Layout, slug
from tests import multigroup_data as md

TOP = {"report.html", "README.txt", "0_tables", "1_results", "2_data_quality", "3_description", "9_more"}
WEB_ONLY_SUFFIXES = {".lock", ".tmp", ".log"}


@pytest.fixture(scope="module")
def three(tmp_path_factory):
    """Three groups, a planned comparison and one chosen after the overview (two rounds)."""
    root = tmp_path_factory.mktemp("zip_three")
    counts, taxonomy, tag = md.load_example()
    run = workflows.start_run(root / "runs", sort_uploads(md.to_upload(counts, taxonomy, md.split_real(tag))))
    jobs.submit(run, "differ", choices={"planned": [{"side_a": ["A"], "side_b": ["B"]}]})
    jobs.run_now(run, root / "cache")
    number = jobs.submit_round(run, [{"side_a": ["A"], "side_b": ["C"]}])
    assert jobs.claim_round(run, number, "test")
    jobs.process_round(run, number, root / "cache")
    return run


def zipped(run):
    with zipfile.ZipFile(io.BytesIO(workflows.build_bundle(run))) as zf:
        return {i.filename: zf.read(i.filename) for i in zf.infolist()}, [i.filename for i in zf.infolist()]


def run_files(run: Path) -> list[Path]:
    return sorted(p for p in run.path.rglob("*") if p.is_file())


def excluded(run, path: Path) -> str | None:
    """Why a file of the run folder is not in the ZIP (the whole list; anything else must be there)."""
    relative = path.relative_to(run.path).parts
    if relative[0] in ("meta.json", "error.log", "work") or path.suffix in WEB_ONLY_SUFFIXES:
        return "internal"
    if relative[0] == "engine.json.lock":
        return "internal"
    if relative[0] == "figures" and (path.suffix == ".json" or relative[1] == "taxa"):
        return "copy for the web page, or a view made on demand"
    if relative[0] == "rounds" and relative[-2:-1] == ("figures",) and path.suffix == ".json":
        return "copy for the web page"
    return None


def test_the_top_level_holds_only_the_report_the_readme_and_five_folders(three):
    _, names = zipped(three)
    assert {n.split("/")[0] for n in names} == TOP


def test_every_file_of_the_run_is_in_the_zip_exactly_once(three):
    files, names = zipped(three)
    assert len(names) == len(set(names))
    layout = Layout.build(three)
    for path in run_files(three):
        reason = excluded(three, path)
        if reason:
            assert layout.dest(path) is None, path
        else:
            assert layout.dest(path) in files, f"{path} is not delivered"
    delivered = [i.dest for i in layout.items if i.source is not None]
    assert len(delivered) == len(set(delivered))
    sources = [i.source for i in layout.items if i.source is not None]
    assert len(sources) == len(set(sources))  # no file goes twice
    for item in layout.items:
        if item.source is not None and not item.interactive:
            assert files[item.dest] == item.source.read_bytes(), item.dest


PICTURES = ("1_results", "2_data_quality", "3_description")


def test_the_picture_folders_hold_only_png_and_every_table_is_in_0_tables_or_9_more(three):
    _, names = zipped(three)
    for n in names:
        if n.split("/")[0] in PICTURES:
            assert n.endswith(".png") or n.endswith("/comparison.txt"), n
            assert not n.endswith("_original.png")
        if n.endswith(".csv"):
            assert n.split("/")[0] in ("0_tables", "9_more"), n
        if n.startswith("0_tables/"):
            assert n.endswith(".csv"), n
        if n.endswith(".png") and not n.startswith("9_more/"):
            assert n.split("/")[0] in PICTURES, n
    assert not [n for n in names if n.endswith((".svg", ".html", ".json")) and not n.startswith("9_more/")
                and n != "report.html"]
    assert {"0_tables/processed_table.csv", "0_tables/3_description/alpha_diversity_tests.csv",
            "0_tables/3_description/beta_pcoa_tests.csv"} <= set(names)


def test_every_link_in_the_report_leads_to_a_file_of_the_zip(three):
    files, names = zipped(three)
    links = [h for h in re.findall(r'href="([^"]+)"', files["report.html"].decode())
             if not h.startswith(("#", "data:", "http:", "https:", "mailto:"))]
    assert any(h.startswith("0_tables/") for h in links)
    assert {html.unescape(h) for h in links} <= set(names)


def test_levels_have_a_folder_and_are_numbered_in_tree_order(three):
    _, names = zipped(three)
    pair = [n for n in names if n.startswith("1_results/pairs_overview/") and n.endswith(".png")]
    assert sorted(pair) == [f"1_results/pairs_overview/{i}_{level}.png" for i, level in
                            enumerate(("phylum", "class", "order", "family", "genus", "species", "leaves"), 1)]
    assert {"0_tables/1_results/pairs_overview/kruskal_wallis.csv", "0_tables/1_results/pairs_overview/counts_per_pair.csv",
            "0_tables/1_results/pairs_overview/taxa_per_pair.csv"} <= set(names)
    assert "3_description/composition_bars/6_species.png" in names and "3_description/composition_pie/1_phylum.png" in names
    assert not any("overview" in n.replace("pairs_overview", "").replace("after_overview", "") for n in names)


def test_comparisons_have_readable_names_and_a_short_file(three):
    files, names = zipped(three)
    folders = sorted({n.split("/")[2] for n in names if n.startswith("1_results/comparisons/")})
    assert folders == ["1_A_vs_B_planned", "2_A_vs_C_after_overview"]
    for folder in folders:
        text = files[f"1_results/comparisons/{folder}/comparison.txt"].decode()
        assert re.search(r"Threshold: p < 0\.\d{1,4}\.", text) and "Why this threshold:" in text and "A-priori test (miMic's gate)" in text
        assert "Taxa found by miMic's tree test" in text
        assert f"1_results/comparisons/{folder}/mimic_cladogram.png" in files
    assert "9_more/1_results/comparisons/1_A_vs_B_planned/apriori_test.csv" in files  # the gate table is in 9_more
    assert "1_results/comparisons/1_A_vs_B_planned/apriori_test.csv" not in files
    assert "0_tables/1_results/comparisons/1_A_vs_B_planned/apriori_test.csv" not in files
    assert "0_tables/1_results/comparisons/1_A_vs_B_planned/significant_taxa.csv" in files
    text = files["1_results/comparisons/1_A_vs_B_planned/comparison.txt"].decode()
    assert "the tables are in 0_tables/1_results/comparisons/1_A_vs_B_planned/" in text


def test_the_gate_line_says_where_it_passed_or_that_only_the_leaf_test_ran(three, tmp_path):
    first = lay.gate_line(three, 0, 1, {"record": {"post_hoc_start": "1"}})
    assert first.startswith("A-priori test (miMic's gate):") and ("passed at" in first or "did not pass" in first)
    table = three.rounds_dir / "0" / "1" / "tables" / "apriori_test.csv"
    original = table.read_text()
    try:
        table.write_text("level,p,minus_log10_p,significant\nkingdom,0.5,0.3,False\nspecies,0.9,0.04,False\n")
        assert "did not pass at any taxonomic level" in lay.gate_line(three, 0, 1, {}) and "Only the leaf test ran" in lay.gate_line(three, 0, 1, {})
        table.write_text("level,p,minus_log10_p,significant\nkingdom,0.5,0.3,False\nspecies,0.01,2,True\n")
        assert "passed at species" in lay.gate_line(three, 0, 1, {"record": {"post_hoc_start": "1"}})
        assert "no significant taxa" in lay.gate_line(three, 0, 1, {"record": {"post_hoc_start": "noAnova"}})
    finally:
        table.write_text(original)


def test_names_are_safe_and_readable():
    assert slug("Healthy / control: 1") == "Healthy_control_1"
    assert slug("קבוצה א") == "קבוצה_א"
    assert len(slug("x" * 80)) <= 24 and slug("///") == "group"
    assert lay.side_name(["B", "C"]) == "B+C"


def test_one_copy_of_plotly_serves_every_page(three):
    files, _ = zipped(three)
    assert bundle.PLOTLY_JS.encode() == files["9_more/plotly.min.js"]
    pages = [n for n in files if n.endswith(".html") and n != "report.html"]
    assert pages
    for name in pages:
        page = files[name].decode()
        assert bundle.PLOTLY_JS not in page and "Plotly.newPlot" in page or "<svg" in page, name
    one = "9_more/3_description/alpha_diversity.html"
    assert '<script src="../plotly.min.js"></script>' in files[one].decode()
    assert bundle.PLOTLY_CDN in files[one].decode() and re.fullmatch(r"https://cdn\.plot\.ly/plotly-\d+\.\d+\.\d+\.min\.js", bundle.PLOTLY_CDN)
    deep = "9_more/3_description/composition_bars/1_phylum.html"
    assert '<script src="../../plotly.min.js"></script>' in files[deep].decode()
    assert b"cdn.plot.ly" not in files["report.html"]  # the report needs nothing from the internet


def test_a_page_of_another_plotly_version_is_left_as_it_is():
    page = "<html><script>/* plotly.js v0.0.1 */ var Plotly = {}</script></html>"
    assert bundle.share_plotly(page, "9_more/x.html") == page


def test_the_readme_describes_exactly_the_folders_there_are(three):
    files, names = zipped(three)
    text = files["README.txt"].decode()
    listed = set(re.findall(r"^ {2}(\S+)/\s", text, flags=re.M))
    directories = {"/".join(n.split("/")[:k]) for n in names for k in range(1, n.count("/") + 1)}
    assert listed <= directories, listed - directories  # nothing is described that is not there
    top = {d for d in directories if "/" not in d}
    assert top <= listed  # every top-level folder is described
    assert {"1_results/comparisons/1_A_vs_B_planned", "1_results/comparisons/2_A_vs_C_after_overview"} <= listed
    order = re.findall(r"^ {2}(\S+)/\s", text, flags=re.M)
    assert order.index("1_results/pairs_overview") < order.index("1_results/comparisons")  # reading order
    assert order.index("1_results/comparisons/1_A_vs_B_planned") == order.index("1_results/comparisons") + 1
    assert "Unzip the whole download" in text and "report.html" in text and "9_more/plotly.min.js" in text
    assert "9_more/FIGURES.txt" in text
    main = {d for d in directories if d.split("/")[0] != "9_more"}
    assert main <= listed, main - listed  # every folder of the tables and the pictures has its line
    described = re.findall(r"^ {2}(0_tables/\S+\.csv)\n {6}(\S.*)$", text, flags=re.M)
    assert sorted(p for p, _ in described) == sorted(n for n in names if n.startswith("0_tables/"))
    assert not [p for p, line in described if line == bundle.UNKNOWN_TABLE]


def test_a_preprocessing_only_run_has_its_processed_table_in_0_tables(tmp_path):
    from microplatform.examples import EXAMPLE_COUNTS
    import microplatform as mp

    view = mp.analyze(EXAMPLE_COUNTS, out_dir=tmp_path / "runs", cache_dir=tmp_path / "cache")
    files, names = zipped(view.run)
    assert "0_tables/processed_table.csv" in files and "9_more/processed_table.csv" not in files
    assert "1_results/processed_table.csv" not in files
    assert not [n for n in names if n.startswith("1_results/comparisons")]
    listed = set(re.findall(r"^ {2}(\S+)/\s", files["README.txt"].decode(), flags=re.M))
    assert "1_results/comparisons" not in listed and "1_results/pairs_overview" not in listed


def test_a_file_that_no_rule_knows_is_kept_not_lost(three):
    extra = three.figures_dir / "surprise.txt"
    extra.write_text("x")
    try:
        files, _ = zipped(three)
        assert "9_more/other_figure_files/surprise.txt" in files
    finally:
        extra.unlink()
