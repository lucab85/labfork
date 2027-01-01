"""The real provider: the official Virtax Python SDK, pinned to 0.1.30.

This module polls with a deadline of its own. The SDK's waits take a `timeout` since 0.1.30 (boxd-sh/virtax#2816), and a call whose
answer is due at once is given up after 60 s there; polling stays, because a deadline here also covers what comes after the wait.
"""

from __future__ import annotations

import functools
import time
from collections.abc import Callable, Mapping, Sequence
from datetime import timedelta
from typing import TypeVar

import virtax

from .base import DeadlineExceeded, ExecResult, Labels, Machine, Point, ProviderError, ProviderUnavailable, Resource

T = TypeVar("T")
NET = "eth0"
POLL = 0.1


def _translated(call: Callable[..., T]) -> Callable[..., T]:
    @functools.wraps(call)
    def translated(*args: object, **kwargs: object) -> T:
        try:
            return call(*args, **kwargs)
        except virtax.Unavailable as error:
            raise ProviderUnavailable(str(error)) from error
        except virtax.VirtaxError as error:
            failure = getattr(error, "failure", None)
            said = [f"{what} {value}" for what in ("why", "lacks") if (value := getattr(failure, what, None))]
            raise ProviderError("; ".join([f"{type(error).__name__}: {error}", *said])) from error

    return translated


def translate_errors(cls: type[T]) -> type[T]:
    """Every public method raises LabFork's errors, never the SDK's."""
    for name, value in list(vars(cls).items()):
        if callable(value) and not name.startswith("_"):
            setattr(cls, name, _translated(value))
    return cls


@translate_errors
class VirtaxProvider:
    real = True

    def __init__(self, client: virtax.Client | None = None) -> None:
        self.client = client or virtax.Client()  # VIRTAX_API and VIRTAX_API_KEY

    def close(self) -> None:
        self.client.close()

    def version(self) -> str:
        return f"sdk {virtax.__version__}, cluster build {self.client.cluster.version().build}"

    # -- making ---------------------------------------------------------------

    def create_network(self, name: str, labels: Labels) -> str:
        return str(self.client.network.create(name=name, labels=dict(labels)).id)

    def create_boot_disk(
        self, image: str, architecture: str, name: str, labels: Labels, deadline: float, size_gib: int | None = None,
    ) -> str:
        disk = self.client.disk.from_image(image, architecture=architecture, name=name, labels=dict(labels))  # type: ignore[arg-type]
        ready = self._disk_ready(str(disk.id), deadline)
        if size_gib is not None and size_gib * virtax.GiB > self.client.disk.get(ready).size:
            self.client.disk.grow(ready, size_gib * virtax.GiB)  # the guest's file system grows at its first boot
        return ready

    def create_machine(
        self, name: str, disk: str, network: str, cpus: int, memory_mib: int,
        command: Sequence[str], egress: bool, labels: Labels, deadline: float, dns: Sequence[str] = (),
        memory_most_mib: int | None = None, cpus_most: int | None = None,
    ) -> Machine:
        boot = self.client.disk.get(disk)
        made = self._placed(lambda: self.client.machine.create(
            virtax.FromOci(disk=boot.id, says=boot.says),
            name=name, cpus=cpus, memory=memory_mib * virtax.MiB, command=list(command),
            most=virtax.MostGiven(cpus=cpus_most, memory=memory_most_mib * virtax.MiB if memory_most_mib else None)
            if memory_most_mib or cpus_most else None,
            devices=[virtax.NetDevice(name=NET, network=network, egress=egress, names=tuple(dns))], labels=dict(labels),
        ))
        return self._running(str(made.id), deadline)  # type: ignore[union-attr]

    def copy_disk(self, disk: str, name: str, labels: Labels, deadline: float) -> str:
        copy = self.client.disk.copy(disk, name=name, labels=dict(labels))
        return self._disk_ready(str(copy.id), deadline)

    def capture_point(self, machine: str, name: str, labels: Labels) -> str:
        return str(self.client.machine.capture(machine, name=name, labels=dict(labels)).id)

    def wait_point(self, point: str, deadline: float) -> Point:
        def ready() -> Point | None:
            seen = self.client.point.get(point)
            if seen.failed:
                raise ProviderError(f"point {point} failed: {seen.failed}")
            if not seen.ready:
                return None
            return Point(point, True, None, {d.name: str(d.disk) for d in seen.disks})

        return self._until(ready, deadline, f"point {point} to be ready")

    def start_from_point(
        self, name: str, point: str, disks: Mapping[str, str], network: str,
        egress: bool, labels: Labels, deadline: float, dns: Sequence[str] = (),
    ) -> Machine:
        shape = self.client.point.get(point).shape
        devices: list[virtax.BlockDevice | virtax.NetDevice] = []
        for device in shape.devices:  # matched to the point's by name; Virtax refuses anything else
            if isinstance(device, virtax.NetDevice):
                devices.append(virtax.NetDevice(name=device.name, network=network, egress=egress, names=tuple(dns)))
            elif device.name != "boot":
                devices.append(virtax.BlockDevice(name=device.name, disk=disks[str(device.name)], mount_at=device.mount_at))
        made = self._placed(lambda: self.client.machine.create(
            virtax.FromPoint(point=point, disk=disks["boot"]), name=name, devices=devices, labels=dict(labels),
        ))
        return self._running(str(made.id), deadline)  # type: ignore[union-attr]

    # -- using ----------------------------------------------------------------

    def exec(self, machine: str, command: Sequence[str], deadline: float) -> ExecResult:
        out, err = bytearray(), bytearray()
        with self.client.inside.exec(machine, list(command), timeout=timedelta(seconds=deadline)) as running:
            running.end()
            for written in running:
                match written:
                    case virtax.Output(bytes=data):
                        out += data
                    case virtax.Errors(bytes=data):
                        err += data
                    case virtax.Exited(code=code):
                        return ExecResult(code, out.decode(errors="replace"), err.decode(errors="replace"))
                    case virtax.Signalled(signal=signal):
                        raise DeadlineExceeded(f"guest command ended by signal {signal} (deadline {deadline}s)")
        raise ProviderError("the command's stream ended without an exit code")

    def write_file(self, machine: str, path: str, data: bytes, mode: int = 0o600) -> None:
        self.client.fs.write(machine, path, data, mode=mode)

    def set_egress(self, machine: str, allowed: bool) -> None:
        self.client.machine.egress(machine, NET, allowed)

    def grow(self, machine: str, memory_mib: int | None = None, cpus: int | None = None) -> None:
        self.client.machine.resize(machine, cpus=cpus, memory=memory_mib * virtax.MiB if memory_mib else None)

    def pause(self, machine: str, deadline: float) -> None:
        self.client.machine.pause(machine)
        self._until(
            lambda: True if self.client.machine.get(machine).phase == "paused" else None,
            deadline, f"machine {machine} to pause",
        )

    def hibernate(self, machine: str, deadline: float) -> None:
        self.client.machine.hibernate(machine)
        self._until(
            lambda: True if self.client.machine.get(machine).phase == "hibernated" else None,
            deadline, f"machine {machine} to hibernate",
        )

    def wake(self, machine: str, deadline: float) -> Machine:
        self.client.machine.wake(machine)
        return self._running(machine, deadline)

    def phases(self, labels: Labels) -> dict[str, str]:
        return {str(m.id): str(m.phase) for m in self.client.machine.list(labels=dict(labels))}

    def control_addresses(self) -> list[str]:
        return [f"{control.at}:7400" for control in self.client.cluster.nodes().controls]

    def free_memory_mib(self) -> int:
        workers = [m for m in self.client.cluster.nodes().members if isinstance(m, virtax.Worker)]
        return max((w.memory_total - (w.memory_in_use or 0)) // virtax.MiB for w in workers) if workers else 0

    memory_figure_seconds = 12.0

    def memory_to_give_mib(self) -> int | None:
        """Virtax refuses a machine when the sizes of all of them would be over `overcommit` times the worker's memory."""
        left = [int(w.memory_total * w.overcommit - (w.memory_given or 0)) // virtax.MiB
                for w in self.client.cluster.nodes().members
                if isinstance(w, virtax.Worker) and w.memory_total and isinstance(w.overcommit, float)]
        return max(left) if left else None

    def _placed(self, create: Callable[[], T]) -> T:
        """After its host slept, Virtax counts its worker as dead until it hears from it (BUGS.md, B30). Nothing was made then."""
        end, tried_again = time.monotonic() + 15, False
        while True:
            try:
                return create()
            except virtax.Exhausted:
                workers = [m for m in self.client.cluster.nodes().members if isinstance(m, virtax.Worker)]
                alive = any(w.health == "alive" for w in workers)
                if tried_again or time.monotonic() > end:
                    raise
                tried_again = alive  # once more: it may have been dead at the moment of the refusal
                time.sleep(0.5)

    def pool_room_mib(self) -> int | None:
        """Virtax keeps a share of the pool for what is new. With less than that free, a disk that exists gets no more room
        and its machine waits, in phase running, until points or disks are removed (boxd-sh/virtax#2210)."""
        pool = self.client.cluster.pool()
        if not pool.volumes:
            return None
        return (sum(v.size - v.used for v in pool.volumes) - pool.reserve) // virtax.MiB

    def _waiting(self, machine: str) -> str:
        """Why the provider says a machine is not as wanted, for the end of a message; empty if it does not say."""
        try:
            why = self.client.machine.get(machine).waiting
        except Exception:  # noqa: BLE001 - a reason is a help, not a need
            return ""
        return f" ({why})" if why else ""

    # -- ending ---------------------------------------------------------------

    def stop(self, machine: str, deadline: float) -> None:
        self.client.machine.stop(machine, force=True)
        try:
            self._until(
                lambda: True if self.client.machine.get(machine).phase == "stopped" else None,
                deadline, f"machine {machine} to stop",
            )
        except DeadlineExceeded as error:
            raise DeadlineExceeded(f"{error}{self._waiting(machine)}") from None

    def remove(self, resource: Resource) -> None:
        group = {
            "network": self.client.network, "disk": self.client.disk,
            "machine": self.client.machine, "point": self.client.point,
        }[resource.kind]
        try:
            group.remove(resource.id)  # type: ignore[attr-defined]
        except virtax.Missing:
            pass  # already gone: removing is repeatable

    def inventory(self, labels: Labels) -> list[Resource]:
        if not labels:
            raise ValueError("an inventory without labels would list what LabFork does not own")
        wanted = dict(labels)
        return [
            Resource(kind, str(r.id), r.name, dict(r.labels))  # type: ignore[arg-type]
            for kind, found in (
                ("machine", self.client.machine.list(labels=wanted)),
                ("point", self.client.point.list(labels=wanted)),
                ("disk", self.client.disk.list(labels=wanted)),
                ("network", self.client.network.list(labels=wanted)),
            )
            for r in found
        ]

    # -- waiting --------------------------------------------------------------

    def _until(self, look: Callable[[], T | None], deadline: float, what: str) -> T:
        end = time.monotonic() + deadline
        while True:
            seen = look()
            if seen is not None:
                return seen
            if time.monotonic() >= end:
                raise DeadlineExceeded(f"gave up after {deadline}s waiting for {what}")
            time.sleep(POLL)

    def _disk_ready(self, disk: str, deadline: float) -> str:
        def ready() -> str | None:
            seen = self.client.disk.get(disk)
            if seen.failed:
                raise ProviderError(f"disk {disk} failed: {seen.failed}")
            return disk if seen.ready else None

        return self._until(ready, deadline, f"disk {disk} to be ready")

    def _running(self, machine: str, deadline: float) -> Machine:
        def running() -> Machine | None:
            seen = self.client.machine.get(machine)
            if seen.called_off:
                raise ProviderError(f"machine {machine} called off: {seen.called_off.why}")
            if seen.phase != "running":
                return None
            nets = [d for d in seen.shape.devices if isinstance(d, virtax.NetDevice)]
            disks = {str(d.name): str(d.disk) for d in seen.shape.devices if isinstance(d, virtax.BlockDevice)}
            return Machine(machine, seen.name, str(seen.phase), str(nets[0].address) if nets else None, disks)

        found = self._until(running, deadline, f"machine {machine} to run")
        self._answers(machine)
        return found

    def _answers(self, machine: str) -> None:
        """One call that may be lost. A machine from a point of an older release changes its init's library as it starts,
        and the first call after that is cut (boxd-sh/virtax#2962); the next one goes through."""
        for last in (False, False, True):
            try:
                with self.client.inside.exec(machine, ["true"], timeout=timedelta(seconds=10)) as running:
                    running.end()
                    for _ in running:
                        pass
                return
            except virtax.Unavailable:
                if last:
                    raise
                time.sleep(1)
