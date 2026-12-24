"""The template manifest: a versioned, validated description of a lab topology.

An invalid or over-budget manifest is refused here, before anything is provisioned.
"""

from __future__ import annotations

import ipaddress
import re
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Name = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,30}[a-z0-9]$")]
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Budget(Strict):
    """The most one lab may ask for. The operator sets it; a manifest cannot raise it."""

    max_nodes: int = 3
    max_cpus: int = 6
    max_memory_mib: int = 6144


class K3s(Strict):
    version: Annotated[str, StringConstraints(pattern=r"^v\d+\.\d+\.\d+\+k3s\d+$")]
    sha256: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class Node(Strict):
    name: Name
    role: Literal["server", "agent"]
    cpus: int = Field(ge=1, le=8)
    memory_mib: int = Field(ge=512, le=16384)
    identity_ip: ipaddress.IPv4Address
    """The node's stable address on the in-guest overlay. K3s knows only this one."""


class NetworkPolicy(Strict):
    identity_cidr: ipaddress.IPv4Network
    lab_egress: Literal["none"] = "none"
    """What a fork may send out. Only bootstrap of a template gets egress."""


class Readiness(Strict):
    expected_nodes: int = Field(ge=2)
    timeout_seconds: int = Field(default=300, ge=10, le=1800)


class Manifest(Strict):
    schema_version: Literal[1]
    name: Name
    image: str
    architecture: Literal["arm64", "x86-64"]
    k3s: K3s
    network: NetworkPolicy
    nodes: tuple[Node, ...] = Field(min_length=2)
    readiness: Readiness

    @model_validator(mode="after")
    def consistent(self) -> Manifest:
        if not DIGEST.search(self.image):
            raise ValueError("image must be pinned by digest (…@sha256:<64 hex>)")
        servers = [n for n in self.nodes if n.role == "server"]
        if len(servers) != 1:
            raise ValueError(f"exactly one server node is supported, not {len(servers)}")
        for what, values in (
            ("names", [n.name for n in self.nodes]),
            ("identity addresses", [n.identity_ip for n in self.nodes]),
        ):
            if len(set(values)) != len(values):
                raise ValueError(f"node {what} must be unique")
        hosts = self.network.identity_cidr
        for node in self.nodes:
            if node.identity_ip not in hosts or node.identity_ip in (
                hosts.network_address,
                hosts.broadcast_address,
            ):
                raise ValueError(f"{node.name}: {node.identity_ip} is not a host of {hosts}")
        if self.readiness.expected_nodes != len(self.nodes):
            raise ValueError("readiness.expected_nodes must equal the number of nodes")
        return self

    def check_budget(self, budget: Budget) -> None:
        asked = (
            ("nodes", len(self.nodes), budget.max_nodes),
            ("cpus", sum(n.cpus for n in self.nodes), budget.max_cpus),
            ("memory_mib", sum(n.memory_mib for n in self.nodes), budget.max_memory_mib),
        )
        over = [f"{what} {have} > {most}" for what, have, most in asked if have > most]
        if over:
            raise OverBudget("; ".join(over))


class OverBudget(ValueError):
    """The manifest is valid but asks for more than the operator allows."""


def load(path: Path) -> Manifest:
    return Manifest.model_validate(yaml.safe_load(path.read_text()))
