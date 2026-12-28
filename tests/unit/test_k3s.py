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


def nodes(*items, alive="ok"):
    return {"/proxy/healthz": alive, "/api/v1/nodes": {"items": list(items)}}


STATE = {"configmaps/state": {"data": {"index.html": "baseline\n"}}}


def test_nodes_count_only_if_exact_ready_and_alive():
    good = node("server", "172.31.255.1"), node("agent", "172.31.255.2")
    assert guest(**nodes(*good))._nodes() == {"server": "172.31.255.1", "agent": "172.31.255.2"}
    for wrong in (
        {"/api/v1/nodes": {"items": list(good)}} | {"/proxy/healthz": "unhealthy"},  # Ready, says a condition from before the capture
        nodes(good[0], node("agent", "172.31.255.2", "Unknown")),
        nodes(good[0], node("agent", "172.31.255.9")),
        nodes(good[0]),
        nodes(*good, node("stranger", "172.31.255.3")),
    ):
        with pytest.raises(Unhealthy):
            guest(**dict(sorted(wrong.items(), key=lambda i: "healthz" not in i[0])))._nodes()


def test_a_kubelet_that_does_not_answer_is_named():
    with pytest.raises(Unhealthy, match="not heard from: agent"):
        guest(**{"nodes/server/proxy/healthz": "ok"})._nodes()


def test_a_deployment_that_is_not_available_is_not_healthy():
    def deployment(available, seen):
        return {"/deployments": {"items": [{
            "metadata": {"name": "web", "generation": 2}, "status": {"availableReplicas": available, "observedGeneration": seen},
            "spec": {"replicas": 1, "template": {"spec": {"containers": [{"image": "i"}]}}}}]}}
    assert guest(**deployment(1, 2), **STATE)._workload()["page in the API"] == "baseline"
    for available, seen in ((0, 2), (1, 1)):  # the second is an old status, not yet about this generation
        with pytest.raises(Unhealthy):
            guest(**deployment(available, seen), **STATE)._workload()


def test_diagnosis_leaves_credentials_out():
    seen = guest(**{"k3s.log": "level=error token=K10abc::server:secret Bearer eyJhbGci password: hunter2"}).diagnose()["server"]
    assert "[removed]" in seen and not any(s in seen for s in ("K10abc", "eyJhbGci", "hunter2"))


def test_no_checksum_for_the_architecture_means_no_install():
    with pytest.raises(ProviderError, match="no K3s checksum"):
        guest(architecture="riscv64").install()


def test_a_check_pod_that_failed_is_not_healthy_and_its_answer_is_its_log():
    assert guest(**{"/log": "baseline record-0001", "/pods": {}})._ask("agent") == "baseline record-0001"
    with pytest.raises(Unhealthy, match="cannot reach"):
        guest(**{"/log": "", "/pods": {"status": {"phase": "Failed"}}})._ask("agent")


def test_nothing_is_captured_while_a_check_pod_is_left():
    left = {"items": [{"metadata": {"name": n}} for n in ("web-1", "check-1")]}
    with pytest.raises(Unhealthy, match="check-1"):
        guest(**{"/pods": left})._no_checks()


def test_the_node_can_ask_the_workload_without_a_new_pod():
    services = {"services/kube-dns": {"spec": {"clusterIP": "10.43.0.10"}}, "services/web": {"spec": {"clusterIP": "10.43.7.7"}}}
    g = guest(**services, nslookup="baseline record-0001\n")
    assert g._ask_from_node("agent") == "baseline record-0001"  # word for word what a pod answers: the checksum is the same
    for wrong in ("NO the cluster's DNS says ''", "NO no answer from the Service"):
        with pytest.raises(Unhealthy, match=wrong[3:]):
            guest(**services, nslookup=wrong)._ask_from_node("agent")


def test_before_a_capture_memory_is_dropped_and_the_kernel_has_time_to_give_it_back(monkeypatch):
    g, said, clock = guest(**{"": "ok"}), [], [100.0]
    monkeypatch.setattr(g, "sh", lambda node, script, deadline=60: said.append((node, script)) or "ok")
    monkeypatch.setattr(g, "_no_checks", lambda: True)
    monkeypatch.setattr("labfork.k3s.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("labfork.k3s.time.sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    g.slim()
    assert {node for node, script in said if "drop_caches" in script} == {"server", "agent"}
    clock[0] += 5  # the proof of the baseline
    g.hold()
    assert clock[0] == 120.0  # 20 s after the drop, not 20 s more
    # connections without an answer are forgotten before K3s stops, or every copy refuses their source ports (B41)
    assert all(script.index("--state SYN_SENT") < script.index("touch /run/labfork/hold")
               for _, script in said if "touch /run/labfork/hold" in script)
    held = [i for i, (_, script) in enumerate(said) if "/run/labfork/hold" in script]
    assert "get pods" in said[held[0] - 1][1]  # while Kubernetes still runs
