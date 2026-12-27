import copy
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from labfork.domain.manifest import Budget, Manifest, OverBudget, fixture, load

GOOD = yaml.safe_load((Path(__file__).parents[2] / "templates/k3s-two-node.yaml").read_text())


def changed(change):
    raw = copy.deepcopy(GOOD)
    change(raw)
    return raw


@pytest.mark.parametrize("path", sorted((Path(__file__).parents[2] / "templates").glob("*.yaml")), ids=lambda p: p.stem)
def test_the_shipped_templates_are_valid_and_within_budget(path):
    manifest = load(path)
    # larger topologies say in their file what budget the operator must give them
    manifest.check_budget(Budget(max_nodes=5, max_cpus=10, max_memory_mib=8192) if len(manifest.nodes) > 3 else Budget())
    assert manifest.name == path.stem and fixture(path, manifest)


@pytest.mark.parametrize("change, says", [
    (lambda m: m.update(image="docker.io/library/alpine:3.25"), "pattern"),
    (lambda m: m["nodes"][1].update(role="server"), "three or five"),
    (lambda m: m["nodes"][1].update(name="server"), "names must be unique"),
    (lambda m: m["nodes"][0].update(name="main"), "first node must be a server"),
    (lambda m: m["readiness"].update(expected_nodes=3), "must equal"),
    (lambda m: (m.pop("k3s"), m.update(distribution="kubeadm", nodes=m["nodes"][:1])), "at least one agent"),
    (lambda m: m.update(distribution="kubeadm"), "only with it"),
    (lambda m: (m.pop("k3s"), m.update(distribution="k0s")), "k0s: is needed"),
    (lambda m: (m.pop("k3s"), m.update(distribution="microshift")), "is one node"),
    (lambda m: m["k3s"].update(version="latest"), "pattern"),
    (lambda m: m["k3s"].update(sha256={}), "at least 1"),
    (lambda m: m["bootstrap"].update(packages=["curl; reboot"]), "pattern"),
    (lambda m: m["workload"].update(manifest="../../secret.yaml"), "below the template"),
    (lambda m: m.update(surprise=1), "Extra inputs"),
    (lambda m: m.update(lab_egress="all"), "none"),
])
def test_invalid_manifests_are_refused(change, says):
    with pytest.raises(ValidationError, match=says):
        Manifest.model_validate(changed(change))


def test_a_k3s_template_may_be_one_node():
    manifest = Manifest.model_validate(changed(lambda m: (m.update(nodes=m["nodes"][:1]), m["readiness"].update(expected_nodes=1))))
    assert manifest.agents == () and manifest.workers == ("server",)


def test_over_budget_is_refused_and_says_every_reason():
    big = changed(lambda m: [n.update(cpus=8, memory_mib=8192) for n in m["nodes"]])
    with pytest.raises(OverBudget, match=r"cpus 16 > 6; memory_mib 16384 > 6144"):
        Manifest.model_validate(big).check_budget(Budget())


def test_the_fixture_is_filled_in():
    path = Path(__file__).parents[2] / "templates/k3s-two-node.yaml"
    text = fixture(path, Manifest.model_validate(GOOD))
    assert "IMAGE" not in text and "AGENT" not in text and "nodeName: agent" in text
    assert [d["kind"] for d in yaml.safe_load_all(text)] == ["Namespace", "ConfigMap", "Deployment", "Service"]


def test_the_templates_of_other_distributions_are_valid() -> None:
    kubeadm = load(Path("templates/kubeadm-three-node.yaml"))
    assert kubeadm.distribution == "kubeadm" and kubeadm.k3s is None and kubeadm.workers == ("agent", "agent2")
    ha = load(Path("templates/kubeadm-ha.yaml"))
    assert ha.servers == ("server", "server2", "server3") and ha.workers == ("agent",)
    k0s = load(Path("templates/k0s-three-node.yaml"))
    assert k0s.distribution == "k0s" and k0s.k0s is not None and k0s.k3s is None
    microshift = load(Path("templates/microshift.yaml"))
    assert microshift.workers == ("server",) and "nodeName: server" in fixture(Path("templates/microshift.yaml"), microshift)
