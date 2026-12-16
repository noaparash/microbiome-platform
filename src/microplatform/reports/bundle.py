"""'Download everything': one ZIP, ``report.html`` at the top (open it first) and everything else in ``data/``."""

from __future__ import annotations

import io
import json
import logging
import zipfile

from microplatform.references import get_tool
from microplatform.reports.figures import load_manifest
from microplatform.reports.report import build_report
from microplatform.runs import Run

log = logging.getLogger(__name__)

README = """Microbiome Platform results
===========================

Run ID:   {run_id}
Input:    {counts_name}
Created:  {created}
Analysis: {analysis}

{open_first}{findings}Contents of the data/ folder
---------------------------
1_result/                     the analysis result: the tool's findings
2_data_quality/               quality checks of the uploaded table (e.g. sequencing depth)
3_descriptive_overview/       what the data looks like (composition, diversity, sparsity): descriptive,
                              the same for every tool, NOT the analysis result. <name>_tests.csv: the
                              group tests shown on a figure, if any (alpha_diversity: Shapiro-Wilk,
                              t-test / Mann-Whitney / ANOVA / Kruskal-Wallis, FDR, Cohen's d;
                              beta_pcoa: PERMANOVA, eta squared, PERMDISP). Exploratory: not corrected
                              across the report, and not the analysis tool's findings
                              Every figure is <name>.png / .svg (SVG text stays editable), <name>.html
                              (interactive; opens offline in any browser) and <name>.csv (its exact data)
FIGURES.txt                   every figure's title, caption (how to read it) and method details
tables/processed_table.csv    {processed}
tables/<table>.csv            the analysis' result tables (e.g. significant taxa), if any
rounds/                       miMic with three or more groups: one folder per comparison round, with its
                              level and the reason (round.json, COMPARISONS.txt), trees and tables
inputs/                       the files you uploaded
run_info/record.json          preprocessing settings and version, to reproduce this run
run_info/analysis.json        the analysis tool's version, settings and findings, if any
run_info/README.txt           this file

Preprocessing settings
----------------------
{settings}

Please cite
-----------
{citations}
"""


# The figure folders inside the ZIP, in reading order: the result first, the descriptive overview last.
FIGURE_FOLDERS = {"findings": "1_result", "quality": "2_data_quality", "overview": "3_descriptive_overview"}


DATA = "data"  # everything but report.html lives here
REPORT_NOT_BUILT = "REPORT_NOT_BUILT.txt"

OPEN_FIRST = ("Open report.html (at the top of the download, outside data/) first: every figure with its caption, in one page\n"
              "that works offline.\n\n")


def figure_folder(section: str) -> str:
    """'data/1_result' etc.: where a figure of this section goes in the ZIP."""
    return f"{DATA}/{FIGURE_FOLDERS.get(section, '2_data_quality')}"


def build_bundle(run: Run) -> bytes:
    meta, record, engine = run.meta(), run.record() or {}, run.engine_record()
    settings = "\n".join(f"{k}: {v}" for k, v in (record.get("settings") or {}).items())
    if record.get("skipped"):
        settings = f"none: the uploaded table was used as it is. {record.get('why', '')}"
    processed = ("the table the analysis used: your upload, as it is (not preprocessed)" if record.get("skipped")
                 else "MIPMLP output: one row per sample, one column per feature")
    sections = {name: fig.section for fig in load_manifest(run.figures_dir) for name in fig.files.values()}
    findings = ""
    if engine and engine["summary"]:
        findings = "Findings\n--------\n" + "\n".join(f"- {line}" for line in engine["summary"]) + "\n\n"
    if engine and engine.get("notes"):
        findings += ("How to read these results\n-------------------------\n"
                     + "\n".join(f"- {line}" for line in engine["notes"]) + "\n\n")

    try:  # the report is a bonus: if it cannot be built, the results are still delivered
        report, open_first = build_report(run, DATA), OPEN_FIRST
    except Exception as error:
        log.exception("report.html could not be built for run %s; the ZIP is built without it", run.id)
        report, open_first = None, ""
        reason = f"{type(error).__name__}: {error}"

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if report is not None:
            zf.writestr("report.html", report)
        else:
            zf.writestr(REPORT_NOT_BUILT, (
                "The report (report.html) could not be built for this run.\n"
                "Your results are complete and unaffected: every figure, table and setting is in the data/ folder\n"
                f"(start with data/FIGURES.txt, which describes each figure).\nReason: {reason}\n"))
        zf.writestr(f"{DATA}/run_info/README.txt", README.format(
            run_id=run.id, counts_name=meta["counts_name"], created=meta["created"],
            analysis=engine["tool"] if engine else "preprocessing only",
            findings=findings, open_first=open_first, settings=settings or "(not run yet)", citations=_citations(engine, record),
            processed=processed,
        ))
        if record:
            zf.writestr(f"{DATA}/run_info/record.json", json.dumps(record, indent=2))
        if engine:
            zf.writestr(f"{DATA}/run_info/analysis.json", json.dumps(engine, indent=2, default=str))
        if run.processed_file.exists():
            zf.write(run.processed_file, f"{DATA}/tables/processed_table.csv")
        if run.tables_dir.exists():
            for path in sorted(run.tables_dir.glob("*.csv")):
                zf.write(path, f"{DATA}/tables/{path.name}")
        _add_rounds(zf, run, in_report=report is not None)
        zf.write(run.counts_file, f"{DATA}/inputs/counts.csv")
        if run.labels_file.exists():
            zf.write(run.labels_file, f"{DATA}/inputs/labels.csv")
        if run.metabolites_file.exists():
            zf.write(run.metabolites_file, f"{DATA}/inputs/metabolites.csv")
        if run.figures_dir.exists():
            zf.writestr(f"{DATA}/FIGURES.txt", figure_notes(run))
            for path in sorted(run.figures_dir.iterdir()):
                # JSON copies are only for the web page; the folders are the page's one-taxon views (on demand)
                if path.is_file() and path.suffix != ".json":
                    zf.write(path, f"{figure_folder(sections.get(path.name, 'quality'))}/{path.name}")
    return buffer.getvalue()


def _add_rounds(zf: zipfile.ZipFile, run: Run, in_report: bool = True) -> None:
    """The comparisons of an analysis with three or more groups: ``data/rounds/<n>/round.json`` and each
    comparison's folder (tables, figures, ``engine.json``), plus ``data/rounds/COMPARISONS.txt`` listing every
    comparison with its level and the reason for that level."""
    lines = []
    for entry in (run.engine_record() or {}).get("rounds", []):
        folder = run.rounds_dir / str(entry["round"])
        if not folder.is_dir():
            continue
        for path in sorted(folder.rglob("*")):
            # the JSON copies of figures are only for the web page; locks are not results
            web_only = path.suffix == ".json" and path.parent.name == "figures"
            if path.is_file() and not web_only and path.suffix not in (".lock", ".tmp", ".log"):
                zf.write(path, f"{DATA}/rounds/{path.relative_to(run.rounds_dir).as_posix()}")
        for index, pair in enumerate(entry["pairs"], 1):
            result = f"results in {index}/" if index in entry.get("completed", []) else "no result"
            lines.append(f"rounds/{entry['round']}/: {' + '.join(pair['side_a'])} vs {' + '.join(pair['side_b'])}, "
                         f"p < {entry['threshold']!r} ({entry['threshold_reason']}); "
                         f"round {entry['status']}, {result}")
    if lines:
        zf.writestr(f"{DATA}/rounds/COMPARISONS.txt",
                    "miMic on the chosen comparisons. Their full files are in the folders beside this file"
                    + ("; report.html shows\nthe main results of each." if in_report else ".")
                    + "\n\n" + "\n".join(lines) + "\n")


def figure_notes(run: Run) -> str:
    """Every figure in reading order: where it is in the ZIP, its title, caption and method details."""
    figures = sorted(load_manifest(run.figures_dir), key=lambda f: list(FIGURE_FOLDERS).index(f.section)
                     if f.section in FIGURE_FOLDERS else 1)
    blocks = []
    for fig in figures:
        lines = [f"{figure_folder(fig.section)}/{fig.name}.*", f"  {fig.title}", f"  {fig.caption}"]
        if fig.details:
            lines.append(f"  Method details: {fig.details}")
        blocks.append("\n".join(lines))
    return "Figures\n=======\n\n" + "\n\n".join(blocks) + "\n"


def _citations(engine: dict | None, record: dict | None = None) -> str:
    """Every tool used in the run (MIPMLP unless the uploaded table was used as it is)."""
    mipmlp = [] if (record or {}).get("skipped") else ["MIPMLP"]
    used = mipmlp + ([engine["tool"]] if engine and engine["tool"] != "MIPMLP" else [])
    return "\n".join(f"{name}: {get_tool(name).paper.citation}" for name in used)
