import copy
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from labfork.domain.manifest import Budget, Manifest, OverBudget

GOOD = yaml.safe_load((Path(__file__).parents[2] / "templates/k3s-two-node.yaml").read_text())


def changed(change):
    raw = copy.deepcopy(GOOD)
    change(raw)
    return raw


def test_the_shipped_template_is_valid_and_within_budget():
    Manifest.model_validate(GOOD).check_budget(Budget())


@pytest.mark.parametrize("change, says", [
    (lambda m: m.update(image="docker.io/library/alpine:3.25"), "pinned by digest"),
    (lambda m: m["nodes"][1].update(role="server"), "exactly one server"),
    (lambda m: m["nodes"][1].update(name="server"), "names must be unique"),
    (lambda m: m["nodes"][1].update(identity_ip="10.99.0.1"), "addresses must be unique"),
    (lambda m: m["nodes"][1].update(identity_ip="10.98.0.2"), "not a host of"),
    (lambda m: m["nodes"][1].update(identity_ip="10.99.0.255"), "not a host of"),
    (lambda m: m["readiness"].update(expected_nodes=3), "must equal"),
    (lambda m: m.update(nodes=m["nodes"][:1]), "at least 2"),
    (lambda m: m["k3s"].update(version="latest"), "pattern"),
    (lambda m: m.update(surprise=1), "Extra inputs"),
    (lambda m: m["network"].update(lab_egress="all"), "none"),
])
def test_invalid_manifests_are_refused(change, says):
    with pytest.raises(ValidationError, match=says):
        Manifest.model_validate(changed(change))


def test_over_budget_is_refused_and_says_every_reason():
    big = changed(lambda m: [n.update(cpus=8, memory_mib=8192) for n in m["nodes"]])
    with pytest.raises(OverBudget, match=r"cpus 16 > 6; memory_mib 16384 > 6144"):
        Manifest.model_validate(big).check_budget(Budget())
