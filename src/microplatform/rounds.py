"""miMic with three or more groups: comparisons chosen after the overview, one round at a time.

A finished run holds the overview of every pair of groups (``engines/mimic_groups.py``). The user may then pick
pairs from it and run miMic on them. Each pick is a *round*, stored in ``rounds/<n>/`` of the same run
(round 0 is the comparison planned before the run, and is written by the run itself):

    rounds/<n>/round.json        the round's own record and status (queued, running, done, failed)
    rounds/<n>/<i>/              the i-th pair: tables/, figures/ and engine.json, laid out like the run's own

A round never touches the run: not its status, its choices, its overview tables or its figures, and nothing is
processed again (the table MIPMLP made for the overview is read from the cache). The only thing written outside
``rounds/<n>/`` is the round's entry in the ``rounds`` list of the run's ``engine.json``.

The number of a round is fixed when it is submitted, and so is the check that its pairs were not compared
before, both inside one lock, so two submissions at nearly the same moment get different numbers and neither
can repeat the other's pair. A pair compared in a round that is still queued or running counts as compared.
"""

from __future__ import annotations

import contextlib
import json
import os
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

from microplatform import runs, workflows
from microplatform.core.errors import UserFacingError
from microplatform.core.inputs import InputError
from microplatform.engines import ENGINES
from microplatform.engines.mimic_contrast import Contrast, contrast_threshold, parse_chosen, run_contrast
from microplatform.engines.mimic_groups import compared_groups

ROUND_FILE = "round.json"
ROUND_LOCK = "round.lock"
KIND = "after_overview"
LOCK_WAIT_SECONDS = 60
LOCK_STALE_SECONDS = 120


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


# --- the run's engine.json, shared by every round ----------------------------------------------

@contextlib.contextmanager
def _record_lock(run: runs.Run):
    """Exclusive access to the run's ``engine.json`` (for read-modify-write), between threads and processes."""
    lock = run.path / "engine.json.lock"
    deadline = time.time() + LOCK_WAIT_SECONDS
    while True:
        try:
            os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            break
        except FileExistsError:
            with contextlib.suppress(OSError):  # a lock left by a process that died: take it over
                if time.time() - lock.stat().st_mtime > LOCK_STALE_SECONDS:
                    lock.unlink()
                    continue
            if time.time() > deadline:
                raise UserFacingError("The results of this analysis are being updated by another request.",
                                      "Wait a moment and try again.") from None
            time.sleep(0.02)
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


def _write_json(path: Path, data: dict) -> None:
    """Write so that a reader sees the old file or the new one, never half of it."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    for attempt in range(5):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # Windows: a reader has it open for a moment
            time.sleep(0.05 * (attempt + 1))
    os.replace(tmp, path)


def _set_entry(run: runs.Run, entry: dict) -> None:
    """Put ``entry`` into the ``rounds`` list of the run's engine.json (replacing the same round's older entry)."""
    record = run.engine_record() or {}
    entries = [e for e in record.get("rounds", []) if e.get("round") != entry["round"]]
    record["rounds"] = sorted(entries + [entry], key=lambda e: e["round"])
    _write_json(run.engine_file, record)


def rounds_of(run: runs.Run) -> list[dict]:
    """Every round of the run (0 = planned, if there was one), as the run's engine.json lists them."""
    return list((run.engine_record() or {}).get("rounds", []))


def active(run: runs.Run) -> bool:
    """True while a round of this run is queued or running."""
    return any(e.get("status") in ("queued", "running") for e in rounds_of(run))


def _info_file(run: runs.Run, number: int) -> Path:
    return run.rounds_dir / str(number) / ROUND_FILE


def read_round(run: runs.Run, number: int) -> dict | None:
    with contextlib.suppress(OSError, ValueError):
        return json.loads(_info_file(run, number).read_text(encoding="utf-8"))
    return None


def _save_info(run: runs.Run, info: dict) -> None:
    """Keep a round's own file and its entry in engine.json the same."""
    with _record_lock(run):
        _write_json(_info_file(run, info["round"]), info)
        _set_entry(run, info)


# --- submit ----------------------------------------------------------------------------------------

def _pair_key(side_a, side_b) -> frozenset:
    return frozenset({frozenset(side_a), frozenset(side_b)})


def _compared(entry: dict) -> list[tuple[frozenset, int]]:
    """The pairs of a round that count as compared, as (unordered pair, index inside the round).

    Every pair of a queued, running or finished round counts. In a round that failed part-way, a pair counts
    exactly when its result was saved (``completed``): that result can be read, on the site and in the files,
    so choosing the pair again would give a second look at the same comparison. The pairs without a result
    can be chosen again. Round 0, the planned comparison, is laid out like every other round."""
    saved = set(entry.get("completed", [])) if entry.get("status") == "failed" else None
    return [(_pair_key(p["side_a"], p["side_b"]), i) for i, p in enumerate(entry["pairs"], 1)
            if saved is None or i in saved]


def _where(number: int, index: int) -> str:
    return f"rounds/{number}/{index}/"


# --- what the run remembers about itself, across running it again ------------------------------------
# ``meta["history"]`` is kept by ``Run.clear_results`` and by running the analysis again (they remove the
# results, not the meta). It holds when the first overview of the run was finished (and the comparison
# declared before it), and every pair that was compared with the round and time, so that running the
# analysis again cannot be used to look at the overview and then declare a comparison "in advance", or to
# take a second look at a pair.

def history(run: runs.Run) -> dict:
    return run.meta().get("history") or {}


def _remember(run: runs.Run, change) -> None:
    with _record_lock(run):
        h = history(run)
        change(h)
        run.update_meta(history=h)


def _same_comparison(a: dict, b: dict) -> bool:
    """The same sides (a side is a set of groups; swapping the sides is another comparison: the colours swap)."""
    return (frozenset(a["side_a"]), frozenset(a["side_b"])) == (frozenset(b["side_a"]), frozenset(b["side_b"]))


def _remember_pairs(h: dict, number: int, pairs: list[dict], when: str, threshold: float) -> None:
    known = {_pair_key(p["side_a"], p["side_b"]) for p in h.setdefault("compared", [])}
    for pair in pairs:
        if _pair_key(pair["side_a"], pair["side_b"]) not in known:
            h["compared"].append({"round": number, "side_a": list(pair["side_a"]), "side_b": list(pair["side_b"]),
                                  "at": when, "threshold": threshold})


def note_overview(run: runs.Run, choices: dict, planned_rounds: list) -> None:
    """The overview of this run was finished: write down when (the first time only), what was declared
    before it, and the planned pair, if any, as compared."""
    def change(h):
        if "first_overview_at" not in h:
            h["first_overview_at"] = _now()
            h["planned"] = [dict(p) for p in (choices.get("planned") or [])]
        for r in planned_rounds:
            _remember_pairs(h, r.number, r.info["pairs"], r.info["finished_at"], r.info["threshold"])
    _remember(run, change)


def note_compared(run: runs.Run, number: int, pair: dict, threshold: float) -> None:
    _remember(run, lambda h: _remember_pairs(h, number, [pair], _now(), threshold))


def check_replan(run: runs.Run, choices: dict) -> None:
    """Refuse a comparison declared "in advance" for a run whose overview was already shown.

    Once the platform has shown the overview of this run, a new or different planned comparison would be
    dated before an overview that was seen, and get the plain threshold. The comparison declared before the
    first overview may be declared again, unchanged (it keeps its original time and ``declared_by``); a run
    without a planned comparison may drop it. To compare other groups, choose them from the overview.
    """
    h = history(run)
    if "first_overview_at" not in h or not choices.get("planned"):
        return
    new, old = choices["planned"], h.get("planned") or []
    if len(new) == len(old) == 1 and _same_comparison(new[0], old[0]):
        new[0]["declared_at"], new[0]["declared_by"] = old[0]["declared_at"], old[0].get("declared_by", "platform")
        return
    raise InputError(
        f"A comparison cannot be planned in advance now: the overview of this analysis was already shown "
        f"({h['first_overview_at'][:19].replace('T', ' ')} UTC).",
        "Choose the pair from the overview instead: pairs chosen after the overview are tested at a stricter "
        "threshold, which accounts for having seen it. "
        + ("The comparison you planned before the overview can still be run again, unchanged."
           if old else "This analysis had no comparison planned before its overview."))


def _already_compared_before(run: runs.Run, key: frozenset) -> dict | None:
    for item in history(run).get("compared", []):
        if _pair_key(item["side_a"], item["side_b"]) == key:
            return item
    return None


def submit_round(run: runs.Run, chosen) -> int:
    """Check the pairs picked from the overview and queue them as a new round; returns its number.

    Refused, before anything is queued: a run that is not finished or has no overview of groups, labels
    that are not three or more groups, an empty list, a pair twice, a merged side, an unknown or too small
    group, and a pair that any round (planned, running, queued or done) has compared already.
    """
    record = run.engine_record() or {}
    if run.status != "done" or (record.get("record") or {}).get("mode") != "overview of groups":
        raise InputError("Pairs can be chosen once the overview of a label with three or more groups is finished.",
                         "Wait for the analysis to finish, or run miMic on labels with three or more groups first.")
    view = workflows.describe(run)
    profile = view.labels
    if profile is None or not profile.ok or profile.kind != "categorical":
        raise InputError("Choosing pairs is for labels with three or more groups.",
                         "Use a labels file with three or more groups.")
    contrasts = parse_chosen(chosen)
    labels = profile.values
    threshold = contrast_threshold(contrasts, labels, planned=False)  # the same refusals as running them
    groups = len(compared_groups(labels.dropna()))
    pairs = [{"side_a": list(c.side_a), "side_b": list(c.side_b)} for c in contrasts]

    with _record_lock(run):
        for contrast in contrasts:
            key = _pair_key(contrast.side_a, contrast.side_b)
            for entry in rounds_of(run):
                for done, index in _compared(entry):
                    if done == key:
                        raise InputError(
                            f"'{contrast.name_a}' and '{contrast.name_b}' were already compared, in round "
                            f"{entry['round']} (status: {entry.get('status', 'done')}).",
                            f"The results are in {_where(entry['round'], index)} of this analysis. "
                            "Choose a pair that has not been compared.")
            present = {_pair_key(p["side_a"], p["side_b"]) for e in rounds_of(run) for p in e["pairs"]}
            before = None if key in present else _already_compared_before(run, key)
            if before:  # compared, but its result went when the analysis was run again
                raise InputError(
                    f"'{contrast.name_a}' and '{contrast.name_b}' were already compared in this analysis "
                    f"(round {before['round']}, {before['at'][:19].replace('T', ' ')} UTC), "
                    "but the result was removed when the analysis was run again.",
                    "A pair is compared once per analysis, so that the threshold keeps counting the comparisons "
                    "made. Choose a pair that has not been compared, or upload the data as a new analysis.")
        number = 1
        while True:  # the folder is the claim on the number: only one submission can create it
            try:
                (run.rounds_dir / str(number)).mkdir(parents=True)
                break
            except FileExistsError:
                number += 1
        info = {"round": number, "kind": KIND, "status": "queued", "submitted_at": _now(),
                "started_at": None, "finished_at": None, "k": len(contrasts), "m": groups * (groups - 1) // 2,
                "pairs": pairs, "completed": [], "threshold": threshold.value, "threshold_reason": threshold.reason,
                "error": None, "progress": None}
        _write_json(_info_file(run, number), info)
        _set_entry(run, info)
    return number


# --- run -------------------------------------------------------------------------------------------

def execute_round(run: runs.Run, number: int, cache_dir: Path | None = None) -> dict:
    """Run a queued round: miMic on each of its pairs, on the table the run already preprocessed.

    Never raises. A failure is written into the round (status failed, with its message and fix); the run and
    the other rounds are not touched. Returns the round's record.
    """
    info = read_round(run, number)
    info.update(status="running", started_at=_now(), progress=None)
    _save_info(run, info)
    folder = run.rounds_dir / str(number)
    engine = ENGINES["differ"]
    try:
        choices = run.meta().get("choices") or {}
        settings, as_is, _ = workflows._settings_for_run(run, engine, choices)
        dataset, _ = workflows.build_dataset(run, settings, cache_dir, engine.name, as_is=as_is)
        from microplatform.engines.mimic_contrast import Threshold
        threshold = Threshold(info["threshold"], info["threshold_reason"])
        for index, pair in enumerate(info["pairs"], 1):
            contrast = Contrast(tuple(pair["side_a"]), tuple(pair["side_b"]))
            info["progress"] = f"Pair {index} of {len(info['pairs'])}: {contrast.name_a} vs {contrast.name_b}"
            _save_info(run, info)
            result = run_contrast(dataset, contrast, threshold,
                                  (run.path / "work" / engine.name.lower() / "rounds" / str(number) / str(index)).resolve())
            workflows.save_comparison(folder / str(index), engine, {**info, "pair": pair, "index": index}, result, choices)
            info["completed"] = sorted({*info["completed"], index})  # its result can be read from now on
            _save_info(run, info)
            note_compared(run, number, pair, info["threshold"])
        info.update(status="done", progress=None)
    except UserFacingError as exc:
        info.update(status="failed", progress=None, error={"message": exc.message, "fix": exc.fix})
    except Exception:  # a bug, not the user's data: keep the details for us, tell the user plainly
        (folder / "error.log").write_text(traceback.format_exc(), encoding="utf-8")
        info.update(status="failed", progress=None, error={
            "message": "Something went wrong on our side while running this comparison.",
            "fix": "Please choose the pair again. If it keeps failing, send the data to the lab."})
    info["finished_at"] = _now()
    _save_info(run, info)
    return info


def run_chosen(run: runs.Run, goal_id: str, choices: dict, cache_dir: Path | None = None) -> None:
    """``workflows.run_goal(run, "differ", choices={"chosen": ...})``: queue one round and run it now.

    Raises ``UserFacingError`` for what ``submit_round`` refuses, and for a round that failed (the round keeps
    the error; the run stays as it was).
    """
    if goal_id != "differ" or set(choices) != {"chosen"}:
        raise InputError("Chosen pairs go on their own, for the miMic task.",
                         'Call run_goal(run, "differ", choices={"chosen": [...]}) with no other choice.')
    info = execute_round(run, submit_round(run, choices["chosen"]), cache_dir)
    if info["status"] == "failed":
        raise UserFacingError(info["error"]["message"], info["error"]["fix"])
