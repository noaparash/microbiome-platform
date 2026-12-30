"""``report.html``: one self-contained page that explains a run's figures, for the top of the results ZIP.

Someone who only receives the folder opens this first. Every figure the run produced is on the page with
its own title, caption and method details, exactly as the manifest holds them (nothing is rewritten here);
the PNGs and the site's fonts are embedded, so the file works offline and can be shared on its own and
opening it sends nothing anywhere. Order: header, findings, 1 result, 2 data quality, 3 descriptive
overview (composition with a "Show composition at:" switch, diversity, sparsity), footer. An analysis of three
or more groups also has "Comparisons between groups" after the result: one card per comparison.
"""

from __future__ import annotations

import base64
import html
import re
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import pandas as pd

from microplatform.core.preprocessing import level_name
from microplatform.core.profiler import RANKS
from microplatform.references import get_tool
from microplatform.reports.figures import DESCRIPTIVE, ExportedFigure, load_manifest
from microplatform.reports.overview import EXPLORATORY
from microplatform.runs import Run

COMPOSITION_DEFAULT = "phylum"  # the rank shown when the run's own level was not drawn (as the website)
# The site's fonts (latin subset, SIL OFL): embedded so the report needs no network.
FONT_FILES = (("Sora", "normal", "sora-latin-wght-normal.woff2"), ("Mulish", "normal", "mulish-latin-wght-normal.woff2"),
              ("Mulish", "italic", "mulish-latin-wght-italic.woff2"))
STATIC = Path(__file__).resolve().parent.parent / "web" / "static"
SECTIONS = (("findings", "1 · Result"), ("quality", "2 · Data quality"), ("overview", "3 · Description of your data"))
TABLE_ROWS = 50  # taxa of one comparison listed in the report; the CSV has them all
COMPARISONS_HEADING = "Comparisons between groups"
NOT_FINISHED = "This comparison had not finished when the download was made."
CHOSEN_LEVEL_NOTE = ("A pair you choose after seeing the chart is tested at a stricter level: 0.05 × (pairs chosen "
                     "together ÷ all {total} pairs). This controls the average rate of false findings over the "
                     "comparisons you chose, not the chance of any single false finding. Each pair is compared once.")
OVERVIEW_NOTE = ("Mostly descriptive. These figures show what your data looks like (composition, diversity and "
                 "sparsity), computed from your uploaded table. They are the same whichever task you ran, and are "
                 "not the analysis result. Where a figure carries group tests they are exploratory.")


def build_report(run: Run, layout=None) -> str:
    """The run's report as one HTML document (a string). ``layout``: where the ZIP keeps the files."""
    from microplatform.reports.layout import Layout

    layout = layout or Layout.build(run)
    meta, record, engine = run.meta(), run.record() or {}, run.engine_record()
    manifest = load_manifest(run.figures_dir)
    by_section = {key: [f for f in manifest if f.section == key] for key, _ in SECTIONS}
    body = [_header(run, meta, record, engine), _findings(engine)]
    comparisons = _comparisons(run, engine, layout)  # "" unless the run compared three or more groups
    for key, heading in SECTIONS:
        body.append(_section(run, key, heading, by_section[key], _default_level(meta, record, by_section["overview"])))
        if key == "findings":
            body.append(comparisons)
    style = STYLE + (COMPARISONS_STYLE if comparisons else "")
    body.append(_footer(engine, record))
    title = f"Results report: {meta.get('counts_name', run.id)}"
    script = SWITCH_JS + (SAMPLES_JS if any(f.view for f in manifest) else "")
    return (f"<!doctype html>\n<html lang=\"en\">\n<head>\n<meta charset=\"utf-8\">\n"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
            f"<title>{_e(title)}</title>\n<style>\n{_fonts()}{_root()}{style}</style>\n</head>\n<body>\n"
            f"<div class=\"page\">\n{''.join(body)}</div>\n<script>\n{script}</script>\n</body>\n</html>\n")


# --- the parts ---------------------------------------------------------------------------------------------

def _header(run: Run, meta: dict, record: dict, engine: dict | None) -> str:
    facts = [("Run", run.id), ("Input", meta.get("counts_name", "")),
             ("Samples", f"{record['samples']:,}" if record.get("samples") else ""),
             ("Taxa", f"{record['input_taxa']:,}" if record.get("input_taxa") else ""),
             ("Groups", _groups(run)), ("Analysis", engine["tool"] if engine else "Preprocessing only"),
             ("Generated", _date(meta.get("updated") or meta.get("created", "")))]
    cells = "".join(f"<div><dt>{_e(k)}</dt><dd>{v}</dd></div>" for k, v in facts if v)
    return ("<header class=\"hero\"><h1>Results report</h1>"
            f"<dl class=\"meta\">{cells}</dl></header>\n")


def _groups(run: Run) -> str:
    """'Tag 0 (20) · Tag 1 (20)' for labels with a few values; '' otherwise (continuous or none)."""
    labels = run.labels()
    if labels is None or labels.empty:
        return ""
    counts = labels.iloc[:, 0].dropna().value_counts()
    if not 1 < len(counts) <= 10:
        return ""
    name = _e(str(labels.columns[0]))
    return " · ".join(f"{name}&nbsp;{_e(str(k))}&nbsp;({n})" for k, n in sorted(counts.items(), key=lambda kv: str(kv[0])))


def _findings(engine: dict | None) -> str:
    if not engine or not (engine.get("summary") or engine.get("notes")):
        return ""
    parts = ["<section class=\"summary\"><h2>Findings</h2>"]
    if engine.get("summary"):
        parts.append("<ul>" + "".join(f"<li>{_e(line)}</li>" for line in engine["summary"]) + "</ul>")
    if engine.get("notes"):
        parts.append("<h3>How to read these results</h3><ul>"
                     + "".join(f"<li>{_e(line)}</li>" for line in engine["notes"]) + "</ul>")
    return "".join(parts) + "</section>\n"


def _section(run: Run, key: str, heading: str, figs: list[ExportedFigure], level: str) -> str:
    if not figs:
        return ""
    out = [f"<h2 class=\"sec\">{_e(heading)}</h2>\n"]
    if key == "overview":
        out.append(f"<p class=\"note\">{_e(OVERVIEW_NOTE)}</p>\n")
        out.append(_overview(run, figs, level))
    else:
        out.extend(_figure(run, f) for f in figs)
    return "".join(out)


def _either(run: Run, fig: ExportedFigure, pooled: dict[str, ExportedFigure]) -> str:
    """A figure; when the run also drew it for all samples together, both, the switch showing one of them."""
    twin = pooled.get(f"{fig.name}_all")
    if twin is None:
        return _figure(run, fig)
    return (f"<div class=\"vw\" data-view=\"split\">{_figure(run, fig)}</div>"
            f"<div class=\"vw\" data-view=\"all\" hidden>{_figure(run, twin)}</div>\n")


def _overview(run: Run, figs: list[ExportedFigure], level: str) -> str:
    """The overview in the run's order, the composition figures once, at a place of their own with a switch
    (one block per rank; only the ranks the run drew). A run that also drew the figures split by label for all
    samples together gets "Show the figures for: Split by label | All samples" (both are in the page)."""
    pooled = {f.name: f for f in figs if f.view}
    figs = [f for f in figs if not f.view]
    ranks = defaultdict(list)
    for fig in figs:
        if fig.level:
            ranks[fig.level].append(fig)
    drawn = [r for r in RANKS if r in ranks]
    shown = level if level in drawn else (COMPOSITION_DEFAULT if COMPOSITION_DEFAULT in drawn else (drawn[:1] or [""])[0])
    out, placed = [], False
    if pooled:
        out.append("<div class=\"switcher\"><label for=\"smp\">Show the figures for:</label>"
                   "<select id=\"smp\"><option value=\"split\" selected>Split by label</option>"
                   "<option value=\"all\">All samples</option></select></div>\n")
    for fig in figs:
        if not fig.level:
            out.append(_either(run, fig, pooled))
        elif not placed:
            placed = True
            out.append(_composition(run, ranks, drawn, shown, pooled))
    return "".join(out)


def _composition(run: Run, ranks: dict, drawn: list[str], shown: str, pooled: dict | None = None) -> str:
    out = ["<div class=\"group\">Composition: what the samples are made of</div>\n"]
    if len(drawn) > 1:
        options = "".join(f"<option value=\"{r}\"{' selected' if r == shown else ''}>{r.capitalize()}</option>"
                          for r in drawn)
        out.append("<div class=\"switcher\"><label for=\"lvl\">Show composition at:</label>"
                   f"<select id=\"lvl\">{options}</select></div>\n")
    for rank in drawn:
        hidden = "" if rank == shown else " hidden"
        out.append(f"<div class=\"comp\" data-level=\"{rank}\"{hidden}>"
                   + "".join(_either(run, f, pooled or {}) for f in ranks[rank]) + "</div>\n")
    return "".join(out)


def _figure(run: Run, fig: ExportedFigure) -> str:
    """A card: title, badge, the figure (embedded PNG), its caption and, if any, its method details."""
    png = run.figure_file(fig.files.get("png", ""))
    badge = ("exploratory" if EXPLORATORY in fig.caption else "descriptive" if DESCRIPTIVE in fig.caption else "")
    image = (f"<img src=\"data:image/png;base64,{base64.b64encode(png.read_bytes()).decode('ascii')}\" "
             f"alt=\"{_e(fig.title)}. {_e(fig.caption)}\" loading=\"lazy\">") if png else ""
    details = (f"<details><summary>Method details</summary><p>{_e(fig.details)}</p></details>" if fig.details else "")
    badge_html = f"<span class=\"badge {badge}\">{badge.capitalize()}</span>" if badge else ""
    return (f"<figure class=\"fig\"><div class=\"fig-head\"><h3>{_e(fig.title)}</h3>{badge_html}</div>"
            f"{image}<figcaption>{_e(fig.caption)}</figcaption>{details}</figure>\n")


def _comparisons(run: Run, engine: dict | None, layout) -> str:
    """One card per comparison of an analysis with three or more groups, in the screen's words
    (``groups_view``): its level and why, what miMic found, its tree and the main table. The other figures and
    the full tables are linked in the download."""
    from microplatform.groups_view import groups_view

    groups = groups_view(run, engine)
    if groups is None or not groups.rounds:
        return ""
    out = [f"<h2 class=\"sec\">{_e(COMPARISONS_HEADING)}</h2>\n",
           f"<p class=\"note\"><b>{_e(groups.extension_label)}.</b> {_e(groups.extension_note)}</p>\n"]
    if any(r.kind != "planned" for r in groups.rounds):
        out.append(f"<p class=\"note\">{_e(CHOSEN_LEVEL_NOTE.format(total=groups.total_pairs))}</p>\n")
    for round_ in groups.rounds:
        for c in round_.comparisons:
            out.append(_comparison(run, groups, round_, c, layout))
    return "".join(out)


def _comparison(run: Run, groups, round_, c, layout) -> str:
    out = [f"<article class=\"cmp\"><div class=\"fig-head\"><h3>{_e(c.title)}</h3>"
           f"<span class=\"badge descriptive\">{_e(round_.title)}: {_e(round_.status_text)}</span></div>",
           f"<p class=\"level\">Tested at p &lt; {_e(round_.level_text)} <span>({_e(round_.reason)})</span>.</p>"]
    if round_.status == "failed" and round_.error:
        out.append(f"<p class=\"failed\">{_e(round_.error.get('message', ''))} {_e(round_.error.get('fix') or '')}</p>")
    if not c.done:
        text = groups.no_result_failed if round_.status == "failed" else NOT_FINISHED
        return "".join(out) + f"<p class=\"note\">{_e(text)}</p></article>\n"
    out.append("<ul>" + "".join(f"<li>{_e(line)}</li>" for line in c.summary) + "</ul>")
    if c.notes:
        out.append("<ul class=\"note\">" + "".join(f"<li>{_e(line)}</li>" for line in c.notes) + "</ul>")
    tree = next((f for f in c.figures if f.name == "mimic_cladogram"), None)
    png = run.rounds_dir / str(c.round) / str(c.index) / "figures" / tree.files.get("png", "") if tree else None
    if png is not None and png.is_file():
        out.append(f"<p class=\"legend\">In the tree: <span class=\"a\">Blue: higher in {_e(c.name_a)}</span> · "
                   f"<span class=\"b\">Red: higher in {_e(c.name_b)}</span></p>"
                   f"<figure class=\"tree\"><img src=\"data:image/png;base64,"
                   f"{base64.b64encode(png.read_bytes()).decode('ascii')}\" alt=\"{_e(tree.title)}: {_e(c.title)}\" "
                   f"loading=\"lazy\"><figcaption>{_e(tree.caption)}</figcaption></figure>")
    else:
        out.append(f"<p class=\"note\">{_e(c.figure_note or 'miMic drew no tree for this comparison.')}</p>")
    out.append(_comparison_tables(run, c, layout))
    if c.pairwise is not None:
        out.append("<h4>The pairs behind this comparison, from the overview (leaf test)</h4>"
                   + _table(c.pairwise))
    return "".join(out) + "</article>\n"


def _comparison_tables(run: Run, c, layout) -> str:
    """miMic's own result; the leaf-test-only table takes its place when the tree test found nothing."""
    headings = {name: heading for name, heading, _, _ in c.tables}
    totals = {name: total for name, _, _, total in c.tables}
    shown = "significant_taxa" if totals.get("significant_taxa") else "leaf_test_only"
    out = []
    if totals.get(shown):
        table = pd.read_csv(run.rounds_dir / str(c.round) / str(c.index) / "tables" / f"{shown}.csv",
                            float_precision="round_trip").sort_values("p", kind="stable").head(TABLE_ROWS)
        table = table[[k for k in ("name", "direction", "p", "found_by") if k in table.columns]]
        table = table.assign(p=[f"{v:.3g}" for v in table["p"]]).rename(
            columns={"name": "taxon", "p": "p-value", "found_by": "found by"})
        more = f", the {TABLE_ROWS} with the smallest p-values shown" if totals[shown] > TABLE_ROWS else ""
        out.append(f"<h4>{_e(headings[shown])} ({totals[shown]:,}{more})</h4>" + _table(table))
    base = run.rounds_dir / str(c.round) / str(c.index) / "tables"
    links = " · ".join(f"<a href=\"{_e(layout.dest(base / (n + '.csv')))}\">{_e(n.replace('_', ' '))}</a>"
                       for n in c.table_names if layout.dest(base / (n + ".csv")))
    more = layout.more(layout.comparison_dir(c.round, c.index))
    out.append(f"<p class=\"note\">Full tables (CSV): {links}. The other files of this comparison (SVG, the "
               f"interactive pages and the data behind each figure) are in <code>{_e(more)}/</code>. These links "
               "work when the download is unzipped.</p>")
    return "".join(out)


def _table(table: pd.DataFrame) -> str:
    head = "".join(f"<th>{_e(k)}</th>" for k in table.columns)
    rows = "".join("<tr>" + "".join(f"<td>{_e(v)}</td>" for v in row) + "</tr>"
                   for row in table.itertuples(index=False, name=None))
    return f"<div class=\"scroll\"><table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>"


def _footer(engine: dict | None, record: dict) -> str:
    used = ([] if record.get("skipped") else ["MIPMLP"]) + ([engine["tool"]] if engine and engine["tool"] != "MIPMLP" else [])
    cites = "".join(f"<li><b>{_e(n)}</b>: {_e(get_tool(n).paper.citation)}</li>" for n in used)
    return ("<footer><p><b>Also in this download</b>, in the <code>9_more/</code> folder: every figure as "
            "editable SVG, an interactive HTML version (hover for values; unzip the download first) and the CSV of its "
            "exact numbers; your uploaded files; and the record of every setting and version used, to reproduce "
            "the run. <code>README.txt</code> lists every folder.</p>"
            + (f"<p>Please cite:</p><ul>{cites}</ul>" if cites else "") + "</footer>\n")


# --- helpers -----------------------------------------------------------------------------------------------

def _default_level(meta: dict, record: dict, overview: list[ExportedFigure]) -> str:
    """The composition rank to open at: the run's own taxonomy level (phylum for a table used as it is)."""
    if record.get("skipped"):
        return COMPOSITION_DEFAULT
    return level_name(int(meta.get("taxonomy_level", 7)))


def _date(stamp: str) -> str:
    try:
        return datetime.fromisoformat(stamp).strftime("%d %b %Y").lstrip("0")
    except ValueError:
        return _e(stamp[:10])


def _e(text: object) -> str:
    return html.escape(str(text), quote=True)


def _fonts() -> str:
    faces = []
    for family, style, name in FONT_FILES:
        path = STATIC / "fonts" / name
        if path.exists():
            data = base64.b64encode(path.read_bytes()).decode("ascii")
            faces.append(f"@font-face{{font-family:\"{family}\";font-style:{style};font-weight:100 1000;"
                         f"font-display:swap;src:url(data:font/woff2;base64,{data}) format(\"woff2\")}}\n")
    return "".join(faces)


SITE_TOKENS = {"--bg": "--bg", "--bg2": "--bg-2", "--surface": "--surface", "--surface2": "--surface-2",
               "--text": "--text", "--muted": "--muted", "--border": "--border", "--accent": "--accent",
               "--ink": "--accent-ink", "--soft": "--accent-soft", "--amber": "--warning",
               "--amber-soft": "--warning-soft", "--radius": "--radius", "--shadow": "--shadow",
               "--font": "--font", "--head": "--font-head"}  # the report's short name → the site's token


def _root() -> str:
    """The ``:root`` block: colours, radius, shadow and font stacks read from the site's static/style.css, so
    the report follows the site's look."""
    css = (STATIC / "style.css").read_text(encoding="utf-8")
    site = dict(re.findall(r"(--[\w-]+):\s*([^;]+);", css[css.index(":root {"):].split("}", 1)[0]))
    declarations = "".join(f"{short}:{site[name]}; " for short, name in SITE_TOKENS.items())
    return ":root{" + declarations + "color-scheme:light}\n"


STYLE = """\
*,*::before,*::after{box-sizing:border-box}
[hidden]{display:none!important}
html{-webkit-text-size-adjust:100%}
body{margin:0;color:var(--text);font:16px/1.65 var(--font);overflow-x:hidden;-webkit-font-smoothing:antialiased;
background:radial-gradient(120% 90% at 85% 4%,var(--bg2) 0%,transparent 55%),
radial-gradient(90% 80% at 6% 100%,var(--bg2) 0%,transparent 50%),var(--bg)}
.page{width:min(820px,100%);margin-inline:auto;padding:22px max(18px,env(safe-area-inset-right,0px)) 60px max(18px,env(safe-area-inset-left,0px))}
h1,h2,h3{font-family:var(--head);color:var(--text);line-height:1.2;text-wrap:balance;margin:0}
a{color:var(--ink)}
code{font-size:.9em}
.hero{background:linear-gradient(135deg,var(--surface) 0%,var(--surface2) 100%);border:1px solid var(--border);
border-radius:var(--radius);padding:26px 26px 22px;box-shadow:var(--shadow)}
.hero h1{font-size:clamp(1.6rem,5vw,2rem);font-weight:700;letter-spacing:-.01em}
.meta{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:2px 18px;margin:18px 0 0}
.meta div{padding:4px 0;min-width:0}
.meta dt{font-size:.72rem;text-transform:uppercase;letter-spacing:.06em;color:var(--muted);font-weight:700}
.meta dd{margin:1px 0 0;font-weight:600;font-size:.98rem;overflow-wrap:anywhere}
.summary{background:var(--soft);border:1px solid #bfe2ec;border-radius:var(--radius);padding:18px 22px;margin-top:16px}
.summary h2{font-size:1.1rem;margin-bottom:6px}
.summary h3{font-size:.95rem;margin:14px 0 4px}
.summary ul{margin:0;padding-left:1.2rem;color:#17474f}
.summary li{margin:3px 0}
.sec{font-size:.86rem;font-weight:700;text-transform:uppercase;letter-spacing:.08em;color:var(--muted);
margin:36px 2px 12px;display:flex;align-items:center;gap:10px}
.sec::after{content:"";flex:1;height:1px;background:var(--border)}
.note{color:var(--muted);font-size:.95rem;margin:0 2px 12px}
.group{font-family:var(--head);font-size:1.1rem;font-weight:600;margin:22px 2px 12px}
.switcher{display:flex;align-items:center;gap:10px;flex-wrap:wrap;background:var(--surface);border:1px solid var(--border);
border-radius:12px;padding:10px 14px;margin-bottom:12px}
.switcher label{font-weight:700;color:var(--ink);font-size:.95rem}
.switcher select{font:600 .95rem var(--font);color:var(--text);background:var(--surface2);border:1px solid var(--border);
border-radius:8px;padding:7px 12px;cursor:pointer;max-width:100%}
.switcher select:focus-visible,summary:focus-visible{outline:3px solid var(--ink);outline-offset:2px}
.fig{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:18px 20px 16px;
margin:0 0 14px;box-shadow:0 14px 30px -24px rgb(14 110 96/.4)}
.fig-head{display:flex;align-items:baseline;justify-content:space-between;gap:12px;flex-wrap:wrap}
.fig h3{font-size:1.1rem;font-weight:600;min-width:0}
.badge{font-size:.68rem;font-weight:700;text-transform:uppercase;letter-spacing:.05em;padding:3px 9px;border-radius:999px;white-space:nowrap}
.badge.descriptive{color:var(--ink);background:var(--soft)}
.badge.exploratory{color:var(--amber);background:var(--amber-soft)}
.fig img{display:block;width:100%;height:auto;margin:14px 0 12px;background:#fff;border:1px solid #eef5f7;border-radius:10px}
figcaption{color:var(--muted);font-size:.96rem;margin:0}
details{margin-top:10px;border-top:1px solid var(--border);padding-top:8px}
summary{cursor:pointer;font-size:.86rem;font-weight:600;color:var(--ink)}
details p{color:var(--muted);font-size:.9rem;margin:6px 0 0}
footer{margin-top:34px;padding-top:18px;border-top:1px solid var(--border);color:var(--muted);font-size:.9rem}
footer ul{padding-left:1.2rem}
footer li{margin:4px 0;overflow-wrap:anywhere}
@media print{body{background:#fff}.switcher{display:none}.comp[hidden]{display:none!important}}
"""

COMPARISONS_STYLE = """\
.cmp{background:var(--surface);border:1px solid var(--border);border-radius:var(--radius);padding:18px 20px 16px;margin:0 0 14px}
.cmp h3{font-size:1.1rem}
.cmp h4{font-family:var(--head);font-size:.98rem;margin:18px 0 6px}
.cmp ul{padding-left:1.2rem;margin:10px 0}
.level{margin:6px 0 0}.level span{color:var(--muted)}
.failed{color:var(--amber);font-weight:700}
.legend{font-weight:600;margin:12px 0 0}.legend .a{color:#1f4fb4}.legend .b{color:#b3261e}
.tree{margin:0}.tree img{display:block;width:100%;height:auto;margin:10px 0;background:#fff;border:1px solid #eef5f7;border-radius:10px}
.scroll{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:.9rem}
th,td{text-align:left;padding:5px 10px 5px 0;border-bottom:1px solid var(--border);vertical-align:top}
"""

SAMPLES_JS = """\
(function () {
  var select = document.getElementById("smp");
  if (!select) return;
  function show(view) {
    document.querySelectorAll(".vw").forEach(function (block) { block.hidden = block.dataset.view !== view; });
  }
  select.addEventListener("change", function (e) { show(e.target.value); });
  show(select.value);
})();
"""

SWITCH_JS = """\
(function () {
  var select = document.getElementById("lvl");
  if (!select) return;
  function show(level) {
    document.querySelectorAll(".comp").forEach(function (block) { block.hidden = block.dataset.level !== level; });
  }
  select.addEventListener("change", function (e) { show(e.target.value); });
  show(select.value);
})();
"""
