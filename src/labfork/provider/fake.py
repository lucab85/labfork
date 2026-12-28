"""An in-memory provider and guest for unit tests. They prove nothing about Virtax: `real` is False.

Disks have contents, and copies and points freeze them, so a test can tell a fork from its template.
"""

from __future__ import annotations

import copy
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from ..domain.manifest import Manifest
from ..guest import Health, Machines, Mark, Unhealthy
from .base import ExecResult, Labels, Machine, Point, ProviderError, ProviderUnavailable, Resource


@dataclass
class Computer:
    machine: Machine
    network: str
    egress: bool


class FakeProvider:
    real = False

    def __init__(self) -> None:
        self.resources: dict[str, Resource] = {}
        self.computers: dict[str, Computer] = {}
        self.contents: dict[str, dict[str, Any]] = {}
        self.fail_on: set[str] = set()
        self.grown: dict[str, tuple[int | None, int | None]] = {}
        """`create <kind>`, `create <kind> <part of the name>` or `remove <id>`: fails every time."""
        self.unanswered: Counter[str] = Counter()
        """Kind to how many creations are done but not answered."""
        self.free_mib = 1 << 20
        self.pool_mib: int | None = None
        self.give_mib: int | None = None
        self._count = 0

    def _make(self, kind: str, name: str, labels: Labels) -> str:
        for fault in self.fail_on:
            if fault == f"create {kind}" or (fault.startswith(f"create {kind} ") and fault.split()[2] in name):
                raise ProviderError(f"injected: create {kind} {name}")
        self._count += 1
        id = f"{kind}-{self._count}"
        self.resources[id] = Resource(kind, id, name, dict(labels))  # type: ignore[arg-type]
        return id

    def _answer(self, kind: str) -> None:
        if self.unanswered[kind] > 0:
            self.unanswered[kind] -= 1
            raise ProviderUnavailable("injected: no answer")

    def version(self) -> str:
        return "fake"

    def create_network(self, name: str, labels: Labels) -> str:
        id = self._make("network", name, labels)
        self._answer("network")
        return id

    def create_boot_disk(
        self, image: str, architecture: str, name: str, labels: Labels, deadline: float, size_gib: int | None = None,
    ) -> str:
        id = self._make("disk", name, labels)
        self.contents[id] = {}
        return id

    def copy_disk(self, disk: str, name: str, labels: Labels, deadline: float) -> str:
        if disk not in self.contents:
            raise ProviderError(f"no disk {disk}")
        id = self._make("disk", name, labels)
        self.contents[id] = copy.deepcopy(self.contents[disk])
        self._answer("disk")
        return id

    def create_machine(
        self, name: str, disk: str, network: str, cpus: int, memory_mib: int,
        command: Sequence[str], egress: bool, labels: Labels, deadline: float, dns: Sequence[str] = (),
        memory_most_mib: int | None = None, cpus_most: int | None = None,
    ) -> Machine:
        id = self._make("machine", name, labels)
        machine = Machine(id, name, "running", f"10.64.0.{self._count}", {"boot": disk})
        self.computers[id] = Computer(machine, network, egress)
        self._answer("machine")
        return machine

    def start_from_point(
        self, name: str, point: str, disks: Mapping[str, str], network: str,
        egress: bool, labels: Labels, deadline: float, dns: Sequence[str] = (),
    ) -> Machine:
        if point not in self.resources:
            raise ProviderError(f"no point {point}")
        return self.create_machine(name, disks["boot"], network, 1, 256, [], egress, labels, deadline)

    def exec(self, machine: str, command: Sequence[str], deadline: float) -> ExecResult:
        return ExecResult(0, "", "")

    def write_file(self, machine: str, path: str, data: bytes, mode: int = 0o600) -> None: ...

    def capture_point(self, machine: str, name: str, labels: Labels) -> str:
        id = self._make("point", name, labels)
        self.contents[f"frozen-{id}"] = copy.deepcopy(self.contents[self.computers[machine].machine.disks["boot"]])
        return id

    def wait_point(self, point: str, deadline: float) -> Point:
        return Point(point, True, None, {"boot": f"frozen-{point}"})

    def _phase(self, machine: str, phase: str) -> Machine:
        computer = self.computers[machine]
        computer.machine = replace(computer.machine, phase=phase)
        return computer.machine

    def set_egress(self, machine: str, allowed: bool) -> None:
        self.computers[machine].egress = allowed

    def grow(self, machine: str, memory_mib: int | None = None, cpus: int | None = None) -> None:
        self.grown[machine] = (memory_mib, cpus)

    def pause(self, machine: str, deadline: float) -> None:
        if "pause" in self.fail_on:
            raise ProviderError("injected: pause")
        self._phase(machine, "paused")

    def hibernate(self, machine: str, deadline: float) -> None:
        self._phase(machine, "hibernated")

    def wake(self, machine: str, deadline: float) -> Machine:
        return self._phase(machine, "running")

    def phases(self, labels: Labels) -> dict[str, str]:
        return {r.id: self.computers[r.id].machine.phase for r in self.inventory(labels) if r.kind == "machine"}

    def control_addresses(self) -> list[str]:
        return ["192.0.2.1:7400"]

    def free_memory_mib(self) -> int:
        return self.free_mib

    memory_figure_seconds = 0.0

    def memory_to_give_mib(self) -> int | None:
        return self.give_mib

    def pool_room_mib(self) -> int | None:
        return self.pool_mib

    def stop(self, machine: str, deadline: float) -> None:
        self._phase(machine, "stopped")

    def remove(self, resource: Resource) -> None:
        if f"remove {resource.id}" in self.fail_on:
            raise ProviderError(f"injected: remove {resource.id}")
        if resource.kind == "machine" and self.computers.pop(resource.id).machine.phase != "stopped":
            raise ProviderError("a running machine cannot be removed")
        self.contents.pop(f"frozen-{resource.id}" if resource.kind == "point" else resource.id, None)
        self.resources.pop(resource.id, None)

    def inventory(self, labels: Labels) -> list[Resource]:
        return [r for r in self.resources.values() if labels.items() <= r.labels.items()]


class FakeGuest:
    """A cluster that is nothing but the contents of its nodes' disks."""

    boot = ("fake",)
    kubectl_command = "kubectl"

    def __init__(self, provider: FakeProvider, manifest: Manifest, architecture: str, machines: Machines, slow: float) -> None:
        self.p, self.manifest, self.machines = provider, manifest, machines

    def _disk(self, node: str) -> dict[str, Any]:
        return self.p.contents[self.p.computers[self.machines[node].id].machine.disks["boot"]]

    def install(self) -> None:
        for node in self.machines:
            self._disk(node)["installed"] = True

    def seed(self, fixture: str) -> None:
        self._disk("server").update(page="baseline", deployment=True, selector=True, dns=True)
        self._disk(self.manifest.workers[0])["record"] = "record-0001"

    def slim(self) -> None:
        pass

    def hold(self) -> None:
        for node in self.machines:
            self._disk(node)["held"] = True

    def release(self) -> None:
        for node in self.machines:
            self._disk(node).pop("held", None)

    def health(self, mark: Mark = lambda _: None, deadline: float | None = None, addons: bool = True,
               new_pod: bool = True) -> Health:
        for node, machine in self.machines.items():
            if self.p.computers[machine.id].machine.phase != "running" or self._disk(node).get("held"):
                raise Unhealthy(f"{node} is down")
        mark("kubernetes_ready")
        server = self._disk("server")
        if wrong := [k for k in ("deployment", "selector", "dns") if not server.get(k)]:
            raise Unhealthy(f"broken: {wrong}")
        mark("workload_ready")
        if self.manifest.addons and addons and not server.get("addons"):
            raise Unhealthy("the add-ons are not installed")
        return Health({n: m.address or "" for n, m in self.machines.items()},
                      {"page": server["page"], "record": self._disk(self.manifest.workers[0])["record"]})

    def change(self, text: str) -> None:
        self._disk("server")["page"] = text

    def state(self) -> str:
        return str(self._disk("server")["page"])

    def damage(self, scenario: str) -> None:
        if scenario == "worker":
            self.p.stop(self.machines[self.manifest.workers[0]].id, 1)
        elif scenario == "data":
            self._disk(self.manifest.workers[0])["record"] = "damaged"
        else:
            self._disk("server")[scenario] = False

    def reach(self, node: str, host: str, port: int) -> bool:
        here = self.p.computers[self.machines[node].id]
        there = next((c for c in self.p.computers.values() if c.machine.address == host), None)
        return there.network == here.network if there else here.egress

    def adopt(self, base: Manifest) -> None:
        self._disk("server")["adopted"] = base.name

    def addons(self, only: set[str] | None = None) -> dict[str, list[str]]:
        self._disk("server")["addons"] = True
        return {a.name: [c.name for c in a.ready] for a in self.manifest.addons}

    def put(self, node: str, path: str, data: bytes, mode: int = 0o600) -> None:
        self.p.write_file(self.machines[node].id, path, data, mode)

    def reach_many(self, node: str, targets: list[tuple[str, int]]) -> list[bool]:
        return [self.reach(node, host, port) for host, port in targets]

    def exec(self, node: str, command: list[str], deadline: float) -> ExecResult:
        return self.p.exec(self.machines[node].id, command, deadline)

    def diagnose(self) -> dict[str, str]:
        return {n: "fake" for n in self.machines}
