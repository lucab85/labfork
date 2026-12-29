"""Expected states: ask the cluster, compare with the answer that counts as right.

The same checks say that an add-on is ready and that an exercise is solved.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass

from .domain.manifest import Check
from .provider.base import ExecResult

Run = Callable[[str, list[str], float], ExecResult]
"""(node, command, deadline) -> what it said. A guest's `exec`."""


@dataclass(frozen=True)
class Verdict:
    name: str
    ok: bool
    got: str
    wanted: str

    def line(self) -> dict[str, object]:
        return asdict(self)


def wanted(check: Check) -> str:
    if check.equals is not None:
        return f"equals {check.equals!r}"
    if check.matches is not None:
        return f"matches /{check.matches}/"
    return f"at least {check.at_least:g}"


def right(check: Check, got: str) -> bool:
    if got.startswith((FAILED, "(no answer")):
        return False
    if check.equals is not None:
        return got == check.equals
    if check.matches is not None:
        return re.search(check.matches, got) is not None
    try:
        return float(got) >= float(check.at_least or 0)
    except ValueError:
        return False


FAILED = "(exit "
"""How the answer of a command that failed begins. Such an answer is never right, whatever was expected."""


def ask(check: Check, run: Run, kubectl: str) -> str:
    """The answer now. A command that fails is an answer too: its error, marked."""
    command = ["sh", "-c", f"{kubectl} {check.kubectl}" if check.kubectl else check.sh]
    try:
        done = run(check.node, command, check.takes_seconds)
    except Exception as error:  # the provider did not answer: that is not the state that was asked for
        return f"(no answer: {error})"
    out = done.stdout.strip()
    return out if done.code == 0 else f"(exit {done.code}) {out or done.stderr.strip()}"[:400]


def evaluate(check: Check, run: Run, kubectl: str, patience: bool = True, slow: float = 1) -> Verdict:
    """Ask until the answer is right or the check's time is over. Without patience, ask once."""
    end = time.monotonic() + (check.within_seconds * slow if patience else 0)
    while True:
        got = ask(check, run, kubectl)
        if right(check, got) or time.monotonic() >= end:
            return Verdict(check.name, right(check, got), got[:400], wanted(check))
        time.sleep(1)


def evaluate_all(checks: Iterable[Check], run: Run, kubectl: str, patience: bool = True, slow: float = 1) -> list[Verdict]:
    checks = list(checks)
    if not checks:
        return []
    together = [c for c in checks if not c.alone]
    verdicts: dict[int, Verdict] = {}
    if together:
        with ThreadPoolExecutor(min(8, len(together))) as pool:
            verdicts.update(zip(map(id, together), pool.map(lambda c: evaluate(c, run, kubectl, patience, slow), together), strict=True))
    for check in checks:  # one that changes what the others read: after them, one at a time
        if check.alone:
            verdicts[id(check)] = evaluate(check, run, kubectl, patience, slow)
    return [verdicts[id(c)] for c in checks]
