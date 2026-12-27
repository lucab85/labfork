"""The parts of the real provider that can be tried without a cluster."""
from types import SimpleNamespace

import pytest
import virtax

from labfork.provider import virtax_sdk
from labfork.provider.virtax_sdk import VirtaxProvider


def worker(**said):
    made = object.__new__(virtax.Worker)
    for name, value in said.items():
        object.__setattr__(made, name, value)
    return made


def provider(*looks):
    """Its cluster answers with each of `looks` in turn, and then with the last one."""
    said = list(looks)
    p = object.__new__(VirtaxProvider)
    p.client = SimpleNamespace(cluster=SimpleNamespace(
        nodes=lambda: SimpleNamespace(members=[said.pop(0) if len(said) > 1 else said[0]])))
    return p


class Refusal(virtax.Exhausted):
    def __init__(self):
        Exception.__init__(self, "no worker has room for the machine")


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(virtax_sdk.time, "sleep", lambda _: None)


def refuses(times):
    left = [times]

    def create():
        if left[0]:
            left[0] -= 1
            raise Refusal
        return "made"
    return create


def test_a_worker_that_is_not_heard_of_yet_is_waited_for():
    p = provider(worker(health="dead"), worker(health="dead"), worker(health="alive"))
    assert p._placed(refuses(3)) == "made"


def test_a_full_worker_is_asked_twice_only():
    with pytest.raises(virtax.Exhausted):
        provider(worker(health="alive"))._placed(refuses(2))


def test_what_machines_may_be_given():
    gib = 2**30
    assert provider(worker(memory_total=32 * gib, overcommit=2.0, memory_given=60 * gib)).memory_to_give_mib() == 4096
    assert provider(worker(memory_total=32 * gib, overcommit="disabled", memory_given=0)).memory_to_give_mib() is None
