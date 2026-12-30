"""The per-sample tables of the results ZIP (reports/sample_tables.py): the same numbers as the figures."""

import io
import re
import shutil
import zipfile
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest
from scipy.spatial.distance import braycurtis

from microplatform import workflows
from microplatform.core.profiler import count_matrix
from microplatform.reports import bundle, composition, figures, overview, sample_tables as st
from microplatform.reports.layout import LEVELS, Layout

RANKS = ("phylum", *composition.FINE_RANKS)
NEW = {"0_tables/2_data_quality/qc_per_sample.csv",
       "0_tables/3_description/alpha_diversity_per_sample.csv",
       "0_tables/3_description/beta_bray_curtis_distances.csv",
       "0_tables/3_description/beta_pcoa_coordinates.csv",
       "0_tables/3_description/beta_pcoa_explained_variance.csv"}


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    root = tmp_path_factory.mktemp("sample_tables")
    run = workflows.start_example_run(root / "runs")
    workflows.run_goal(run, "preprocess", cache_dir=root / "cache")
    return run


def zipped(run) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(workflows.build_bundle(run))) as zf:
        return {i.filename: zf.read(i.filename) for i in zf.infolist()}


@pytest.fixture(scope="module")
def files(run):
    return zipped(run)


def table(files, path) -> pd.DataFrame:
    return pd.read_csv(io.BytesIO(files[path]), float_precision="round_trip", dtype={"sample": str})


def figure_data(run, name) -> pd.DataFrame:
    return pd.read_csv(run.figures_dir / f"{name}.csv", float_precision="round_trip", dtype={"sample": str})


def test_the_new_tables_are_in_the_zip_under_the_folders_of_their_pictures(run, files):
    assert NEW <= set(files)
    bars = [n for n in files if n.startswith("3_description/composition_bars/")]
    tables = [n for n in files if n.startswith("0_tables/3_description/composition_bars/")]
    assert bars and sorted(tables) == sorted(
        f"0_tables/{n.removesuffix('.png')}_percent.csv" for n in bars)
    assert "0_tables/3_description/composition_bars/1_phylum_percent.csv" in tables
    layout = Layout.build(run)
    for path in sorted(run.sample_tables_dir.iterdir()):  # delivered once, byte for byte
        assert files[layout.dest(path)] == path.read_bytes()


def test_the_website_lists_none_of_them_among_the_results(run):
    listed = {p.stem for p in run.tables_dir.glob("*.csv")} if run.tables_dir.exists() else set()
    assert not listed & {p.stem for p in run.sample_tables_dir.iterdir()}


def test_alpha_diversity_is_the_figures(run, files):
    alpha = table(files, "0_tables/3_description/alpha_diversity_per_sample.csv")
    assert list(alpha.columns) == ["sample", "group", "shannon", "richness"]
    drawn = figure_data(run, "alpha_diversity")
    for column, measure in (("shannon", overview.SHANNON), ("richness", overview.RICHNESS)):
        of_figure = drawn[drawn["measure"] == measure].set_index("sample")
        assert set(of_figure.index) == set(alpha["sample"])
        assert np.array_equal(alpha[column].round(6).to_numpy(), of_figure.loc[alpha["sample"], "value"].to_numpy())
        assert list(of_figure.loc[alpha["sample"], "group"]) == list(alpha["group"])


def test_distances_are_braycurtis_on_relative_abundance(run, files):
    distances = table(files, "0_tables/3_description/beta_bray_curtis_distances.csv").set_index("sample")
    assert list(distances.index) == list(distances.columns)
    values = distances.to_numpy()
    assert np.array_equal(values, values.T) and not np.diag(values).any()
    counts = count_matrix(run.counts())
    counts = counts.loc[distances.index]
    relative = counts.div(counts.sum(axis=1), axis=0).to_numpy()
    for i in range(0, len(counts), 7):
        for j in range(len(counts)):
            assert values[i, j] == pytest.approx(braycurtis(relative[i], relative[j]), abs=1e-12)


def test_pcoa_tables_start_with_the_two_axes_of_the_figure(run, files):
    coords = table(files, "0_tables/3_description/beta_pcoa_coordinates.csv")
    axes = [c for c in coords.columns if c.startswith("PCo")]
    assert list(coords.columns) == ["sample", "group", *axes] and axes == [f"PCo{i + 1}" for i in range(len(axes))]
    assert 2 <= len(axes) <= st.PCOA_AXES
    drawn = figure_data(run, "beta_pcoa").set_index("sample")
    for axis in ("PCo1", "PCo2"):
        assert np.array_equal(coords[axis].round(6).to_numpy(), drawn.loc[coords["sample"], axis].to_numpy())
    share = table(files, "0_tables/3_description/beta_pcoa_explained_variance.csv")
    assert list(share.columns) == ["axis", "share_of_variation"] and list(share["axis"]) == axes
    assert share["share_of_variation"].is_monotonic_decreasing and 0 < share["share_of_variation"].sum() <= 1 + 1e-9
    label = next(f for f in figures.load_manifest(run.figures_dir) if f.name == "beta_pcoa")
    assert label  # the figure exists; its axis titles carry the same two shares
    page = (run.figures_dir / "beta_pcoa.json").read_text(encoding="utf-8")
    for axis, value in zip(share["axis"][:2], share["share_of_variation"][:2]):
        assert f"{axis} ({value:.1%} of variation)" in page


def test_composition_is_the_figures_numbers_and_every_row_adds_up_to_100(run, files):
    for number, rank in enumerate(LEVELS[:len(RANKS)], 1):
        path = f"0_tables/3_description/composition_bars/{number}_{rank}_percent.csv"
        if path not in files:
            continue
        wide = table(files, path).set_index("sample")
        assert np.allclose(wide.sum(axis=1), 100, atol=1e-6), rank
        name = "composition_bars" + ("" if rank == "phylum" else f"_{rank}")
        drawn = figure_data(run, name)
        drawn = drawn[drawn["panel"] == "Samples"].pivot(index="sample", columns=rank, values="percent")
        assert sorted(drawn.columns) == sorted(wide.columns), rank
        assert np.allclose(drawn.loc[wide.index, wide.columns], wide.round(4), atol=1e-4), rank


def test_quality_checks_are_the_reads_and_the_flags_of_the_figure(run, files):
    qc = table(files, "0_tables/2_data_quality/qc_per_sample.csv")
    assert list(qc.columns) == ["sample", "group", "reads", "taxa_detected", "species_detected", "flag"]
    counts = count_matrix(run.counts())
    assert list(qc["sample"]) == list(counts.index)
    assert np.array_equal(qc["reads"], counts.sum(axis=1))
    assert np.array_equal(qc["taxa_detected"], (counts > 0).sum(axis=1))
    assert (qc["species_detected"] <= qc["taxa_detected"]).all()
    drawn = figure_data(run, "reads_vs_taxa").set_index("sample")
    of_qc = qc.set_index("sample").loc[drawn.index]
    assert list(of_qc["flag"]) == list(drawn["flag"])
    assert np.array_equal(of_qc["taxa_detected"], drawn["taxa"]) and np.array_equal(of_qc["reads"], drawn["reads"])


def test_the_readme_says_what_each_new_table_holds(files):
    text = files["README.txt"].decode()
    described = dict(re.findall(r"^ {2}(0_tables/\S+\.csv)\n {6}(\S.*)$", text, flags=re.M))
    assert sorted(described) == sorted(n for n in files if n.startswith("0_tables/"))
    assert bundle.UNKNOWN_TABLE not in described.values()
    for column in ("reads", "taxa_detected", "species_detected", "flag"):
        assert column in described["0_tables/2_data_quality/qc_per_sample.csv"]
    assert "in 9_more, next to its SVG" in text


# --- small tables: the rules one by one -------------------------------------------------

def lineage(species: str) -> str:
    return f"k__Bacteria;p__Firmicutes;c__Bacilli;o__Lactobacillales;f__F;g__G;s__{species}"


def small(values, columns=("a", "b")) -> pd.DataFrame:
    return pd.DataFrame(values, index=[f"s{i}" for i in range(len(values))], columns=[lineage(c) for c in columns],
                        dtype=float)


def test_a_sample_with_no_reads_is_listed_in_the_quality_table_only():
    tables, note = st.sample_tables(small([[5, 1], [2, 0], [0, 0], [3, 3]]))
    qc = tables["qc_per_sample"].set_index("sample")
    assert note is None and list(qc.index) == ["s0", "s1", "s2", "s3"]
    assert qc.loc["s2", ["reads", "taxa_detected", "species_detected", "flag"]].tolist() == [0, 0, 0, st.NO_READS]
    assert list(qc["group"]) == [overview.ALL_SAMPLES] * 4
    for name in ("alpha_diversity_per_sample", "beta_bray_curtis_distances", "beta_pcoa_coordinates",
                 "composition_species_percent"):
        assert "s2" not in set(tables[name]["sample"]), name


def test_relative_abundances_have_no_reads_and_no_flag():
    tables, _ = st.sample_tables(small([[0.5, 0.5], [0.25, 0.75], [1.0, 0.0]]))
    qc = tables["qc_per_sample"]
    assert qc["reads"].isna().all() and (qc["flag"] == "").all()
    assert list(qc["taxa_detected"]) == [2, 2, 1] == list(qc["species_detected"])
    assert np.allclose(tables["composition_species_percent"].set_index("sample").sum(axis=1), 100)


def test_groups_are_the_labels_and_a_number_that_is_not_a_group_is_not_one():
    counts = small([[5, 1], [2, 2], [1, 3]])
    labels = pd.Series(["x", "y"], index=["s0", "s1"])
    grouped, _ = st.sample_tables(counts, labels, "binary")
    assert list(grouped["qc_per_sample"]["group"]) == ["x", "y", overview.NO_LABEL]
    assert list(grouped["beta_pcoa_coordinates"]["group"]) == ["x", "y", overview.NO_LABEL]
    measured, _ = st.sample_tables(counts, pd.Series([1.5, 2.0, 3.0], index=counts.index), "continuous")
    assert list(measured["qc_per_sample"]["group"]) == [overview.ALL_SAMPLES] * 3


def test_a_table_that_names_no_species_has_an_empty_species_column_and_no_species_file():
    counts = pd.DataFrame([[5, 1], [2, 2], [1, 3]], index=list("abc"),
                          columns=["k__Bacteria;p__Firmicutes", "k__Bacteria;p__Bacteroidetes"])
    tables, _ = st.sample_tables(counts)
    assert tables["qc_per_sample"]["species_detected"].isna().all()
    assert "composition_phylum_percent" in tables and "composition_species_percent" not in tables


def test_fewer_than_three_samples_have_no_distance_or_pcoa_tables():
    tables, note = st.sample_tables(small([[5, 1], [2, 2], [0, 0]]))
    assert note == st.FEW_SAMPLES and not [n for n in tables if n.startswith("beta_")]
    assert "alpha_diversity_per_sample" in tables


def test_identical_samples_have_distances_and_no_axes():
    tables, _ = st.sample_tables(small([[1, 1], [2, 2], [3, 3]]))
    assert not tables["beta_bray_curtis_distances"].set_index("sample").to_numpy().any()
    assert "beta_pcoa_coordinates" not in tables and "beta_pcoa_explained_variance" not in tables


def test_a_table_with_negative_values_gets_none_of_them():
    assert st.sample_tables(small([[-1, 1], [2, 2], [1, 3]])) == ({}, st.NEGATIVE_VALUES)


# --- through a run ------------------------------------------------------------------------

def test_a_run_of_a_table_with_negative_values_says_why_it_has_none(tmp_path):
    taxa = 24
    rows = [f"s{i}," + ",".join(f"{((i * 5 + j * 3) % 11 - 5) / 7:.3f}" for j in range(taxa)) for i in range(8)]
    names = ",".join(f"k__Bacteria;p__P{j % 3};c__C{j % 4};o__O{j % 6};f__F{j % 8};g__G{j % 12};s__S{j}"
                     for j in range(taxa))  # a tree wide enough for GIMIC's images
    from microplatform.core.inputs import sort_uploads

    run = workflows.start_run(tmp_path / "runs", sort_uploads([("z.csv", f"ID,{names}\n".encode()
                                                              + "\n".join(rows).encode())]))
    workflows.set_preprocessing(run, "as_is")
    run.sample_tables_dir.mkdir()
    (run.sample_tables_dir / "qc_per_sample.csv").write_text("left over from an earlier attempt")
    workflows.describe(run)
    workflows.run_goal(run, "group", cache_dir=tmp_path / "cache")
    found = zipped(run)
    assert [n for n in found if n.startswith("0_tables/2_data_quality/") or "3_description" in n] == []
    assert "0_tables/processed_table.csv" in found
    assert st.NEGATIVE_VALUES in found["README.txt"].decode()


def test_a_run_made_before_these_tables_still_builds_its_zip(run, tmp_path):
    old = replace(run, path=shutil.copytree(run.path, tmp_path / run.id))
    shutil.rmtree(old.sample_tables_dir)
    found = zipped(old)
    assert "0_tables/processed_table.csv" in found and "report.html" in found
    assert not NEW & set(found)
