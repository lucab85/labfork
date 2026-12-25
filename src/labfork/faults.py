"""Injected faults, to prove what happens when something breaks. Off unless LABFORK_FAULT is set.

LABFORK_FAULT="fail:capture.agent" makes that step fail; "crash:swapped" ends the process there without any
cleanup, as a power cut would. The steps are the names the orchestrator passes to `at`.
"""

from __future__ import annotations

import os


class InjectedFault(RuntimeError):
    pass


def at(step: str) -> None:
    how, _, where = os.environ.get("LABFORK_FAULT", "").partition(":")
    if where != step:
        return
    if how == "crash":
        os._exit(137)
    raise InjectedFault(f"injected fault at {step}")
