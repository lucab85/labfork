"""The template manifest: a versioned, validated description of a lab topology.

An invalid or over-budget manifest is refused here, before anything is provisioned.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Name = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,30}[a-z0-9]$")]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Pinned = Annotated[str, StringConstraints(pattern=r"^[a-z0-9./_-]+@sha256:[0-9a-f]{64}$")]
"""An image by digest. A tag can change under a template, so it is refused."""
Package = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9.+_-]*$")]
Architecture = Literal["arm64", "x86-64"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Budget(Strict):
    """The most one lab may ask for. The operator sets it; a manifest cannot raise it."""

    max_nodes: int = 3
    max_cpus: int = 6
    max_memory_mib: int = 6144


class K3s(Strict):
    version: Annotated[str, StringConstraints(pattern=r"^v\d+\.\d+\.\d+\+k3s\d+$")]
    sha256: dict[Architecture, Sha256] = Field(min_length=1)


class Node(Strict):
    name: Name
    role: Literal["server", "agent"]
    cpus: int = Field(ge=1, le=8)
    memory_mib: int = Field(ge=512, le=16384, multiple_of=128)


class Bootstrap(Strict):
    packages: tuple[Package, ...] = ()


class Workload(Strict):
    manifest: str
    """Kubernetes YAML, relative to the template file. IMAGE and AGENT in it are filled in."""
    image: Pinned

    @model_validator(mode="after")
    def inside(self) -> Workload:
        path = Path(self.manifest)
        if path.is_absolute() or ".." in path.parts:
            raise ValueError("workload.manifest must be a path below the template's directory")
        return self


class Readiness(Strict):
    expected_nodes: int = Field(ge=2)
    timeout_seconds: int = Field(default=300, ge=10, le=1800)


class Manifest(Strict):
    schema_version: Literal[1]
    name: Name
    image: Pinned
    k3s: K3s
    bootstrap: Bootstrap = Bootstrap()
    workload: Workload
    lab_egress: Literal["none"] = "none"
    """What a lab may send out. Only the bootstrap of a template gets egress."""
    nodes: tuple[Node, ...] = Field(min_length=2)
    readiness: Readiness

    @model_validator(mode="after")
    def consistent(self) -> Manifest:
        servers = [n for n in self.nodes if n.role == "server"]
        if len(servers) != 1:
            raise ValueError(f"exactly one server node is supported, not {len(servers)}")
        if servers[0].name != "server":
            raise ValueError('the server node must be named "server": agents join it by that DNS name')
        if len({n.name for n in self.nodes}) != len(self.nodes):
            raise ValueError("node names must be unique")
        if self.readiness.expected_nodes != len(self.nodes):
            raise ValueError("readiness.expected_nodes must equal the number of nodes")
        return self

    @property
    def agents(self) -> tuple[str, ...]:
        return tuple(n.name for n in self.nodes if n.role == "agent")

    @property
    def memory_mib(self) -> int:
        return sum(n.memory_mib for n in self.nodes)

    def check_budget(self, budget: Budget) -> None:
        asked = (
            ("nodes", len(self.nodes), budget.max_nodes),
            ("cpus", sum(n.cpus for n in self.nodes), budget.max_cpus),
            ("memory_mib", self.memory_mib, budget.max_memory_mib),
        )
        over = [f"{what} {have} > {most}" for what, have, most in asked if have > most]
        if over:
            raise OverBudget("; ".join(over))


class OverBudget(ValueError):
    """The manifest is valid but asks for more than the operator allows."""


def load(path: Path) -> Manifest:
    return Manifest.model_validate(yaml.safe_load(path.read_text()))


def fixture(path: Path, manifest: Manifest) -> str:
    """The workload's Kubernetes YAML, filled in. `path` is the template file."""
    text = (path.parent / manifest.workload.manifest).read_text()
    return re.sub(r"\bAGENT\b", manifest.agents[0], re.sub(r"\bIMAGE\b", manifest.workload.image, text))
