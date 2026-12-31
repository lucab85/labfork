"""The labfork command. Exit codes: 0 success, 1 failed or blocked, 2 usage, invalid input or refused."""

from __future__ import annotations

import argparse
import json
import os
import platform
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from .domain.manifest import OverBudget, load
from .domain.policy import LimitReached, Policy
from .guest import SCENARIOS

# doctor runs ssh as a child process; gRPC's fork handlers only add noise there
os.environ.setdefault("GRPC_ENABLE_FORK_SUPPORT", "0")
STATE = Path(os.environ.get("LABFORK_STATE", "~/.local/state/labfork")).expanduser()
ARCHITECTURES = ("arm64", "x86-64")
HERE = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x86-64"


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="labfork", description="Fork and reset multi-node Kubernetes labs on Virtax")
    commands = top.add_subparsers(dest="command", required=True)

    def add(to: Any, name: str, help: str, key: bool = False, dry: bool = False) -> argparse.ArgumentParser:
        made: argparse.ArgumentParser = to.add_parser(name, help=help)
        if key:
            made.add_argument("--key", help="idempotency key: the same key does the work once")
        if dry:
            made.add_argument("--dry-run", action="store_true", help="check and say what would happen; change nothing")
        return made

    doctor = add(commands, "doctor", "prove the real provider works: create, capture, fork, isolate, remove")
    doctor.add_argument("--host", metavar="SSH", help="also check the worker host over ssh")
    doctor.add_argument("--architecture", choices=ARCHITECTURES, default=HERE)
    doctor.add_argument("--start", choices=("memory", "disk"), default="memory",
                        help="how forks begin; disk does not test memory restore and never answers a full go")
    doctor.add_argument("--memory", type=int, default=256, metavar="MIB", help="memory of each test machine")
    doctor.add_argument("--deadline", type=float, default=60, metavar="SECONDS", help="time limit of each step; raise it on a slow host")
    doctor.add_argument("--report", type=Path, help="write the JSON report here")
    add(commands, "validate", "check a template manifest and its budget; provisions nothing").add_argument("manifest", type=Path)

    template = commands.add_parser("template", help="build, capture and remove templates").add_subparsers(dest="action", required=True)
    create = add(template, "create", "build the source cluster of a new template version and prove its baseline", key=True, dry=True)
    create.add_argument("manifest", type=Path)
    create.add_argument("--architecture", choices=ARCHITECTURES, default=HERE, help="of the Virtax worker")
    capture = add(template, "capture", "quiesce the source, capture every node, publish all points together", key=True)
    capture.add_argument("template")
    capture.add_argument("--keep-source", action="store_true", help="leave the source machines running (they keep their memory)")
    add(template, "list", "list the templates")
    add(template, "warm", "load a template into the host's memory again, as after a restart of the host").add_argument("template")
    add(template, "delete", "remove a template that no lab uses").add_argument("template")
    add(template, "prune", "remove failed and old versions that no lab uses", dry=True).add_argument(
        "--unused", action="store_true", help="also the templates that no exercise in the exercises directory names or is made of")

    lab = commands.add_parser("lab", help="fork, use, reset and remove labs").add_subparsers(dest="action", required=True)
    fork = add(lab, "fork", "make a new lab from a template", key=True, dry=True)
    fork.add_argument("name", nargs="+", help="one name, or several for a class: those are made side by side")
    fork.add_argument("--template", default="k3s-two-node", help="a name (its newest ready version) or name-vN")
    fork.add_argument("--ttl", type=float, metavar="MINUTES", help="destroyed by `labfork cleanup` after this time")
    add(lab, "list", "list the labs")
    ex = commands.add_parser("exercise", help="put an exercise into a lab and check whether it is solved (LABFORK_EXERCISES)") \
        .add_subparsers(dest="action", required=True)
    add(ex, "list", "the exercises there are")
    add(ex, "show", "an exercise's task").add_argument("exercise")
    for name, about in (("start", "put the exercise into the lab"), ("check", "is it solved? exit 0 if it is"),
                        ("solve", "run the exercise's own solution, to test the validator")):
        one = add(ex, name, about)
        one.add_argument("name", metavar="LAB")
        one.add_argument("exercise")
    ready = add(ex, "ready", "capture a template with the exercise begun in it: its copies need no start script")
    ready.add_argument("exercise", nargs="+")
    test = add(ex, "test", "prove an exercise in a new lab: not solved after the start, solved after the solution, gone after a reset")
    test.add_argument("exercise", nargs="+")
    test.add_argument("--template", default="", help="default: the exercise's own template, or k3s-two-node")
    test.add_argument("--report", type=Path)
    add(lab, "status", "ask the lab's machines how they are now").add_argument("name")
    run = add(lab, "exec", "run a command on a node: labfork lab exec NAME -- k3s kubectl get nodes")
    run.add_argument("name")
    run.add_argument("--node", default="server")
    run.add_argument("--deadline", type=float, default=60)
    run.add_argument("argv", nargs="+", metavar="COMMAND")
    reset = add(lab, "reset", "replace the lab by a fresh one from the same points, once that one is healthy", key=True, dry=True)
    reset.add_argument("name")
    add(lab, "destroy", "remove the lab and everything it owns", key=True, dry=True).add_argument("name")
    broken = add(lab, "break", "break the lab on purpose: " + "; ".join(f"{k}: {v}" for k, v in SCENARIOS.items()))
    broken.add_argument("name")
    broken.add_argument("--scenario", choices=tuple(SCENARIOS), default="deployment")
    add(lab, "hibernate", "write the lab's memory to disk and free it").add_argument("name")
    add(lab, "wake", "bring a hibernated lab back and prove it healthy").add_argument("name")
    save = add(lab, "save", "hibernate the lab and keep it beyond its ttl; `cleanup` destroys it when the days are over")
    save.add_argument("name")
    save.add_argument("--days", type=float, help="default and most: LABFORK_MAX_SAVED_DAYS (7)")
    resume = add(lab, "resume", "wake a saved lab, prove it healthy and give it a normal ttl again")
    resume.add_argument("name")
    resume.add_argument("--ttl", type=float, metavar="MINUTES", help="as for `lab fork`")

    verify = add(commands, "verify", "check that every ready lab is healthy and isolated, and that nothing is left over")
    verify.add_argument("--wait", type=float, default=60, metavar="SECONDS",
                        help="how long a lab that is being removed may take to go before it counts as a failure (default 60)")
    demo = add(commands, "demo", "the whole story: template if needed, two forks, break one, reset it, prove both")
    demo.add_argument("--manifest", type=Path, default=Path("templates/k3s-two-node.yaml"))
    demo.add_argument("--architecture", choices=ARCHITECTURES, default=HERE)
    demo.add_argument("--scenario", choices=tuple(SCENARIOS), default="deployment")
    demo.add_argument("--keep", action="store_true", help="leave the two labs running")
    demo.add_argument("--report", type=Path)
    bench = add(commands, "bench", "fork, reset and destroy a lab N times; raw CSV and a summary")
    bench.add_argument("--template", default="k3s-two-node")
    bench.add_argument("--times", type=int, default=10)
    bench.add_argument("--cold", type=int, default=0, metavar="N", help="in the first N rounds, also build the cluster from nothing")
    bench.add_argument("--manifest", type=Path, default=Path("templates/k3s-two-node.yaml"), help="what --cold builds")
    bench.add_argument("--architecture", choices=ARCHITECTURES, default=HERE)
    bench.add_argument("--environment", required=True, help="what it ran on, in words; it goes into the report")
    bench.add_argument("--out", type=Path, default=Path("bench"), help="path without suffix for the .csv and .json")
    dashboard = add(commands, "dashboard", "a read-only page on this computer: labs, templates, operations")
    dashboard.add_argument("--port", type=int, default=8787)
    clean = add(commands, "cleanup", "undo interrupted work and destroy expired labs")
    clean.add_argument("--all", action="store_true", help="remove EVERYTHING this journal owns, templates too")
    clean.add_argument("--strays", action="store_true", help="remove every resource labelled owner=labfork, whichever journal made it")
    clean.add_argument("--yes", action="store_true", help="really do --all or --strays; without it, only list")
    return top


def show(value: Any) -> None:
    print(json.dumps(value, indent=2, default=str))


def lab_line(lab: Any) -> dict[str, Any]:
    return {"lab": lab.id, "template": lab.template, "state": str(lab.state), "generation": lab.generation,
            "nodes": {n: r.address for n, r in lab.nodes.items()}} | ({"error": lab.error} if lab.error else {}) | (
                {"saved_until": datetime.fromtimestamp(lab.saved_until, UTC).isoformat(timespec="seconds")} if lab.saved else {})


def template_line(t: Any) -> dict[str, Any]:
    return {"template": t.id, "state": str(t.state), "architecture": t.architecture, "k3s": t.versions.get("k3s"),
            "points": list(t.points), "baseline": t.expected[:12]} | ({"error": t.error} if t.error else {})


def write(path: Path | None, report: dict[str, Any]) -> None:
    if path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2) + "\n")


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "validate":
            manifest = load(args.manifest)
            manifest.check_budget(Policy.from_env().budget)
            print(f"{manifest.name}: valid, {len(manifest.nodes)} nodes, within budget")
            return 0
        if args.command == "exercise" and args.action in ("list", "show"):
            from . import exercises

            if args.action == "list":
                show([{"exercise": e.name, "title": e.title, "source": e.source, "needs": list(e.needs)} for e in exercises.every()])
            else:
                print(exercises.find(args.exercise).task.rstrip())
            return 0
        if args.command == "dashboard":
            from .dashboard import serve

            serve(STATE, args.port)
            return 0
        return with_provider(args)
    except (ValidationError, OverBudget, LimitReached, ValueError, FileNotFoundError) as error:
        print(f"refused: {error}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\ninterrupted: the next labfork command undoes what was left half done (or: labfork cleanup)", file=sys.stderr)
        return 1
    except RuntimeError as error:  # the provider's errors, an unhealthy cluster, a busy journal
        print(f"failed: {error}", file=sys.stderr)
        return 1


def with_provider(args: argparse.Namespace) -> int:
    from .provider.virtax_sdk import VirtaxProvider  # only commands that need the provider load the SDK

    provider = VirtaxProvider()
    try:
        if args.command == "doctor":
            return run_doctor(provider, args)
        if args.command == "cleanup" and args.strays:
            return strays(provider, args.yes)
        from .k3s import guest_for
        from .orchestrator.service import Service
        from .store.journal import Journal

        journal = Journal(STATE)
        try:
            service = Service(provider, journal, Policy.from_env(), guest_for, say=lambda line: print(line, file=sys.stderr))
            service.patience = 60.0  # another process may make a copy just now
            return dispatch(service, args)
        finally:
            journal.close()
    finally:
        provider.close()


def dispatch(s: Any, args: argparse.Namespace) -> int:
    match args.command, getattr(args, "action", ""):
        case "template", "create":
            made = s.template_create(args.manifest, args.architecture, args.key, args.dry_run)
            show(made if args.dry_run else template_line(made))
        case "template", "capture":
            show(template_line(s.template_capture(args.template, args.keep_source, args.key)))
        case "template", "list":
            show([template_line(t) for t in s.journal.templates()])
        case "template", "delete":
            s.template_delete(args.template)
        case "template", "warm":
            show({"template": args.template, "warm": s.template_warm(args.template)})
        case "template", "prune":
            wanted = None
            if args.unused:
                from . import exercises
                from .orchestrator.service import Refused
                every = exercises.every()
                if not every:  # an empty or wrong LABFORK_EXERCISES would make every template count as unused
                    raise Refused(f"no exercises in {exercises.home()}: --unused would remove every template")
                wanted = {e.template for e in every} | {exercises.ready_name(e.name) for e in every}
            show(s.template_prune(args.dry_run, wanted))
        case "lab", "fork":
            if len(args.name) > 1:
                if args.key or args.dry_run:
                    raise ValueError("--key and --dry-run are for one lab at a time")
                all_made = s.lab_fork_many(args.name, args.template, args.ttl)
                show([lab_line(lab) for lab in all_made])
                return 0 if all(str(lab.state) == "ready" for lab in all_made) else 1
            made = s.lab_fork(args.name[0], args.template, args.ttl, args.key, args.dry_run)
            show(made if args.dry_run else lab_line(made))
        case "exercise", "start" | "check" | "solve":
            from . import exercises

            exercise, guest = exercises.find(args.exercise), s.guest(args.name)
            if args.action == "start":
                begins = exercises.start(guest, exercise)
                started = all(v.ok for v in begins)
                show({"exercise": exercise.name, "lab": args.name, "started": started, "starts_with": [v.line() for v in begins]})
                return 0 if started else 1
            if args.action == "solve":
                exercises.solve(guest, exercise)
            answer = exercises.check(guest, exercise, patience=args.action == "solve")
            show(answer | {"lab": args.name})
            return 0 if answer["solved"] else 1
        case "exercise", "ready":
            from . import exercises

            made, failed = {}, {}
            for name in args.exercise:
                try:
                    made[name] = exercises.make_ready(s, exercises.find(name)).id
                except Exception as error:  # noqa: BLE001 - the others go on
                    failed[name] = str(error)[:500]
            show({"made": made, "failed": failed})
            return 1 if failed else 0
        case "exercise", "test":
            from .exercises_test import prove

            results = [prove(s, name, args.template) for name in args.exercise]
            write(args.report, {"report": "exercise test", "exercises": results})
            show([{k: r[k] for k in ("exercise", "passed", "seconds", "failed_at") if k in r} for r in results])
            return 0 if all(r["passed"] for r in results) else 1
        case "lab", "list":
            show([lab_line(lab) for lab in s.journal.labs()])
        case "lab", "status":
            seen = s.lab_status(args.name)
            show(seen)
            return 0 if seen["healthy"] else 1
        case "lab", "exec":
            done = s.guest(args.name).exec(args.node, args.argv, args.deadline)
            sys.stdout.write(done.stdout)
            sys.stderr.write(done.stderr)
            return int(done.code)
        case "lab", "reset":
            made = s.lab_reset(args.name, args.key, args.dry_run)
            show(made if args.dry_run else lab_line(made))
        case "lab", "destroy":
            show(s.lab_destroy(args.name, args.key, args.dry_run))
        case "lab", "break":
            show(s.lab_break(args.name, args.scenario))
        case "lab", "hibernate":
            show(lab_line(s.lab_hibernate(args.name)))
        case "lab", "wake":
            show(lab_line(s.lab_wake(args.name)))
        case "lab", "save":
            show(lab_line(s.lab_save(args.name, args.days)))
        case "lab", "resume":
            show(lab_line(s.lab_resume(args.name, args.ttl)))
        case "verify", _:
            seen = s.verify(args.wait)
            show(seen)
            return 0 if seen["passed"] else 1
        case "demo", _:
            return run_demo(s, args)
        case "bench", _:
            from .demo import bench

            report = bench(s, args.template, args.times, args.out.with_suffix(".csv"), args.environment,
                           manifest=args.manifest, architecture=args.architecture, cold=args.cold)
            write(args.out.with_suffix(".json"), report)
            show(report["operations"])
            return 1 if any(o["failed"] for o in report["operations"].values()) else 0
        case "cleanup", _:
            if not args.all:
                show(s.cleanup())
            elif args.yes:
                removed, left = s.teardown()
                show({"removed": removed, "left_behind": left})
                return 1 if left else 0
            else:
                for r in s.p.inventory({"owner": "labfork", "journal": s.journal.id}):
                    print(f"{r.kind:8} {r.id}  {r.name}")
    return 0


def run_demo(s: Any, args: argparse.Namespace) -> int:
    from .demo import demo
    from .domain.model import TemplateState

    name = load(args.manifest).name
    if not any(t.name == name and t.state == TemplateState.READY for t in s.journal.templates()):
        if not any(t.name == name and t.state == TemplateState.PREPARED for t in s.journal.templates()):
            print(f">> no template yet: building {name} (once)")
            s.template_create(args.manifest, args.architecture)
        print(">> capturing it")
        s.template_capture(name)
    report = demo(s, name, args.scenario, keep=args.keep)
    write(args.report, report)
    print(f"\nverdict: {report['verdict']} in {report['seconds']}s")
    return 0 if report["verdict"] == "passed" else 1


def run_doctor(provider: Any, args: argparse.Namespace) -> int:
    from .doctor import Doctor

    report = Doctor(provider, args.architecture, args.start, args.deadline, args.memory).examine(args.host)
    for c in report["checks"]:
        print(f"{c['status']:8} {c.get('seconds', 0):8.3f}s  {c['check']}")
        if "reason" in c:
            print(f"{'':19}{c['reason']}")
    for line in report["left_behind"]:
        print(f"LEFT BEHIND: {line}")
    print(f"verdict: {report['verdict']}")
    write(args.report, report)
    return 0 if report["verdict"].startswith("go") else 1


def strays(provider: Any, yes: bool) -> int:
    from .cleanup import cleanup

    owned = {"owner": "labfork"}
    if not yes:
        for r in provider.inventory(owned):
            print(f"{r.kind:8} {r.id}  {r.name}")
        return 0
    removed, left = cleanup(provider, owned)
    print(f"removed {len(removed)}")
    for line in left:
        print(f"LEFT BEHIND: {line}")
    return 1 if left else 0
