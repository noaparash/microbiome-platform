"""Three or more groups for miMic, step 2: the authors' miMic on one chosen comparison (a platform
extension around the unchanged tool).

A comparison (``Contrast``) has two sides, each one group or several. Its samples get a two-group
label, side A coded 1 and side B coded 0, so miMic colours blue what is higher in side A and red
what is higher in side B. miMic then runs exactly as for a two-group file (``engines.mimic.run_mimic``)
on the table already preprocessed for the whole data, at the threshold of that comparison
(``contrast_threshold``).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from microplatform.core.contract import Dataset
from microplatform.core.errors import UserFacingError
from microplatform.engines.base import EngineResult
from microplatform.engines.mimic import run_mimic
from microplatform.engines.mimic_groups import MIN_PER_GROUP, compared_groups, group_name

# The one significance level of the comparisons (the authors' default).
ALPHA = 0.05
PLANNED = "planned before the overview"


@dataclass(frozen=True)
class Contrast:
    """Side A against side B; each side is one or more groups."""

    side_a: tuple[str, ...]
    side_b: tuple[str, ...]

    def __post_init__(self):
        for side in ("side_a", "side_b"):
            groups = getattr(self, side)
            groups = (groups,) if isinstance(groups, str) or not hasattr(groups, "__iter__") else groups
            object.__setattr__(self, side, tuple(dict.fromkeys(group_name(g) for g in groups)))

    @property
    def name_a(self) -> str:
        return " + ".join(self.side_a)

    @property
    def name_b(self) -> str:
        return " + ".join(self.side_b)

    @property
    def is_pair(self) -> bool:
        return len(self.side_a) == 1 and len(self.side_b) == 1


@dataclass(frozen=True)
class Threshold:
    """The significance level of a comparison, and why it is that."""

    value: float
    reason: str


def contrast_tag(labels: pd.Series, contrast: Contrast) -> tuple[pd.DataFrame, dict[str, str]]:
    """The two-group label of a comparison (side A = 1, side B = 0) for its samples only, in the
    table's order, and the coding."""
    labels = labels.dropna()
    names = labels.map(group_name)
    if not contrast.side_a or not contrast.side_b:
        raise UserFacingError("One side of the comparison has no group.", "Choose at least one group for each side.")
    both = [g for g in contrast.side_a if g in contrast.side_b]
    if both:
        raise UserFacingError(f"Group '{both[0]}' is on both sides of the comparison.",
                              "Put each group on one side only.")
    known = set(names)
    unknown = [g for g in contrast.side_a + contrast.side_b if g not in known]
    if unknown:
        raise UserFacingError(f"There is no group '{unknown[0]}' in the labels file.",
                              f"Choose from the groups in the file: {', '.join(sorted(known))}.")
    in_a, in_b = names.isin(contrast.side_a), names.isin(contrast.side_b)
    for side, mask in ((contrast.name_a, in_a), (contrast.name_b, in_b)):
        if mask.sum() < MIN_PER_GROUP:
            raise UserFacingError(f"The side '{side}' has fewer than {MIN_PER_GROUP} samples.",
                                  "Choose a larger group, or put several groups on that side.")
    tag = in_a[in_a | in_b].astype(int).to_frame(labels.name)
    return tag, {"0": contrast.name_b, "1": contrast.name_a}


def contrast_threshold(chosen: list[Contrast], labels: pd.Series, planned: bool) -> Threshold:
    """The threshold of the comparisons chosen together.

    ``planned``: they were set before anyone saw the overview; each is tested at ``ALPHA``.
    Otherwise they are pairs picked from the overview, and each is tested at ``ALPHA * k / m``
    (k pairs picked together, m pairs in the overview). Several groups on one side are allowed only
    for a planned comparison. ``planned`` is the caller's statement; nothing here can check it.
    """
    if not chosen:
        raise UserFacingError("No comparison was chosen.", "Choose at least one comparison.")
    seen = []
    for contrast in chosen:
        contrast_tag(labels, contrast)  # the same refusals as for running it
        sides = {frozenset(contrast.side_a), frozenset(contrast.side_b)}
        if sides in seen:
            raise UserFacingError(
                f"The comparison of '{contrast.name_a}' and '{contrast.name_b}' was chosen twice "
                "(the order of the two sides does not make it a different comparison).",
                "Keep it once.")
        seen.append(sides)
    if planned:
        return Threshold(ALPHA, PLANNED)
    if not all(contrast.is_pair for contrast in chosen):
        raise UserFacingError(
            "Several groups on one side can only be compared if that was planned before seeing the overview.",
            "After the overview, choose pairs of single groups.")
    groups = len(compared_groups(labels.dropna().map(group_name)))
    pairs = groups * (groups - 1) // 2
    return Threshold(ALPHA * (len(chosen) / pairs), f"chosen after the overview: {len(chosen)} of {pairs} pairs")


def run_contrast(data: Dataset, contrast: Contrast, threshold: Threshold, work_dir: Path) -> EngineResult:
    """miMic on one comparison of ``data``'s groups. MIPMLP is not run again."""
    if data.labels is None:
        raise UserFacingError("miMic needs a labels file.", "Add a labels file in the Plan step.")
    if data.label_kind == "continuous":
        raise UserFacingError("Groups can only be compared when the label names groups, not a continuous value.",
                              "Use a labels file with one group per sample.")
    tag, coding = contrast_tag(data.labels, contrast)
    result = run_mimic(data.features, tag, coding, "binary", data.settings.taxonomy_level, work_dir,
                       threshold=threshold.value, threshold_note=threshold.reason)
    result.record.update({
        "extension": "platform",
        "contrast": {"side_a": list(contrast.side_a), "side_b": list(contrast.side_b)},
        "threshold_reason": threshold.reason,
    })
    return result


def parse_planned(value, declared_at: str) -> list[dict]:
    """The planned comparison of a run's choices, in one shape: ``[{"side_a": [...], "side_b": [...],
    "declared_at": time}]`` (empty when there is none).

    ``value`` is one comparison or a list of them; a comparison is ``{"side_a": ..., "side_b": ...}`` where
    a side is a group name or a list of names. Names are never split on any character, so a name with a
    comma or a bar is safe. At most one comparison can be planned. ``declared_at`` stamps a comparison
    that has no time yet (``declared_by`` = platform); one that has it keeps it, so reading the choices again
    does not move it, and a time given by the caller is recorded as the caller's (``declared_by`` = caller).
    """
    if value in (None, "", [], ()):
        return []
    items = [value] if isinstance(value, dict) else value
    if not isinstance(items, (list, tuple)) or not all(isinstance(i, dict) for i in items):
        raise UserFacingError("A planned comparison must be given as two sides, each a group name or a list of group names.",
                              'For example {"side_a": ["B", "C"], "side_b": ["A"]}.')
    if len(items) > 1:
        raise UserFacingError(
            f"{len(items)} planned comparisons were given, but only one can be planned before the overview.",
            "Keep the one you decided on beforehand. You can pick more pairs after you see the overview.")
    item = items[0]
    sides = []
    for key in ("side_a", "side_b"):
        side = item.get(key)
        names = [side] if isinstance(side, (str, int)) and not isinstance(side, bool) else side
        if not isinstance(names, (list, tuple)) or not all(isinstance(n, (str, int)) for n in names):
            raise UserFacingError(f"The planned comparison's {key.replace('_', ' ')} is not a list of group names.",
                                  "Give each side as one group name or a list of group names.")
        sides.append([str(n) for n in names])
    # A time we stamped says so; a time that arrived with the comparison (mp.analyze) is the caller's word.
    given = item.get("declared_at")
    return [{"side_a": sides[0], "side_b": sides[1], "declared_at": given or declared_at,
             "declared_by": (item.get("declared_by") or "caller") if given else "platform"}]


def planned_contrast(planned: list[dict]) -> Contrast | None:
    """The ``Contrast`` of ``parse_planned``'s result, or None."""
    return Contrast(tuple(planned[0]["side_a"]), tuple(planned[0]["side_b"])) if planned else None


def parse_chosen(value) -> list[Contrast]:
    """The comparisons picked after the overview, as ``Contrast`` objects.

    ``value`` is a list of ``{"side_a": ..., "side_b": ...}``, in the shape ``parse_planned`` takes (a side is
    a group name or a list of names; names are never split on any character). Only the structure is checked
    here; ``contrast_threshold`` refuses an empty list, a repeated pair and a merged side.
    """
    items = [value] if isinstance(value, dict) else value
    if not isinstance(items, (list, tuple)) or not all(isinstance(i, dict) for i in items):
        raise UserFacingError("The chosen comparisons must be a list of pairs, each with a side_a and a side_b.",
                              'For example [{"side_a": ["A"], "side_b": ["B"]}].')
    contrasts = []
    for item in items:
        entry = parse_planned(item, "")[0]
        contrasts.append(Contrast(tuple(entry["side_a"]), tuple(entry["side_b"])))
    return contrasts
