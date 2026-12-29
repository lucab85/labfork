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
    network_policy: bool = True
    """K3s's own NetworkPolicy controller. With it a pod that calls a Service without endpoints waits for a timeout:
    the controller accepts the packet before kube-proxy's rule can refuse it (seen with K3s v1.37.4). Without it the
    connection is refused at once, as in a kind cluster, and no NetworkPolicy is enforced."""


class K0s(Strict):
    version: Annotated[str, StringConstraints(pattern=r"^v\d+\.\d+\.\d+\+k0s\.\d+$")]
    sha256: dict[Architecture, Sha256] = Field(min_length=1)


class Node(Strict):
    name: Name
    role: Literal["server", "agent"]
    cpus: int = Field(ge=1, le=8)
    memory_mib: int = Field(ge=512, le=16384, multiple_of=128)
    cpus_most: int | None = Field(default=None, ge=1, le=8)
    """The most processors this node's machine can be given while it runs. Left out: `cpus`."""
    memory_most_mib: int | None = Field(default=None, ge=512, le=16384, multiple_of=128)
    """The most this node's machine can be given while it runs. A copy can never have more than its template's machine
    could: a template that others are made from by growing a copy must say so here. Left out: `memory_mib`."""
    # The boot disk is as large as the provider makes it (10 GiB on Virtax) unless this says more: large images need it.
    disk_gib: int | None = Field(default=None, ge=10, le=64)

    @model_validator(mode="after")
    def most_is_not_less(self) -> Node:
        if self.memory_most_mib is not None and self.memory_most_mib < self.memory_mib:
            raise ValueError("memory_most_mib must not be less than memory_mib")
        if self.cpus_most is not None and self.cpus_most < self.cpus:
            raise ValueError("cpus_most must not be less than cpus")
        return self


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


class Check(Strict):
    """One expected state: a question to the cluster and the answer that counts as right.

    Used for an add-on's readiness and for an exercise's validator. Exactly one of `kubectl` and `sh`, and one of the answers.
    """

    name: str = Field(min_length=3, max_length=120)
    kubectl: str = ""
    """Arguments of kubectl, run on the server: `get deployment web -n demo -o jsonpath={.status.availableReplicas}`."""
    sh: str = ""
    """A shell script on `node`. Its output is the answer; a failing script is a wrong answer."""
    node: Name = "server"
    equals: str | None = None
    matches: str | None = None
    """A regular expression that must be found in the answer."""
    at_least: float | None = None
    within_seconds: int = Field(default=60, ge=1, le=1800)
    """The state may take this long to come about."""
    takes_seconds: int = Field(default=30, ge=1, le=600)
    """One question may take this long to answer: a check that sends load for half a minute, for example."""
    alone: bool = False
    """Asked after the others, by itself: for a check that changes what the others read (it stops a container, sends load)."""

    @model_validator(mode="after")
    def one_question_one_answer(self) -> Check:
        if bool(self.kubectl) == bool(self.sh):
            raise ValueError(f"check {self.name!r}: give kubectl or sh, one of them")
        if sum(x is not None for x in (self.equals, self.matches, self.at_least)) != 1:
            raise ValueError(f"check {self.name!r}: give equals, matches or at_least, one of them")
        if self.matches is not None:
            re.compile(self.matches)
        return self


class Source(Strict):
    """A file from the internet, taken while the template is built and refused if it is not the one that was reviewed."""

    url: Annotated[str, StringConstraints(pattern=r"^https://[A-Za-z0-9._~:/?#@!$&()*+,;=%-]+$")]
    sha256: Sha256


class Addon(Strict):
    """Something installed on the cluster before it is captured: every fork then has it running.

    In a template file an add-on is a name; `load` reads templates/addons/NAME/addon.yaml and the files beside it.
    """

    name: Name
    about: str = ""
    sources: tuple[Source, ...] = ()
    """Kubernetes YAML to apply, from the internet."""
    files: tuple[str, ...] = ()
    """Kubernetes YAML to apply after the sources, from files beside addon.yaml."""
    texts: dict[str, str] = {}
    """What those files hold. `load` fills it in, so that a stored template needs no file."""
    namespace: str = ""
    """Given to kubectl apply for the sources and files, and created first."""
    images: tuple[str, ...] = ()
    """Pulled on every node while the template has egress, for pods that start later: a lab has no egress.
    "NAME" is pulled as it is. "NAME PIN" pulls PIN, an image by digest, and gives it the name the manifests use."""
    tree: str = ""
    """A folder beside addon.yaml, copied to the server as it is and not applied: scripts and YAML the exercises use."""
    tree_to: str = Field(default="/opt/lab", pattern=r"^/opt/[a-z0-9/-]+$")
    tree_texts: dict[str, str] = {}
    setup: str = ""
    """A shell script on the server after the apply, with egress: to pull a model, for example."""
    ready: tuple[Check, ...] = Field(min_length=1)
    """Expected states. A template is built, and a fork is handed over, only when all hold."""


class Readiness(Strict):
    expected_nodes: int = Field(ge=1)
    timeout_seconds: int = Field(default=300, ge=10, le=1800)
    workload: bool = True
    """False for a template of a lab whose exercise breaks the way to the demo workload on purpose (DNS, the CNI): its
    health and its copies' health then leave that question out. Only `exercise ready` sets it."""
    nodes_ready: bool = True
    """False when the exercise leaves the nodes NotReady on purpose (no CNI): the nodes must be there on their addresses and the
    API must answer, and nothing is asked of the workload."""


class Manifest(Strict):
    schema_version: Literal[1]
    name: Name
    image: Pinned
    distribution: Literal["k3s", "k0s", "kubeadm", "microshift"] = "k3s"
    """What runs Kubernetes on the nodes. `kubeadm` needs the kind project's node image (kindest/node), which carries the
    kubelet, kubeadm and containerd of one Kubernetes version; of three servers each is in etcd. `microshift` needs MicroShift's own
    image and is one node: the server, which also runs the workload. `k0s` runs on the image of the K3s templates,
    with one controller that is a worker too."""
    k3s: K3s | None = None
    k0s: K0s | None = None
    bootstrap: Bootstrap = Bootstrap()
    addons: tuple[Addon, ...] = ()
    based_on: Name | None = None
    """In a file: the template that this one is made of. A copy of it is given this manifest's memory, packages, K3s options and
    add-ons, and is captured: the points hold only what that changed, and its labs share the rest with the labs of the other one.
    Image, K3s version and nodes must be the same, and no node may have more memory or processors than the other's
    `memory_most_mib` and `cpus_most`."""
    made_from: str = ""
    """The template of the lab that this one was captured from (`Service.template_from_lab`). Never in a file."""
    exercise_digest: str = ""
    """Of a ready template: `exercises.digest` of the exercise that had begun in the lab it was captured from. Never in a file."""
    workload: Workload
    lab_egress: Literal["none"] = "none"
    """What a lab may send out. Only the bootstrap of a template gets egress."""
    nodes: tuple[Node, ...] = Field(min_length=1)
    readiness: Readiness

    @model_validator(mode="after")
    def consistent(self) -> Manifest:
        servers = [n for n in self.nodes if n.role == "server"]
        if (self.distribution == "k3s") != (self.k3s is not None):
            raise ValueError("k3s: is needed with distribution k3s, and only with it")
        if (self.distribution == "k0s") != (self.k0s is not None):
            raise ValueError("k0s: is needed with distribution k0s, and only with it")
        if self.distribution in ("k0s", "microshift") and len(servers) != 1:
            raise ValueError(f"a {self.distribution} template has one server")
        if len(servers) not in (1, 3, 5):
            raise ValueError(f"one server, or three or five for a control plane that keeps its quorum, not {len(servers)}")
        if self.nodes[0].name != "server" or self.nodes[0].role != "server":
            raise ValueError('the first node must be a server named "server": the others join it')
        if self.distribution == "microshift" and len(self.nodes) != 1:
            raise ValueError("a microshift template is one node, the server: MicroShift has no second node")
        if not self.agents and (self.distribution not in ("k3s", "microshift") or len(servers) > 1):
            raise ValueError("at least one agent node is needed: the workload that proves a lab runs on it")
        if self.based_on and self.distribution != "k3s":
            raise ValueError("based_on: is for K3s templates")
        if len({a.name for a in self.addons}) != len(self.addons):
            raise ValueError("an add-on is named twice")
        if len({n.name for n in self.nodes}) != len(self.nodes):
            raise ValueError("node names must be unique")
        if self.readiness.expected_nodes != len(self.nodes):
            raise ValueError("readiness.expected_nodes must equal the number of nodes")
        return self

    @property
    def agents(self) -> tuple[str, ...]:
        return tuple(n.name for n in self.nodes if n.role == "agent")

    @property
    def workers(self) -> tuple[str, ...]:
        """The nodes that run the workload: the agents, or the server of a template that is one node."""
        return self.agents or self.servers[:1]

    @property
    def servers(self) -> tuple[str, ...]:
        return tuple(n.name for n in self.nodes if n.role == "server")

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
    raw = yaml.safe_load(path.read_text())
    if isinstance(raw, dict) and isinstance(raw.get("addons"), list):
        raw["addons"] = [load_addon(path.parent / "addons" / a) if isinstance(a, str) else a for a in raw["addons"]]
    return Manifest.model_validate(raw)


def load_addon(folder: Path) -> dict[str, object]:
    """An add-on's definition with its files read in. `folder` is templates/addons/NAME."""
    if not re.fullmatch(r"[a-z][a-z0-9-]*", folder.name) or not (folder / "addon.yaml").is_file():
        raise ValueError(f"no add-on {folder.name!r}: {folder}/addon.yaml is not there")
    raw = yaml.safe_load((folder / "addon.yaml").read_text())
    names = raw.get("files", [])
    if any(Path(n).is_absolute() or ".." in Path(n).parts for n in names):
        raise ValueError(f"add-on {folder.name}: files must be beside addon.yaml")
    tree = raw.get("tree", "")
    if tree and (Path(tree).is_absolute() or ".." in Path(tree).parts or not (folder / tree).is_dir()):
        raise ValueError(f"add-on {folder.name}: tree must be a folder beside addon.yaml")
    kept = {str(f.relative_to(folder / tree)): f.read_text() for f in sorted((folder / tree).rglob("*")) if f.is_file()} if tree else {}
    return raw | {"name": folder.name, "texts": {n: (folder / n).read_text() for n in names}, "tree_texts": kept}


def fixture(path: Path, manifest: Manifest) -> str:
    """The workload's Kubernetes YAML, filled in. `path` is the template file."""
    text = (path.parent / manifest.workload.manifest).read_text()
    return re.sub(r"\bAGENT\b", manifest.workers[0], re.sub(r"\bIMAGE\b", manifest.workload.image, text))




def differences(new: Manifest, base: Manifest) -> list[str]:
    """Why a copy of BASE's template cannot become NEW's. Empty: it can."""
    wrong = []
    if new.image != base.image:
        wrong.append("another image")
    if new.distribution != base.distribution or new.k3s is None or base.k3s is None or new.k3s.version != base.k3s.version:
        wrong.append("another distribution or version of Kubernetes")
    if [(n.name, n.role) for n in new.nodes] != [(n.name, n.role) for n in base.nodes]:
        wrong.append("other nodes")
    else:
        for n, b in zip(new.nodes, base.nodes, strict=True):
            if not b.cpus <= n.cpus <= (b.cpus_most or b.cpus):
                wrong.append(f"{n.name} wants {n.cpus} processors, and a copy can have {b.cpus} to {b.cpus_most or b.cpus}")
            if not b.memory_mib <= n.memory_mib <= (b.memory_most_mib or b.memory_mib):
                most = b.memory_most_mib or b.memory_mib
                wrong.append(f"{n.name} wants {n.memory_mib} MiB, and a copy can have {b.memory_mib} to {most}")
            if (n.memory_most_mib or 0) > (b.memory_most_mib or b.memory_mib) or (n.cpus_most or 0) > (b.cpus_most or b.cpus):
                wrong.append(f"{n.name} wants to grow further than a copy can")
            if (n.disk_gib or 0) > (b.disk_gib or 0):
                wrong.append(f"{n.name} wants a larger disk")
    if missing := {a.name for a in base.addons} - {a.name for a in new.addons}:
        wrong.append(f"it lacks the add-ons {sorted(missing)}, which a copy has")
    if set(base.bootstrap.packages) - set(new.bootstrap.packages):
        wrong.append("it lacks packages that a copy has")
    return wrong
