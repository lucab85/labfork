"""What counts as healthy, judged on answers a cluster could give. No cluster runs here."""

import json
from pathlib import Path

import pytest

from labfork.domain.manifest import load
from labfork.guest import Unhealthy
from labfork.k3s import K3sGuest
from labfork.provider.base import ExecResult, Machine, ProviderError
from labfork.provider.fake import FakeProvider

MANIFEST = load(Path(__file__).parents[2] / "templates/k3s-two-node.yaml")


class Scripted(FakeProvider):
    """Answers a command by the first key found in it."""

    def __init__(self, **answers):
        super().__init__()
        self.answers = answers

    def exec(self, machine, command, deadline):
        for key, answer in self.answers.items():
            if key in command[-1]:
                return ExecResult(0, answer if isinstance(answer, str) else json.dumps(answer), "")
        return ExecResult(1, "", "no answer")


def guest(architecture="arm64", **answers):
    machines = {n: Machine(n, n, "running", a, {}) for n, a in (("server", "10.64.0.9"), ("agent", "10.64.0.8"))}
    return K3sGuest(Scripted(**answers), MANIFEST, architecture, machines)


def node(name, address, ready="True"):
    return {"metadata": {"name": name}, "status": {
        "conditions": [{"type": "Ready", "status": ready}], "addresses": [{"type": "InternalIP", "address": address}]}}


def nodes(*items, renewed="later"):
    leases = [{"metadata": {"name": i["metadata"]["name"]}, "spec": {"renewTime": renewed}} for i in items]
    return {"get nodes": {"items": list(items)}, "get leases": {"items": leases}}


def test_nodes_count_only_if_exact_ready_and_heard_from():
    good = node("server", "172.31.255.1"), node("agent", "172.31.255.2")
    before = {"server": "earlier", "agent": "earlier"}
    assert guest(**nodes(*good))._nodes(before) == {"server": "172.31.255.1", "agent": "172.31.255.2"}
    for wrong in (
        nodes(*good, renewed="earlier"),  # Ready, says a condition from before the capture
        nodes(good[0], node("agent", "172.31.255.2", "Unknown")),
        nodes(good[0], node("agent", "172.31.255.9")),
        nodes(good[0]),
        nodes(*good, node("stranger", "172.31.255.3")),
    ):
        with pytest.raises(Unhealthy):
            guest(**wrong)._nodes(before)


def test_a_deployment_that_is_not_available_is_not_healthy():
    def deployment(available, seen):
        return {"items": [{"metadata": {"name": "web", "generation": 2},
                           "status": {"availableReplicas": available, "observedGeneration": seen},
                           "spec": {"replicas": 1, "template": {"spec": {"containers": [{"image": "i"}]}}}}]}
    assert guest(**{"get deployments": deployment(1, 2), "configmap": "baseline"})._workload()["page in the API"] == "baseline"
    for available, seen in ((0, 2), (1, 1)):  # the second is an old status, not yet about this generation
        with pytest.raises(Unhealthy):
            guest(**{"get deployments": deployment(available, seen), "configmap": "baseline"})._workload()


def test_diagnosis_leaves_credentials_out():
    seen = guest(**{"k3s.log": "level=error token=K10abc::server:secret Bearer eyJhbGci password: hunter2"}).diagnose()["server"]
    assert "[removed]" in seen and not any(s in seen for s in ("K10abc", "eyJhbGci", "hunter2"))


def test_no_checksum_for_the_architecture_means_no_install():
    with pytest.raises(ProviderError, match="no K3s checksum"):
        guest(architecture="riscv64").install()
