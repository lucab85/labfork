"""Templates and labs: capture a cluster once, fork it, replace it, remove it.

Three rules hold everywhere here:
  - the journal knows of a resource before the provider is asked for it;
  - a lab's active generation changes in one transaction, and only to a generation that was proved healthy;
  - an operation that fails removes what it made. One that is cut off (a crash, Ctrl-C) removes nothing: the
    next operation reconciles first. That is why the handlers below catch Exception and never BaseException.
"""

from __future__ import annotations

import json
import random
import re
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, TypeVar

from .. import faults
from ..cleanup import cleanup
from ..domain import manifest as manifests
from ..domain.manifest import Manifest
from ..domain.model import Lab, LabState, NodePoint, NodeRef, Operation, Owned, Template, TemplateState
from ..domain.policy import LimitReached, Policy, mirrored
from ..guest import SCENARIOS, Guest, MakeGuest
from ..provider.base import Labels, Machine, Provider, ProviderError, ProviderUnavailable
from ..store.journal import Journal, now

T = TypeVar("T")
SOURCE, POINTS, WARM = 0, 1, 2
"""A template's generations of resources: its source machines, its points, and the paused machines that keep it in memory."""
NAME = re.compile(r"[a-z]([a-z0-9-]{0,18}[a-z0-9])?")
OUTSIDE = (("cloud metadata", "169.254.169.254", 80), ("the internet", "1.1.1.1", 443))
NEIGHBOUR_SECONDS = 8.0
"""How long another lab may take to say whether it reaches a new one. A closed path is 3 of them."""


Way = tuple[str, Guest, str, str, int]
"""What it is, who asks, from which node, host, port."""


COPY_WRITES = 0.3
"""Of its template's memory, what a lab writes itself in use, and so does not share. Measured: 0.05 to 0.2 at its start (BUGS.md, B29)."""


def agent_of(nodes: Mapping[str, NodeRef]) -> str:
    return next((n for n in nodes if n != "server"), "server")  # a template of one node asks from its server


class Refused(ValueError):
    """Asked for something that cannot be done in the present state. Nothing was changed."""


class NotIsolated(RuntimeError):
    pass


class NotBaseline(RuntimeError):
    """The cluster is healthy but does not hold the template's data."""


class Service:
    def __init__(self, provider: Provider, journal: Journal, policy: Policy, guest: MakeGuest,
                 say: Callable[[str], None] = lambda _: None, clock: Callable[[], float] = time.time) -> None:
        self.p, self.journal, self.policy, self.make_guest = provider, journal, policy, guest
        self.say, self.clock, self.slow = say, clock, policy.slow
        self.patience = 0.0
        """How many seconds a change waits for the one that another process makes now."""
        self._start = 0.0
        self._starts: dict[str, float] = {}
        """When an operation of a batch began, by its id: the operations of a batch run side by side."""

    # -- operations -----------------------------------------------------------

    @contextmanager
    def _operation(self, kind: str, target: str, key: str | None = None) -> Iterator[Operation]:
        """One journalled operation. The caller holds the lock."""
        op = self.journal.begin(kind, target, key)
        self._start = time.monotonic()
        try:
            yield op
            op.phase = "done"
        except Exception as error:
            op.phase, op.error = "failed", f"{type(error).__name__}: {error}"
            raise
        finally:
            if op.phase in ("done", "failed"):
                self._mark(op, "finished")
                op.finished_at = now()
                self.journal.save_operation(op)
                self._report(op)

    def _phase(self, op: Operation, phase: str) -> None:
        op.phase = phase
        self.journal.save_operation(op)
        self.say(f"{op.kind} {op.target}: {phase}")

    def _mark(self, op: Operation, milestone: str) -> None:
        op.timings[milestone] = round(time.monotonic() - self._starts.get(op.id, self._start), 3)

    def _report(self, op: Operation) -> None:
        reports = self.journal.directory / "reports"
        reports.mkdir(exist_ok=True)
        stamp = re.sub(r"\D", "", op.created_at[:19])
        body = asdict(op) | {"real_provider": self.p.real, "slow": self.slow}
        (reports / f"{stamp}-{op.kind.replace(' ', '-')}-{op.target}-{op.id}.json").write_text(json.dumps(body, indent=2) + "\n")

    def _repeated(self, key: str | None, kind: str, target: str) -> Operation | None:
        """The finished operation this key already stands for, if any."""
        if key is None or (before := self.journal.operation_by_key(key)) is None:
            return None
        if (before.kind, before.target) != (kind, target):
            raise Refused(f"key {key!r} already stands for {before.kind} {before.target}")
        return before if before.phase == "done" else None

    @contextmanager
    def _exclusive(self) -> Iterator[None]:
        """One mutating operation at a time, and always from a reconciled state."""
        with self.journal.lock("all", self.patience):
            self._reconcile()
            yield

    def _in_work(self) -> set[str]:
        """Templates that a living process builds now. It holds a lock of their own, and not the common one."""
        return {t.id for t in self.journal.templates()
                if t.state == TemplateState.BUILDING and self.journal.locked(f"building-{t.id}")}

    # -- resources ------------------------------------------------------------

    def _labels(self, owner: str, generation: int) -> dict[str, str]:
        return {"owner": "labfork", "journal": self.journal.id, "for": owner, "generation": str(generation)}

    def _make(self, op: Operation, owner: str, generation: int, kind: str, what: str,
              create: Callable[[str, Labels], T], id_of: Callable[[T], str] = str) -> T:
        """Create one resource: intent first, and at most three tries when the provider does not answer."""
        name = f"lf-{owner}-g{generation}-{what}-{op.id}"
        labels = self._labels(owner, generation) | {"op": op.id}
        self.journal.intend(Owned(name, kind, owner, generation, op.id))
        for attempt in (1, 2, 3):
            try:
                made = create(name, labels)
                break
            except ProviderUnavailable:
                if attempt == 3:
                    raise
                time.sleep(attempt * self.slow)
                # it may have done what was asked without saying so
                for found in self.p.inventory(labels):
                    if found.name == name:
                        if found.kind == "machine":
                            self.p.stop(found.id, 60 * self.slow)
                        self.p.remove(found)
        self.journal.present(name, id_of(made))
        return made

    def _drop(self, owner: str, generation: int) -> list[str]:
        """Remove one generation. Goes by the provider's labels, so it also finds what the journal missed."""
        _, left = cleanup(self.p, self._labels(owner, generation), 90 * self.slow)
        if not left:
            for r in self.journal.resources(owner):
                if r.generation == generation:
                    self.journal.gone(r.name)
        return left

    def _each(self, names: Mapping[str, Any] | list[str], work: Callable[[str], T]) -> dict[str, T]:
        with ThreadPoolExecutor(max(1, len(names))) as pool:
            return dict(zip(names, pool.map(work, names), strict=True))

    # -- reconcile ------------------------------------------------------------

    def _wanted(self) -> set[tuple[str, str]]:
        """Every (owner, generation) that should exist. Nothing else this journal owns should."""
        wanted = {(f"lab-{lab.id}", str(lab.generation)) for lab in self.journal.labs() if lab.nodes}
        wanted |= {(f"template-{id}", str(SOURCE)) for id in self._in_work()}
        for t in self.journal.templates():
            wanted |= {(f"template-{t.id}", str(SOURCE))} if t.source else set()
            wanted |= {(f"template-{t.id}", str(POINTS))} if t.points else set()
            wanted |= {(f"template-{t.id}", str(WARM))} if self._is_warm(t) else set()  # half a warm copy is of no use
        return wanted

    def _reconcile(self) -> list[str]:
        """Finish or undo whatever was cut off, then remove what nothing refers to. Answers what it did."""
        in_work = self._in_work()
        did = [f"{op.kind} {op.target}: {op.error}" for op in self.journal.interrupt_unfinished(in_work)]
        for t in self.journal.templates():
            if t.id in in_work:
                continue
            if t.state == TemplateState.BUILDING:
                self.journal.save_template(replace(t, state=TemplateState.FAILED, source={}, error="interrupted while building"))
                did.append(f"template {t.id}: interrupted while building, now failed")
            elif t.state == TemplateState.CAPTURING:
                self._drop(f"template-{t.id}", POINTS)
                try:
                    self._guest(t, t.source).release()
                    t = replace(t, state=TemplateState.PREPARED, error="interrupted while capturing")
                except Exception as error:  # the source is gone too, as after a reboot of the host
                    t = replace(t, state=TemplateState.FAILED, source={}, error=f"interrupted while capturing; the source is lost: {error}")
                self.journal.save_template(t)
                did.append(f"template {t.id}: interrupted while capturing, nothing published, now {t.state}")
        for lab in self.journal.labs():
            match lab.state:
                case LabState.PROVISIONING | LabState.VERIFYING:
                    self.journal.save_lab(replace(lab, state=LabState.FAILED, error=f"interrupted while {lab.state}"))
                    did.append(f"lab {lab.id}: interrupted while {lab.state}, now failed")
                case LabState.RESETTING:
                    self.journal.save_lab(replace(lab, state=LabState.READY, error="interrupted while resetting; nothing was replaced"))
                    did.append(f"lab {lab.id}: interrupted while resetting, generation {lab.generation} stays")
                case LabState.DELETING:
                    try:
                        self._finish_destroy(lab)
                        did.append(f"lab {lab.id}: finished deleting")
                    except ProviderError as error:
                        # It stays DELETING and the next operation tries again. It must not stand in the way of that operation:
                        # a machine that waits for room in the pool cannot stop until a template is deleted.
                        did.append(f"lab {lab.id}: NOT deleted yet: {error}")
        wanted = self._wanted()
        found = {(r.labels["for"], r.labels["generation"])
                 for r in self.p.inventory({"owner": "labfork", "journal": self.journal.id})}
        for owner, generation in sorted(found - wanted):
            left = self._drop(owner, int(generation))
            did.append(f"{owner} generation {generation}: " + (f"NOT removed: {'; '.join(left)}" if left else "leftovers removed"))
        for line in did:
            self.say(f"reconcile: {line}")
        return did

    def reconcile(self) -> list[str]:
        with self.journal.lock("all", self.patience):
            return self._reconcile()

    # -- capacity -------------------------------------------------------------

    def _room(self, more_mib: int, new_lab: bool, count: int = 1, pool_mib: int = 0, template: str = "") -> None:
        """more_mib is for one lab; count labs are asked for at once. pool_mib: what they will write to the storage pool, about.
        template: what they are copies of, if they are."""
        if pool_mib and (room := self.p.pool_room_mib()) is not None and room < pool_mib * count:
            raise LimitReached(f"the storage pool has room for {max(room, 0)} MiB before machines that exist must wait, and about "
                               f"{pool_mib * count} are needed: delete templates that are not used (labfork template prune)")
        labs = [lab for lab in self.journal.labs() if lab.exists]
        open_ = sum(not lab.saved for lab in labs)  # a saved lab has its own limit (max_saved_labs) until it is resumed
        if new_lab and open_ + count > self.policy.max_labs:
            asked = f" and {count} are asked" if count > 1 else ""
            raise LimitReached(f"{open_} labs exist{asked} and the limit is {self.policy.max_labs}")
        used = sum(self._manifest(self._template(lab.template)).memory_mib for lab in labs if lab.state != LabState.HIBERNATED)
        in_work = self._in_work()
        used += sum(self._manifest(t).memory_mib for t in self.journal.templates() if t.source or t.id in in_work)
        if used + more_mib * count > self.policy.max_total_memory_mib:
            raise LimitReached(f"{used} MiB in use and {more_mib * count} asked, the limit is {self.policy.max_total_memory_mib}")
        if (left := self.p.memory_to_give_mib()) is not None and left < more_mib * count:
            raise LimitReached(f"the provider gives machines at most {max(left, 0)} MiB more, by their size, and "
                               f"{more_mib * count} are asked")
        need = more_mib
        if template:  # copies share what they have not written: only the first one brings the template into memory
            root = self._root(template)
            loaded = any(lab.state == LabState.READY and self._root(lab.template) == root for lab in labs)
            need = int((0 if loaded else more_mib) + more_mib * COPY_WRITES * (count if loaded else count - 1))
        end = time.monotonic() + self.p.memory_figure_seconds
        while (free := self.p.free_memory_mib()) < need:
            if time.monotonic() >= end:  # the figure is late: a lab may have ended just now
                raise LimitReached(f"the host has {free} MiB free and {need} are needed")
            time.sleep(1)

    # -- templates ------------------------------------------------------------

    def _template(self, id: str, state: TemplateState = TemplateState.READY) -> Template:
        """By id, or by name: then the newest version in the wanted state, or else the newest."""
        all_ = self.journal.templates()
        exact = [t for t in all_ if t.id == id]
        named = [t for t in all_ if t.name == id]
        usable = [t for t in named if t.state == state] or named
        if not (exact or usable):
            raise Refused(f"no template {id!r}")
        return (exact or sorted(usable, key=lambda t: t.version))[-1]

    def _root(self, id: str) -> str:
        """The template whose memory the copies of this one share: its own, or that of the lab it was captured from."""
        for _ in range(8):
            if not (before := next((t.manifest.get("made_from") for t in self.journal.templates() if t.id == id), None)):
                break
            id = before
        return id

    def _manifest(self, t: Template) -> Manifest:
        return Manifest.model_validate(t.manifest)

    def _guest(self, t: Template, nodes: Mapping[str, NodeRef]) -> Guest:
        machines = {n: Machine(r.machine, n, "running", r.address, {}) for n, r in nodes.items()}
        return self.make_guest(self.p, self._manifest(t), t.architecture, machines, self.slow)

    def template_create(self, path: Path, architecture: str, key: str | None = None, dry_run: bool = False) -> Template | dict[str, Any]:
        manifest = manifests.load(path)
        manifest.check_budget(self.policy.budget)
        program = manifest.k3s or manifest.k0s
        if program and architecture not in program.sha256:
            raise Refused(f"{manifest.name} has no {manifest.distribution} checksum for {architecture}")
        fixture = manifests.fixture(path, manifest)
        if done := self._repeated(key, "template create", manifest.name):
            return self._template(done.result["template"])
        if dry_run:
            return {"would create": manifest.name, "nodes": len(manifest.nodes), "memory_mib": manifest.memory_mib,
                    "egress": "during bootstrap only"}
        if manifest.based_on:
            return self._template_on(manifest, fixture)
        with ExitStack() as until_built:
            with self._exclusive():
                # a point keeps its machine's memory and what the machine wrote to its disk: about a GiB a node, as measured
                self._room(manifest.memory_mib, new_lab=False, pool_mib=manifest.memory_mib + 1024 * len(manifest.nodes))
                version = self.journal.next_version(manifest.name)
                t = Template(f"{manifest.name}-v{version}", manifest.name, version, TemplateState.BUILDING,
                             manifest.model_dump(mode="json"), fixture, architecture, created_at=now(),
                             versions={"k3s": program.version if program else manifest.distribution, "image": manifest.image,
                                       "provider": self.p.version()})
                until_built.enter_context(self.journal.lock(f"building-{t.id}"))
                op = until_built.enter_context(self._operation("template create", manifest.name, key))
                self._starts[op.id] = self._start
                op.result["template"] = t.id
                self.journal.save_operation(op)
                self.journal.save_template(t)
                with self._or_failed(op, t):  # the machines take the room that was just counted: nobody may count it again before
                    machines = self._source(op, t, manifest)
            with self._or_failed(op, t):  # minutes, in which others may work
                t = self._build(op, t, manifest, machines)
        return t

    def _template_on(self, manifest: Manifest, fixture: str) -> Template:
        """A template made of a copy of another (`based_on`): the copy is given this manifest's memory, packages, K3s options and
        add-ons, and is captured as it then is. Ready at once: there is no source to capture later."""
        lab = "based-on"
        base = self._template(manifest.based_on or "")
        if base.state != TemplateState.READY:
            raise Refused(f"template {base.id} is {base.state}, not ready")
        before = self._manifest(base)
        if wrong := manifests.differences(manifest, before):
            raise Refused(f"{manifest.name} cannot be made of a copy of {base.id}: " + "; ".join(wrong))
        self.must_be_free(lab)
        try:
            made = self.lab_fork(lab, base.id)
            assert isinstance(made, Lab)
            machines = {n: Machine(r.machine, n, "running", r.address, {}) for n, r in made.nodes.items()}
            guest = self.make_guest(self.p, manifest, base.architecture, machines, self.slow)
            with self._operation("template on", manifest.name) as op:
                op.result |= {"lab": lab, "based_on": base.id}
                try:
                    self._phase(op, "giving the copy its memory, packages and options")
                    was = {n.name: n for n in before.nodes}
                    for node in manifest.nodes:
                        more_memory, more_cpus = node.memory_mib > was[node.name].memory_mib, node.cpus > was[node.name].cpus
                        if more_memory or more_cpus:
                            self.p.grow(made.nodes[node.name].machine, node.memory_mib if more_memory else None,
                                        node.cpus if more_cpus else None)
                    for ref in made.nodes.values():
                        self.p.set_egress(ref.machine, True)
                    guest.adopt(before)
                    if new := {a.name for a in manifest.addons} - {a.name for a in before.addons}:
                        self._phase(op, "installing add-ons: " + ", ".join(sorted(new)))
                        op.result["addons"] = guest.addons(only=new)
                    for ref in made.nodes.values():
                        self.p.set_egress(ref.machine, False)
                    self._phase(op, "proving the baseline, as offline as a fork will be")
                    guest.health()
                except Exception:
                    op.result["diagnosis"] = guest.diagnose()
                    raise
            # how far a copy can grow is the first machine's, whatever the file leaves out: a template made of this one asks it
            nodes = tuple(n.model_copy(update={"memory_most_mib": b.memory_most_mib or b.memory_mib, "cpus_most": b.cpus_most or b.cpus})
                          for n, b in zip(manifest.nodes, before.nodes, strict=True))
            return self.template_from_lab(lab, manifest.name, manifest.model_copy(update={"nodes": nodes}), fixture)
        finally:
            if (left := self.journal.lab(lab)) and left.exists:
                self.lab_destroy(lab)

    @contextmanager
    def _or_failed(self, op: Operation, t: Template) -> Iterator[None]:
        try:
            yield
        except Exception as error:
            self.journal.save_template(replace(t, state=TemplateState.FAILED, source={}, error=str(error)))
            op.result["left_behind"] = self._drop(f"template-{t.id}", SOURCE)
            raise

    def _source(self, op: Operation, t: Template, manifest: Manifest) -> dict[str, Machine]:
        owner, shape = f"template-{t.id}", {n.name: n for n in manifest.nodes}
        self._phase(op, "creating machines")
        net = self._make(op, owner, SOURCE, "network", "net", self.p.create_network)
        boot = self.make_guest(self.p, manifest, t.architecture, {}, self.slow).boot

        def one(node: str) -> Machine:
            # an image of more than 1 GiB took over 3 minutes to become a disk
            disk = self._make(op, owner, SOURCE, "disk", f"{node}-boot", lambda name, labels: self.p.create_boot_disk(
                mirrored(manifest.image), t.architecture, name, labels, 600 * self.slow, shape[node].disk_gib))
            return self._make(op, owner, SOURCE, "machine", node, lambda name, labels: self.p.create_machine(
                name, disk, net, shape[node].cpus, shape[node].memory_mib, boot, True, labels, 90 * self.slow, dns=(node,),
                memory_most_mib=shape[node].memory_most_mib, cpus_most=shape[node].cpus_most),
                lambda m: m.id)

        machines = self._each(shape, one)
        self._mark(op, "machines_running")
        return machines

    def _build(self, op: Operation, t: Template, manifest: Manifest, machines: Mapping[str, Machine]) -> Template:
        source = {n: NodeRef(m.id, m.address or "") for n, m in machines.items()}
        guest = self._guest(t, source)
        try:
            self._phase(op, "installing K3s")
            guest.install()
            self._phase(op, "seeding the workload")
            guest.seed(t.fixture)
            self._phase(op, "waiting for the cluster to be healthy")
            guest.health(lambda m: self._mark(op, m), addons=False)  # K3s still pulls its own images here
            if manifest.addons:
                self._phase(op, "installing add-ons: " + ", ".join(a.name for a in manifest.addons))
                op.result["addons"] = guest.addons()
                self._mark(op, "addons_ready")
            for machine in machines.values():
                self.p.set_egress(machine.id, False)
            self._phase(op, "proving the baseline, as offline as a fork will be")
            health = guest.health()
        except Exception:
            op.result["diagnosis"] = guest.diagnose()
            raise
        op.result |= {"nodes": health.nodes, "observed": health.observed, "checksum": health.checksum}
        t = replace(t, state=TemplateState.PREPARED, source=source, expected=health.checksum)
        return self.journal.save_template(t)

    def template_capture(self, id: str, keep_source: bool = False, key: str | None = None) -> Template:
        if done := self._repeated(key, "template capture", id):
            return self._template(done.result["template"])
        with self._exclusive():
            t = self._template(id, TemplateState.PREPARED)
            if t.state != TemplateState.PREPARED:
                raise Refused(f"template {t.id} is {t.state}; only a prepared one can be captured")
            guest = self._guest(t, t.source)
            with self._operation("template capture", id, key) as op:
                op.result["template"] = t.id
                self._phase(op, "dropping the files that memory keeps")
                guest.slim()
                self._phase(op, "proving the baseline")
                if (health := guest.health()).checksum != t.expected:
                    raise NotBaseline(f"the source changed since it was prepared: {health.observed}")
                self.journal.save_template(replace(t, state=TemplateState.CAPTURING, error=""))
                try:
                    points = self._capture(op, t, guest)
                    faults.at("capture.publish")
                except Exception as error:
                    op.result["left_behind"] = self._drop(f"template-{t.id}", POINTS)
                    self.journal.save_template(replace(t, error=f"capture failed: {error}"))  # prepared again
                    guest.release()
                    raise
                # every point is ready: publish them together or not at all
                t = self.journal.save_template(replace(
                    t, state=TemplateState.READY, points=points, error="", source=t.source if keep_source else {}))
                self._mark(op, "published")
                if keep_source:
                    guest.release()
                else:
                    self._phase(op, "removing the source machines")
                    op.result["left_behind"] = self._drop(f"template-{t.id}", SOURCE)
                if self.policy.keep_warm:
                    for older in self.journal.templates():
                        if older.name == t.name and older.id != t.id:
                            self._drop(f"template-{older.id}", WARM)
                    self._warm(op, t)
        return t

    def template_from_lab(self, lab_id: str, name: str, becomes: Manifest | None = None, fixture: str | None = None,
                          workload: bool = True, nodes_ready: bool = True, exercise_digest: str = "") -> Template:
        """A template of a lab as it is now, with all that was done in it. Its points hold only what the lab wrote: the rest is shared
        with the template that the lab was copied from. The lab goes on. What its add-ons must look like is not checked in the copies:
        an exercise breaks them on purpose. The demo workload and the nodes still are."""
        if not re.fullmatch(r"[a-z]([a-z0-9-]{0,38}[a-z0-9])?", name):
            raise Refused("a template's name has 1 to 40 lower-case letters, digits and hyphens, and starts with a letter")
        with self._exclusive():
            lab = self._lab(lab_id, LabState.READY)
            base = self._template(lab.template)
            if becomes is None and any(t.name == name and not t.manifest.get("made_from") for t in self.journal.templates()):
                raise Refused(f"{name} is the name of a template with a file of its own")
            if (then := base.versions.get("provider")) != (today := self.p.version()):  # B34: copies would be 10 s late
                raise Refused(f"{base.id} was captured with {then}, and this is {today}: make {base.name} again first")
            self._room(0, new_lab=False, pool_mib=1024 * len(lab.nodes))
            version = self.journal.next_version(name)
            manifest = base.manifest | {"name": name, "addons": [], "made_from": base.id, "exercise_digest": exercise_digest}
            if not workload:  # the lab's exercise broke the way to the demo workload on purpose
                manifest["readiness"] = manifest["readiness"] | {"workload": False}
            if not nodes_ready:
                manifest["readiness"] = manifest["readiness"] | {"nodes_ready": False}
            if becomes is not None:  # a template with a file of its own (based_on): its copies are checked as the file says
                manifest = becomes.model_dump(mode="json") | {"made_from": base.id}
            t = replace(base, id=f"{name}-v{version}", name=name, version=version, state=TemplateState.PREPARED, manifest=manifest,
                        points={}, source={}, created_at=now(), error="", fixture=fixture if fixture is not None else base.fixture)
            guest = self._guest(t, lab.nodes)
            with self._operation("template from lab", name) as op:
                op.result |= {"template": t.id, "lab": lab.id, "made_from": base.id}
                self._phase(op, "looking at the lab")
                if becomes is not None:  # as before any template's capture: the files that only the installation read
                    guest.slim()
                # not the template's own patience: nobody else can work meanwhile, and what the lab broke may stay broken
                t = replace(t, expected=guest.health(deadline=45 * self.slow).checksum)
                try:
                    points = self._capture(op, replace(t, source=dict(lab.nodes)), guest)
                except Exception:
                    op.result["left_behind"] = self._drop(f"template-{t.id}", POINTS)
                    raise
                finally:
                    guest.release()
                return self.journal.save_template(replace(t, state=TemplateState.READY, points=points))

    # -- warm: a start from a point is quick only while some machine made from it exists (ADR-006) ----

    def _newest(self, t: Template) -> bool:
        return not any(o.name == t.name and o.version > t.version and o.state == TemplateState.READY for o in self.journal.templates())

    def _is_warm(self, t: Template) -> bool:
        if not self.policy.keep_warm or t.state != TemplateState.READY or not self._newest(t):
            return False
        phases = self.p.phases(self._labels(f"template-{t.id}", WARM))
        return len(phases) == len(t.points) and set(phases.values()) == {"paused"}

    def _warm(self, op: Operation, t: Template) -> None:
        """Start a machine from every point and pause it at once. It serves nobody: K3s is still frozen in it, as it was captured.

        A template that could not be kept warm works as well, only slower, so this never fails the operation.
        """
        self._phase(op, "keeping the template in memory")
        owner = f"template-{t.id}"
        try:
            self._drop(owner, WARM)
            if (free := self.p.free_memory_mib()) < (need := self._manifest(t).memory_mib):
                raise LimitReached(f"the host has {free} MiB free and {need} are needed")
            net = self._make(op, owner, WARM, "network", "net", self.p.create_network)

            def one(node: str) -> None:
                point, disks = t.points[node], {}
                for device, frozen in point.disks.items():
                    disks[device] = self._make(op, owner, WARM, "disk", f"{node}-{device}", lambda name, labels, frozen=frozen: (
                        self.p.copy_disk(frozen, name, labels, 90 * self.slow)))
                machine = self._make(op, owner, WARM, "machine", node, lambda name, labels: self.p.start_from_point(
                    name, point.point, disks, net, False, labels, 90 * self.slow, dns=(node,)), lambda m: m.id)
                faults.at(f"warm.{node}")
                self.p.pause(machine.id, 60 * self.slow)

            self._each(t.points, one)
            op.result["warm"] = True
        except Exception as error:
            op.result["warm"] = f"no: {error}"
            self.say(f"template {t.id} is not kept in memory, forks will start slower: {error}")
            self._drop(owner, WARM)

    def template_warm(self, id: str) -> bool:
        """Load a template again, as after a restart of the host. Answers whether it is warm now."""
        if not self.policy.keep_warm:
            raise Refused("LABFORK_KEEP_WARM is off")
        with self._exclusive():
            t = self._template(id)
            if not self._newest(t):
                raise Refused(f"only the newest version of {t.name} is kept warm")
            if not self._is_warm(t):
                with self._operation("template warm", t.id) as op:
                    self._warm(op, t)
            return self._is_warm(t)

    def _capture(self, op: Operation, t: Template, guest: Guest) -> dict[str, NodePoint]:
        """One point per node while K3s is frozen on all of them. Not a distributed atomic snapshot: nothing writes meanwhile."""
        roles = {n.name: n.role for n in self._manifest(t).nodes}
        self._phase(op, "holding K3s on every node")
        guest.hold()
        self._mark(op, "held")
        self._phase(op, "capturing")
        ids = {}
        for node, ref in t.source.items():
            faults.at(f"capture.{node}")
            ids[node] = self._make(op, f"template-{t.id}", POINTS, "point", node,
                                   lambda name, labels, machine=ref.machine: self.p.capture_point(machine, name, labels))
        ready = self._each(ids, lambda node: self.p.wait_point(ids[node], 300 * self.slow))
        self._mark(op, "points_ready")
        return {n: NodePoint(roles[n], p.id, dict(p.disks)) for n, p in ready.items()}

    def template_delete(self, id: str) -> None:
        with self._exclusive():
            self._delete_template(self._template(id))

    def _delete_template(self, t: Template) -> None:
        if t.id in self._in_work():
            raise Refused(f"template {t.id} is being built by another process")
        if users := [lab.id for lab in self.journal.labs() if lab.template == t.id and lab.exists]:
            raise Refused(f"template {t.id} is used by {', '.join(users)}: a reset needs its points")
        with self._operation("template delete", t.id) as op:
            self.journal.save_template(replace(t, state=TemplateState.DELETED, source={}, points={}))
            left = [line for generation in (WARM, SOURCE, POINTS) for line in self._drop(f"template-{t.id}", generation)]
            op.result["left_behind"] = left
            if left:
                raise ProviderError(f"still there: {'; '.join(left)}")

    def template_prune(self, dry_run: bool = False, wanted: set[str] | None = None) -> list[str]:
        """Remove failed versions, and ready ones beyond the newest `keep_versions`. Never one a lab uses. With `wanted`, the
        names of the templates that are in use (those of the exercises, and their ready templates): also every version of a
        template that is not among them and that none of them is made of (`based_on`, `made_from`)."""
        def old() -> list[Template]:
            all_, used = self.journal.templates(), {lab.template for lab in self.journal.labs() if lab.exists}
            ready = sorted((t for t in all_ if t.state == TemplateState.READY), key=lambda t: -t.version)
            keep = {t.id for t in ready if t in [r for r in ready if r.name == t.name][:self.policy.keep_versions]}
            if wanted is not None:
                names, by_id = set(wanted), {t.id: t for t in all_}
                while True:  # what a wanted template is made of is wanted too
                    more = {t.manifest.get("based_on") for t in ready if t.id in keep and t.name in names}
                    more |= {by_id[m].name for t in ready if t.id in keep and t.name in names
                             if (m := t.manifest.get("made_from")) in by_id}
                    if (more - {None, ""}) <= names:
                        break
                    names |= more - {None, ""}
                keep = {id for id in keep if by_id[id].name in names}
            return [t for t in all_ if t.id not in keep | used and t.state in (TemplateState.READY, TemplateState.FAILED)]
        if dry_run:
            return [t.id for t in old()]
        with self._exclusive():
            gone = old()
            for t in gone:
                self._delete_template(t)
        return [t.id for t in gone]

    # -- labs -----------------------------------------------------------------

    def _lab(self, id: str, *states: LabState) -> Lab:
        lab = self.journal.lab(id)
        if lab is None or lab.state == LabState.DELETED:
            raise Refused(f"no lab {id!r}")
        if states and lab.state not in states:
            raise Refused(f"lab {id} is {lab.state}; this needs {' or '.join(states)}")
        return lab

    def must_be_free(self, *names: str) -> None:
        """For the demo and the benchmark: they remove the labs they name."""
        for name in names:
            if (lab := self.journal.lab(name)) and lab.exists:
                raise Refused(f"lab {name} exists; destroy it first")

    def guest(self, id: str) -> Guest:
        lab = self._lab(id)
        if not lab.nodes:
            raise Refused(f"lab {id} has no machines: {lab.error}")
        return self._guest(self._template(lab.template), lab.nodes)

    def lab_fork(self, id: str, template: str, ttl_minutes: float | None = None, key: str | None = None,
                 dry_run: bool = False) -> Lab | dict[str, Any]:
        if not NAME.fullmatch(id):
            raise Refused("a lab's name has 1 to 20 lower-case letters, digits and hyphens, and starts with a letter")
        ttl = ttl_minutes if ttl_minutes is not None else self.policy.ttl_minutes
        if not 0 < ttl <= self.policy.ttl_minutes:
            raise LimitReached(f"a lab lives at most {self.policy.ttl_minutes:g} minutes")
        if self._repeated(key, "lab fork", id):
            return self._lab(id)

        def check() -> tuple[Template, int]:
            t = self._template(template)
            if t.state != TemplateState.READY:
                raise Refused(f"template {t.id} is {t.state}, not ready")
            before = self.journal.lab(id)
            if before and before.exists:
                raise Refused(f"lab {id} exists and is {before.state}")
            self._room(self._manifest(t).memory_mib, new_lab=True, pool_mib=512 * len(t.points), template=t.id)
            return t, before.generation + 1 if before else 1

        if dry_run:
            t, _ = check()
            return {"would fork": t.id, "into": id, "nodes": list(t.points), "memory_mib": self._manifest(t).memory_mib,
                    "ttl_minutes": ttl, "egress": "none"}
        with self._exclusive():
            t, generation = check()
            with self._operation("lab fork", id, key) as op:
                lab = self.journal.save_lab(Lab(id, t.id, LabState.PROVISIONING, generation, created_at=now(),
                                                expires_at=self.clock() + ttl * 60))
                try:
                    network, nodes = self._provision(op, lab, t, generation)
                    lab = self.journal.save_lab(replace(lab, state=LabState.VERIFYING))
                    faults.at("fork.verify")
                    self._prove(op, lab, t, nodes)
                except Exception as error:
                    self.journal.save_lab(replace(lab, state=LabState.FAILED, error=str(error)))
                    op.result["left_behind"] = self._drop(f"lab-{id}", generation)
                    raise
                lab = self.journal.save_lab(replace(lab, state=LabState.READY, network=network, nodes=nodes))
        return lab

    def lab_fork_many(self, ids: list[str], template: str | list[str], ttl_minutes: float | None = None) -> list[Lab]:
        """Several labs for a class, policy.fork_width of them at the same moment. Each is its own operation and is proved like a
        single fork, also against the others made at that moment. One that fails is removed and does not stop the others: read
        each lab's state in the answer. template: one for all, or one for each id."""
        names = [template] * len(ids) if isinstance(template, str) else template
        if len(names) != len(ids):
            raise Refused(f"{len(ids)} labs and {len(names)} templates")
        if len(set(ids)) != len(ids):
            raise Refused("a lab is named twice")
        for id in ids:
            if not NAME.fullmatch(id):
                raise Refused(f"{id!r}: a lab's name has 1 to 20 lower-case letters, digits and hyphens, and starts with a letter")
        ttl = ttl_minutes if ttl_minutes is not None else self.policy.ttl_minutes
        if not 0 < ttl <= self.policy.ttl_minutes:
            raise LimitReached(f"a lab lives at most {self.policy.ttl_minutes:g} minutes")
        with self._exclusive():
            found = {name: self._template(name) for name in dict.fromkeys(names)}
            for t in found.values():
                if t.state != TemplateState.READY:
                    raise Refused(f"template {t.id} is {t.state}, not ready")
            of = {id: found[name] for id, name in zip(ids, names, strict=True)}
            generations = {}
            for id in ids:
                before = self.journal.lab(id)
                if before and before.exists:
                    raise Refused(f"lab {id} exists and is {before.state}")
                generations[id] = before.generation + 1 if before else 1
            largest = max(found.values(), key=lambda t: self._manifest(t).memory_mib)
            self._room(self._manifest(largest).memory_mib, new_lab=True, count=len(ids), pool_mib=512 * len(largest.points),
                       template=largest.id)
            ops: dict[str, Operation] = {}
            labs: dict[str, Lab] = {}
            for id in ids:  # every record exists before anything is made
                ops[id] = self.journal.begin("lab fork", id, None)
                labs[id] = self.journal.save_lab(Lab(id, of[id].id, LabState.PROVISIONING, generations[id], created_at=now(),
                                                     expires_at=self.clock() + ttl * 60))

            def failed(id: str, error: Exception) -> None:
                op = ops[id]
                labs[id] = self.journal.save_lab(replace(labs[id], state=LabState.FAILED, error=str(error)))
                op.result["left_behind"] = self._drop(f"lab-{id}", generations[id])
                op.phase, op.error = "failed", f"{type(error).__name__}: {error}"
                self._close(op)

            def provision(id: str) -> tuple[str, dict[str, NodeRef]] | None:
                try:
                    made = self._provision(ops[id], labs[id], of[id], generations[id])
                    labs[id] = self.journal.save_lab(replace(labs[id], state=LabState.VERIFYING))
                    return made
                except Exception as error:
                    failed(id, error)
                    return None

            made: dict[str, tuple[str, dict[str, NodeRef]]] = {}
            siblings: dict[str, tuple[Template, dict[str, NodeRef]]] = {}

            def prove(id: str) -> None:
                network, nodes = made[id]
                try:
                    faults.at("fork.verify")
                    self._prove(ops[id], labs[id], of[id], nodes, {other: s for other, s in siblings.items() if other != id})
                except Exception as error:
                    failed(id, error)
                    return
                labs[id] = self.journal.save_lab(replace(labs[id], state=LabState.READY, network=network, nodes=nodes))
                ops[id].phase = "done"
                self._close(ops[id])

            width = self.policy.fork_width
            for wave in (ids[i:i + width] for i in range(0, len(ids), width)):  # the labs of earlier waves are ready: _forbidden has them
                began = time.monotonic()
                for id in wave:
                    self._starts[ops[id].id] = began
                made = {id: m for id, m in self._each(wave, provision).items() if m}
                siblings = {id: (of[id], nodes) for id, (_, nodes) in made.items()}
                self._each(list(made), prove)
            for op in ops.values():
                self._starts.pop(op.id, None)
        return [labs[id] for id in ids]

    def _close(self, op: Operation) -> None:
        self._mark(op, "finished")
        op.finished_at = now()
        self.journal.save_operation(op)
        self._report(op)

    def _provision(self, op: Operation, lab: Lab, t: Template, generation: int) -> tuple[str, dict[str, NodeRef]]:
        """New network, new disks, new machines. Nothing is shared with any other lab or generation."""
        owner = f"lab-{lab.id}"
        op.result |= {"template": t.id, "generation": generation}
        self._phase(op, "copying disks")
        net = self._make(op, owner, generation, "network", "net", self.p.create_network)
        wanted = {f"{node}-{device}": frozen for node, point in t.points.items() for device, frozen in point.disks.items()}
        copies = self._each(wanted, lambda what: self._make(op, owner, generation, "disk", what, lambda name, labels: (
            faults.at(f"copy.{what}"), self.p.copy_disk(wanted[what], name, labels, 90 * self.slow))[1]))
        self._mark(op, "disks_copied")
        self._phase(op, "starting machines")

        def start(node: str) -> Machine:
            point = t.points[node]
            disks = {device: copies[f"{node}-{device}"] for device in point.disks}
            return self._make(op, owner, generation, "machine", node, lambda name, labels: self.p.start_from_point(
                name, point.point, disks, net, False, labels, 90 * self.slow, dns=(node,)), lambda m: m.id)

        machines = self._each(t.points, start)
        self._mark(op, "machines_running")
        faults.at("machines")
        return net, {n: NodeRef(m.id, m.address or "") for n, m in machines.items()}

    def _prove(self, op: Operation, lab: Lab, t: Template, nodes: dict[str, NodeRef],
               siblings: Mapping[str, tuple[Template, dict[str, NodeRef]]] | None = None) -> None:
        """Healthy, holding the template's data, and isolated. Anything less is a failure.

        siblings: the other labs made in the same batch. They are not ready yet, and must be out of reach all the same."""
        guest = self._guest(t, nodes)
        self._phase(op, "waiting for the cluster to be healthy")
        few = self.policy.isolation_neighbours
        paths = self._forbidden(lab.id, guest, nodes, few)
        if few and siblings:
            siblings = {other: siblings[other] for other in random.sample(sorted(siblings), min(few, len(siblings)))}
        # Each lab of a batch probes the way to every other one; the way back is the other lab's own probe.
        agent = agent_of(nodes)
        paths += [(f"lab {other}'s API", guest, agent, far["server"].address, 6443) for other, (_, far) in (siblings or {}).items()]
        probing: list[Future[dict[str, str]]] = []

        with ThreadPoolExecutor(1) as beside:  # a denial is a timeout, so it is waited for while the cluster is checked
            def reached(milestone: str) -> None:
                self._mark(op, milestone)

            try:
                guest.release()
                # From here the nodes have their network and their peers. The probes do not need Kubernetes: the positive
                # control is a connection from the agent to its server's API port, and it is waited for before any denial counts.
                probing.append(beside.submit(self._probe, guest, nodes, paths, 20 * self.slow))
                health = guest.health(reached, self.policy.copy_ready_seconds or None, new_pod=self.policy.new_pod_check)
            except Exception:
                op.result["diagnosis"] = guest.diagnose()
                raise
            op.result |= {"nodes": health.nodes, "checksum": health.checksum, "new_pod": self.policy.new_pod_check}
            if health.checksum != t.expected:
                raise NotBaseline(f"checksum {health.checksum[:12]}, the template's is {t.expected[:12]}: {health.observed}")
            self._phase(op, "checking isolation")
            op.result["isolation"] = probing[0].result()
        self._mark(op, "isolation_checked")

    def _forbidden(self, id: str, guest: Guest, nodes: Mapping[str, NodeRef], few: int = 0) -> list[Way]:
        """Every path that must not exist for this lab; with `few`, to and from so many of the other labs only."""
        agent = agent_of(nodes)
        denied: list[Way] = []
        others = [lab for lab in self.journal.labs() if lab.id != id and lab.nodes and lab.state == LabState.READY]
        if few and others:  # chosen among those that run: one that sleeps cannot be asked
            phases = self.p.phases({"owner": "labfork", "journal": self.journal.id})
            others = [lab for lab in others if all(phases.get(r.machine) == "running" for r in lab.nodes.values())]
            others = random.sample(others, min(few, len(others)))
        for other in others:
            far = self._guest(self._template(other.template), other.nodes)
            denied.append((f"lab {other.id}'s API", guest, agent, other.nodes["server"].address, 6443))
            denied.append((f"from lab {other.id}, this API", far, agent_of(other.nodes), nodes["server"].address, 6443))
        for t in self.journal.templates():
            if t.source:
                denied.append((f"template {t.id}'s source", guest, agent, t.source["server"].address, 6443))
        for address in self.p.control_addresses():
            host, _, port = address.rpartition(":")
            denied.append(("the provider's control API", guest, agent, host, int(port)))
        for node in nodes:
            denied += [(f"{what} from {node}", guest, node, host, port) for what, host, port in OUTSIDE]
        return denied

    @staticmethod
    def _probe(guest: Guest, nodes: Mapping[str, NodeRef], denied: list[Way], patience: float = 0) -> dict[str, str]:
        """Try every forbidden path, against a positive control. Raises if one exists. Does not touch the journal: it runs in a thread.

        patience: how long the positive control may take to pass, for a lab that was released a moment ago."""
        give_up = time.monotonic() + patience
        while not guest.reach(agent_of(nodes), nodes["server"].address, 6443):
            if time.monotonic() < give_up:
                time.sleep(0.1)
                continue
            raise NotIsolated("positive control failed: the agent cannot reach its own server, so a denial would prove nothing")
        seen = {"its own API": "reached"}

        # A denial is a timeout, so all paths are tried at once: one command on each node tries all of that node's targets.
        # Every other lab adds two paths; with one command per path, ten labs were already too many for a small pool.
        groups: dict[tuple[int, str], list[Way]] = {}
        for way in denied:
            groups.setdefault((id(way[1]), way[2]), []).append(way)

        def answers_of(ways: list[Way]) -> list[str]:
            _, who, node, _, _ = ways[0]
            return ["REACHED" if open_ else "denied" for open_ in who.reach_many(node, [(host, port) for *_, host, port in ways])]

        def probe(ways: list[Way]) -> list[str]:
            who = ways[0][1]
            if who is guest:
                return answers_of(ways)
            # Another lab may be paused while it is asked. A command's timeout is counted inside its machine, so it stands still
            # with it, and this lab waited for as long as the other one slept (BUGS.md, B39). So this host's clock counts here.
            box: list[list[str]] = []

            def ask() -> None:
                try:
                    box.append(answers_of(ways))
                except Exception as error:  # another lab's machine is down; that must not stop this one
                    box.append([f"not tested: {error}"] * len(ways))

            asking = threading.Thread(target=ask, daemon=True)
            asking.start()
            asking.join(NEIGHBOUR_SECONDS)
            return box[0] if box else [f"not tested: no answer in {NEIGHBOUR_SECONDS:g} s"] * len(ways)

        with ThreadPoolExecutor(min(64, max(1, len(groups)))) as pool:
            for ways, answers in zip(groups.values(), pool.map(probe, groups.values()), strict=True):
                seen |= {way[0]: answer for way, answer in zip(ways, answers, strict=True)}
        seen = {"its own API": "reached"} | {what: seen[what] for what, *_ in denied}
        open_ = [what for what, answer in seen.items() if answer == "REACHED"]
        if open_:
            raise NotIsolated(f"reached, and must not be: {', '.join(open_)}")
        return seen

    def lab_reset(self, id: str, key: str | None = None, dry_run: bool = False) -> Lab | dict[str, Any]:
        """Replace the lab by a new generation from the same points. Until that one is proved, the old one stays."""
        if self._repeated(key, "lab reset", id):
            return self._lab(id)

        def check() -> tuple[Lab, Template]:
            lab = self._lab(id, LabState.READY, LabState.FAILED)
            if not lab.nodes:
                raise Refused(f"lab {id} has no machines; fork it again")
            t = self._template(lab.template)
            self._room(self._manifest(t).memory_mib, new_lab=False)
            return lab, t

        if dry_run:
            lab, t = check()
            return {"would reset": id, "to": t.id, "generation": f"{lab.generation} -> {lab.generation + 1}",
                    "memory_mib_during_reset": self._manifest(t).memory_mib}
        with self._exclusive():
            lab, t = check()
            with self._operation("lab reset", id, key) as op:
                self.journal.save_lab(replace(lab, state=LabState.RESETTING))
                # a reset that was cut off never took its number, but its names carry another operation's id
                generation = lab.generation + 1
                try:
                    network, nodes = self._provision(op, lab, t, generation)
                    faults.at("reset.verify")
                    self._prove(op, lab, t, nodes)
                    faults.at("reset.verified")
                except Exception as error:
                    self.journal.save_lab(replace(lab, error=f"reset failed, generation {lab.generation} stays: {error}"))
                    op.result["left_behind"] = self._drop(f"lab-{id}", generation)
                    raise
                old = lab.generation
                lab = self.journal.save_lab(replace(
                    lab, state=LabState.READY, generation=generation, network=network, nodes=nodes, error=""))
                self._mark(op, "swapped")
                faults.at("reset.swapped")
                self._phase(op, f"removing generation {old}")
                if left := self._drop(f"lab-{id}", old):
                    op.result["left_behind"] = left  # the next operation tries again
        return lab

    def lab_destroy(self, id: str, key: str | None = None, dry_run: bool = False) -> dict[str, Any]:
        if self._repeated(key, "lab destroy", id):
            return {"destroyed": id}
        if dry_run:
            self._lab(id)
            owned = {"owner": "labfork", "journal": self.journal.id, "for": f"lab-{id}"}
            return {"would remove": [f"{r.kind} {r.name}" for r in self.p.inventory(owned)]}
        with self._exclusive():
            lab = self.journal.lab(id)
            if lab is None:
                raise Refused(f"no lab {id!r}")
            if lab.state != LabState.DELETED:  # destroying twice is not an error
                self._destroy(lab, key)
        return {"destroyed": id}

    def _destroy(self, lab: Lab, key: str | None = None) -> None:
        with self._operation("lab destroy", lab.id, key):
            lab = self.journal.save_lab(replace(lab, state=LabState.DELETING))
            faults.at("destroy")
            self._finish_destroy(lab)

    def _finish_destroy(self, lab: Lab) -> None:
        if left := self._drop(f"lab-{lab.id}", lab.generation):
            raise ProviderError(f"still there: {'; '.join(left)}")  # stays DELETING: the next operation goes on
        self.journal.save_lab(replace(lab, state=LabState.DELETED, nodes={}, network=""))

    def lab_break(self, id: str, scenario: str) -> dict[str, str]:
        if scenario not in SCENARIOS:
            raise Refused(f"no scenario {scenario!r}; there are {', '.join(SCENARIOS)}")
        with self._exclusive():
            self._lab(id, LabState.READY)
            with self._operation("lab break", id) as op:
                op.result["scenario"] = scenario
                self.guest(id).damage(scenario)
        return {"lab": id, "broken": SCENARIOS[scenario]}

    def _to_disk(self, lab: Lab) -> None:
        """Hibernate every machine of the lab, or none: a lab sleeps as a whole."""
        done: list[str] = []
        try:
            for ref in lab.nodes.values():
                self.p.hibernate(ref.machine, 120 * self.slow)
                done.append(ref.machine)
        except Exception:
            for machine in done:
                self.p.wake(machine, 120 * self.slow)
            raise

    def lab_hibernate(self, id: str) -> Lab:
        with self._exclusive():
            lab = self._lab(id, LabState.READY)
            with self._operation("lab hibernate", id):
                self._to_disk(lab)
                return self.journal.save_lab(replace(lab, state=LabState.HIBERNATED))

    def lab_save(self, id: str, days: float | None = None) -> Lab:
        """Hibernate the lab and keep it beyond its ttl, for `days` (policy.max_saved_days at most): `cleanup` leaves it until then
        and destroys it after. A lab that is hibernated already is only marked. Saved labs take no memory and have a limit of their
        own, policy.max_saved_labs. A broken cluster is saved as well: what is recorded is whether it was healthy, for the resume."""
        days = days if days is not None else self.policy.max_saved_days
        if not 0 < days <= self.policy.max_saved_days:
            raise LimitReached(f"a saved lab is kept at most {self.policy.max_saved_days:g} days")
        with self._exclusive():
            lab = self._lab(id, LabState.READY, LabState.HIBERNATED)
            if lab.saved:  # a second save would be a way around max_saved_days
                raise Refused(f"lab {id} is saved already: resume it first")
            if (saved := sum(each.saved for each in self.journal.labs())) >= self.policy.max_saved_labs:
                raise LimitReached(f"{saved} labs are saved and the limit is {self.policy.max_saved_labs}")
            t = self._template(lab.template)
            memory = self._manifest(t).memory_mib
            if lab.state == LabState.READY and (room := self.p.pool_room_mib()) is not None and room < memory:
                raise LimitReached(f"the storage pool has room for {max(room, 0)} MiB and the lab's memory, up to {memory}, goes there")
            with self._operation("lab save", id) as op:
                healthy = False  # of a lab that sleeps already nothing is known
                if lab.state == LabState.READY:
                    try:
                        self._guest(t, lab.nodes).health(deadline=15 * self.slow, new_pod=self.policy.new_pod_check)
                        healthy = True
                    except Exception as error:  # noqa: BLE001 - not a reason to refuse: half-way through an exercise it is broken
                        op.result["not_healthy"] = str(error)[:300]
                    self._mark(op, "health_asked")
                    self._to_disk(lab)
                    self._mark(op, "hibernated")
                until = self.clock() + days * 86400
                op.result |= {"days": days, "saved_until": until, "healthy": healthy}
                return self.journal.save_lab(replace(lab, state=LabState.HIBERNATED, saved_until=until, saved_healthy=healthy))

    def _wake(self, op: Operation, lab: Lab, t: Template, healthy: bool = True) -> Lab:
        """-> the lab in VERIFYING, awake and seen healthy. One that does not come back is FAILED, and `cleanup` removes it.
        Without `healthy`, for a lab that was not healthy before it slept: every node must answer a command, and no more is asked."""
        try:
            woken = self._each(lab.nodes, lambda n: self.p.wake(lab.nodes[n].machine, 120 * self.slow))
            self._mark(op, "machines_running")
            nodes = {n: NodeRef(m.id, m.address or "") for n, m in woken.items()}
            lab = self.journal.save_lab(replace(lab, state=LabState.VERIFYING, nodes=nodes))
            guest = self._guest(t, nodes)
            if healthy:
                # healthy, not at the baseline: a learner's work must survive hibernation
                op.result["nodes"] = guest.health(lambda m: self._mark(op, m)).nodes
            else:
                self._each(nodes, lambda n: guest.exec(n, ["true"], 60 * self.slow).ok())
                self._mark(op, "nodes_answer")
            op.result["proved"] = "healthy" if healthy else "awake, as it was saved: not healthy"
        except Exception as error:
            self.journal.save_lab(replace(lab, state=LabState.FAILED, error=f"wake failed: {error}"))
            raise
        return lab

    def lab_wake(self, id: str) -> Lab:
        with self._exclusive():
            lab = self._lab(id, LabState.HIBERNATED)
            if lab.saved:  # awake it would keep saved_until, and its ttl is long over
                raise Refused(f"lab {id} is saved: resume it (labfork lab resume)")
            t = self._template(lab.template)
            self._room(self._manifest(t).memory_mib, new_lab=False)
            with self._operation("lab wake", id) as op:
                return self.journal.save_lab(replace(self._wake(op, lab, t), state=LabState.READY))

    def lab_resume(self, id: str, ttl_minutes: float | None = None) -> Lab:
        """Wake a saved lab, prove it healthy if it was when it was saved, and let it live a normal ttl from now. It is admitted
        like a new lab: max_labs and memory are checked first, and a refusal leaves it saved."""
        ttl = ttl_minutes if ttl_minutes is not None else self.policy.ttl_minutes
        if not 0 < ttl <= self.policy.ttl_minutes:
            raise LimitReached(f"a lab lives at most {self.policy.ttl_minutes:g} minutes")
        with self._exclusive():
            lab = self._lab(id, LabState.HIBERNATED)
            if not lab.saved:
                raise Refused(f"lab {id} is hibernated, not saved: wake it (labfork lab wake)")
            if lab.saved_until <= self.clock():
                raise Refused(f"lab {id} was saved until its time was over: labfork cleanup removes it")
            t = self._template(lab.template)
            # as a copy of its template is admitted. What a lab that comes back from the disk really takes is not measured
            self._room(self._manifest(t).memory_mib, new_lab=True, template=t.id)
            with self._operation("lab resume", id) as op:
                op.result["saved_days_left"] = round((lab.saved_until - self.clock()) / 86400, 2)
                lab = self._wake(op, lab, t, healthy=lab.saved_healthy)
                return self.journal.save_lab(replace(lab, state=LabState.READY, saved_until=0, saved_healthy=False,
                                                     expires_at=self.clock() + ttl * 60))

    # -- looking --------------------------------------------------------------

    def lab_status(self, id: str, deadline: float = 20) -> dict[str, Any]:
        """The journal's record and what the machines say now. Never claims health it did not see."""
        lab = self._lab(id)
        seen = self.p.phases(self._labels(f"lab-{id}", lab.generation)) if lab.nodes else {}
        answer: dict[str, Any] = {
            "lab": id, "template": lab.template, "state": str(lab.state), "generation": lab.generation, "error": lab.error,
            "expires_in_minutes": round((lab.ends_at - self.clock()) / 60, 1), "saved": lab.saved,
            "nodes": {n: {"address": r.address, "machine": seen.get(r.machine, "missing")} for n, r in lab.nodes.items()},
        }
        if lab.state != LabState.READY:
            return answer | {"healthy": None}
        if any(phase != "running" for phase in (seen.get(r.machine) for r in lab.nodes.values())):
            return answer | {"healthy": False, "why": "a machine is not running"}
        t = self._template(lab.template)
        try:
            health = self._guest(t, lab.nodes).health(deadline=deadline)
        except Exception as error:
            return answer | {"healthy": False, "why": str(error)}
        return answer | {"healthy": True, "at_baseline": health.checksum == t.expected, "observed": health.observed}

    def verify(self, wait: float = 60) -> dict[str, Any]:
        """Check every ready lab: healthy, and isolated from all others. A lab that is being removed gets `wait` seconds to go."""
        began, leaving = time.monotonic(), {lab.id for lab in self.journal.labs() if lab.state == LabState.DELETING}
        while leaving and time.monotonic() - began < wait:  # another process removes it: no fault, only not over yet
            time.sleep(min(1.0, wait))
            leaving = {lab.id for lab in self.journal.labs() if lab.state == LabState.DELETING}
        waited = round(time.monotonic() - began, 1)
        labs: dict[str, dict[str, Any]] = {}
        probing: dict[str, Future[dict[str, str]]] = {}
        with ThreadPoolExecutor(8) as pool:  # the probes of one lab wait for timeouts, so the labs are probed side by side
            for lab in (each for each in self.journal.labs() if each.exists):
                if lab.state != LabState.READY:  # a hibernated lab cannot be asked, and that is no fault
                    labs[lab.id] = {"state": str(lab.state), "verified": None if lab.state == LabState.HIBERNATED else False}
                    if lab.state == LabState.DELETING:
                        labs[lab.id] |= {"waited_s": waited, "error": f"still being removed after {waited} s"}
                    continue
                try:
                    labs[lab.id] = self.lab_status(lab.id, 60)
                    guest = self.guest(lab.id)  # the journal is read here, not in the threads
                except Refused:
                    if any(each.id == lab.id and each.exists for each in self.journal.labs()):
                        raise
                    labs.pop(lab.id, None)  # another process removed it since the list was read: no fault (#34)
                    continue
                probing[lab.id] = pool.submit(self._probe, guest, lab.nodes, self._forbidden(lab.id, guest, lab.nodes))
            for id, probe in probing.items():
                try:
                    labs[id]["isolation"] = probe.result()
                except Exception as error:
                    labs[id]["isolation_error"] = str(error)
                labs[id]["verified"] = bool(labs[id]["healthy"]) and "isolation_error" not in labs[id]
        wanted = self._wanted()
        unwanted = [f"{r.kind} {r.name}" for r in self.p.inventory({"owner": "labfork", "journal": self.journal.id})
                    if (r.labels["for"], r.labels["generation"]) not in wanted]
        return {"labs": labs, "unreferenced_resources": unwanted,
                "passed": not unwanted and all(entry["verified"] is not False for entry in labs.values())}

    # -- ending ---------------------------------------------------------------

    def cleanup(self) -> list[str]:
        """Reconcile, then destroy every lab past its time."""
        with self.journal.lock("all", self.patience):
            did = self._reconcile()
            for lab in self.journal.labs():
                if lab.exists and lab.ends_at <= self.clock():
                    self._destroy(lab)
                    did.append(f"lab {lab.id}: {'saved, its time is over' if lab.saved else 'expired'}, destroyed")
        return did

    def teardown(self) -> tuple[int, list[str]]:
        """Remove everything this journal owns, whatever state it is in."""
        with self.journal.lock("all", self.patience), self._operation("teardown", "everything") as op:
            if in_work := self._in_work():
                raise Refused(f"being built by another process: {', '.join(sorted(in_work))}")
            removed, left = cleanup(self.p, {"owner": "labfork", "journal": self.journal.id}, 90 * self.slow)
            if not left:
                for lab in self.journal.labs():
                    if lab.state != LabState.DELETING:
                        lab = self.journal.save_lab(replace(lab, state=LabState.DELETING))
                    self.journal.save_lab(replace(lab, state=LabState.DELETED, nodes={}, network=""))
                for t in self.journal.templates():
                    self.journal.save_template(replace(t, state=TemplateState.DELETED, source={}, points={}))
                for r in self.journal.resources():
                    self.journal.gone(r.name)
            op.result |= {"removed": len(removed), "left_behind": left}
        return len(removed), left
