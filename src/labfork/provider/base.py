"""The provider contract. These are LabFork's names, not the names of any SDK.

`dns` are the names other machines on the same network find a machine by.

Every wait takes a deadline in seconds. Every created resource carries the labels it is
given, and `inventory` finds resources by label, so nothing unowned is ever touched.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol

Kind = Literal["network", "disk", "machine", "point"]
Labels = Mapping[str, str]


class ProviderError(RuntimeError):
    """The provider refused, failed, or a resource can never become ready."""


class ProviderUnavailable(ProviderError):
    """The provider did not answer. Whether it did what was asked is not known."""


class DeadlineExceeded(ProviderError):
    """A wait ran out of time. The resource may still exist and must be cleaned up."""


@dataclass(frozen=True)
class ExecResult:
    code: int
    stdout: str
    stderr: str

    def ok(self) -> str:
        if self.code != 0:
            raise ProviderError(f"guest command exited {self.code}: {(self.stderr or self.stdout)[-800:]}")
        return self.stdout


@dataclass(frozen=True)
class Machine:
    id: str
    name: str | None
    phase: str
    address: str | None
    disks: Mapping[str, str]
    """Device name to disk id."""


@dataclass(frozen=True)
class Point:
    id: str
    ready: bool
    failed: str | None
    disks: Mapping[str, str]
    """Device name to frozen disk id."""


@dataclass(frozen=True)
class Resource:
    kind: Kind
    id: str
    name: str | None
    labels: Labels = field(default_factory=dict)


class Provider(Protocol):
    real: bool
    """False for the fake. Evidence from a provider that is not real is never a demo."""

    def version(self) -> str: ...
    def create_network(self, name: str, labels: Labels) -> str: ...
    def create_boot_disk(
        self, image: str, architecture: str, name: str, labels: Labels, deadline: float, size_gib: int | None = None,
    ) -> str: ...
    def create_machine(
        self, name: str, disk: str, network: str, cpus: int, memory_mib: int,
        command: Sequence[str], egress: bool, labels: Labels, deadline: float, dns: Sequence[str] = (),
        memory_most_mib: int | None = None, cpus_most: int | None = None,
    ) -> Machine: ...
    def exec(self, machine: str, command: Sequence[str], deadline: float) -> ExecResult: ...
    def write_file(self, machine: str, path: str, data: bytes, mode: int = 0o600) -> None: ...
    def capture_point(self, machine: str, name: str, labels: Labels) -> str: ...
    def wait_point(self, point: str, deadline: float) -> Point: ...
    def copy_disk(self, disk: str, name: str, labels: Labels, deadline: float) -> str: ...
    def start_from_point(
        self, name: str, point: str, disks: Mapping[str, str], network: str,
        egress: bool, labels: Labels, deadline: float, dns: Sequence[str] = (),
    ) -> Machine: ...
    def set_egress(self, machine: str, allowed: bool) -> None: ...
    def grow(self, machine: str, memory_mib: int | None = None, cpus: int | None = None) -> None:
        """Give a running machine this much memory or this many processors in all: not more than it was made to grow to."""
        ...
    def pause(self, machine: str, deadline: float) -> None: ...
    def hibernate(self, machine: str, deadline: float) -> None: ...
    def wake(self, machine: str, deadline: float) -> Machine: ...
    def phases(self, labels: Labels) -> dict[str, str]:
        """Machine id to phase, for every machine with these labels."""
        ...
    def control_addresses(self) -> list[str]:
        """host:port of the provider's own control API, which no lab may reach."""
        ...
    def free_memory_mib(self) -> int:
        """What the roomiest worker has not in use."""
        ...
    memory_figure_seconds: float
    """How old what free_memory_mib says can be."""

    def memory_to_give_mib(self) -> int | None:
        """How much more memory machines may be given by their size, used or not. None: there is no such limit."""
        ...

    def pool_room_mib(self) -> int | None:
        """How much the storage pool can still take before the provider makes disks that exist wait. None: not known."""
        ...
    def stop(self, machine: str, deadline: float) -> None: ...
    def remove(self, resource: Resource) -> None: ...
    def inventory(self, labels: Labels) -> list[Resource]: ...
