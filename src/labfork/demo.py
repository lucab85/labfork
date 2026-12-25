"""The demo story, and the benchmark. Both run the ordinary service and judge what they saw, not what was asked."""

from __future__ import annotations

import csv
import statistics
import time
from collections.abc import Callable
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Any

from .orchestrator.service import Service

tell = partial(print, flush=True)


class Wrong(RuntimeError):
    """The demo ran, and the result is not what LabFork promises."""


def demo(s: Service, template: str, scenario: str = "deployment", names: tuple[str, str] = ("demo-a", "demo-b"),
         keep: bool = False, say: Callable[[str], None] = tell) -> dict[str, Any]:
    """Fork two labs, change B, break A, reset A, and prove that A is back and B did not notice."""
    a, b = names
    s.must_be_free(a, b)
    steps: list[dict[str, Any]] = []
    begin = time.monotonic()

    def step(what: str, work: Callable[[], Any], detail: Callable[[Any], str] = lambda _: "") -> Any:
        say(f"\n>> {what}")
        start = time.monotonic()
        answer = work()
        seconds = round(time.monotonic() - start, 1)
        steps.append({"step": what, "seconds": seconds} | ({"detail": detail(answer)} if detail(answer) else {}))
        say(f"   done in {seconds}s {detail(answer)}")
        return answer

    def expect(what: str, seen: dict[str, Any], **wanted: Any) -> dict[str, Any]:
        wrong = {k: seen.get(k) for k, v in wanted.items() if seen.get(k) != v}
        if wrong:
            raise Wrong(f"{what}: {wrong}, wanted {wanted}; {seen.get('why', '')}")
        return seen

    def nodes(lab: Any) -> str:
        return ", ".join(f"{n} {r.address}" for n, r in lab.nodes.items())

    report: dict[str, Any] = {"report": "demo", "started": datetime.now(UTC).isoformat(), "real_provider": s.p.real,
                              "provider": s.p.version(), "slow": s.slow, "template": template, "scenario": scenario, "steps": steps}
    made = []
    try:
        first = {}
        for name in (a, b):
            made.append(name)
            first[name] = step(f"fork {name}", lambda n=name: s.lab_fork(n, template), nodes).generation
        step(f"{b}: a learner writes their own work", lambda: s.guest(b).change(f"work of {b}"))
        step(f"{a}: break it ({scenario})", lambda: s.lab_break(a, scenario), lambda r: r["broken"])
        broken = step(f"{a}: look", lambda: s.lab_status(a), lambda r: r.get("why", "")[:160])
        if broken["healthy"] and broken["at_baseline"]:
            raise Wrong(f"{a} was broken and still looks right")
        report["broken"] = broken
        step(f"{a}: reset", lambda: s.lab_reset(a), nodes)
        report[a] = step(f"{a}: is it back at the baseline?", lambda: expect(
            a, s.lab_status(a, 60), healthy=True, at_baseline=True, generation=first[a] + 1), lambda r: "yes, healthy, checksum equal")
        seen = step(f"{b}: is its work still there?", lambda: expect(
            b, s.lab_status(b, 60), healthy=True, generation=first[b]), lambda r: "yes, healthy, same machines")
        if (state := s.guest(b).state()) != f"work of {b}":
            raise Wrong(f"{b} holds {state!r}")
        report[b] = seen
        report["verify"] = step("both labs healthy and isolated, nothing unreferenced", s.verify)
        if not report["verify"]["passed"]:
            raise Wrong(f"verify: {report['verify']}")
        report["verdict"] = "passed"
    except Exception as error:
        report |= {"verdict": "failed", "error": f"{type(error).__name__}: {error}"}
        say(f"\nFAILED: {report['error']}")
    finally:
        if not keep:
            for name in made:
                try:
                    if s.journal.lab(name):
                        step(f"destroy {name}", lambda n=name: s.lab_destroy(n))
                except Exception as error:
                    report |= {"verdict": "failed", "cleanup_error": str(error)}
        report["seconds"] = round(time.monotonic() - begin, 1)
        report["finished"] = datetime.now(UTC).isoformat()
    if not s.p.real:
        report["verdict"] += " (fake provider: proves nothing about Virtax)"
    return report


def bench(s: Service, template: str, times: int, out: Path, environment: str, say: Callable[[str], None] = tell,
          manifest: Path | None = None, architecture: str = "arm64", cold: int = 0) -> dict[str, Any]:
    """Fork, reset and destroy one lab `times` times. Every attempt is in the CSV, failures too.

    The first `cold` rounds also build the same cluster from nothing, which is what a fork saves.
    """
    rows: list[dict[str, Any]] = []
    name = "bench"
    s.must_be_free(name)
    for i in range(1, times + 1):
        def build() -> None:
            s.template_delete(s.template_create(manifest, architecture).id)  # type: ignore[arg-type,union-attr]

        rounds: list[tuple[str, Callable[[], Any]]] = [("cold build", build)] if manifest and i <= cold else []
        for kind, work in (*rounds, ("fork", lambda: s.lab_fork(name, template)), ("reset", lambda: s.lab_reset(name)),
                           ("destroy", lambda: s.lab_destroy(name))):
            start, error = time.monotonic(), ""
            try:
                work()
            except Exception as failure:
                error = f"{type(failure).__name__}: {failure}"[:300]
            total = round(time.monotonic() - start, 3)
            wanted = "template create" if kind == "cold build" else f"lab {kind}"
            op = next((o for o in reversed(s.journal.operations(5)) if o.kind == wanted), None)
            marks = op.timings if op else {}
            total = marks.get("finished", total)  # without what came after the operation itself
            rows.append({"iteration": i, "operation": kind, "ok": not error, "total": total} | {
                m: marks.get(m, "") for m in ("disks_copied", "machines_running", "kubernetes_ready", "workload_ready",
                                              "isolation_checked", "swapped")} | {"error": error})
            say(f"{i}/{times} {kind}: {'ok' if not error else error} {total}s")
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as file:
        writer = csv.DictWriter(file, list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return {"report": "bench", "environment": environment, "real_provider": s.p.real, "provider": s.p.version(), "slow": s.slow,
            "template": template, "iterations": times, "raw": out.name, "operations": summary(rows)}


def summary(rows: list[dict[str, Any]]) -> dict[str, Any]:
    answer: dict[str, Any] = {}
    for kind in dict.fromkeys(r["operation"] for r in rows):
        mine = [r for r in rows if r["operation"] == kind]
        good = [r for r in mine if r["ok"]]
        entry: dict[str, Any] = {"n": len(mine), "failed": len(mine) - len(good)}
        for milestone in ("disks_copied", "machines_running", "kubernetes_ready", "workload_ready", "swapped", "total"):
            values = sorted(r[milestone] for r in good if r.get(milestone) not in ("", None))
            if values:
                entry[milestone] = {
                    "median": round(statistics.median(values), 3), "min": values[0], "max": values[-1],
                    # nearest rank; with few samples it is simply the largest
                    "p95": values[max(0, -(-len(values) * 95 // 100) - 1)]}
        answer[kind] = entry
    return answer
