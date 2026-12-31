"""The records of the journal, and the states a lab and a template go through."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any


class LabState(StrEnum):
    PROVISIONING = "provisioning"
    VERIFYING = "verifying"
    READY = "ready"
    RESETTING = "resetting"
    HIBERNATED = "hibernated"
    FAILED = "failed"
    DELETING = "deleting"
    DELETED = "deleted"


NEXT: dict[LabState, frozenset[LabState]] = {
    LabState.PROVISIONING: frozenset({LabState.VERIFYING, LabState.FAILED, LabState.DELETING}),
    LabState.VERIFYING: frozenset({LabState.READY, LabState.FAILED, LabState.DELETING}),
    LabState.READY: frozenset({LabState.RESETTING, LabState.HIBERNATED, LabState.DELETING, LabState.FAILED}),
    # a failed reset goes back to READY: the old generation is still the active one
    LabState.RESETTING: frozenset({LabState.READY, LabState.FAILED, LabState.DELETING}),
    LabState.HIBERNATED: frozenset({LabState.VERIFYING, LabState.READY, LabState.DELETING, LabState.FAILED}),
    # a lab that never got nodes can be forked again under its name; one that has them can be reset
    LabState.FAILED: frozenset({LabState.PROVISIONING, LabState.RESETTING, LabState.DELETING}),
    LabState.DELETING: frozenset({LabState.DELETED, LabState.FAILED}),
    LabState.DELETED: frozenset(),
}


class TemplateState(StrEnum):
    BUILDING = "building"
    """Its source machines are being prepared, or are up and healthy but not captured."""
    PREPARED = "prepared"
    CAPTURING = "capturing"
    READY = "ready"
    FAILED = "failed"
    DELETED = "deleted"


@dataclass(frozen=True)
class NodeRef:
    """One node of a running generation."""

    machine: str
    address: str


@dataclass(frozen=True)
class NodePoint:
    """One node of a captured template: a point and each frozen disk by device name."""

    role: str
    point: str
    disks: dict[str, str]


@dataclass(frozen=True)
class Template:
    id: str
    """<name>-v<version>"""
    name: str
    version: int
    state: TemplateState
    manifest: dict[str, Any]
    fixture: str
    architecture: str
    source: dict[str, NodeRef] = field(default_factory=dict)
    points: dict[str, NodePoint] = field(default_factory=dict)
    expected: str = ""
    """The checksum a healthy baseline answers."""
    versions: dict[str, str] = field(default_factory=dict)
    created_at: str = ""
    error: str = ""


@dataclass(frozen=True)
class Lab:
    id: str
    template: str
    state: LabState
    generation: int
    """The active generation. A reset raises it only after the replacement is healthy."""
    network: str = ""
    nodes: dict[str, NodeRef] = field(default_factory=dict)
    expires_at: float = 0
    created_at: str = ""
    error: str = ""
    saved_until: float = 0
    """Set by `lab save` only: kept, hibernated, until then, whatever expires_at says. 0 again once it is resumed."""
    saved_healthy: bool = False
    """Whether the cluster was healthy when it was saved. A learner may save a cluster that is broken, by the exercise or by
    their own hand: that one must come back as it was, and only one that was healthy must be healthy again."""

    @property
    def saved(self) -> bool:
        """Only a lab that sleeps is kept: one that runs, or failed to wake, lives its normal time."""
        return self.state == LabState.HIBERNATED and self.saved_until > 0

    @property
    def ends_at(self) -> float:
        """When `cleanup` may destroy it."""
        return self.saved_until if self.saved else self.expires_at

    @property
    def exists(self) -> bool:
        """Whether it holds or is getting anything. A failed fork was removed: only its record is left."""
        return self.state != LabState.DELETED and not (self.state == LabState.FAILED and not self.nodes)


@dataclass
class Operation:
    id: str
    kind: str
    target: str
    phase: str
    key: str | None = None
    attempts: int = 1
    created_at: str = ""
    finished_at: str = ""
    error: str = ""
    timings: dict[str, float] = field(default_factory=dict)
    """Seconds from the operation's start to each milestone, on a monotonic clock."""
    result: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Owned:
    """One provider resource LabFork made or meant to make. Written before the provider is asked."""

    name: str
    kind: str
    owner: str
    generation: int
    operation: str
    provider_id: str = ""
    state: str = "intended"
    """intended, present or deleted"""
