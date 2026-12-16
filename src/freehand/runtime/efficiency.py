"""Opt-in lab accounting. One durable ledger per task, shared by cooperating Freehand processes."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any, Iterator

try:
    import fcntl
except ImportError:
    fcntl = None
    import msvcrt

HARD_LIMIT = 60
RESERVE = 5
TARGETS = (15, 30, 50)
MODES = ("auto", *(str(n) for n in (*TARGETS, HARD_LIMIT)))
REVIEWS = ("pending", "passed", "changes needed")
LINK_ENV = "FREEHAND_LAB_TASK"
OUTPUT_CHARS = 8000


class BudgetReached(Exception):
    """No inference was sent because a task limit or its auxiliary reserve was reached."""


def validate_config(config: dict[str, Any], *, active: bool) -> None:
    if "lab_efficiency" in config and type(config["lab_efficiency"]) is not bool:
        raise ValueError("lab_efficiency must be true or false")
    if config.get("lab_efficiency", active) and "tool_output_max_chars" in config:
        cap = config["tool_output_max_chars"]
        if type(cap) is not int or cap < 512:
            raise ValueError("tool_output_max_chars must be an integer of at least 512 with task efficiency")


def initial_target(task: str) -> int:
    # Look only at the person's request, never project instructions, and never ask a model to classify it.
    size = len(task.split())
    steps = len(re.findall(r"(?m)^\s*(?:[-*] |\d+[.)] )", task))
    return 50 if size >= 220 or steps >= 5 else 30 if size >= 70 or steps >= 3 else 15


class Ledger:
    def __init__(self, path: Path) -> None:
        self.path = path.resolve()

    def read(self) -> dict[str, Any]:
        try:
            return json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {"calls": {}, "input": 0, "cached": 0, "output": 0, "usage_reports": 0,
                    "mode": "auto", "target": None, "standards": "pending", "spec": "pending"}

    @contextlib.contextmanager
    def update(self) -> Iterator[dict[str, Any]]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(".lock").open("a+b") as lock:
            if fcntl is not None:
                fcntl.flock(lock, fcntl.LOCK_EX)
            else:
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            data = self.read()
            yield data
            temporary = self.path.with_suffix(".tmp")
            with temporary.open("w", encoding="utf-8") as stream:
                stream.write(json.dumps(data) + "\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)

    def classify(self, task: str) -> None:
        if self.read()["target"] is None:
            with self.update() as data:
                if data["target"] is None:
                    data["target"] = initial_target(task)

    def configure(self, key: str, value: str) -> None:
        choices = {"mode": MODES, "spec": REVIEWS}
        if value not in choices.get(key, ()):
            raise ValueError("Invalid lab mode or review status.")
        with self.update() as data:
            if key == "mode" and value != "auto" and int(value) < sum(data["calls"].values()):
                raise ValueError("The budget cannot be lower than the calls already used.")
            data[key] = value

    def review(self, status: str, report: str, evidence: str | None = None) -> tuple[str, str]:
        with self.update() as data:
            if status == "passed" and sum(data["calls"].values()) >= self.limit(data):
                status, report = "pending", "Task budget exhausted before Standards could approve completion."
            data["standards"] = status
            data["standards_report"] = report
            data["standards_evidence"] = evidence
        return status, report

    @staticmethod
    def limit(data: dict[str, Any]) -> int:
        return HARD_LIMIT if data["mode"] == "auto" else int(data["mode"])

    def snapshot(self) -> dict[str, Any]:
        data = self.read()
        used = sum(data["calls"].values())
        limit = self.limit(data)
        return {**data, "used": used, "limit": limit, "remaining": max(0, limit - used),
                "hard_limit": HARD_LIMIT, "reserve": RESERVE, "new_input": max(0, data["input"] - data["cached"])}

    def dispatch(self, purpose: str) -> int:
        with self.update() as data:
            used = sum(data["calls"].values())
            limit = self.limit(data)
            if used >= limit:
                raise BudgetReached(f"Task call limit reached ({used}/{limit}). Work is not marked complete.")
            target = (data["target"] or TARGETS[0]) if data["mode"] == "auto" else limit
            if purpose == "standards":
                if used + 1 >= limit:
                    raise BudgetReached("Not enough calls to review without exhausting the task budget.")
            elif purpose not in ("main", "delegated"):
                if used >= target - RESERVE or used + 1 >= HARD_LIMIT - RESERVE:
                    raise BudgetReached("Auxiliary calls paused to reserve calls for review and tests.")
            if purpose != "standards" and data["mode"] == "auto" and used >= target:
                data["target"] = next((n for n in TARGETS if n > used), HARD_LIMIT)
            data["calls"][purpose] = data["calls"].get(purpose, 0) + 1
            return used + 1

    def account(self, inp: int, cached: int, out: int) -> None:
        with self.update() as data:
            data["input"] += inp
            data["cached"] += cached
            data["output"] += out
            data["usage_reports"] += 1


class Repetitions:
    def __init__(self) -> None:
        self.recent: dict[str, tuple[bytes, int, int]] = {}

    def observe(self, command: str, path: Path, exit_code: int) -> bool:
        with path.open("rb") as stream:
            stream.seek(len(f"$ {command}\n".encode()))
            digest = hashlib.sha256()
            for chunk in iter(lambda: stream.read(65536), b""):
                digest.update(chunk)
        key = hashlib.sha256(command.encode()).hexdigest()
        result = digest.digest()
        previous, code, count = self.recent.pop(key, (b"", 0, 0))
        count = count + 1 if (result, exit_code) == (previous, code) else 1
        self.recent[key] = (result, exit_code, count)
        if len(self.recent) > 32:
            del self.recent[next(iter(self.recent))]
        return count == 3
