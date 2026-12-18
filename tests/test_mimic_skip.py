"""The website's miMic run leaves out the interaction network (plots/interaction.png, build_interactions).

No file of the platform shows it, and it goes through every pair of the taxa found, which takes hours on a
table with thousands of taxa. The proof that this changes nothing else: the same run, in the same process,
with and without the skip, gives byte-for-byte the same tables, figures and record, except the one record field
that says the skip happened. The authors' own bundle (engines/mimic_authors.py) still draws the network.
"""

import json
from pathlib import Path

import pytest

from microplatform import jobs, workflows
from microplatform.core.inputs import sort_uploads
from microplatform.engines import mimic_authors
from tests import multigroup_data as md

SKIPPED = "authors_plots_skipped"


def scrub(value):
    """A record without its clock times (fields ending in ``_at``), which differ in any two runs."""
    if isinstance(value, dict):
        return {k: scrub(v) for k, v in value.items() if not k.endswith("_at")}
    return [scrub(v) for v in value] if isinstance(value, list) else value


def snapshot(run) -> dict[str, bytes]:
    """Every result file of the run (tables, figures, rounds, engine record), by relative path."""
    out = {}
    for path in sorted(run.path.rglob("*")):
        relative = path.relative_to(run.path)
        if not path.is_file() or relative.parts[0] in ("work", "meta.json") or path.suffix in (".lock", ".log"):
            continue
        data = path.read_bytes()
        if path.name in ("engine.json", "round.json"):  # the record, without its times and the one field the skip adds
            record = scrub(json.loads(data))
            if isinstance(record.get("record"), dict):
                record["record"].pop(SKIPPED, None)
            data = json.dumps(record, sort_keys=True, default=str).encode()
        out[relative.as_posix()] = data
    return out


def interaction_files(run) -> list[Path]:
    return sorted(run.path.rglob("interaction.png"))


def run_three(upload, choices, root, monkeypatch):
    """(a run without the network, the same run again, the same run with the network): the same data and
    settings, in this one process. The second run shows what two identical runs already differ in."""
    runs = []
    for name in ("skip", "again"):
        run = upload(root / name)
        jobs.submit(run, "differ", choices=choices)
        jobs.run_now(run, root / "cache")
        runs.append(run)
    real = mimic_authors.compatible
    monkeypatch.setattr(mimic_authors, "compatible", lambda skip_interactions=False: real(skip_interactions=False))
    run = upload(root / "full")
    jobs.submit(run, "differ", choices=choices)
    jobs.run_now(run, root / "cache")
    return runs[0], runs[1], run


# What miMic produced, as opposed to the platform's own drawings (whose SVG/HTML carry a different random
# element id every time they are drawn): all of this must be byte-identical.
def is_miMic_output(name: str) -> bool:
    return (name.endswith(("engine.json", "round.json", ".csv")) and not name.endswith("_tests.csv")
            or "mimic_cladogram" in name or "mimic_rp_sp_original" in name)


def differences(first: dict, second: dict) -> set[str]:
    assert first.keys() == second.keys()
    return {k for k in first if first[k] != second[k]}


def check(skipped, again, full):
    a, b, c = snapshot(skipped), snapshot(again), snapshot(full)
    noise = differences(a, b)  # what two identical runs differ in anyway
    changed = differences(a, c)
    assert changed <= noise, sorted(changed - noise)
    assert not [k for k in changed if is_miMic_output(k)], sorted(changed)
    assert len([k for k in a if is_miMic_output(k)]) > 10  # something was compared


def test_two_groups_give_identical_results_without_the_network(tmp_path, monkeypatch):
    def upload(root):
        return workflows.start_example_run(root)

    skipped, again, full = run_three(upload, {}, tmp_path, monkeypatch)
    assert skipped.status == again.status == full.status == "done"
    check(skipped, again, full)
    assert any(k.startswith("figures/mimic_cladogram") for k in snapshot(skipped))
    record = json.loads((skipped.engine_file).read_text())["record"]
    assert "interaction.png" in record[SKIPPED]
    assert interaction_files(skipped) == [] and len(interaction_files(full)) == 1  # it was really not drawn / drawn


def test_three_groups_give_identical_results_without_the_network(tmp_path, monkeypatch):
    counts, taxonomy, tag = md.load_example()
    groups = md.split_real(tag)

    def upload(root):
        return workflows.start_run(root, sort_uploads(md.to_upload(counts, taxonomy, groups)))

    planned = {"planned": [{"side_a": ["A"], "side_b": ["B"]}]}
    skipped, again, full = run_three(upload, planned, tmp_path, monkeypatch)
    check(skipped, again, full)
    assert any(k.startswith("rounds/0/1/figures/mimic_cladogram") for k in snapshot(skipped))
    assert interaction_files(skipped) == [] and len(interaction_files(full)) >= 1


def test_the_authors_bundle_still_draws_the_network(tmp_path):
    from microplatform.core.preprocessing import CANONICAL

    run = workflows.start_example_run(tmp_path / "runs")
    features = workflows.build_dataset(run, CANONICAL, tmp_path / "cache")[0]
    tags = features.labels.to_frame()
    mimic_authors.run_bundle(features.features.loc[tags.index], tags, tmp_path / "authors")
    assert (tmp_path / "authors" / "plots" / "interaction.png").exists()


def test_the_skip_is_a_declared_adjustment_and_is_restored_afterwards():
    import mimic_da.miMic_test as mt

    assert "no_interactions" in mimic_authors.ADJUSTMENTS
    original = mt.build_interactions
    with mimic_authors.compatible(skip_interactions=True):
        assert mt.build_interactions is not original
        assert mt.build_interactions("a", "b", "c") is None
    assert mt.build_interactions is original
    with mimic_authors.compatible():
        assert mt.build_interactions is original  # the default leaves it alone
