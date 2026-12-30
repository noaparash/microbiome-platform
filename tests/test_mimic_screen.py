"""The screen of miMic with three or more groups: the planned comparison in the Plan step, the overview,
choosing pairs, and the rounds, in every state the page can be in.

The package works out what is shown (``groups_view``); these tests go through the website, as a user would.
"""

import html as html_lib
import io
import json
import re
import zipfile
from html.parser import HTMLParser

import pytest

from microplatform import jobs, rounds, runs, workflows
from microplatform.core.errors import UserFacingError
from microplatform.groups_view import EXTENSION_NOTE
from microplatform.reports import report
from microplatform.web import create_app
from tests import multigroup_data as md

ALPHA = 0.05


@pytest.fixture(scope="module")
def example():
    counts, taxonomy, tag = md.load_example()
    return counts, taxonomy, md.split_real(tag)


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    instance = tmp_path_factory.mktemp("screen")
    return create_app({"TESTING": True, "JOBS": "inline", "SECRET_KEY": "test",
                       "RUNS_DIR": instance / "runs", "CACHE_DIR": instance / "cache"})


@pytest.fixture(scope="module")
def client(app):
    return app.test_client()


def upload(client, example, labels=None) -> str:
    counts, taxonomy, groups = example
    files = md.to_upload(counts, taxonomy, groups if labels is None else labels)
    data = [(io.BytesIO(content), name) for name, content in files]
    response = client.post("/upload", data={"files": data}, content_type="multipart/form-data")
    return response.headers["Location"].split("#")[0]


def the_run(app, url) -> runs.Run:
    return runs.load(app.config["RUNS_DIR"], url.rstrip("/").split("/")[-1])


def analyse(client, url, side_a=(), side_b=()) -> str:
    fields = {"goal": "differ"}
    if side_a or side_b:
        fields["differ:planned_a"], fields["differ:planned_b"] = list(side_a), list(side_b)
    client.post(f"{url}/run", data=fields)
    return page(client, url)


def page(client, url, query="") -> str:
    response = client.get(url + query)
    assert response.status_code == 200
    return response.get_data(as_text=True)


class Form(HTMLParser):
    """The inputs of a page, and the ids on it."""

    def __init__(self, html):
        super().__init__()
        self.inputs, self.ids, self.actions = [], [], []
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            self.ids.append(attrs["id"])
        if tag == "input":
            self.inputs.append(attrs)
        if tag == "form":
            self.actions.append(attrs.get("action"))

    def named(self, name):
        return [i for i in self.inputs if i.get("name") == name]


def unique_ids(html):
    ids = Form(html).ids
    assert len(ids) == len(set(ids)), sorted({i for i in ids if ids.count(i) > 1})


# --- the Plan step ---------------------------------------------------------------------------------

def test_the_plan_step_offers_one_comparison_with_two_sides(client, example):
    counts, taxonomy, groups = example
    small = groups.copy()
    small.iloc[:2] = "D"  # a group too small to compare
    html = page(client, upload(client, example, small))
    form = Form(html)
    for side in ("a", "b"):
        boxes = form.named(f"differ:planned_{side}")
        assert [b["value"] for b in boxes] == ["A", "B", "C", "D"]
        assert [("disabled" in b) for b in boxes] == [False, False, False, True]
        assert all(b["data-side"] == side and b["data-group"] == b["value"] for b in boxes)
    assert "not available, fewer than 3 samples" in html
    assert "Side A (blue in the tree)" in html and "Side B (red in the tree)" in html
    assert "p &lt; 0.05" in html


def test_two_groups_have_none_of_the_new_screen(client, example):
    counts, taxonomy, groups = example
    url = upload(client, example, groups.where(groups == "A", "B"))
    assert "Plan a comparison" not in page(client, url)
    html = analyse(client, url)
    for text in ("Overview of every pair", "Run miMic on pairs", "Platform extension", "data-poll"):
        assert text not in html


# --- the results: overview, pairs, rounds ----------------------------------------------------------

@pytest.fixture(scope="module")
def unplanned(client, app, example):
    url = upload(client, example)
    html = analyse(client, url)
    return url, html, the_run(app, url)


def test_the_overview_without_a_planned_comparison(client, unplanned):
    url, html, run = unplanned
    assert "Platform extension" in html and "miMic itself runs unchanged" in html
    assert "gate (a-priori) test" in html
    assert "Leaves (miMic leaf test)" in html and "Genus (per-level test)" in html
    assert 'id="fig-mimic_overview_leaves"' in html and "mimic_overview_genus" not in html
    assert "miMic on the comparisons" not in html and "data-poll" not in html
    assert not run.rounds_dir.exists()
    unique_ids(html)


def test_the_level_switch_keeps_the_pairs_in_the_same_order(client, unplanned):
    url, _, run = unplanned
    html = page(client, url, "?level=genus")
    assert 'id="fig-mimic_overview_genus"' in html and "mimic_overview_leaves" not in html
    orders = []
    for level in ("leaves", "phylum", "genus"):
        data = (run.figures_dir / f"mimic_overview_{level}.csv").read_text().splitlines()[1:]
        orders.append([line.split(",")[0] for line in data])
    assert orders[0] == orders[1] == orders[2] == ["A vs B", "A vs C", "B vs C"]
    view = workflows.describe(run)
    assert list(view.groups.counts_at("genus")["group A"]) == list(view.groups.counts_at("leaves")["group A"])


def test_the_pair_form_sends_each_pair_as_one_field_to_the_contrast_route(unplanned):
    url, html, _ = unplanned
    form = Form(html)
    assert f"{url}/contrast" in form.actions
    assert [json.loads(box["value"]) for box in form.named("pair")] == [["A", "B"], ["A", "C"], ["B", "C"]]
    assert "1 pair: p &lt; 0.0167 · 2 pairs: p &lt; 0.0333 · 3 pairs: p &lt; 0.05" in html
    assert "<em>average</em> rate of false findings" in html


def test_the_screen_shows_the_level_the_rounds_module_uses(unplanned):
    view = workflows.describe(unplanned[2])
    assert view.groups.thresholds == [(k, f"{ALPHA * (k / 3):.3g}") for k in (1, 2, 3)]


@pytest.fixture(scope="module")
def planned(client, app, example):
    """A planned merged comparison, B + C vs A."""
    url = upload(client, example)
    html = analyse(client, url, ["B", "C"], ["A"])
    return url, html, the_run(app, url)


def test_the_planned_comparison_is_shown_with_its_level_colours_tree_and_pairs(client, planned):
    url, html, _ = planned
    assert "Planned comparison:</strong> B + C vs A" in html
    assert "p&nbsp;&lt;&nbsp;0.05" in html and "planned before the overview" in html
    assert "Blue: higher in B + C" in html and "Red: higher in A" in html
    assert "The pairs behind this comparison, from the overview" in html
    tree = f"{url}/rounds/0/1/figures/mimic_cladogram.svg"
    assert f'src="{tree}"' in html and client.get(tree).status_code == 200
    assert client.get(f"{url}/rounds/0/1/tables/significant_taxa.csv").status_code == 200
    unique_ids(html)


@pytest.mark.parametrize("path", [
    "rounds/0/1/figures/nothing.svg", "rounds/0/1/tables/..%2Fengine.json", "rounds/0/1/engine.json",
    "rounds/0/2/figures/mimic_cladogram.svg", "rounds/7/1/figures/mimic_cladogram.svg",
    "rounds/0/1/figures/figures.json..",
])
def test_only_existing_files_of_a_comparison_are_served(client, planned, path):
    assert client.get(f"{planned[0]}/{path}").status_code == 404


def test_the_zip_holds_every_comparison_with_its_level_and_reason(client, planned):
    url, _, run = planned
    with zipfile.ZipFile(io.BytesIO(client.get(f"{url}/bundle").data)) as bundle:
        names = set(bundle.namelist())
        listed = bundle.read("1_results/comparisons/1_B+C_vs_A_planned/comparison.txt").decode()
    folder = "1_results/comparisons/1_B+C_vs_A_planned"
    assert {f"9_more/1_results/comparisons/round_0.json", f"9_more/{folder}/engine.json", f"9_more/{folder}/mimic_cladogram.svg",
            f"{folder}/mimic_cladogram.png", f"0_tables/{folder}/significant_taxa.csv", f"{folder}/comparison.txt"} <= names
    assert not [n for n in names if n.endswith((".lock", "figures.json"))]
    assert "B + C vs A" in listed and "Threshold: p < 0.05" in listed and "planned before the overview" in listed
    assert "A-priori test (miMic's gate)" in listed


def test_choosing_a_pair_adds_a_round_and_marks_the_pair(client, app, example):
    url = upload(client, example)
    analyse(client, url, ["B"], ["C"])
    response = client.post(f"{url}/contrast", data={"pair": [json.dumps(["A", "B"])]})
    assert response.headers["Location"].endswith("#round-1")
    html = page(client, url)
    assert "Round 1:</strong> A vs B" in html and "p&nbsp;&lt;&nbsp;0.0167" in html
    assert "chosen after the overview: 1 of 3 pairs" in html
    assert 'href="#comparison-1-1"' in html and 'href="#comparison-0-1"' in html
    assert 'id="comparison-1-1"' in html and "planned comparison: see it" in html
    assert [json.loads(b["value"]) for b in Form(html).named("pair")] == [["A", "C"]]
    assert "1 pair: p &lt; 0.0167" in html
    unique_ids(html)
    # the same pair again, however it is sent: refused with a message, nothing added
    html = client.post(f"{url}/contrast", data={"side_a": ["B"], "side_b": ["A"]},
                       follow_redirects=True).get_data(as_text=True)
    assert "were already compared" in html
    assert [r["round"] for r in rounds.rounds_of(the_run(app, url))] == [0, 1]
    # the analysis fails and is planned again: the declared comparison is locked in, and sent as it was
    the_run(app, url).set_status("failed", error={"message": "x", "fix": "y"})
    html = page(client, url)
    assert "nothing new can be planned" in html
    boxes = Form(html).named("differ:planned_a")
    assert [b["value"] for b in boxes if b.get("type") == "hidden"] == ["B"]
    assert all("disabled" in b for b in boxes if b.get("type") == "checkbox")


@pytest.mark.parametrize("value", ["A|B", "[1]", '["A"]', '{"a": 1}', '["A", 2]'])
def test_a_pair_field_that_cannot_be_read_is_refused(client, unplanned, value):
    url, _, run = unplanned
    html = client.post(f"{url}/contrast", data={"pair": [value]}, follow_redirects=True).get_data(as_text=True)
    assert "could not be read" in html and not rounds.rounds_of(run)


def test_nothing_chosen_is_refused(client, unplanned):
    url, _, run = unplanned
    html = client.post(f"{url}/contrast", data={}, follow_redirects=True).get_data(as_text=True)
    assert 'role="alert"' in html and not rounds.rounds_of(run)


def test_a_waiting_and_a_running_round_keep_the_results_on_screen(client, app, example):
    url = upload(client, example)
    analyse(client, url)
    run = the_run(app, url)
    jobs.submit_round(run, [{"side_a": ["A"], "side_b": ["B"]}])
    html = page(client, url)
    assert 'data-poll data-state="1:queued"' in html and "Waiting to start" in html
    assert 'http-equiv="refresh"' in html and "The result will appear here." in html
    assert "Overview of every pair of groups" in html and "waiting to start: see it" in html
    info = rounds.read_round(run, 1)
    info.update(status="running", progress="Pair 1 of 1: A vs B")
    rounds._save_info(run, info)
    html = page(client, url)
    assert 'data-state="1:running"' in html and "Pair 1 of 1: A vs B" in html
    unique_ids(html)


def test_a_failed_round_shows_its_error_and_the_pair_can_be_chosen_again(client, app, example, monkeypatch):
    url = upload(client, example)
    analyse(client, url)

    def broken(*args, **kwargs):
        raise UserFacingError("miMic could not compare these two groups.", "Choose another pair.")

    monkeypatch.setattr(rounds, "run_contrast", broken)
    client.post(f"{url}/contrast", data={"pair": [json.dumps(["A", "B"])]})
    html = page(client, url)
    assert "round-failed" in html and "miMic could not compare these two groups." in html
    assert "No result for this comparison: it can be chosen again." in html
    assert [json.loads(b["value"]) for b in Form(html).named("pair")] == [["A", "B"], ["A", "C"], ["B", "C"]]
    assert "data-poll" not in html and the_run(app, url).status == "done"


# --- report.html: one card per comparison, in the screen's words -----------------------------------

def report_of(run) -> str:
    return report.build_report(run)


def test_the_report_shows_the_planned_comparison_with_its_level_tree_and_tables(client, planned):
    _, screen, run = planned
    text = report_of(run)
    assert "Comparisons between groups" in text and html_lib.escape(EXTENSION_NOTE) in text
    assert text.index("1 · Result") < text.index("Comparisons between groups") < text.index("2 · Data quality")
    card = text.split('<article class="cmp">')[1].split("</article>")[0]
    assert "<h3>B + C vs A</h3>" in card and "Planned comparison: Finished" in card
    assert "Tested at p &lt; 0.05" in card and "planned before the overview" in card
    assert "Blue: higher in B + C" in card and "Red: higher in A" in card
    assert 'src="data:image/png;base64,' in card and "miMic&#x27;s cladogram" in card
    assert "Taxa found by miMic&#x27;s tree test" in card and "<td>" in card
    assert 'href="0_tables/1_results/comparisons/1_B+C_vs_A_planned/significant_taxa.csv"' in card
    assert "The pairs behind this comparison" in card
    # no comparison was chosen afterwards, so the stricter level is not explained
    assert "stricter level" not in text
    with zipfile.ZipFile(io.BytesIO(workflows.build_bundle(run))) as bundle:
        names, in_zip = set(bundle.namelist()), bundle.read("report.html").decode()
    links = re.findall(r'href="((?:0_tables|1_results|9_more)/[^"]+)"', in_zip)
    assert links and set(links) <= names


def test_the_report_says_the_stricter_level_in_the_screens_words(client, app, example):
    url = upload(client, example)
    analyse(client, url)
    run = the_run(app, url)
    assert "Comparisons between groups" not in report_of(run)  # nothing was compared yet
    client.post(f"{url}/contrast", data={"pair": [json.dumps(["A", "B"])]})
    text = report_of(run)
    assert "Round 1: Finished" in text and "chosen after the overview: 1 of 3 pairs" in text
    assert "Tested at p &lt; 0.0167" in text
    screen = re.sub(r"<[^>]+>", "", page(client, url))
    sentence = report.CHOSEN_LEVEL_NOTE.format(total=3)
    assert " ".join(sentence.split()) in " ".join(screen.split())
    assert html_lib.escape(sentence) in text


@pytest.mark.parametrize("status, shown", [("queued", "had not finished"), ("running", "had not finished"),
                                           ("failed", "No result for this comparison: it can be chosen again.")])
def test_the_report_says_what_has_no_result(client, app, example, status, shown):
    url = upload(client, example)
    analyse(client, url)
    run = the_run(app, url)
    jobs.submit_round(run, [{"side_a": ["A"], "side_b": ["B"]}])
    info = rounds.read_round(run, 1)
    info.update(status=status, error={"message": "miMic stopped.", "fix": "Try again."} if status == "failed" else None)
    rounds._save_info(run, info)
    card = report_of(run).split('<article class="cmp">')[1]
    assert shown in card and "<img" not in card.split("</article>")[0]
    assert ("miMic stopped. Try again." in card) == (status == "failed")


def test_a_group_name_cannot_add_markup_to_the_report(client, app, example):
    counts, taxonomy, groups = example
    url = upload(client, example, groups.where(groups != "A", "<b>A</b>"))
    analyse(client, url, ["<b>A</b>"], ["B"])
    text = report_of(the_run(app, url))
    assert "<b>A</b> vs" not in text and "&lt;b&gt;A&lt;/b&gt; vs B" in text
