"""MetaPhlAn 4 output (shotgun) as an upload (core/metaphlan.py): species kept, % or read counts."""

import io
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from microplatform import workflows
from microplatform.core import metaphlan
from microplatform.core.inputs import InputError, sort_uploads
from microplatform.core.profiler import count_matrix, profile_counts
from microplatform.examples import EXAMPLE_COUNTS
from microplatform.web import create_app

REAL = Path(__file__).parents[1] / "docs" / "yamas_examples" / "ERP020710_Pregnant_SG.csv"
DB = "#mpa_vJun23_CHOCOPhlAnSGB_202307"
SPECIES = {  # lineage (MetaPhlAn's '|' form) -> per-sample abundance in %, three samples
    "k__Bacteria|p__Firmicutes|c__Clostridia|o__Eubacteriales|f__Lachnospiraceae|g__Blautia|s__Blautia_obeum":
        [60.0, 10.5, 0.0],
    "k__Bacteria|p__Bacteroidota|c__Bacteroidia|o__Bacteroidales|f__Bacteroidaceae|g__Bacteroides|s__Bacteroides_uniformis":
        [39.95, 89.5, 99.0],
    "k__Archaea|p__Euryarchaeota|c__Methanobacteria|o__Methanobacteriales|f__Methanobacteriaceae|g__Methanobrevibacter|s__Methanobrevibacter_smithii":
        [0.05, 0.0, 1.0],
}
SAMPLES = ["S1", "S2", "S3"]


def _all_ranks(species: dict[str, list[float]]) -> dict[str, list[float]]:
    """Every rank, as MetaPhlAn writes it: each parent clade is the sum of its children, plus one SGB per species."""
    out: dict[str, np.ndarray] = {}
    for lineage, values in species.items():
        ranks = lineage.split("|")
        for depth in range(1, len(ranks) + 1):
            clade = "|".join(ranks[:depth])
            out[clade] = out.get(clade, 0) + np.array(values, dtype=float)
        out[lineage + "|t__SGB" + str(len(lineage))] = np.array(values, dtype=float)
    return {k: list(v) for k, v in out.items()}


def merged_table(species=SPECIES, samples=SAMPLES) -> bytes:
    """merge_metaphlan_tables.py output: clades as rows, one tab-separated column per sample."""
    rows = [DB, "clade_name\tclade_taxid\t" + "\t".join(samples)]
    rows += [f"{c}\t123|456\t" + "\t".join(f"{v:g}" for v in vals) for c, vals in _all_ranks(species).items()]
    return ("\n".join(rows) + "\n").encode()


def samples_as_rows(species=SPECIES, samples=SAMPLES) -> bytes:
    """The layout of the lab's ERP020710 file: samples as rows, comma-separated, ranks separated by ','."""
    clades = _all_ranks(species)
    table = pd.DataFrame({c.replace("|", ","): v for c, v in clades.items()}, index=pd.Index(samples, name="clade_name"))
    return (DB + "\n" + table.to_csv()).encode()


def read_stats_profile(reads: dict[str, int], sample: str = "patient7") -> bytes:
    """One sample's profile from ``metaphlan -t rel_ab_w_read_stats``."""
    total = sum(reads.values())
    rows = [DB, "#/usr/bin/metaphlan sample.fastq -t rel_ab_w_read_stats", f"#SampleID\t{sample}",
            "#estimated_reads_mapped_to_known_clades:" + str(total),
            "#clade_name\tclade_taxid\trelative_abundance\tcoverage\testimated_number_of_reads_from_the_clade"]
    for clade, n in _all_ranks({k: [v] for k, v in reads.items()}).items():
        rows.append(f"{clade}\t1|2\t{100 * n[0] / total:.5f}\t0.5\t{int(n[0])}")
    return ("\n".join(rows) + "\n").encode()


def _counts(name: str, content: bytes):
    inputs = sort_uploads([(name, content)])
    return inputs, count_matrix(inputs.counts)


@pytest.mark.parametrize("make", [merged_table, samples_as_rows], ids=["clades-as-rows", "samples-as-rows"])
def test_only_the_species_are_kept_in_either_orientation(make):
    inputs, counts = _counts("profile.csv", make())
    assert inputs.counts_layout == "metaphlan"
    assert list(counts.index) == SAMPLES
    assert counts.shape == (3, 3)  # three species, not the 8 ranks + SGB rows
    assert all(c.startswith("k__") and ";s__" in c for c in counts.columns)  # standard form, '|' and ',' alike
    np.testing.assert_allclose(counts.sum(axis=1), 100)  # nothing counted twice
    assert inputs.counts_details["values"] == "relative"
    assert inputs.counts_details["species"] == 3


def test_relative_abundance_is_passed_on_as_it_is_and_the_limitation_is_measured():
    inputs, counts = _counts("profile.tsv", merged_table())
    blautia = next(c for c in counts.columns if "Blautia" in c)
    assert counts.loc["S2", blautia] == 10.5
    assert profile_counts(inputs.counts).value_kind == "relative"
    present = np.array([v for vals in SPECIES.values() for v in vals if v > 0])
    assert inputs.counts_details["below_low_percent"] == round((present < 0.1).mean() * 100, 1)


def test_read_counts_are_accepted_and_the_switch_can_still_turn_them_off(monkeypatch):
    assert metaphlan.COUNTS_VALIDATED is True  # confirmed on a real counts file (the tests below)
    reads = dict(zip(SPECIES, [1200, 800, 0]))
    assert sort_uploads([("sample.txt", read_stats_profile(reads))]).counts_details["values"] == "counts"
    monkeypatch.setattr(metaphlan, "COUNTS_VALIDATED", False)
    with pytest.raises(InputError, match="not yet confirmed"):
        sort_uploads([("sample.txt", read_stats_profile(reads))])


def test_read_counts_are_kept_as_counts():
    reads = {"S1": [6000, 105, 0], "S2": [3995, 895, 990], "S3": [5, 0, 10]}
    species = {lin: [reads[s][i] for s in SAMPLES] for i, lin in enumerate(SPECIES)}
    inputs, counts = _counts("reads.tsv", merged_table(species))
    assert inputs.counts_details["values"] == "counts"
    assert (counts.dtypes == "int64").all()
    assert counts.loc["S1"].tolist() == [6000, 105, 0]
    profile = profile_counts(inputs.counts)
    assert profile.value_kind == "counts" and profile.median_reads > 0  # the depth checks apply


def test_a_read_stats_profile_uses_its_estimated_reads():
    reads = dict(zip(SPECIES, [1200, 800, 0]))
    inputs, counts = _counts("sample.txt", read_stats_profile(reads))
    assert inputs.counts_details["values"] == "counts"
    assert list(counts.index) == ["patient7"]  # from MetaPhlAn's #SampleID line
    assert sorted(counts.loc["patient7"].tolist()) == [0, 800, 1200]


def test_unclassified_is_left_out_and_its_share_reported():
    content = merged_table().decode() + "UNCLASSIFIED\t-1\t20\t0\t50\n"
    inputs, counts = _counts("profile.tsv", content.encode())
    assert not any("UNCLASSIFIED" in c for c in counts.columns)
    assert inputs.counts_details["unclassified_percent"] > 0


@pytest.mark.parametrize("content, message", [
    (f"{DB}\nclade_name\tS1\nk__Bacteria\t100\nk__Bacteria|p__Firmicutes\t100\n", "no species-level"),
    (f"{DB}\nclade_name\tS1\tS2\nk__Bacteria|p__F|c__C|o__O|f__F|g__G|s__G_x\tabc\t1\n", "not numbers"),
    (f"{DB}\nclade_name\tS1\tS1\nk__Bacteria|p__F|c__C|o__O|f__F|g__G|s__G_x\t1\t1\n", "more than once"),
])
def test_problems_are_explained(content, message):
    with pytest.raises(InputError, match=message):
        sort_uploads([("profile.tsv", content.encode())])


def test_an_ordinary_counts_table_is_not_taken_for_metaphlan():
    assert not metaphlan.is_metaphlan(EXAMPLE_COUNTS.read_bytes())
    assert sort_uploads([(EXAMPLE_COUNTS.name, EXAMPLE_COUNTS.read_bytes())]).counts_layout == "row"


def test_the_data_check_says_how_it_was_read_and_states_the_limitation(tmp_path):
    client = create_app({"TESTING": True, "JOBS": "inline", "RUNS_DIR": tmp_path / "runs",
                         "CACHE_DIR": tmp_path / "cache"}).test_client()
    data = {"files": [(io.BytesIO(samples_as_rows()), "profile.csv")]}
    response = client.post("/upload", data=data, content_type="multipart/form-data", follow_redirects=True)
    page = response.get_data(as_text=True)
    assert response.status_code == 200
    assert "Read as MetaPhlAn output (mpa_vJun23_CHOCOPhlAnSGB_202307)" in page and "3 species are kept" in page
    assert "relative abundances (%), not read counts" in page and "rel_ab_w_read_stats" in page


def test_a_whole_analysis_runs_on_metaphlan_output(tmp_path):
    run = workflows.start_run(tmp_path / "runs", sort_uploads([("profile.tsv", merged_table())]))
    workflows.run_goal(run, "preprocess", tmp_path / "cache")
    assert run.meta()["status"] == "done" and run.meta()["counts_layout"] == "metaphlan"
    assert (run.path / "processed.csv").exists()


# A real MetaPhlAn read-count file: a public sample (ERR5532537, American Gut Project), run on peptibase9 with
# `metaphlan -t rel_ab_w_read_stats`; see tests/data/metaphlan_counts/README.md. Its reads_summary.csv holds
# the reads processed (1,324,736) and the estimated reads mapped to known clades (816,172).
REAL_COUNTS = Path(__file__).parent / "data" / "metaphlan_counts"
PERCENT_FILE = "ERR5532537_final.txt"
COUNT_FILES = ["ERR5532537_final_counts.txt", "ERR5532537_readstats.txt"]


def _real(name: str) -> bytes:
    return (REAL_COUNTS / name).read_bytes()


def _transposed(content: bytes) -> bytes:
    """The same file with the sample as a row and the clades as columns (the layout of a transposed merged table)."""
    lines = content.decode().splitlines()
    header = next(i for i, ln in enumerate(lines) if ln.startswith("clade_name"))
    rows = [ln.split("\t") for ln in lines[header + 1:] if ln.strip()]
    sample = lines[header].split("\t")[1]
    return "\n".join([lines[0], "clade_name\t" + "\t".join(r[0] for r in rows),
                      sample + "\t" + "\t".join(r[1] for r in rows)]).encode() + b"\n"


@pytest.fixture(scope="module")
def real_percent():
    inputs, counts = _counts(PERCENT_FILE, _real(PERCENT_FILE))
    assert inputs.counts_details["values"] == "relative"
    return counts


@pytest.mark.parametrize("name, make", [
    ("ERR5532537_final_counts.txt", lambda b: b),                   # clades as rows (merged-table form)
    ("ERR5532537_readstats.txt", lambda b: b),                      # one sample's profile with read stats
    ("ERR5532537_final_counts.txt", _transposed),                   # the same table, samples as rows
], ids=["clades-as-rows", "profile-with-read-stats", "samples-as-rows"])
def test_the_real_counts_file_is_read_as_counts(name, make, real_percent):
    inputs, counts = _counts(name, make(_real(name)))
    reads = pd.read_csv(REAL_COUNTS / "ERR5532537_reads_summary.csv").iloc[0]
    assert inputs.counts_layout == "metaphlan" and inputs.counts_details["values"] == "counts"
    assert counts.shape == (1, 61) and (counts.dtypes == "int64").all()  # whole numbers, one sample
    assert set(counts.columns) == set(real_percent.columns)  # the species of the percentage table of the same sample
    total = int(counts.iloc[0].sum())
    assert total == reads.estimated_reads_mapped_to_known_clades == 816172
    assert total <= reads.reads_processed
    assert profile_counts(inputs.counts).value_kind == "counts"


def test_the_real_counts_agree_with_the_percentages_up_to_genome_length(real_percent):
    """Each species' share of the counts is not its percentage (MetaPhlAn corrects for genome length), but it is close."""
    _, counts = _counts(COUNT_FILES[0], _real(COUNT_FILES[0]))
    share = counts.iloc[0] / counts.iloc[0].sum() * 100
    percent = real_percent.iloc[0].reindex(share.index)
    assert share.corr(percent, method="spearman") > 0.95


def test_the_three_forms_of_the_real_counts_give_the_same_numbers():
    tables = [_counts(n, _real(n))[1].iloc[0] for n in COUNT_FILES]
    tables.append(_counts("ERR5532537_final_counts.txt", _transposed(_real(COUNT_FILES[0])))[1].iloc[0])
    assert all(t.reindex(tables[0].index).equals(tables[0]) for t in tables)


def test_the_data_check_page_reads_the_real_counts_file_as_counts(tmp_path):
    client = create_app({"TESTING": True, "JOBS": "inline", "RUNS_DIR": tmp_path / "runs",
                         "CACHE_DIR": tmp_path / "cache"}).test_client()
    data = {"files": [(io.BytesIO(_real(COUNT_FILES[0])), COUNT_FILES[0])]}
    page = client.post("/upload", data=data, content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)
    assert "61 species are kept" in page and "MetaPhlAn's estimated read counts, kept as they are" in page
    assert "not read counts" not in page  # the note for percentages (which suggests uploading counts) is not shown


def test_the_percentage_note_points_to_read_counts_which_are_now_accepted(tmp_path):
    """The note shown for a percentage file suggests uploading read counts: that is true only while they are accepted."""
    client = create_app({"TESTING": True, "JOBS": "inline", "RUNS_DIR": tmp_path / "runs",
                         "CACHE_DIR": tmp_path / "cache"}).test_client()
    data = {"files": [(io.BytesIO(_real(PERCENT_FILE)), PERCENT_FILE)]}
    page = client.post("/upload", data=data, content_type="multipart/form-data", follow_redirects=True).get_data(as_text=True)
    assert "upload MetaPhlAn's read-count output instead" in page and metaphlan.COUNTS_VALIDATED is True


@pytest.mark.skipif(not REAL.exists(), reason="the lab's real MetaPhlAn file is not in this checkout")
def test_the_labs_real_file():
    inputs, counts = _counts(REAL.name, REAL.read_bytes())
    assert counts.shape == (54, 1268)
    assert inputs.counts_details["values"] == "relative"
    np.testing.assert_allclose(counts.sum(axis=1), 100, atol=0.01)


def test_a_whole_analysis_runs_on_metaphlan_read_counts(tmp_path):
    reads = {"S1": [6000, 105, 0], "S2": [3995, 895, 990], "S3": [5, 0, 10]}
    species = {lin: [reads[s][i] for s in SAMPLES] for i, lin in enumerate(SPECIES)}
    run = workflows.start_run(tmp_path / "runs", sort_uploads([("reads.tsv", merged_table(species))]))
    workflows.run_goal(run, "preprocess", tmp_path / "cache")
    assert run.meta()["status"] == "done" and run.meta()["counts_details"]["values"] == "counts"
    assert (run.path / "processed.csv").exists()
