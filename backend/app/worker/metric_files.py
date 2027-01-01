"""One metric file per kind for all the worker children that have ended.

prometheus_client keeps a file per metric kind and process. A child's counters
and histograms must outlive it, so a worker that replaces its children every
few minutes gathered files until the file guard restarted it, about six times a
day on an idle install (issue 1008). The worker parent folds the files of ended
children into ``<kind>_ended.db`` instead: the totals stay, the files do not.

A scrape reads the directory between two steps of that, so both hold one lock:
a scrape sees every observation once, never twice or not at all.
"""
from __future__ import annotations

import contextlib
import os
from pathlib import Path
import re
import threading

import structlog

logger = structlog.get_logger("worker.metric_files")

FILES_LOCK = threading.Lock()
# The other gauge modes are per process (removed or kept as they are).
_CHILD_FILE = re.compile(r"(counter|histogram|summary|gauge_(?:sum|min|max|mostrecent))_([1-9][0-9]*)\.db")
_TAKEN_SUFFIX = ".folding"


def process_is_gone(pid: int) -> bool:
    """Only a definite "no such process" counts; a refused or failed probe does not."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except (OSError, OverflowError):
        return False
    return False


def _combined(kind: str, old: tuple[float, float] | None, new: tuple[float, float]) -> tuple[float, float]:
    if old is None:
        return new
    if kind == "gauge_mostrecent":
        return max(old, new, key=lambda sample: sample[1])
    if kind == "gauge_min":
        return min(old, new)
    if kind == "gauge_max":
        return max(old, new)
    return old[0] + new[0], 0.0


def _fold(kind: str, taken: Path, target: Path) -> None:
    from prometheus_client.mmap_dict import MmapedDict

    # Read whole first: a damaged file must not leave half of itself behind.
    samples = [(key, value, stamp) for key, value, stamp, _ in MmapedDict.read_all_values_from_file(str(taken))]
    known = {}
    if target.exists():
        known = {key: (value, stamp) for key, value, stamp, _ in MmapedDict.read_all_values_from_file(str(target))}
    total = MmapedDict(str(target))
    try:
        for key, value, stamp in samples:
            known[key] = _combined(kind, known.get(key), (value, stamp))
            total.write_value(key, *known[key])
    finally:
        total.close()


def fold_ended_children(metric_dir: Path) -> int:
    """Fold the files of ended children into one per kind. Returns how many were folded."""
    if os.name != "posix":
        return 0
    folded = 0
    with FILES_LOCK:
        try:
            files = sorted(metric_dir.glob("*.db"))
        except OSError:
            return 0
        for path in files:
            match = _CHILD_FILE.fullmatch(path.name)
            if match is None or path.is_symlink() or not path.is_file() or not process_is_gone(int(match[2])):
                continue
            # Out of the way first: a new child that gets this process id then starts a file of its own.
            taken = path.with_name(path.name + _TAKEN_SUFFIX)
            try:
                os.replace(path, taken)
                _fold(match[1], taken, metric_dir / f"{match[1]}_ended.db")
                taken.unlink()
                folded += 1
            except Exception as exc:  # noqa: BLE001 -- metrics must never stop a worker
                with contextlib.suppress(OSError):
                    if taken.exists() and not path.exists():
                        os.replace(taken, path)
                logger.warning("worker_metric_file_not_folded", file=path.name, error_type=type(exc).__name__)
    return folded


class WorkerCollector:
    """prometheus_client's collector, which waits for a fold in progress."""

    def __init__(self, registry, path: str) -> None:
        from prometheus_client import multiprocess

        self._files = multiprocess.MultiProcessCollector(None, path=path)
        registry.register(self)

    def collect(self):
        with FILES_LOCK:
            return list(self._files.collect())
