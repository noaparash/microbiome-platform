"""Where every file of a run goes in the results ZIP (and nothing else about the ZIP).

The ZIP has, at its top, only ``report.html``, ``README.txt`` and the folders ``0_tables``, ``1_results``,
``2_data_quality``, ``3_description`` and ``9_more``. ``0_tables`` holds the tables a reader opens: the
processed table, and, under the same folder names as the pictures, the tool's tables and the group tests of
a figure. The three picture folders hold one PNG per figure; everything else (SVG, the interactive HTML, the
CSV behind each figure, the inputs and the technical records) is in ``9_more``, in the same order, under
the same names.

Figures that exist at several taxonomy levels get a folder of their own, numbered in the order of the
tree: ``1_phylum`` … ``6_species``, ``7_leaves``. Each comparison of an analysis with three or more groups
gets a folder with a readable name (``2_A_vs_C_after_overview``) and a short ``comparison.txt``.

``Layout.build(run)`` lists every file with its place; ``bundle`` writes them. The website keeps its own
files as they are: nothing here changes a run folder.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, replace
from pathlib import Path

import pandas as pd

from microplatform.engines.mimic import TREE_NAME
from microplatform.reports.figures import ExportedFigure, load_manifest
from microplatform.runs import Run

MAIN = {"findings": "1_results", "quality": "2_data_quality", "overview": "3_description"}
TABLES = "0_tables"  # a table sits at the path of its picture folder, under this one
MORE = "9_more"
COMPARISONS = "comparisons"
PLOTLY_FILE = f"{MORE}/plotly.min.js"
POOLED_FOLDER = "all_samples"  # inside a picture folder: the figures drawn for all samples together
LEVELS = ("phylum", "class", "order", "family", "genus", "species", "leaves")  # the tree's order, 1 … 7
FAMILY_NAMES = {"mimic_overview": "pairs_overview"}  # one name for the pair chart, not "overview" twice

# The tables that go to 0_tables are the ones a reader opens; these are for the reproduction only.
MORE_TABLES = {"apriori_test", "latent_representation"}
# The overview tables of three or more groups sit beside the pair chart, under plain names.
PAIR_TABLES = {"overview_counts": "counts_per_pair", "overview_pairs": "taxa_per_pair", "overview_nodes": "kruskal_wallis"}
FIGURE_FORMATS = {"png", "svg", "html", "csv", "tests", "original_png", "original_svg"}  # keys of ExportedFigure.files

# The folder of each per-sample table (reports/sample_tables.py), as its pictures' folder.
SAMPLE_TABLES = {"qc_per_sample": "quality", "alpha_diversity_per_sample": "overview",
                 "beta_bray_curtis_distances": "overview", "beta_pcoa_coordinates": "overview",
                 "beta_pcoa_explained_variance": "overview"}
_RANK_TABLE = re.compile(rf"^composition_({'|'.join(LEVELS)})_percent$")

_LEVEL_SUFFIX = re.compile(rf"^(.+)_({'|'.join(LEVELS)})$")


@dataclass(frozen=True)
class Item:
    """One file of the ZIP: copied from ``source``, or written from ``text``. ``interactive``: a plotly page."""

    dest: str
    source: Path | None = None
    text: str | None = None
    interactive: bool = False


@dataclass
class Layout:
    items: list[Item] = field(default_factory=list)
    comparison_folders: dict[tuple[int, int], str] = field(default_factory=dict)  # (round, pair) → folder
    by_source: dict[Path, str] = field(default_factory=dict)

    def add(self, dest: str, source: Path | None = None, text: str | None = None, interactive: bool = False) -> None:
        assert not any(i.dest == dest for i in self.items), f"two files for {dest}"
        self.items.append(Item(dest, source, text, interactive))
        if source is not None:
            self.by_source[Path(source)] = dest

    def dest(self, source: Path) -> str | None:
        """Where a run file is in the ZIP (None if it is not delivered)."""
        return self.by_source.get(Path(source))

    def comparison_dir(self, number: int, index: int) -> str:
        return self.comparison_folders.get((number, index), f"{MAIN['findings']}/{COMPARISONS}/{number}_{index}")

    def more(self, dest: str) -> str:
        return f"{MORE}/{dest}"

    def tables(self, dest: str) -> str:
        return f"{TABLES}/{dest}"

    @property
    def folders(self) -> set[str]:
        """Every folder that holds a file, from the top down."""
        out = set()
        for item in self.items:
            parts = item.dest.split("/")[:-1]
            out.update("/".join(parts[:n]) for n in range(1, len(parts) + 1))
        return out

    # --- building ------------------------------------------------------------------------------------

    @classmethod
    def build(cls, run: Run) -> "Layout":
        layout = cls()
        engine = run.engine_record()
        _figures(layout, run)
        _tables(layout, run)
        _sample_tables(layout, run)
        _rounds(layout, run, engine)
        for source, dest in ((run.counts_file, "inputs/counts.csv"), (run.labels_file, "inputs/labels.csv"),
                             (run.metabolites_file, "inputs/metabolites.csv"),
                             (run.record_file, "run_info/record.json"), (run.engine_file, "run_info/analysis.json")):
            if source.exists():
                layout.add(layout.more(dest), source)
        return layout


# --- names -----------------------------------------------------------------------------------------------

def slug(text: str, limit: int = 24) -> str:
    """A name that is safe in a file name on every system, and still readable (letters of any language)."""
    cleaned = re.sub(r"[^\w.+-]+", "_", str(text), flags=re.UNICODE).strip("_.")
    return (cleaned[:limit].strip("_.") or "group")


def side_name(names) -> str:
    return "+".join(slug(n) for n in names)


def family(fig: ExportedFigure) -> tuple[str, str] | None:
    """('composition_bars', 'class') for a figure drawn at several levels, else None."""
    if fig.level:
        base = fig.name[: -len(fig.level) - 1] if fig.name.endswith(f"_{fig.level}") else fig.name
        return base, fig.level
    found = _LEVEL_SUFFIX.match(fig.name)
    return (found.group(1), found.group(2)) if found else None


def _stem(fig: ExportedFigure) -> tuple[str, str]:
    """(sub-folder, file stem) of a figure inside its section folder. A figure drawn for all samples together
    (``view``) goes in ``all_samples/``, named as its split twin."""
    if fig.view:
        sub, stem = _stem(replace(fig, name=fig.name[: -len(fig.view) - 1], view=""))
        return POOLED_FOLDER, f"{sub}_{stem}" if sub else stem  # one flat folder: composition_pie_1_phylum.png
    leveled = family(fig)
    if leveled and leveled[1] in LEVELS:
        base, level = leveled
        return FAMILY_NAMES.get(base, base), f"{LEVELS.index(level) + 1}_{level}"
    return "", fig.name


def _place_figure(layout: Layout, run: Run, fig: ExportedFigure, folder: str, figures_dir: Path, stem: str) -> None:
    """The PNG in ``folder``, the group tests under the same path in 0_tables, and every other format under the
    same path in 9_more."""
    for fmt, name in fig.files.items():
        source = figures_dir / name
        if not source.is_file():
            continue
        if fmt == "png":
            layout.add(f"{folder}/{stem}.png", source)
        elif fmt == "tests":
            layout.add(layout.tables(f"{folder}/{stem}_tests.csv"), source)
        elif fmt in ("svg", "csv", "html"):
            layout.add(layout.more(f"{folder}/{stem}.{fmt}"), source, interactive=fmt == "html" and not fig.rendered)
        elif fmt in ("original_png", "original_svg"):
            layout.add(layout.more(f"{folder}/{stem}_original.{fmt[9:]}"), source)


def _figures(layout: Layout, run: Run) -> None:
    claimed = set()
    for fig in load_manifest(run.figures_dir):
        sub, stem = _stem(fig)
        folder = "/".join(p for p in (MAIN.get(fig.section, MAIN["quality"]), sub) if p)
        _place_figure(layout, run, fig, folder, run.figures_dir, stem)
        claimed.update(run.figures_dir / n for n in fig.files.values())
    # a file of the figures folder that no manifest entry names is kept, not lost (the web copies are not results)
    if run.figures_dir.exists():
        for path in sorted(run.figures_dir.iterdir()):
            if path.is_file() and path.suffix != ".json" and path not in claimed:
                layout.add(layout.more(f"other_figure_files/{path.name}"), path)


def _tables(layout: Layout, run: Run) -> None:
    if run.processed_file.exists():
        layout.add(layout.tables("processed_table.csv"), run.processed_file)
    if run.tables_dir.exists():
        for path in sorted(run.tables_dir.glob("*.csv")):
            name = path.stem
            if name in PAIR_TABLES:
                layout.add(layout.tables(f"{MAIN['findings']}/pairs_overview/{PAIR_TABLES[name]}.csv"), path)
            elif name in MORE_TABLES:
                layout.add(layout.more(f"{MAIN['findings']}/{name}.csv"), path)
            else:
                layout.add(layout.tables(f"{MAIN['findings']}/{name}.csv"), path)


def _sample_tables(layout: Layout, run: Run) -> None:
    """The per-sample tables, in 0_tables under their pictures' folders; the composition tables carry the
    number and rank of their composition_bars picture. A run made before they existed has none."""
    if not run.sample_tables_dir.exists():
        return
    for path in sorted(p for p in run.sample_tables_dir.iterdir() if p.is_file()):
        rank = _RANK_TABLE.match(path.stem)
        if path.stem in SAMPLE_TABLES:
            layout.add(layout.tables(f"{MAIN[SAMPLE_TABLES[path.stem]]}/{path.stem}.csv"), path)
        elif rank:
            number = LEVELS.index(rank[1]) + 1
            layout.add(layout.tables(f"{MAIN['overview']}/composition_bars/{number}_{rank[1]}_percent.csv"), path)
        else:
            layout.add(layout.more(f"other_sample_tables/{path.name}"), path)


def _rounds(layout: Layout, run: Run, engine: dict | None) -> None:
    """Each comparison in a folder of its own, named for what it compares, in the order it was made."""
    entries = {e["round"]: e for e in (engine or {}).get("rounds", [])}
    sequence = 0
    names: dict[tuple[int, int], str] = {}
    for number in sorted(entries):
        entry = entries[number]
        for index, pair in enumerate(entry["pairs"], 1):
            sequence += 1
            kind = "planned" if entry["kind"] == "planned" else "after_overview"
            names[(number, index)] = (f"{sequence}_{side_name(pair['side_a'])}_vs_{side_name(pair['side_b'])}_{kind}")
    layout.comparison_folders = {k: f"{MAIN['findings']}/{COMPARISONS}/{v}" for k, v in names.items()}
    if not run.rounds_dir.exists():
        return
    for path in sorted(run.rounds_dir.rglob("*")):
        if not path.is_file() or path.suffix in (".lock", ".tmp", ".log"):
            continue
        relative = path.relative_to(run.rounds_dir).parts
        if len(relative) == 2 and relative[1] == "round.json" and relative[0].isdigit():
            layout.add(layout.more(f"{MAIN['findings']}/{COMPARISONS}/round_{relative[0]}.json"), path)
            continue
        if not (len(relative) > 2 and relative[0].isdigit() and relative[1].isdigit()):
            continue  # not a comparison's file
        number, index = int(relative[0]), int(relative[1])
        folder = layout.comparison_dir(number, index)
        rest = relative[2:]
        if rest == ("engine.json",):
            layout.add(layout.more(f"{folder}/engine.json"), path)
        elif rest[0] == "tables":
            name = path.stem
            place = layout.more if name in MORE_TABLES else layout.tables
            where = place(f"{folder}/{path.name}")
            layout.add(where, path)
        elif rest[0] == "figures" and path.suffix != ".json":
            continue  # placed from the manifest below
    for (number, index), folder in layout.comparison_folders.items():
        figures_dir = run.rounds_dir / str(number) / str(index) / "figures"
        for fig in load_manifest(figures_dir):
            _place_figure(layout, run, fig, folder, figures_dir, fig.name)
        if figures_dir.exists():
            for path in sorted(figures_dir.iterdir()):
                if path.is_file() and path.suffix != ".json" and layout.dest(path) is None:
                    layout.add(layout.more(f"{folder}/other_figure_files/{path.name}"), path)
        layout.add(f"{folder}/comparison.txt", text=comparison_text(run, entries[number], index, folder))


# --- comparison.txt --------------------------------------------------------------------------------------

def gate_line(run: Run, number: int, index: int, saved: dict | None) -> str:
    """miMic's a-priori test (its gate) for one comparison: where it passed, or that only the leaf test ran."""
    path = run.rounds_dir / str(number) / str(index) / "tables" / "apriori_test.csv"
    if not path.exists():
        return "A-priori test (miMic's gate): no result."
    table = pd.read_csv(path)
    passed = [str(v).lower() for v in table.loc[table["significant"].astype(bool), "level"]]
    start = str(((saved or {}).get("record") or {}).get("post_hoc_start", ""))
    if not passed:
        return ("A-priori test (miMic's gate): did not pass at any taxonomic level, so miMic's tree test did not "
                "run. Only the leaf test ran.")
    where = ", ".join(passed)
    if start in ("noAnova", "nosignificant"):
        return (f"A-priori test (miMic's gate): passed at {where}, but miMic's tree test then found no significant "
                "taxa. Only the leaf test found taxa.")
    return f"A-priori test (miMic's gate): passed at {where}; miMic's tree test then ran."


def comparison_text(run: Run, entry: dict, index: int, folder: str) -> str:
    pair = entry["pairs"][index - 1]
    a, b = " + ".join(pair["side_a"]), " + ".join(pair["side_b"])
    when = ("the comparison planned before the overview was shown" if entry["kind"] == "planned"
            else "chosen after the overview was shown")
    lines = [f"{a} vs {b}", "=" * len(f"{a} vs {b}"), "",
             f"Comparison: {when} (round {entry['round']}).",
             f"Threshold: p < {entry['threshold']:.3g}.", f"Why this threshold: {entry['threshold_reason']}",
             f"Round status: {entry['status']}."]
    base = run.rounds_dir / str(entry["round"]) / str(index)
    saved = None
    if index in entry.get("completed", []) and (base / "engine.json").exists():
        saved = json.loads((base / "engine.json").read_text(encoding="utf-8"))
    if saved is None:
        lines += ["", "No result for this comparison (it had not finished, or it failed)."]
        return "\n".join(lines) + "\n"
    lines += ["", gate_line(run, entry["round"], index, saved)]
    counts = []
    for name, label in (("significant_taxa", "Taxa found by miMic's tree test"),
                        ("leaf_test_only", "Taxa found by the leaf test only (not miMic's result)")):
        path = base / "tables" / f"{name}.csv"
        if path.exists():
            table = pd.read_csv(path)
            detail = ""
            if "direction" in table.columns and len(table):
                detail = " (" + ", ".join(f"{k}: {v}" for k, v in table["direction"].value_counts().items()) + ")"
            counts.append(f"{label}: {len(table):,}{detail}")
    lines += counts + ["", "What miMic found:"] + [f"- {s}" for s in saved["summary"]]
    if saved.get("notes"):
        lines += ["", "How to read it:"] + [f"- {s}" for s in saved["notes"]]
    failure = (saved.get("record") or {}).get("plot_failure") or {}
    here = "The pictures are" if TREE_NAME in failure.get("not_drawn", ()) else "The tree and the other pictures are"
    lines += ["", f"{here} in this folder; the tables are in {TABLES}/{folder}/; the SVG, the interactive pages, "
              f"the data behind each figure and the technical files are in {MORE}/{folder}/."]
    return "\n".join(lines) + "\n"
