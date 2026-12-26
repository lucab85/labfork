"""Prove an exercise on a real lab: the validator must say no before the solution and yes after it."""

from __future__ import annotations

import time
from typing import Any

from . import exercises


def prove(service: Any, name: str, template: str = "") -> dict[str, Any]:
    """A new lab, the exercise, its checks, its solution, a reset. Answers each step with what was seen."""
    exercise = exercises.find(name)
    template = template or exercise.template or "k3s-two-node"
    lab = f"x-{name}"[:20].rstrip("-")
    began, steps = time.monotonic(), []
    report: dict[str, Any] = {"exercise": name, "title": exercise.title, "lab": lab, "template": template, "passed": False, "steps": steps}

    def step(what: str, ok: bool, seen: Any = None) -> bool:
        steps.append({"step": what, "ok": ok} | ({"seen": seen} if seen is not None else {}))
        if not ok:
            report["failed_at"] = what
        return ok

    try:
        made = service.lab_fork(lab, template)
        has = {a["name"] for t in service.journal.templates() if t.id == made.template for a in t.manifest.get("addons", [])}
        missing = [a for a in exercise.needs if a not in has]
        if not step("the template has what the exercise needs", not missing, missing or None):
            return report
        guest = service.guest(lab)
        before = exercises.check(guest, exercise, patience=False)
        step("a new lab is in a known state before the start", True, {"solved": before["solved"]})
        begins = exercises.start(guest, exercise)
        if not step("the start puts the fault in", all(v.ok for v in begins), [v.line() for v in begins]):
            return report
        broken = exercises.check(guest, exercise, patience=False)
        if not step("the validator says not solved", not broken["solved"], broken["checks"]):
            return report
        exercises.solve(guest, exercise)
        fixed = exercises.check(guest, exercise)
        if not step("the validator says solved after the solution", fixed["solved"], fixed["checks"]):
            return report
        service.lab_reset(lab)
        state = service.lab_status(lab)
        if not step("a reset gives the first state back", bool(state["healthy"]) and bool(state.get("at_baseline")),
                    {k: state.get(k) for k in ("healthy", "at_baseline", "why")}):
            return report
        report["passed"] = True
        return report
    except Exception as error:
        step("no error", False, f"{type(error).__name__}: {error}"[:800])
        return report
    finally:
        report["seconds"] = round(time.monotonic() - began, 1)
        try:
            service.lab_destroy(lab)
        except Exception as error:  # the report matters more; cleanup finds what is left
            report["left"] = str(error)
