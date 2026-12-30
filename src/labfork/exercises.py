"""Exercises: a fault or a task put into a lab, and a validator that says whether it is solved.

An exercise is a folder with exercise.yaml and the files it names. The folders live outside this repository if the
operator wants: LABFORK_EXERCISES names their parent (default ./exercises).
"""

from __future__ import annotations

import hashlib
import os
import shlex
from pathlib import Path
from typing import Any

import yaml
from pydantic import Field

from . import checks
from .domain.manifest import Check, Name, Strict
from .guest import Guest

HOME = "/opt/labfork/exercises"


class Exercise(Strict):
    name: Name
    title: str = Field(min_length=3)
    source: str = ""
    """Where it comes from: course and lesson."""
    template: str = ""
    """The template it is made for. `exercise test` forks this one if no other is named."""
    needs: tuple[str, ...] = ()
    """Add-ons the template must have."""
    task: str = Field(min_length=10)
    """What the learner reads."""
    files: tuple[str, ...] = ()
    texts: dict[str, str] = {}
    start: str
    """Shell on the server, in the folder with the files: puts the lab into the state the task begins with."""
    starts_with: tuple[Check, ...] = ()
    """States that hold right after the start: the fault is really there."""
    solved: tuple[Check, ...] = Field(min_length=1)
    """The validator: expected states of a solved exercise."""
    solution: str = ""
    """Shell on the server that solves it. Used to test the validator, and as the answer key."""
    breaks_workload: bool = False
    """The fault takes away the way to the demo workload (cluster DNS, the CNI), which a lab's health asks for. A ready
    template of such an exercise is checked without that question."""
    breaks_nodes: bool = False
    """The fault leaves the nodes NotReady (no CNI). A ready template is then checked only for its nodes' addresses and its API."""


def home() -> Path:
    return Path(os.environ.get("LABFORK_EXERCISES", "exercises")).expanduser()


def load(folder: Path) -> Exercise:
    if not (folder / "exercise.yaml").is_file():
        raise ValueError(f"no exercise {folder.name!r}: {folder}/exercise.yaml is not there")
    raw = yaml.safe_load((folder / "exercise.yaml").read_text())
    names = raw.get("files", [])
    if any(Path(n).is_absolute() or ".." in Path(n).parts for n in names):
        raise ValueError(f"exercise {folder.name}: files must be in its folder")
    # lib.sh beside the exercises' folders: helpers every script and every `sh` check of every exercise may use, in bash
    prelude = (folder.parent / "lib.sh").read_text() if (folder.parent / "lib.sh").is_file() else ""
    if prelude:
        def bash(script: str) -> str:
            return "bash -c " + shlex.quote(f"{prelude}\n{script}")
        for key in ("start", "solution"):
            if raw.get(key):
                raw[key] = bash("set -eu\n" + raw[key])
        for key in ("starts_with", "solved"):
            raw[key] = [c | {"sh": bash(c["sh"])} if c.get("sh") else c for c in raw.get(key, [])]
    return Exercise.model_validate(raw | {"name": folder.name, "texts": {n: (folder / n).read_text() for n in names}})


def every(parent: Path | None = None) -> list[Exercise]:
    parent = parent or home()
    return [load(f) for f in sorted(parent.iterdir()) if (f / "exercise.yaml").is_file()] if parent.is_dir() else []


def find(name: str) -> Exercise:
    return load(home() / name)


def _folder(e: Exercise) -> str:
    return f"{HOME}/{e.name}"


def start(guest: Guest, e: Exercise) -> list[checks.Verdict]:
    """Put the files on the server and run the start script. Answers the states it must begin with."""
    guest.exec("server", ["mkdir", "-p", _folder(e)], 15).ok()
    for name in e.files:
        guest.put("server", f"{_folder(e)}/{Path(name).name}", e.texts[name].encode())
    _run(guest, e, "start.sh", e.start)
    return checks.evaluate_all(e.starts_with, guest.exec, guest.kubectl_command)


def check(guest: Guest, e: Exercise, patience: bool = True) -> dict[str, Any]:
    verdicts = checks.evaluate_all(e.solved, guest.exec, guest.kubectl_command, patience)
    return {"exercise": e.name, "solved": all(v.ok for v in verdicts), "checks": [v.line() for v in verdicts]}


def solve(guest: Guest, e: Exercise) -> None:
    if not e.solution:
        raise ValueError(f"exercise {e.name} has no solution script")
    _run(guest, e, "solution.sh", e.solution)


def digest(name: str) -> str:
    """What the files of an exercise hold, their names and their content: it changes only when one of them does. A ready template
    made for another digest is of an older exercise. Dates do not count: a new copy of the same files is the same exercise."""
    folder, h = home() / name, hashlib.sha256()
    for f in sorted(p for p in folder.rglob("*") if p.is_file()):
        h.update(f.relative_to(folder).as_posix().encode() + b"\0" + hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()[:16]


def ready_name(name: str) -> str:
    """The template that has this exercise's fault in it already."""
    return f"ready-{name}"


def make_ready(service: Any, e: Exercise, lab: str = "make-ready") -> Any:
    """Captures a lab in which the exercise has begun: a copy of it needs no start script, only the time of a copy."""
    service.must_be_free(lab)
    try:
        if str(service.lab_fork(lab, e.template).state) != "ready":
            raise RuntimeError(service.journal.lab(lab).error)
        guest = service.guest(lab)
        if wrong := [v.name for v in start(guest, e) if not v.ok]:
            raise RuntimeError(f"{e.name} does not begin as it must: {', '.join(wrong)}")
        if check(guest, e, patience=False)["solved"]:
            raise RuntimeError(f"{e.name} counts as solved before anybody has worked on it")
        guest.exec("server", ["rm", "-f", f"{_folder(e)}/start.sh"], 15).ok()  # it tells what the fault is
        return service.template_from_lab(lab, ready_name(e.name), workload=not (e.breaks_workload or e.breaks_nodes),
                                         nodes_ready=not e.breaks_nodes, exercise_digest=digest(e.name))
    finally:
        if (made := service.journal.lab(lab)) and made.exists:
            service.lab_destroy(lab)


def _run(guest: Guest, e: Exercise, name: str, script: str) -> None:
    guest.put("server", f"{_folder(e)}/{name}", ("set -eu\n" + script).encode(), 0o755)
    guest.exec("server", ["sh", "-c", f"cd {shlex.quote(_folder(e))} && sh ./{name}"], 900).ok()
