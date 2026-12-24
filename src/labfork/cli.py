"""The labfork command. Exit codes: 0 success, 1 failed or blocked, 2 usage or invalid input."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from .domain.manifest import Budget, load

# doctor runs ssh as a child process; gRPC's fork handlers only add noise there
os.environ.setdefault("GRPC_ENABLE_FORK_SUPPORT", "0")


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(prog="labfork", description="Fork and reset multi-node Kubernetes labs on Virtax")
    commands = top.add_subparsers(dest="command", required=True)
    doctor = commands.add_parser("doctor", help="prove the real provider works: create, capture, fork, isolate, remove")
    doctor.add_argument("--host", metavar="SSH", help="also check the worker host over ssh")
    doctor.add_argument("--architecture", choices=("arm64", "x86-64"), default="arm64")
    doctor.add_argument("--start", choices=("memory", "disk"), default="memory",
                        help="how forks begin; disk does not test memory restore and never answers a full go")
    doctor.add_argument("--memory", type=int, default=256, metavar="MIB", help="memory of each test machine")
    doctor.add_argument("--deadline", type=float, default=60, metavar="SECONDS",
                        help="time limit of each step; raise it on a slow host")
    doctor.add_argument("--report", type=Path, help="write the JSON report here")
    validate = commands.add_parser("validate", help="check a template manifest and its budget; provisions nothing")
    validate.add_argument("manifest", type=Path)
    clean = commands.add_parser("cleanup", help="remove every resource labelled owner=labfork")
    clean.add_argument("--yes", action="store_true", help="really remove; without it, only list")
    return top


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    if args.command == "validate":
        try:
            manifest = load(args.manifest)
            manifest.check_budget(Budget())
        except (OSError, ValueError) as error:
            print(f"refused: {error}", file=sys.stderr)
            return 2
        print(f"{manifest.name}: valid, {len(manifest.nodes)} nodes, within budget")
        return 0

    from .provider.virtax_sdk import VirtaxProvider  # only commands that need the provider load the SDK

    provider = VirtaxProvider()
    try:
        if args.command == "doctor":
            from .doctor import Doctor

            report = Doctor(
                provider, args.architecture, args.start, args.deadline, args.memory).examine(args.host)
            for c in report["checks"]:
                print(f"{c['status']:8} {c.get('seconds', 0):8.3f}s  {c['check']}")
                if "reason" in c:
                    print(f"{'':19}{c['reason']}")
            for line in report["left_behind"]:
                print(f"LEFT BEHIND: {line}")
            print(f"verdict: {report['verdict']}")
            if args.report:
                args.report.parent.mkdir(parents=True, exist_ok=True)
                args.report.write_text(json.dumps(report, indent=2) + "\n")
            return 0 if report["verdict"].startswith("go") else 1

        from .cleanup import cleanup

        owned = {"owner": "labfork"}
        if not args.yes:
            for r in provider.inventory(owned):
                print(f"{r.kind:8} {r.id}  {r.name}")
            return 0
        removed, left = cleanup(provider, owned)
        print(f"removed {len(removed)}")
        for line in left:
            print(f"LEFT BEHIND: {line}")
        return 1 if left else 0
    finally:
        provider.close()
