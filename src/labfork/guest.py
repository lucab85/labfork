"""What the orchestrator needs from the machines of a lab, whatever runs in them."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Protocol

from .domain.manifest import Manifest
from .provider.base import ExecResult, Machine, Provider

SCENARIOS = {
    "deployment": "the workload's deployment is deleted",
    "selector": "the service selects no pod",
    "dns": "cluster DNS has no replica",
    "worker": "the agent machine is stopped",
    "data": "the record on the agent's disk is overwritten",
}

Machines = Mapping[str, Machine]
Mark = Callable[[str], None]
"""Called with the name of a milestone when it is reached."""


class Unhealthy(RuntimeError):
    """The cluster answers, but is not what it should be. Never reported as healthy."""


@dataclass(frozen=True)
class Health:
    nodes: dict[str, str]
    """Node name to the address it is Ready on."""
    observed: dict[str, Any]
    """What the fixture is made of, as seen now. The checksum is over this and nothing else."""
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def checksum(self) -> str:
        return hashlib.sha256(json.dumps(self.observed, sort_keys=True).encode()).hexdigest()


class Guest(Protocol):
    boot: tuple[str, ...]
    kubectl_command: str
    """How kubectl is called on the server: an expected state's `kubectl` goes after it."""
    """The command of every machine."""

    def install(self) -> None: ...
    def seed(self, fixture: str) -> None: ...
    def addons(self, only: set[str] | None = None) -> dict[str, list[str]]:
        """Install the manifest's add-ons, or only those named, and wait for the expected states of all. Answers the states that
        hold, by add-on."""
        ...
    def adopt(self, base: Manifest) -> None:
        """In a copy of BASE's template: what this manifest has more or other than BASE, but the add-ons."""
        ...
    def slim(self) -> None:
        """Before the last proof and `hold`: let go of memory that a copy does not need."""
        ...
    def hold(self) -> None:
        """Quiesce: no writer runs and everything is flushed. Ends with `release`."""
        ...
    def release(self) -> None: ...
    def health(self, mark: Mark = lambda _: None, deadline: float | None = None, addons: bool = True,
               new_pod: bool = True) -> Health: ...
    def change(self, text: str) -> None:
        """What a learner does: write state through the cluster's own API."""
        ...
    def state(self) -> str: ...
    def damage(self, scenario: str) -> None: ...
    def reach(self, node: str, host: str, port: int) -> bool: ...
    def reach_many(self, node: str, targets: list[tuple[str, int]]) -> list[bool]:
        """The same for many targets at once, in one command on the node: with many labs, one command per path is too many."""
        ...
    def exec(self, node: str, command: list[str], deadline: float) -> ExecResult: ...
    def put(self, node: str, path: str, data: bytes, mode: int = 0o600) -> None: ...
    def diagnose(self) -> dict[str, str]: ...


MakeGuest = Callable[[Provider, Manifest, str, Machines, float], Guest]
"""(provider, manifest, architecture, machines, slow)"""
