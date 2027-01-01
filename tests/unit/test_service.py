"""The orchestrator against the in-memory provider. T-numbers are those of docs/test-matrix.md."""

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import replace
from pathlib import Path

import pytest
import yaml

from labfork import faults
from labfork.domain.model import LabState, TemplateState
from labfork.domain.policy import LimitReached, Policy
from labfork.orchestrator.service import NotBaseline, NotIsolated, Refused, Service
from labfork.provider.base import ProviderError
from labfork.provider.fake import FakeGuest, FakeProvider
from labfork.store.journal import Busy, Journal

MANIFEST = Path(__file__).parents[2] / "templates/k3s-two-node.yaml"


class Crash(BaseException):
    """Ends the operation without any handler running, as a power cut would."""


class World:
    def __init__(self, folder, **policy):
        self.p, self.folder, self.time = FakeProvider(), folder, 1000.0
        self.policy = Policy(**{"max_total_memory_mib": 12288, "slow": 1} | policy)
        self.restart()

    def restart(self):
        self.s = Service(self.p, Journal(self.folder), self.policy, FakeGuest, clock=lambda: self.time)

    def template(self, **kw):
        self.s.template_create(MANIFEST, "arm64")
        return self.s.template_capture("k3s-two-node", **kw)

    def owned(self, **labels):
        return [r.name for r in self.p.inventory({"owner": "labfork"} | labels)]


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


@pytest.fixture
def ready(w):
    w.template()
    return w


@pytest.fixture
def fault(monkeypatch):
    def set_(step, crash=False):
        def at(here):
            if here == step:
                raise Crash(step) if crash else faults.InjectedFault(step)
        monkeypatch.setattr(faults, "at", at)
    yield set_


def test_create_capture_publishes_one_point_per_node_and_removes_the_source(w):
    t = w.template()
    assert (t.state, set(t.points), t.source) == (TemplateState.READY, {"server", "agent"}, {})
    assert {r.kind for r in w.p.inventory({"owner": "labfork", "generation": "1"})} == {"point"}
    assert not w.owned(generation="0")


def test_a_source_has_egress_only_while_it_is_built(w):
    w.s.template_create(MANIFEST, "arm64")
    assert [c.egress for c in w.p.computers.values()] == [False, False]


def test_t06_a_failed_second_capture_publishes_nothing_and_keeps_the_source(w, fault):
    w.s.template_create(MANIFEST, "arm64")
    fault("capture.agent")
    with pytest.raises(faults.InjectedFault):
        w.s.template_capture("k3s-two-node")
    t = w.s.journal.templates()[0]
    assert t.state == TemplateState.PREPARED and not t.points and "capture failed" in t.error
    assert not [r for r in w.p.resources.values() if r.kind == "point"]
    assert w.s._guest(t, t.source).health().checksum == t.expected  # released again
    with pytest.raises(Refused, match="not ready"):
        w.s.lab_fork("a", "k3s-two-node")
    fault("nowhere")
    assert w.s.template_capture("k3s-two-node").state == TemplateState.READY


@pytest.mark.parametrize("step", ["capture.server", "capture.agent", "capture.publish"])
def test_t08_a_crash_while_capturing_is_undone_by_the_next_operation(w, fault, step):
    w.s.template_create(MANIFEST, "arm64")
    fault(step, crash=True)
    with pytest.raises(Crash):
        w.s.template_capture("k3s-two-node")
    fault("nowhere")
    w.restart()
    assert w.s.template_capture("k3s-two-node").state == TemplateState.READY
    assert len(w.owned()) == 2


def test_a_changed_source_is_not_captured(w):
    t = w.s.template_create(MANIFEST, "arm64")
    w.s._guest(t, t.source).change("something else")
    with pytest.raises(NotBaseline):
        w.s.template_capture("k3s-two-node")


def test_t04_two_forks_have_their_own_everything(ready):
    a, b = ready.s.lab_fork("a", "k3s-two-node"), ready.s.lab_fork("b", "k3s-two-node")
    assert a.network != b.network
    assert not {n.address for n in a.nodes.values()} & {n.address for n in b.nodes.values()}
    ready.s.guest("a").change("mine")
    assert (ready.s.guest("a").state(), ready.s.guest("b").state()) == ("mine", "baseline")


def test_t04_isolation_is_checked_against_a_positive_control(ready, monkeypatch):
    ready.s.lab_fork("a", "k3s-two-node")
    ready.s.lab_fork("b", "k3s-two-node")
    seen = json.loads(max((ready.folder / "reports").glob("*lab-fork-b*")).read_text())["result"]["isolation"]
    assert seen.pop("its own API") == "reached"
    assert set(seen.values()) == {"denied"} and {"lab a's API", "from lab a, this API", "the provider's control API"} <= set(seen)
    monkeypatch.setattr(FakeGuest, "reach", lambda *_: False)
    with pytest.raises(NotIsolated, match="positive control"):
        ready.s.lab_reset("a")
    monkeypatch.setattr(FakeGuest, "reach", lambda *_: True)
    with pytest.raises(NotIsolated, match="lab b's API"):
        ready.s.lab_reset("a")


@pytest.mark.parametrize("scenario", ["deployment", "selector", "dns", "worker", "data"])
def test_t05_break_is_seen_and_reset_restores_only_that_lab(ready, scenario):
    ready.s.lab_fork("a", "k3s-two-node")
    ready.s.lab_fork("b", "k3s-two-node")
    ready.s.guest("b").change("b was here")
    ready.s.lab_break("a", scenario)
    seen = ready.s.lab_status("a")
    assert not (seen["healthy"] and seen["at_baseline"])
    ready.s.lab_reset("a")
    ready.s.lab_reset("a")
    a, b = ready.s.lab_status("a"), ready.s.lab_status("b")
    assert (a["healthy"], a["at_baseline"], a["generation"]) == (True, True, 3)
    assert (b["healthy"], b["at_baseline"], b["generation"], b["observed"]["page"]) == (True, False, 1, "b was here")
    assert len(ready.owned(**{"for": "lab-a"})) == 5  # one generation: a network, two disks, two machines
    assert ready.s.verify()["passed"]


@pytest.mark.parametrize("step", ["copy.agent-boot", "machines", "reset.verify", "reset.verified"])
@pytest.mark.parametrize("crash", [False, True])
def test_t07_a_reset_that_does_not_finish_keeps_the_old_generation(ready, fault, step, crash):
    before = ready.s.lab_fork("a", "k3s-two-node")
    ready.s.guest("a").change("work in progress")
    fault(step, crash)
    with pytest.raises((Crash, faults.InjectedFault)):
        ready.s.lab_reset("a")
    fault("nowhere")
    if crash:
        ready.restart()
        ready.s.reconcile()
    lab = ready.s.journal.lab("a")
    assert (lab.state, lab.generation, lab.nodes) == (LabState.READY, 1, before.nodes) and lab.error
    assert ready.s.guest("a").state() == "work in progress"
    assert len(ready.owned(**{"for": "lab-a"})) == 5
    assert ready.s.lab_reset("a").generation == 2


def test_t08_a_crash_after_the_swap_keeps_the_new_generation_and_removes_the_old(ready, fault):
    ready.s.lab_fork("a", "k3s-two-node")
    fault("reset.swapped", crash=True)
    with pytest.raises(Crash):
        ready.s.lab_reset("a")
    assert len(ready.owned(**{"for": "lab-a"})) == 10
    ready.restart()
    assert any("generation 1: leftovers removed" in line for line in ready.s.reconcile())
    assert ready.s.lab_status("a")["at_baseline"] and ready.s.journal.lab("a").generation == 2
    assert ready.s.reconcile() == []
    assert "interrupted" in {op.phase for op in ready.s.journal.operations()}


@pytest.mark.parametrize("step", ["copy.server-boot", "machines", "fork.verify"])
@pytest.mark.parametrize("crash", [False, True])
def test_t08_a_fork_that_does_not_finish_leaves_nothing_and_can_be_repeated(ready, fault, step, crash):
    fault(step, crash)
    with pytest.raises((Crash, faults.InjectedFault)):
        ready.s.lab_fork("a", "k3s-two-node")
    fault("nowhere")
    if crash:
        ready.restart()
        ready.s.reconcile()
    assert ready.s.journal.lab("a").state == LabState.FAILED and ready.owned(**{"for": "lab-a"}) == []
    assert ready.s.lab_fork("a", "k3s-two-node").state == LabState.READY


def test_t08_a_crash_while_destroying_is_finished(ready, fault):
    ready.s.lab_fork("a", "k3s-two-node")
    fault("destroy", crash=True)
    with pytest.raises(Crash):
        ready.s.lab_destroy("a")
    fault("nowhere")
    ready.restart()
    ready.s.reconcile()
    assert ready.s.journal.lab("a").state == LabState.DELETED and ready.owned(**{"for": "lab-a"}) == []


def test_t06_a_disk_copy_that_fails_removes_the_other(ready):
    ready.p.fail_on.add("create disk agent")
    with pytest.raises(ProviderError):
        ready.s.lab_fork("a", "k3s-two-node")
    assert ready.owned(**{"for": "lab-a"}) == []


@pytest.mark.parametrize("kind", ["network", "disk", "machine"])
def test_a_creation_without_an_answer_is_repeated_without_a_duplicate(ready, kind, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda _: None)
    ready.p.unanswered[kind] = 2
    ready.s.lab_fork("a", "k3s-two-node")
    assert len(ready.owned(**{"for": "lab-a"})) == 5
    ready.p.unanswered[kind] = 9
    with pytest.raises(ProviderError):
        ready.s.lab_reset("a")
    assert ready.s.lab_status("a")["healthy"] and len(ready.owned(**{"for": "lab-a"})) == 5


def test_a_key_makes_an_operation_happen_once(ready):
    ready.s.lab_fork("a", "k3s-two-node", key="k1")
    count = ready.p._count
    assert ready.s.lab_fork("a", "k3s-two-node", key="k1").generation == 1
    assert ready.s.lab_reset("a", key="k2").generation == ready.s.lab_reset("a", key="k2").generation == 2
    assert ready.p._count == count + 5
    with pytest.raises(Refused, match="already stands for"):
        ready.s.lab_fork("b", "k3s-two-node", key="k1")


def test_t09_limits_refuse_before_anything_is_made(tmp_path):
    w = World(tmp_path, max_total_memory_mib=6144)
    w.template()
    w.s.lab_fork("a", "k3s-two-node")
    with pytest.raises(LimitReached, match="minutes"):
        w.s.lab_fork("b", "k3s-two-node", ttl_minutes=9999)
    w.s.lab_fork("b", "k3s-two-node")
    count = w.p._count
    with pytest.raises(LimitReached, match="limit is 2"):
        w.s.lab_fork("c", "k3s-two-node")
    with pytest.raises(LimitReached, match="limit is 6144"):
        w.s.lab_reset("a")
    w.s.lab_destroy("b")
    w.p.free_mib = 100
    with pytest.raises(LimitReached, match="100 MiB free"):
        w.s.lab_reset("a")
    w.p.free_mib, w.p.pool_mib = 1 << 20, 300
    with pytest.raises(LimitReached, match="storage pool has room for 300 MiB"):
        w.s.lab_fork("b", "k3s-two-node")
    w.p.pool_mib, w.p.give_mib = None, 1000
    with pytest.raises(LimitReached, match="at most 1000 MiB more, by their size"):
        w.s.lab_fork("b", "k3s-two-node")
    assert w.p._count == count


def test_a_second_copy_needs_only_what_it_writes(tmp_path):
    w = World(tmp_path)
    size = 3072
    w.template()
    w.p.free_mib = size - 1
    with pytest.raises(LimitReached, match=f"{size} are needed"):
        w.s.lab_fork("a", "k3s-two-node")
    w.p.free_mib = size
    w.s.lab_fork("a", "k3s-two-node")
    w.p.free_mib = int(size * 0.3)
    assert w.s.lab_fork("b", "k3s-two-node").state == LabState.READY


def test_a_late_memory_figure_is_waited_for(tmp_path, monkeypatch):
    w = World(tmp_path)
    w.template()
    figures = iter([100, 100, 1 << 20])
    monkeypatch.setattr(w.p, "memory_figure_seconds", 5.0)
    monkeypatch.setattr(w.p, "free_memory_mib", lambda: next(figures))
    monkeypatch.setattr("labfork.orchestrator.service.time.sleep", lambda _: None)
    assert w.s.lab_fork("a", "k3s-two-node").state == LabState.READY


def test_a_dry_run_changes_nothing(ready):
    ready.s.lab_fork("a", "k3s-two-node")
    count, operations = ready.p._count, len(ready.s.journal.operations())
    assert ready.s.template_create(MANIFEST, "arm64", dry_run=True)["memory_mib"] == 3072
    assert ready.s.lab_fork("b", "k3s-two-node", dry_run=True)["egress"] == "none"
    assert ready.s.lab_reset("a", dry_run=True)["generation"] == "1 -> 2"
    assert len(ready.s.lab_destroy("a", dry_run=True)["would remove"]) == 5
    assert (ready.p._count, len(ready.s.journal.operations())) == (count, operations)


def test_t09_expired_labs_are_destroyed_and_others_are_not(ready):
    ready.s.lab_fork("a", "k3s-two-node", ttl_minutes=1)
    ready.s.lab_fork("b", "k3s-two-node", ttl_minutes=10)
    ready.time += 61
    assert ready.s.cleanup() == ["lab a: expired, destroyed"]
    assert [lab.id for lab in ready.s.journal.labs()] == ["b"]


def test_t10_destroy_twice_and_a_template_in_use_is_kept(ready):
    ready.s.lab_fork("a", "k3s-two-node")
    with pytest.raises(Refused, match="used by a"):
        ready.s.template_delete("k3s-two-node")
    ready.s.lab_destroy("a")
    ready.s.lab_destroy("a")
    ready.s.template_delete("k3s-two-node")
    assert ready.p.resources == {}


def test_prune_keeps_the_newest_versions_and_the_used_ones(ready):
    ready.s.lab_fork("a", "k3s-two-node-v1")
    for _ in range(3):
        ready.template()
    assert ready.s.template_prune(dry_run=True) == ["k3s-two-node-v2"] == ready.s.template_prune()
    assert [t.version for t in ready.s.journal.templates()] == [1, 3, 4]


def test_hibernate_keeps_the_learners_work_and_frees_memory(ready):
    ready.s.lab_fork("a", "k3s-two-node")
    ready.s.guest("a").change("half way")
    assert ready.s.lab_hibernate("a").state == LabState.HIBERNATED
    assert ready.s.lab_status("a")["healthy"] is None
    ready.s.lab_wake("a")
    assert ready.s.lab_status("a")["observed"]["page"] == "half way"


def test_t10_only_what_this_journal_owns_is_touched(ready, tmp_path):
    foreign = ready.p.create_network("theirs", {"owner": "labfork", "journal": "another", "for": "lab-a", "generation": "1"})
    unlabelled = ready.p.create_network("other", {})
    ready.s.lab_fork("a", "k3s-two-node")
    removed, left = ready.s.teardown()
    assert (removed, left) == (7, []) and set(ready.p.resources) == {foreign, unlabelled}
    assert not ready.s.journal.labs() and not ready.s.journal.templates()


def test_a_resource_that_will_not_go_is_reported_and_tried_again(ready):
    lab = ready.s.lab_fork("a", "k3s-two-node")
    stuck = f"remove {lab.network}"
    ready.p.fail_on.add(stuck)
    with pytest.raises(ProviderError, match=lab.network):
        ready.s.lab_destroy("a")
    assert ready.s.journal.lab("a").state == LabState.DELETING
    # it blocks no other command: with a full pool, the delete of a template is what lets the stuck machine go
    assert ready.s.lab_fork("b", "k3s-two-node").state == LabState.READY
    assert ready.s.journal.lab("a").state == LabState.DELETING
    ready.p.fail_on.remove(stuck)
    ready.s.reconcile()
    assert ready.owned(**{"for": "lab-a"}) == []


def test_two_processes_do_not_work_at_the_same_time(ready):
    other = Service(ready.p, Journal(ready.folder), ready.policy, FakeGuest)
    with ready.s.journal.lock("all"), pytest.raises(Busy):
        other.lab_fork("a", "k3s-two-node")


def test_a_change_waits_for_the_other_process_if_it_has_patience(ready):
    other = Service(ready.p, Journal(ready.folder), ready.policy, FakeGuest)
    other.patience = 10
    with ThreadPoolExecutor(1) as pool:
        with ready.s.journal.lock("all"):
            lab = pool.submit(other.lab_fork, "a", "k3s-two-node")
            assert not wait([lab], timeout=0.3).done
        assert lab.result(10).state == LabState.READY


def while_it_builds(w, monkeypatch, do):
    """Runs do(another process) while a template's guests install K3s."""
    install, answers = FakeGuest.install, []

    def slow_install(guest):
        monkeypatch.setattr(FakeGuest, "install", install)
        answers.append(do(Service(w.p, Journal(w.folder), w.policy, FakeGuest, clock=lambda: w.time)))
        install(guest)

    monkeypatch.setattr(FakeGuest, "install", slow_install)
    built = w.s.template_create(MANIFEST, "arm64")
    return built, answers[0]


def test_labs_start_and_end_while_a_template_is_built(ready, monkeypatch):
    def do(other):
        assert not other.reconcile()  # what the build has made is not a leftover
        lab = other.lab_fork("a", "k3s-two-node-v1")
        other.lab_destroy("a")
        return lab

    built, lab = while_it_builds(ready, monkeypatch, do)
    assert (built.state, lab.state) == (TemplateState.PREPARED, LabState.READY)
    assert [op.phase for op in ready.s.journal.operations() if op.kind == "template create"] == ["done", "done"]
    assert ready.s.template_capture("k3s-two-node").version == 2


def test_nobody_removes_a_template_that_is_being_built(ready, monkeypatch):
    def do(other):
        for change in (lambda: other.template_delete("k3s-two-node-v2"), other.teardown):
            with pytest.raises(Refused, match="being built"):
                change()

    built, _ = while_it_builds(ready, monkeypatch, do)
    assert built.state == TemplateState.PREPARED


def test_the_memory_of_a_template_that_is_being_built_counts(tmp_path, monkeypatch):
    w = World(tmp_path, max_total_memory_mib=3072)  # one cluster
    w.template()

    def do(other):
        with pytest.raises(LimitReached, match="in use"):
            other.lab_fork("a", "k3s-two-node-v1")

    while_it_builds(w, monkeypatch, do)


def test_a_neighbour_whose_machine_is_down_does_not_block_a_reset(ready, monkeypatch):
    ready.s.lab_fork("a", "k3s-two-node")
    ready.s.lab_fork("b", "k3s-two-node")
    ready.s.lab_break("b", "worker")
    reach = FakeGuest.reach

    def down(self, node, host, port):
        if self.p.computers[self.machines[node].id].machine.phase != "running":
            raise ProviderError("the machine is not running")
        return reach(self, node, host, port)

    monkeypatch.setattr(FakeGuest, "reach", down)
    assert ready.s.lab_reset("a").generation == 2
    seen = json.loads(max((ready.folder / "reports").glob("*lab-reset-a*")).read_text())["result"]["isolation"]
    assert seen["from lab b, this API"].startswith("not tested") and seen["lab b's API"] == "denied"


def test_a_neighbour_that_is_paused_while_it_is_asked_does_not_hold_up_a_new_lab(ready, monkeypatch):
    """Its command stands still with it, timeout and all: a new lab once waited 60 s for another one to wake (B39)."""
    ready.s.lab_fork("b", "k3s-two-node")
    asleep, reach = threading.Event(), FakeGuest.reach
    theirs = {r.machine for r in ready.s.journal.lab("b").nodes.values()}

    def frozen(self, node, host, port):
        if self.machines[node].id in theirs:
            asleep.wait(30)
        return reach(self, node, host, port)

    monkeypatch.setattr(FakeGuest, "reach", frozen)
    monkeypatch.setattr("labfork.orchestrator.service.NEIGHBOUR_SECONDS", 0.2)
    began = time.monotonic()
    ready.s.lab_fork("a", "k3s-two-node")
    took = time.monotonic() - began
    asleep.set()
    seen = json.loads(max((ready.folder / "reports").glob("*lab-fork-a*")).read_text())["result"]["isolation"]
    assert took < 10 and seen["from lab b, this API"].startswith("not tested: no answer")


def test_verify_passes_over_failed_records_and_sleeping_labs(ready, fault):
    fault("machines")
    with pytest.raises(faults.InjectedFault):
        ready.s.lab_fork("a", "k3s-two-node")
    fault("nowhere")
    ready.s.lab_fork("b", "k3s-two-node")
    ready.s.lab_hibernate("b")
    seen = ready.s.verify()
    assert seen["passed"] and seen["labs"] == {"b": {"state": "hibernated", "verified": None}}


def test_verify_waits_for_a_lab_that_is_being_removed(ready, monkeypatch):
    lab = ready.s.lab_fork("a", "k3s-two-node")
    journal = ready.s.journal
    journal.save_lab(replace(journal.lab(lab.id), state=LabState.DELETING))
    naps = []

    def nap(seconds):
        naps.append(seconds)
        if len(naps) == 2:  # the other process finishes its removal
            ready.s.lab_destroy("a")

    monkeypatch.setattr("labfork.orchestrator.service.time.sleep", nap)
    seen = ready.s.verify()
    assert len(naps) == 2 and seen["labs"] == {} and seen["passed"]


def test_verify_leaves_out_a_lab_that_another_process_removed_after_the_list_was_read(ready, monkeypatch):
    ready.s.lab_fork("a", "k3s-two-node")
    ready.s.lab_fork("b", "k3s-two-node")
    status = ready.s.lab_status

    def gone_meanwhile(id, *rest):
        if id == "a":
            ready.s.lab_destroy("a")
        return status(id, *rest)

    monkeypatch.setattr(ready.s, "lab_status", gone_meanwhile)
    seen = ready.s.verify()
    assert seen["passed"] and list(seen["labs"]) == ["b"] and seen["labs"]["b"]["verified"]


def test_verify_fails_for_a_lab_still_being_removed_after_the_wait(ready):
    lab = ready.s.lab_fork("a", "k3s-two-node")
    ready.s.journal.save_lab(replace(ready.s.journal.lab(lab.id), state=LabState.DELETING))
    seen = ready.s.verify(wait=0)
    assert not seen["passed"] and seen["labs"][lab.id]["state"] == "deleting" and "still being removed" in seen["labs"][lab.id]["error"]


def test_t08_a_source_lost_during_a_capture_does_not_block_later_work(w, fault, monkeypatch):
    w.s.template_create(MANIFEST, "arm64")
    fault("capture.agent", crash=True)
    with pytest.raises(Crash):
        w.s.template_capture("k3s-two-node")
    fault("nowhere")

    def gone(self):
        raise ProviderError("the machine is not running")

    with monkeypatch.context() as m:
        m.setattr(FakeGuest, "release", gone)
        w.s.reconcile()
    assert w.s.journal.templates()[0].state == TemplateState.FAILED and w.owned() == []
    assert w.template().version == 2


@pytest.fixture
def ww(tmp_path):
    return World(tmp_path / "warm", keep_warm=True)


def warm(w, version=1):
    return {r.kind: w.p.computers[r.id].machine.phase if r.kind == "machine" else "" for r in w.p.inventory(
        {"for": f"template-k3s-two-node-v{version}", "generation": "2"})}


def test_the_newest_template_is_kept_warm_and_only_that(ww):
    ww.template()
    assert warm(ww) == {"network": "", "disk": "", "machine": "paused"}
    ww.template()
    assert not warm(ww, 1) and warm(ww, 2)["machine"] == "paused"
    assert ww.s.verify()["passed"]
    ww.s.template_delete("k3s-two-node-v2")
    assert not warm(ww, 2)


def test_a_template_that_cannot_be_kept_warm_still_works(ww):
    ww.p.fail_on.add("pause")
    assert ww.template().state == TemplateState.READY
    assert not warm(ww) and ww.s.lab_fork("a", "k3s-two-node").state == LabState.READY
    ww.p.fail_on.clear()
    assert ww.s.template_warm("k3s-two-node") and warm(ww)["machine"] == "paused"


def test_half_a_warm_copy_is_removed_and_can_be_made_again(ww):
    ww.template()
    ww.p.stop(next(r.id for r in ww.p.inventory({"generation": "2"}) if r.kind == "machine"), 1)  # as after a restart of the host
    ww.s.reconcile()
    assert not warm(ww)
    assert ww.s.template_warm("k3s-two-node") and warm(ww)


def test_a_crash_while_warming_leaves_a_ready_template_and_no_leftovers(ww, fault):
    ww.s.template_create(MANIFEST, "arm64")
    fault("warm.agent", crash=True)
    with pytest.raises(Crash):
        ww.s.template_capture("k3s-two-node")
    fault("nowhere")
    ww.restart()
    ww.s.reconcile()
    assert len(ww.owned()) == 2 and ww.s.lab_fork("a", "k3s-two-node").state == LabState.READY


def test_a_template_is_kept_warm_only_when_asked(w, ww):
    w.template()
    assert len(w.owned()) == 2
    with pytest.raises(Refused):
        w.s.template_warm("k3s-two-node")
    ww.template()
    ww.s.lab_fork("a", "k3s-two-node")
    assert ww.s.teardown() == (2 + 5 + 5, [])  # the points; a network, two disks and two paused machines; the lab


# -- several labs at once ----------------------------------------------------

def many(tmp_path, labs=8):
    w = World(tmp_path / "many", max_labs=labs, max_total_memory_mib=3072 * (labs + 1))
    w.template()
    return w


def test_a_class_is_forked_side_by_side_and_each_lab_is_proved_against_the_others(tmp_path):
    w = many(tmp_path)
    w.s.lab_fork("old", "k3s-two-node")
    names = ["a", "b", "c", "d", "e"]
    made = w.s.lab_fork_many(names, "k3s-two-node")
    assert [lab.id for lab in made] == names and all(lab.state == LabState.READY for lab in made)
    assert len({lab.network for lab in made}) == 5
    reports = {name: json.loads(next((w.folder / "reports").glob(f"*-lab-fork-{name}-*.json")).read_text()) for name in names}
    seen = {name: report["result"]["isolation"] for name, report in reports.items()}
    for x in names:  # every pair is proved in both directions: by the two labs of one wave, or by the later lab alone
        for y in names:
            if x < y:
                assert (seen[x].get(f"lab {y}'s API") == seen[y].get(f"lab {x}'s API") == "denied"
                        or seen[y][f"lab {x}'s API"] == seen[y][f"from lab {x}, this API"] == "denied")
    assert "lab e's API" not in seen["a"] and "lab b's API" in seen["a"]  # the default width is 4: e is in the second wave
    for report in reports.values():
        seen = report["result"]["isolation"]
        assert seen["lab old's API"] == "denied" and seen["from lab old, this API"] == "denied" and seen["its own API"] == "reached"
        assert report["phase"] == "done" and report["timings"]["finished"] >= report["timings"]["machines_running"]
    assert w.s.verify()["passed"]


def test_one_lab_of_a_class_that_fails_is_removed_and_the_others_are_ready(tmp_path, monkeypatch):
    w = many(tmp_path)
    health, calls = FakeGuest.health, []

    def sick_once(self, *a, **kw):
        calls.append(1)
        if len(calls) == 2:
            raise ProviderError("this one does not answer")
        return health(self, *a, **kw)

    monkeypatch.setattr(FakeGuest, "health", sick_once)
    made = w.s.lab_fork_many(["a", "b", "c"], "k3s-two-node")
    bad = [lab for lab in made if lab.state == LabState.FAILED]
    assert len(bad) == 1 and sum(lab.state == LabState.READY for lab in made) == 2
    assert not w.owned(**{"for": f"lab-{bad[0].id}"})
    monkeypatch.setattr(FakeGuest, "health", health)
    assert w.s.verify()["passed"]
    assert w.s.lab_fork(bad[0].id, "k3s-two-node").state == LabState.READY  # the name can be used again


def test_a_class_is_refused_as_a_whole_before_anything_is_made(tmp_path):
    w = many(tmp_path, labs=3)
    before = w.owned()
    with pytest.raises(LimitReached, match="4 are asked"):
        w.s.lab_fork_many(["a", "b", "c", "d"], "k3s-two-node")
    with pytest.raises(Refused, match="twice"):
        w.s.lab_fork_many(["a", "a"], "k3s-two-node")
    w.s.lab_fork("a", "k3s-two-node")
    with pytest.raises(Refused, match="lab a exists"):
        w.s.lab_fork_many(["b", "a"], "k3s-two-node")
    assert w.s.journal.lab("b") is None and len(w.owned()) == len(before) + 5


def test_a_template_from_a_lab_keeps_what_was_done_in_it(ready):
    ready.s.lab_fork("a", "k3s-two-node")
    t = ready.s.template_from_lab("a", "ready-broken")
    assert (t.id, t.state, set(t.points)) == ("ready-broken-v1", TemplateState.READY, {"server", "agent"})
    assert t.manifest["made_from"] == "k3s-two-node-v1" and not t.manifest["addons"]
    assert ready.s.journal.lab("a").state == LabState.READY  # the lab goes on
    ready.s.lab_destroy("a")
    assert ready.s.lab_fork("b", "ready-broken").state == LabState.READY
    assert not ready.s.reconcile()
    assert ready.s.template_from_lab("b", "ready-broken").version == 2


def test_a_template_from_a_lab_that_cannot_be_captured_leaves_nothing(ready, fault):
    ready.s.lab_fork("a", "k3s-two-node")
    fault("capture.agent")
    with pytest.raises(faults.InjectedFault):
        ready.s.template_from_lab("a", "ready-broken")
    assert ready.owned(**{"for": "template-ready-broken-v1"}) == []
    assert ready.s.journal.lab("a").state == LabState.READY
    with pytest.raises(Refused, match="file of its own"):
        ready.s.template_from_lab("a", "k3s-two-node")


def test_a_template_captured_with_another_virtax_makes_no_template_from_its_labs(ready, monkeypatch):  # noqa: F811
    ready.s.lab_fork("a", "k3s-two-node")
    monkeypatch.setattr(ready.p, "version", lambda: "newer")
    with pytest.raises(Refused, match="captured with fake, and this is newer"):
        ready.s.template_from_lab("a", "ready-broken")


def test_a_class_is_probed_against_a_few_neighbours_if_the_operator_says_so(tmp_path):
    w = World(tmp_path, max_labs=8, max_total_memory_mib=3072 * 9, isolation_neighbours=2)
    w.template()
    for i in range(5):
        w.s.lab_fork(f"n{i}", "k3s-two-node")
    machine = next(iter(w.s.journal.lab("n0").nodes.values())).machine
    w.p.hibernate(machine, 1)
    w.s.lab_fork("last", "k3s-two-node")
    seen = json.loads(max((w.folder / "reports").glob("*lab-fork-last*")).read_text())["result"]["isolation"]
    asked = {way.split("lab ")[1].split("'")[0].split(",")[0] for way in seen if "lab n" in way}
    assert len(asked) == 2 and "n0" not in asked  # a lab that sleeps cannot be asked
    assert any("internet" in way for way in seen)


def test_a_copy_starts_a_pod_of_its_own_unless_the_operator_says_no(tmp_path, monkeypatch):
    asked, health = [], FakeGuest.health
    monkeypatch.setattr(FakeGuest, "health", lambda self, *a, **kw: asked.append(kw.get("new_pod", True)) or health(self, *a, **kw))
    w = World(tmp_path, new_pod_check=False)
    w.template()
    assert asked and all(asked)  # a template's own checks always do
    asked.clear()
    w.s.lab_fork("a", "k3s-two-node")
    assert asked == [False]
    assert json.loads(max((w.folder / "reports").glob("*lab-fork-a*")).read_text())["result"]["new_pod"] is False
    asked.clear()
    w.s.verify()
    assert asked and all(asked)


def test_a_copy_has_its_own_time_to_be_ready(tmp_path, monkeypatch):
    given, health = [], FakeGuest.health

    def noted(self, mark=lambda _: None, deadline=None, **kw):
        given.append(deadline)
        return health(self, mark, deadline, **kw)

    monkeypatch.setattr(FakeGuest, "health", noted)
    w = World(tmp_path, copy_ready_seconds=60)
    w.template()
    assert set(given) == {None}  # a template starts from nothing and has its own time
    given.clear()
    w.s.lab_fork("a", "k3s-two-node")
    assert given == [60]


def test_a_batch_may_mix_templates(ready):
    ready.s.lab_fork("a", "k3s-two-node")
    ready.s.template_from_lab("a", "ready-broken")
    ready.s.lab_destroy("a")
    made = ready.s.lab_fork_many(["x", "y"], ["k3s-two-node", "ready-broken"])
    assert [(lab.template, lab.state) for lab in made] == [("k3s-two-node-v1", LabState.READY), ("ready-broken-v1", LabState.READY)]
    with pytest.raises(Refused, match="2 labs and 1 templates"):
        ready.s.lab_fork_many(["p", "q"], ["k3s-two-node"])


def based_on(tmp_path, **changes):
    """A manifest file like the two-node one, made of a copy of it."""
    raw = yaml.safe_load(MANIFEST.read_text()) | {"name": "k3s-larger", "based_on": "k3s-two-node"}
    for node in raw["nodes"]:
        node.update(changes.get(node["name"], {}))
    path = tmp_path / "k3s-larger.yaml"
    path.write_text(yaml.safe_dump(raw))
    return path


def test_a_template_based_on_another_is_a_copy_with_more_memory(tmp_path):
    raw = yaml.safe_load(MANIFEST.read_text())
    raw["nodes"][0]["memory_most_mib"] = 4096
    base = tmp_path / "k3s-two-node.yaml"
    base.write_text(yaml.safe_dump(raw))
    (tmp_path / "fixtures").mkdir()
    (tmp_path / raw["workload"]["manifest"]).write_text((MANIFEST.parent / raw["workload"]["manifest"]).read_text())
    w = World(tmp_path / "state")
    w.s.template_create(base, "arm64")
    w.s.template_capture("k3s-two-node")
    made = w.s.template_create(based_on(tmp_path, server={"memory_mib": raw["nodes"][0]["memory_mib"] + 1024}), "arm64")
    assert made.state == "ready" and made.manifest["made_from"] == "k3s-two-node-v1" and set(made.points) == {"server", "agent"}
    assert list(w.p.grown.values()) == [(raw["nodes"][0]["memory_mib"] + 1024, None)]  # only the server grew, and only its memory
    assert [n["memory_most_mib"] for n in made.manifest["nodes"]] == [4096, 1024]  # as the first machines', whatever the file says
    assert w.s.journal.lab("based-on").state == "deleted"  # the copy it was made of is gone
    assert w.s.lab_fork("anna", "k3s-larger").state == "ready"
    with pytest.raises(Refused, match="server wants 3 processors"):
        w.s.template_create(based_on(tmp_path, server={"cpus": 3}), "arm64")
    with pytest.raises(Refused, match="agent wants"):  # the agent was not made to grow
        w.s.template_create(based_on(tmp_path, agent={"memory_mib": raw["nodes"][1]["memory_mib"] + 1024}), "arm64")


def test_prune_with_wanted_names_removes_what_nothing_uses_but_keeps_what_a_wanted_one_is_made_of(ready):
    ready.s.lab_fork("a", "k3s-two-node")
    made = ready.s.template_from_lab("a", "ready-broken", exercise_digest="abc")
    ready.s.template_from_lab("a", "ready-gone")
    ready.s.lab_destroy("a")
    assert made.manifest["exercise_digest"] == "abc"
    # the exercise's own template is not named, but ready-broken was made from it
    wanted = {"ready-broken"}
    assert ready.s.template_prune(dry_run=True, wanted=wanted) == ["ready-gone-v1"] == ready.s.template_prune(wanted=wanted)
    assert ready.s.template_prune(dry_run=True, wanted={"other"}) == ["k3s-two-node-v1", "ready-broken-v1"]
    assert ready.s.template_prune(dry_run=True) == []
