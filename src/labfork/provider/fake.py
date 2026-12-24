"""An in-memory provider for unit tests. It proves nothing about Virtax: `real` is False."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from .base import ExecResult, Labels, Machine, Point, ProviderError, Resource


class FakeProvider:
    real = False

    def __init__(self) -> None:
        self.resources: dict[str, Resource] = {}
        self.running: set[str] = set()
        self.fail_on: set[str] = set()
        self._count = 0

    def _make(self, kind: str, name: str, labels: Labels) -> str:
        if f"create {kind}" in self.fail_on:
            raise ProviderError(f"injected: create {kind}")
        self._count += 1
        id = f"{kind}-{self._count}"
        self.resources[id] = Resource(kind, id, name, dict(labels))  # type: ignore[arg-type]
        return id

    def version(self) -> str:
        return "fake"

    def create_network(self, name: str, labels: Labels) -> str:
        return self._make("network", name, labels)

    def create_boot_disk(self, image: str, architecture: str, name: str, labels: Labels, deadline: float) -> str:
        return self._make("disk", name, labels)

    def copy_disk(self, disk: str, name: str, labels: Labels, deadline: float) -> str:
        return self._make("disk", name, labels)

    def create_machine(
        self, name: str, disk: str, network: str, cpus: int, memory_mib: int,
        command: Sequence[str], egress: bool, labels: Labels, deadline: float, dns: Sequence[str] = (),
    ) -> Machine:
        id = self._make("machine", name, labels)
        self.running.add(id)
        return Machine(id, name, "running", f"10.64.0.{self._count}", {"boot": disk})

    def start_from_point(
        self, name: str, point: str, disks: Mapping[str, str], network: str,
        egress: bool, labels: Labels, deadline: float, dns: Sequence[str] = (),
    ) -> Machine:
        return self.create_machine(name, disks["boot"], network, 1, 256, [], egress, labels, deadline)

    def exec(self, machine: str, command: Sequence[str], deadline: float) -> ExecResult:
        return ExecResult(0, "", "")

    def capture_point(self, machine: str, name: str, labels: Labels) -> str:
        return self._make("point", name, labels)

    def wait_point(self, point: str, deadline: float) -> Point:
        return Point(point, True, None, {"boot": f"frozen-{point}"})

    def set_egress(self, machine: str, allowed: bool) -> None: ...

    def stop(self, machine: str, deadline: float) -> None:
        self.running.discard(machine)

    def remove(self, resource: Resource) -> None:
        if f"remove {resource.id}" in self.fail_on:
            raise ProviderError(f"injected: remove {resource.id}")
        if resource.id in self.running:
            raise ProviderError("a running machine cannot be removed")
        self.resources.pop(resource.id, None)

    def inventory(self, labels: Labels) -> list[Resource]:
        return [r for r in self.resources.values() if labels.items() <= r.labels.items()]
