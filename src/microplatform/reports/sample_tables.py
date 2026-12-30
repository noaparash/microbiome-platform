"""The per-sample tables of the results ZIP: the numbers of the data overview, as tables to open.

They are computed once, with the run, from the same table and labels as the overview figures, and with the
same functions (``reports/overview.py``, ``reports/composition.py``, ``core/profiler.py``). Descriptive only.
``layout.py`` decides where each one goes in the ZIP.

    qc_per_sample                     reads, taxa and species found, and the quality flag of every sample
    alpha_diversity_per_sample        Shannon index and richness
    beta_bray_curtis_distances        the distances between samples that the PCoA uses
    beta_pcoa_coordinates             each sample on the first axes (up to ``PCOA_AXES``)
    beta_pcoa_explained_variance      the share of the variation each of those axes shows
    composition_<rank>_percent        each taxon's share of each sample, one table per rank (phylum to species)
"""

from __future__ import annotations

import pandas as pd

from microplatform.core.contract import LabelKind
from microplatform.core.profiler import low_samples, value_kind
from microplatform.reports import composition, overview
from microplatform.reports.composition import CompositionError

PCOA_AXES = 10  # coordinates of at most this many axes
NO_READS = "no reads"  # the flag of a sample with none
FEW_SAMPLES = (f"No distance or PCoA tables: fewer than {overview.MIN_ORDINATION} samples have any abundance.")
NEGATIVE_VALUES = ("No per-sample tables (quality checks, diversity, distances, composition): the table has "
                   "negative values (it is already log-transformed or z-scored), and they need abundances.")


def sample_tables(counts: pd.DataFrame, labels: pd.Series | None = None,
                  label_kind: LabelKind | None = None) -> tuple[dict[str, pd.DataFrame], str | None]:
    """The tables by name, from the user's own table (samples × taxa, columns named by lineage), and why some
    are missing (None if none are). As the overview: a table with negative values gets none; diversity,
    distances and composition leave out samples without any abundance."""
    if (counts.to_numpy() < 0).any():
        return {}, NEGATIVE_VALUES
    grouped = label_kind in overview.GROUPABLE and labels is not None
    groups = overview.sample_groups(counts.index, labels if grouped else None)
    with_reads = counts.loc[counts.sum(axis=1) > 0]
    tables = {"qc_per_sample": _quality(counts, groups)}
    note = None
    if len(with_reads):
        tables["alpha_diversity_per_sample"] = _alpha(with_reads, groups.loc[with_reads.index])
    if len(with_reads) >= overview.MIN_ORDINATION:
        tables.update(_beta(with_reads, groups.loc[with_reads.index]))
    else:
        note = FEW_SAMPLES
    tables.update(_composition(with_reads))
    return tables, note


def _quality(counts: pd.DataFrame, groups: pd.Series) -> pd.DataFrame:
    """One row per sample of the uploaded table, those with nothing in them included. Reads and the flag exist
    only for read counts (the rule of the reads-per-sample figure)."""
    table = pd.DataFrame({"sample": counts.index, "group": groups.to_numpy()})
    reads = pd.Series(pd.NA, index=counts.index, dtype="Int64")
    flags = pd.Series("", index=counts.index, dtype=object)
    if value_kind(counts) == "counts":
        reads = counts.sum(axis=1).round().astype("Int64")
        flags = low_samples(counts).flags.reindex(counts.index).fillna(NO_READS)
    table["reads"] = reads.array
    table["taxa_detected"] = (counts > 0).sum(axis=1).to_numpy()
    table["species_detected"] = _species_detected(counts).array
    table["flag"] = flags.to_numpy()
    return table


def _species_detected(counts: pd.DataFrame) -> pd.Series:
    """Named species above zero in each sample (empty if the table names no species)."""
    empty = pd.Series(pd.NA, index=counts.index, dtype="Int64")
    try:
        percent, info = composition.rank_percent(counts, "species")
    except CompositionError:  # no sample has any abundance
        return empty
    if not info["named_taxa"]:
        return empty
    found = (percent.drop(columns=[composition.not_named("species")]) > 0).sum(axis=1)
    return found.reindex(counts.index, fill_value=0).astype("Int64")


def _alpha(with_reads: pd.DataFrame, groups: pd.Series) -> pd.DataFrame:
    alpha = overview.alpha_diversity(with_reads)
    return pd.DataFrame({"sample": alpha.index, "group": groups.to_numpy(),
                         "shannon": alpha[overview.SHANNON].to_numpy(),
                         "richness": alpha[overview.RICHNESS].to_numpy()})


def _beta(with_reads: pd.DataFrame, groups: pd.Series) -> dict[str, pd.DataFrame]:
    distances = overview.bray_curtis_distances(with_reads)
    tables = {"beta_bray_curtis_distances": distances.rename_axis("sample").reset_index()}
    found = overview.bray_curtis_pcoa(with_reads, axes=PCOA_AXES)
    if found is None:  # the samples do not differ at all: there are no axes
        return tables
    coords, explained = found
    table = coords.rename_axis("sample").reset_index()
    table.insert(1, "group", groups.loc[coords.index].to_numpy())
    tables["beta_pcoa_coordinates"] = table
    tables["beta_pcoa_explained_variance"] = pd.DataFrame({"axis": coords.columns,
                                                           "share_of_variation": explained})
    return tables


def _composition(with_reads: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """One table per rank that has composition figures: every taxon found, and "Not named at <rank>" where the
    figures have it. The figures' own percentages and column order."""
    tables = {}
    try:
        percent, _ = composition.phylum_percent(with_reads)
        tables["phylum"] = composition.top_phyla(percent, percent.shape[1])
    except CompositionError:  # nothing at phylum level: no phylum figure either
        pass
    for rank in composition.FINE_RANKS:
        try:
            percent, info = composition.rank_percent(with_reads, rank)
        except CompositionError:
            break
        if info["named_taxa"]:
            tables[rank] = composition.top_taxa(percent, rank, percent.shape[1])
    return {f"composition_{rank}_percent": table.rename_axis("sample").reset_index()
            for rank, table in tables.items()}
