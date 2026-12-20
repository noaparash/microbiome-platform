"""What the results and plan pages show for miMic with three or more groups.

Read from the run's files (the overview tables, the history and the rounds) and worked out here, so the web
layer only renders it (see "Package first" in docs/package-guide.md). Nothing is computed about the data:
no test runs here.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import pandas as pd

from microplatform import runs
from microplatform.engines.mimic import TREE_NAME
from microplatform.engines.mimic_contrast import ALPHA, Contrast
from microplatform.engines.mimic_groups import LEAVES, LEVELS, MIN_PER_GROUP, compared_groups, group_name

TREE_TABLES = (("significant_taxa", "Taxa found by miMic's tree test"),
               ("leaf_test_only", "Found by the leaf test only (not miMic's result)"))
OVERVIEW_FIGURE = "mimic_overview_"
ROWS = 20
# The words the screen and report.html share.
STATUS = {"queued": "Waiting to start", "running": "Running", "done": "Finished", "failed": "Failed"}
EXTENSION_LABEL = "Platform extension"
EXTENSION_NOTE = ("Comparing three or more groups is a platform extension: miMic was written for two groups or a "
                  "continuous label. miMic itself runs unchanged on every comparison. The overview below does not "
                  "include miMic's gate (a-priori) test.")
NO_RESULT_FAILED = "No result for this comparison: it can be chosen again."
NO_RESULT_YET = "The result will appear here."


@dataclass
class GroupChoice:
    """One group in the Plan step's two lists."""

    name: str
    size: int
    usable: bool  # at least MIN_PER_GROUP samples


@dataclass
class PlanGroups:
    """The "Plan a comparison" field (only for labels with three or more groups)."""

    groups: list[GroupChoice]
    locked: bool  # the overview of this run was already shown: nothing new can be declared
    side_a: list[str] = field(default_factory=list)  # what was declared before it
    side_b: list[str] = field(default_factory=list)
    min_per_group: int = MIN_PER_GROUP


@dataclass
class Pair:
    group_a: str
    group_b: str
    value: str  # the form value: a JSON list, so no character in a group name can split it
    compared: str = ""  # "" (can be chosen), "planned", "queued", "running", "done", "failed" or "removed"
    anchor: str = ""  # where its result is on the page


@dataclass
class Comparison:
    """One comparison of a round (a pair, or the planned merged one)."""

    round: int
    index: int
    name_a: str
    name_b: str
    merged: bool
    done: bool
    summary: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    figures: list = field(default_factory=list)  # ExportedFigure
    tables: list = field(default_factory=list)  # (name, heading, DataFrame of the first rows, total rows)
    table_names: list[str] = field(default_factory=list)
    pairwise: pd.DataFrame | None = None  # for a merged side: the overview's leaf counts of its pairs
    figure_note: str | None = None
    tree_failed: bool = False  # miMic's drawing code failed, so there is no tree to explain

    @property
    def title(self) -> str:
        return f"{self.name_a} vs {self.name_b}"


@dataclass
class Round:
    number: int
    kind: str  # "planned" or "after_overview"
    status: str
    threshold: float
    reason: str
    comparisons: list[Comparison]
    error: dict | None = None
    progress: str | None = None

    @property
    def title(self) -> str:
        return "Planned comparison" if self.kind == "planned" else f"Round {self.number}"

    @property
    def status_text(self) -> str:
        return STATUS[self.status]

    @property
    def level_text(self) -> str:
        return f"{self.threshold:.3g}"


@dataclass
class GroupsView:
    """The overview of every pair of groups, the pairs that can still be chosen, and the rounds."""

    sizes: dict[str, int]
    levels: list[str]  # the levels of this run's overview, "leaves" first
    counts: pd.DataFrame  # overview_counts
    pairs: list[Pair]
    total_pairs: int  # m: all pairs of groups that are compared
    rounds: list[Round]
    extension_label: str = EXTENSION_LABEL
    extension_note: str = EXTENSION_NOTE
    no_result_failed: str = NO_RESULT_FAILED
    no_result_yet: str = NO_RESULT_YET
    status_words: dict[str, str] = field(default_factory=lambda: dict(STATUS))

    def level(self, requested: str | None = None) -> str:
        return requested if requested in self.levels else LEAVES

    def counts_at(self, level: str) -> pd.DataFrame:
        """The counts of one level, pairs in the groups' order (the same at every level)."""
        part = self.counts[self.counts["level"] == level]
        order = {(p.group_a, p.group_b): i for i, p in enumerate(self.pairs)}
        part = part.assign(_order=[order.get((a, b), len(order)) for a, b in zip(part["group_a"], part["group_b"])])
        return part.sort_values("_order")[["group_a", "group_b", "tested", "significant", "higher_in_a",
                                           "higher_in_b"]].rename(columns={
            "group_a": "group A", "group_b": "group B", "significant": "differ",
            "higher_in_a": "higher in A", "higher_in_b": "higher in B"})

    @property
    def free(self) -> list[Pair]:
        return [p for p in self.pairs if not p.compared]

    @property
    def thresholds(self) -> list[tuple[int, str]]:
        """(how many pairs are chosen together, the level each is tested at)."""
        return [(k, f"{ALPHA * (k / self.total_pairs):.3g}") for k in range(1, len(self.free) + 1)]

    @property
    def state(self) -> str:
        """Changes whenever a round's status does: the page reloads then."""
        return ",".join(f"{r.number}:{r.status}" for r in self.rounds)

    @property
    def active(self) -> bool:
        return any(r.status in ("queued", "running") for r in self.rounds)

    @property
    def latest(self) -> int:
        return max((r.number for r in self.rounds), default=0)


def _rounds():
    from microplatform import rounds  # rounds imports workflows, which imports this module
    return rounds


def plan_groups(run: runs.Run, labels: pd.Series | None, label_kind: str | None) -> PlanGroups | None:
    """The groups a comparison can be planned from, or None when the labels have no three groups."""
    if labels is None or label_kind != "categorical":
        return None
    sizes = labels.dropna().map(group_name).value_counts()
    names = compared_groups(labels.dropna().map(group_name))
    others = sorted(n for n in sizes.index if n not in names)
    groups = [GroupChoice(n, int(sizes[n]), True) for n in names] + [GroupChoice(n, int(sizes[n]), False) for n in others]
    history = _rounds().history(run)
    declared = history.get("planned") or []
    return PlanGroups(groups, locked="first_overview_at" in history,
                      side_a=list(declared[0]["side_a"]) if declared else [],
                      side_b=list(declared[0]["side_b"]) if declared else [])


def _anchor(number: int, index: int) -> str:
    return f"comparison-{number}-{index}"


def _pairs(run: runs.Run, names: list[str]) -> list[Pair]:
    """Every pair of the compared groups, in the groups' order, marked if it was compared already
    (the same rules as ``rounds.submit_round``)."""
    now = {}
    for entry in _rounds().rounds_of(run):
        for key, index in _rounds()._compared(entry):
            status = "planned" if entry["kind"] == "planned" else entry["status"]
            now[key] = (status, _anchor(entry["round"], index))
    before = {frozenset({frozenset(c["side_a"]), frozenset(c["side_b"])})
              for c in _rounds().history(run).get("compared", [])}
    present = {frozenset({frozenset(p["side_a"]), frozenset(p["side_b"])})
               for e in _rounds().rounds_of(run) for p in e["pairs"]}
    pairs = []
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            key = frozenset({frozenset({a}), frozenset({b})})
            status, anchor = now.get(key, ("", ""))
            if not status and key in before and key not in present:
                status = "removed"
            pairs.append(Pair(a, b, json.dumps([a, b]), status, anchor))
    return pairs


def _comparison(run: runs.Run, entry: dict, index: int, pair: dict, counts: pd.DataFrame) -> Comparison:
    from microplatform.reports.figures import load_manifest

    contrast = Contrast(tuple(pair["side_a"]), tuple(pair["side_b"]))
    folder = run.rounds_dir / str(entry["round"]) / str(index)
    merged = len(contrast.side_a) > 1 or len(contrast.side_b) > 1
    found = Comparison(entry["round"], index, contrast.name_a, contrast.name_b, merged, done=False)
    if merged:  # the overview's own pairs behind a merged side
        leaves = counts[counts["level"] == LEAVES]
        wanted = {frozenset({a, b}) for a in contrast.side_a for b in contrast.side_b}
        part = leaves[[frozenset({a, b}) in wanted for a, b in zip(leaves["group_a"], leaves["group_b"])]]
        found.pairwise = part[["group_a", "group_b", "tested", "significant", "higher_in_a", "higher_in_b"]].rename(
            columns={"group_a": "group A", "group_b": "group B", "significant": "differ",
                     "higher_in_a": "higher in A", "higher_in_b": "higher in B"})
    record = folder / "engine.json"
    if index not in entry.get("completed", []) or not record.exists():
        return found
    saved = json.loads(record.read_text(encoding="utf-8"))
    found.done = True
    found.summary, found.notes = saved["summary"], saved["notes"]
    found.figure_note = saved.get("figure_note")
    failure = (saved.get("record") or {}).get("plot_failure") or {}
    found.tree_failed = TREE_NAME in failure.get("not_drawn", ())
    found.figures = load_manifest(folder / "figures")
    found.table_names = saved["tables"]
    for name, heading in TREE_TABLES:
        path = folder / "tables" / f"{name}.csv"
        if path.exists():
            table = pd.read_csv(path, float_precision="round_trip")
            found.tables.append((name, heading, table.head(ROWS), len(table)))
    return found


def groups_view(run: runs.Run, engine: dict | None) -> GroupsView | None:
    """The overview and rounds of a finished run with three or more groups, or None for any other run."""
    record = (engine or {}).get("record") or {}
    if record.get("mode") != "overview of groups" or not (run.tables_dir / "overview_counts.csv").exists():
        return None
    counts = pd.read_csv(run.tables_dir / "overview_counts.csv", dtype={"group_a": str, "group_b": str})
    sizes = {str(k): int(v) for k, v in record["groups"].items()}
    names = list(sizes)
    present = set(counts["level"])
    levels = [level for level in (LEAVES, *LEVELS) if level in present]
    levels = list(dict.fromkeys(levels))
    listed = []
    for entry in _rounds().rounds_of(run):
        comparisons = [_comparison(run, entry, i, pair, counts) for i, pair in enumerate(entry["pairs"], 1)]
        listed.append(Round(entry["round"], entry["kind"], entry["status"], entry["threshold"],
                            entry["threshold_reason"], comparisons, entry.get("error"), entry.get("progress")))
    return GroupsView(sizes, levels, counts, _pairs(run, names), len(names) * (len(names) - 1) // 2, listed)
