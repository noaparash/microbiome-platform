"""'Download everything': one ZIP. Open ``report.html`` first, then ``README.txt``.

The top level holds only those two files and the folders ``1_results``, ``2_data_quality``,
``3_description`` and ``9_more`` (``layout.py`` decides where each file goes). The main folders hold one PNG
per figure and the main tables; the SVG, the interactive pages, the CSV behind each figure and the technical
files are in ``9_more``, in the same order. One copy of plotly serves every interactive page.
"""

from __future__ import annotations

import io
import logging
import os
import re
import zipfile

from plotly.offline import get_plotlyjs

from microplatform.references import get_tool
from microplatform.reports.figures import load_manifest
from microplatform.reports.layout import COMPARISONS, MAIN, MORE, PLOTLY_FILE, Layout
from microplatform.reports.report import build_report
from microplatform.runs import Run

log = logging.getLogger(__name__)

PLOTLY_JS = get_plotlyjs()
PLOTLY_VERSION = (re.search(r"plotly\.js v([\d.]+)", PLOTLY_JS[:400]) or [None, "latest"])[1]
PLOTLY_CDN = f"https://cdn.plot.ly/plotly-{PLOTLY_VERSION}.min.js"  # the same version, only if the shared copy is missing

README = """Microbiome Platform results
===========================

Run ID:   {run_id}
Input:    {counts_name}
Created:  {created}
Analysis: {analysis}

{open_first}{findings}What is in this folder
-----------------------
{folders}
Interactive figures
-------------------
Unzip the whole download before you open the interactive pages (the .html files in 9_more): they use the
shared copy of plotly in 9_more/plotly.min.js, which a ZIP viewer does not extract for you. If that copy is
not found next to them, the page loads the same plotly version ({plotly}) from the internet instead, when
you are online; this is the only time anything is fetched. report.html and the PNG files need nothing.

Preprocessing settings
----------------------
{settings}

Please cite
-----------
{citations}
"""

REPORT_FAILED = ("report.html could not be built for this run. Your results are complete and unaffected: every "
                 "figure, table and setting is in the folders below (9_more/FIGURES.txt describes each figure).\n"
                 "Reason: {reason}\n\n")
OPEN_FIRST = ("Open report.html first: every figure with its caption, in one page that works offline.\n"
              "Then come back here to find the files.\n\n")

FOLDER_TEXT = {
    "1_results": "the analysis result: the tool's findings. One PNG per figure and the main tables (CSV)",
    "1_results/pairs_overview": "one chart per taxonomy level (1_phylum … 6_species, 7_leaves): for every pair of groups, how many "
                                "taxa differ; and its three tables: counts_per_pair, taxa_per_pair, kruskal_wallis",
    "1_results/comparisons": "the comparisons of this analysis, one folder each, in the order they were made; "
                             "each has a short comparison.txt (threshold, why, the a-priori test, the counts)",
    "2_data_quality": "quality checks of the uploaded table (sequencing depth, taxa per sample)",
    "3_description": "what the data looks like (composition, diversity, sparsity): descriptive, the same for "
                     "every tool, not the analysis result. *_tests.csv are the group tests drawn on a figure "
                     "(exploratory: not corrected across the report)",
    "3_description/composition_bars": "composition at each taxonomy level, 1_phylum … 6_species",
    "3_description/composition_pie": "the same as pie charts, 1_phylum … 6_species",
    "9_more": "everything else, in the same order as the folders above",
    "9_more/1_results": "for each figure of 1_results: the SVG (editable text), the interactive page (.html) and the "
                        "CSV with the exact numbers behind it",
    "9_more/2_data_quality": "the same for the quality figures",
    "9_more/3_description": "the same for the descriptive figures",
    "9_more/inputs": "the files you uploaded",
    "9_more/run_info": "record.json (preprocessing settings and versions, to reproduce the run) and analysis.json "
                       "(the tool's version, settings and findings)",
}
EXTRA_TEXT = {
    "9_more/FIGURES.txt": "every figure's title, caption (how to read it) and method details",
    "9_more/processed_table.csv": "the table the analysis used (MIPMLP output, or your upload as it is)",
    "9_more/plotly.min.js": "the one copy of plotly that every interactive page uses",
}


def build_bundle(run: Run) -> bytes:
    meta, record, engine = run.meta(), run.record() or {}, run.engine_record()
    layout = Layout.build(run)
    settings = "\n".join(f"{k}: {v}" for k, v in (record.get("settings") or {}).items())
    if record.get("skipped"):
        settings = f"none: the uploaded table was used as it is. {record.get('why', '')}"
    findings = ""
    if engine and engine["summary"]:
        findings = "Findings\n--------\n" + "\n".join(f"- {line}" for line in engine["summary"]) + "\n\n"
    if engine and engine.get("notes"):
        findings += ("How to read these results\n-------------------------\n"
                     + "\n".join(f"- {line}" for line in engine["notes"]) + "\n\n")

    try:  # the report is a bonus: if it cannot be built, the results are still delivered
        report, open_first = build_report(run, layout), OPEN_FIRST
    except Exception as error:
        log.exception("report.html could not be built for run %s; the ZIP is built without it", run.id)
        report, open_first = None, REPORT_FAILED.format(reason=f"{type(error).__name__}: {error}")

    if run.figures_dir.exists():
        layout.add(f"{MORE}/FIGURES.txt", text=figure_notes(run, layout))
    layout.add(PLOTLY_FILE, text=PLOTLY_JS)
    readme = README.format(
        run_id=run.id, counts_name=meta["counts_name"], created=meta["created"],
        analysis=engine["tool"] if engine else "preprocessing only", findings=findings, open_first=open_first,
        folders=describe_folders(layout, report is not None), plotly=PLOTLY_VERSION, settings=settings or "(not run yet)",
        citations=_citations(engine, record))

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        if report is not None:
            zf.writestr("report.html", report)
        zf.writestr("README.txt", readme)
        for item in layout.items:
            if item.source is not None and item.interactive:
                zf.writestr(item.dest, share_plotly(item.source.read_text(encoding="utf-8"), item.dest))
            elif item.source is not None:
                zf.write(item.source, item.dest)
            else:
                zf.writestr(item.dest, item.text or "")
    return buffer.getvalue()


def share_plotly(page: str, dest: str) -> str:
    """An interactive page that loads the ZIP's one copy of plotly instead of carrying its own (one copy
    for every page: about 4.5 MB each otherwise). If the copy is not there, the same version is loaded from
    the internet. A page written by another plotly version is left as it is: it still works."""
    start = page.find(PLOTLY_JS)
    if start < 0:
        return page
    first = page.rfind("<script", 0, start)
    last = page.find("</script>", start) + len("</script>")
    relative = os.path.relpath(PLOTLY_FILE, os.path.dirname(dest)).replace(os.sep, "/")
    loader = (f'<script src="{relative}"></script>\n'
              f'<script>window.Plotly||document.write(\'<script src="{PLOTLY_CDN}"><\\/script>\')</script>')
    return page[:first] + loader + page[last:]


def describe_folders(layout: Layout, with_report: bool = True) -> str:
    """The README's list of folders: only those this ZIP has, each comparison named."""
    present = layout.folders
    lines = []
    for path in sorted({f for f in present if f.count("/") <= 1} | {f for f in present if f.startswith(f"{MAIN['findings']}/{COMPARISONS}/")},
                       key=_order):  # a folder is followed by its own folders
        text = FOLDER_TEXT.get(path)
        if text is None and path.startswith(f"{MAIN['findings']}/{COMPARISONS}/"):
            text = "this comparison: its tree, tables and comparison.txt"
        if text is None:
            continue
        lines.append(f"  {path}/  ".ljust(46) + text)
    lines += [f"  {path}  ".ljust(46) + text for path, text in EXTRA_TEXT.items() if any(i.dest == path for i in layout.items)]
    if with_report:
        lines.append("  report.html  ".ljust(46) + "every figure with its caption, in one page (open this first)")
    return "\n".join(lines) + "\n"


def _order(path: str) -> str:
    """Reading order: the pair chart before the comparisons, each folder followed by what is inside it."""
    return path.replace("/comparisons", "/~comparisons")


def figure_notes(run: Run, layout: Layout) -> str:
    """Every figure in reading order: where it is in the ZIP, its title, caption and method details."""
    order = list(MAIN)
    figures = sorted(load_manifest(run.figures_dir), key=lambda f: order.index(f.section) if f.section in order else 1)
    blocks = []
    for fig in figures:
        png = layout.dest(run.figures_dir / fig.files.get("png", ""))
        where = f"{png}  (SVG, interactive page and data: {MORE}/{png[:-4]}.*)" if png else fig.name
        lines = [where, f"  {fig.title}", f"  {fig.caption}"]
        if fig.details:
            lines.append(f"  Method details: {fig.details}")
        blocks.append("\n".join(lines))
    return "Figures\n=======\n\n" + "\n\n".join(blocks) + "\n"


def _citations(engine: dict | None, record: dict | None = None) -> str:
    """Every tool used in the run (MIPMLP unless the uploaded table was used as it is)."""
    mipmlp = [] if (record or {}).get("skipped") else ["MIPMLP"]
    used = mipmlp + ([engine["tool"]] if engine and engine["tool"] != "MIPMLP" else [])
    return "\n".join(f"{name}: {get_tool(name).paper.citation}" for name in used)
