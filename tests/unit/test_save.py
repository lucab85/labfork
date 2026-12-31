"""Save my lab: a lab that is hibernated and kept beyond its ttl, then resumed. Against the in-memory provider only."""

import json
from dataclasses import asdict

import pytest
from test_service import World, ready, w  # noqa: F401  (fixtures)

from labfork.cli import dispatch, lab_line, parser
from labfork.domain.model import LabState
from labfork.domain.policy import LimitReached, Policy
from labfork.orchestrator.service import Refused
from labfork.provider.base import ExecResult, ProviderError
from labfork.provider.fake import FakeGuest
from labfork.store.journal import _lab

DAY = 86400


def phases(world, lab):
    return {world.p.computers[ref.machine].machine.phase for ref in world.s.journal.lab(lab).nodes.values()}


def test_a_saved_lab_is_hibernated_and_outlives_its_ttl_until_its_days_are_over(ready):  # noqa: F811
    ready.s.lab_fork("a", "k3s-two-node", ttl_minutes=60)
    ready.s.lab_fork("b", "k3s-two-node", ttl_minutes=60)
    saved = ready.s.lab_save("a", days=3)
    assert (saved.state, saved.saved, saved.saved_until) == (LabState.HIBERNATED, True, ready.time + 3 * DAY)
    assert phases(ready, "a") == {"hibernated"}
    ready.time += 2 * DAY  # long past both ttls
    assert ready.s.cleanup() == ["lab b: expired, destroyed"]
    assert ready.s.lab_status("a") | {"nodes": 0} == {
        "lab": "a", "template": "k3s-two-node-v1", "state": "hibernated", "generation": 1, "error": "", "saved": True,
        "expires_in_minutes": 1440.0, "nodes": 0, "healthy": None}
    ready.time += DAY
    assert ready.s.cleanup() == ["lab a: saved, its time is over, destroyed"]
    assert ready.s.journal.labs() == [] and not ready.owned(**{"for": "lab-a"})


def test_resume_wakes_it_with_the_learners_work_and_gives_it_a_normal_ttl(ready):  # noqa: F811
    ready.s.lab_fork("a", "k3s-two-node", ttl_minutes=60)
    ready.s.guest("a").change("half way")
    ready.s.lab_save("a")
    ready.time += 5 * DAY
    lab = ready.s.lab_resume("a", ttl_minutes=30)
    assert (lab.state, lab.saved, lab.saved_until, lab.expires_at) == (LabState.READY, False, 0, ready.time + 30 * 60)
    seen = ready.s.lab_status("a")
    assert seen["healthy"] and seen["observed"]["page"] == "half way" and seen["expires_in_minutes"] == 30
    assert ready.s.cleanup() == []
    ready.time += 31 * 60
    assert ready.s.cleanup() == ["lab a: expired, destroyed"]


def test_the_days_and_the_number_of_saved_labs_are_bounded(tmp_path):
    world = World(tmp_path, max_labs=3, max_saved_labs=1, max_saved_days=2)
    world.template()
    world.s.lab_fork("a", "k3s-two-node")
    world.s.lab_fork("b", "k3s-two-node")
    for days in (0, -1, 2.01, 9999):
        with pytest.raises(LimitReached, match="at most 2 days"):
            world.s.lab_save("a", days=days)
    assert world.s.lab_save("a").saved_until == world.time + 2 * DAY  # the most is the default
    with pytest.raises(LimitReached, match="1 labs are saved and the limit is 1"):
        world.s.lab_save("b")
    with pytest.raises(Refused, match="saved already"):  # a second save would be a way around the days
        world.s.lab_save("a", days=1)
    assert world.s.journal.lab("b").state == LabState.READY and phases(world, "b") == {"running"}
    with pytest.raises(LimitReached, match="at most 240 minutes"):
        world.s.lab_resume("a", ttl_minutes=9999)
    assert world.s.journal.lab("a").saved


def test_nobody_saves_where_the_operator_allows_no_saved_labs(tmp_path):
    world = World(tmp_path, max_saved_labs=0)
    world.template()
    world.s.lab_fork("a", "k3s-two-node")
    with pytest.raises(LimitReached, match="limit is 0"):
        world.s.lab_save("a")
    assert phases(world, "a") == {"running"}


def test_a_saved_lab_does_not_count_as_a_lab_until_it_is_resumed_and_resume_is_admitted_like_a_new_lab(ready):  # noqa: F811
    ready.s.lab_fork("a", "k3s-two-node")
    ready.s.lab_fork("b", "k3s-two-node")
    ready.s.lab_save("a")
    ready.s.lab_fork("c", "k3s-two-node")  # max_labs is 2: a is not counted
    with pytest.raises(LimitReached, match="2 labs exist and the limit is 2"):
        ready.s.lab_resume("a")
    assert ready.s.journal.lab("a").saved and phases(ready, "a") == {"hibernated"}  # a refusal changes nothing
    ready.s.lab_destroy("c")
    ready.p.free_mib = 100
    with pytest.raises(LimitReached, match="100 MiB free"):
        ready.s.lab_resume("a")
    assert ready.s.journal.lab("a").saved
    ready.p.free_mib = 1 << 20
    assert ready.s.lab_resume("a").state == LabState.READY
    with pytest.raises(LimitReached, match="limit is 2"):
        ready.s.lab_fork("c", "k3s-two-node")


def test_a_saved_lab_is_resumed_and_never_just_woken_and_a_hibernated_one_the_other_way(ready):  # noqa: F811
    ready.s.lab_fork("a", "k3s-two-node")
    ready.s.lab_fork("b", "k3s-two-node")
    ready.s.lab_save("a")
    with pytest.raises(Refused, match="is saved: resume it"):  # awake with saved_until it would live for days
        ready.s.lab_wake("a")
    ready.s.lab_hibernate("b")
    with pytest.raises(Refused, match="hibernated, not saved"):
        ready.s.lab_resume("b")
    ready.s.lab_destroy("b")
    ready.s.lab_resume("a")
    with pytest.raises(Refused, match="needs hibernated"):
        ready.s.lab_resume("a")


def test_a_lab_that_is_hibernated_already_can_be_saved_without_a_second_hibernation(ready, monkeypatch):  # noqa: F811
    ready.s.lab_fork("a", "k3s-two-node", ttl_minutes=1)
    ready.s.lab_hibernate("a")
    monkeypatch.setattr(ready.p, "hibernate", lambda *_: pytest.fail("it sleeps already"))
    assert ready.s.lab_save("a", days=1).saved
    ready.time += 3600
    assert ready.s.cleanup() == []


def test_a_saved_lab_past_its_time_cannot_be_resumed(ready):  # noqa: F811
    ready.s.lab_fork("a", "k3s-two-node")
    ready.s.lab_save("a", days=1)
    ready.time += DAY
    with pytest.raises(Refused, match="its time was over"):
        ready.s.lab_resume("a")


def test_a_save_that_fails_half_way_leaves_the_lab_running_and_not_saved(ready, monkeypatch):  # noqa: F811
    ready.s.lab_fork("a", "k3s-two-node")
    real, asked = ready.p.hibernate, []

    def second_fails(machine, deadline):
        asked.append(machine)
        if len(asked) == 2:
            raise ProviderError("injected: hibernate")
        real(machine, deadline)

    monkeypatch.setattr(ready.p, "hibernate", second_fails)
    with pytest.raises(ProviderError):
        ready.s.lab_save("a")
    lab = ready.s.journal.lab("a")
    assert (lab.state, lab.saved_until) == (LabState.READY, 0) and phases(ready, "a") == {"running"}
    assert ready.s.lab_status("a")["healthy"]


def test_a_save_is_refused_when_the_pool_has_no_room_for_the_labs_memory(ready):  # noqa: F811
    ready.s.lab_fork("a", "k3s-two-node")
    ready.p.pool_mib = 100
    with pytest.raises(LimitReached, match="storage pool has room for 100 MiB"):
        ready.s.lab_save("a")
    assert phases(ready, "a") == {"running"}


def test_a_saved_lab_that_does_not_wake_healthy_is_failed_and_cleanup_removes_it(ready, monkeypatch):  # noqa: F811
    ready.s.lab_fork("a", "k3s-two-node", ttl_minutes=60)
    ready.s.lab_save("a")
    ready.time += 2 * DAY
    health = FakeGuest.health
    monkeypatch.setattr(FakeGuest, "health", lambda self, *a, **kw: (_ for _ in ()).throw(RuntimeError("certificates expired")))
    with pytest.raises(RuntimeError, match="certificates"):
        ready.s.lab_resume("a")
    monkeypatch.setattr(FakeGuest, "health", health)
    lab = ready.s.journal.lab("a")
    assert (lab.state, lab.saved) == (LabState.FAILED, False) and "wake failed" in lab.error
    assert ready.s.cleanup() == ["lab a: expired, destroyed"]  # no failed lab is kept for days
    assert not ready.owned(**{"for": "lab-a"})


def test_a_broken_cluster_is_saved_too_and_comes_back_as_it_was(ready):  # noqa: F811
    ready.s.lab_fork("a", "k3s-two-node")
    ready.s.lab_break("a", "deployment")  # as an exercise does, or a learner half-way through one
    saved = ready.s.lab_save("a")
    assert saved.saved and not saved.saved_healthy
    lab = ready.s.lab_resume("a")
    assert lab.state == LabState.READY and phases(ready, "a") == {"running"}
    assert ready.s.lab_status("a")["healthy"] is False  # still broken, and still the learner's to fix
    report = json.loads(max((ready.folder / "reports").glob("*lab-resume-a*")).read_text())["result"]
    assert report["proved"].startswith("awake")


def test_a_cluster_that_was_healthy_when_saved_must_be_healthy_again_and_a_node_that_is_silent_fails_either_way(ready, monkeypatch):  # noqa: F811
    ready.s.lab_fork("a", "k3s-two-node")
    assert ready.s.lab_save("a").saved_healthy
    ready.s.lab_resume("a")
    assert not ready.s.journal.lab("a").saved_healthy
    ready.s.lab_break("a", "selector")
    ready.s.lab_save("a")
    monkeypatch.setattr(ready.p, "exec", lambda *_: ExecResult(1, "", "no answer"))
    with pytest.raises(ProviderError, match="no answer"):
        ready.s.lab_resume("a")
    assert ready.s.journal.lab("a").state == LabState.FAILED


def test_saved_labs_survive_a_restart_and_are_read_from_a_journal_written_before_there_were_any(ready):  # noqa: F811
    ready.s.lab_fork("a", "k3s-two-node")
    ready.s.lab_save("a", days=2)
    ready.s.journal.close()
    ready.restart()
    assert ready.s.journal.lab("a").saved and ready.s.verify()["passed"]
    old = {k: v for k, v in asdict(ready.s.journal.lab("a")).items() if not k.startswith("saved")}  # a record of LabFork 0.2.2
    assert _lab(old).saved_until == 0 and not _lab(old).saved
    ready.s.lab_resume("a")
    (body,) = ready.s.journal._all("select body from labs where id='a'")[0]
    assert "saved" not in body  # and a lab that is not saved is written as 0.2.2 reads it


def test_a_saved_lab_can_be_destroyed_by_hand_and_its_machines_are_what_cleanup_all_removes(ready):  # noqa: F811
    ready.s.lab_fork("a", "k3s-two-node")
    ready.s.lab_save("a")
    assert ready.s.lab_destroy("a") == {"destroyed": "a"} and not ready.owned(**{"for": "lab-a"})
    ready.s.lab_fork("b", "k3s-two-node")
    ready.s.lab_save("b")
    assert ready.s.teardown()[1] == [] and ready.p.resources == {}


def test_the_command_line_saves_and_resumes_and_shows_until_when(ready, capsys):  # noqa: F811
    ready.s.lab_fork("a", "k3s-two-node")
    assert dispatch(ready.s, parser().parse_args(["lab", "save", "a", "--days", "1"])) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["state"] == "hibernated" and shown["saved_until"].startswith("1970-01-02T00:16:40")
    assert dispatch(ready.s, parser().parse_args(["lab", "resume", "a", "--ttl", "10"])) == 0
    shown = json.loads(capsys.readouterr().out)
    assert shown["state"] == "ready" and "saved_until" not in shown and "saved_until" not in lab_line(ready.s.journal.lab("a"))


def test_the_limits_of_saved_labs_come_from_the_environment(monkeypatch):
    monkeypatch.setenv("LABFORK_MAX_SAVED_LABS", "20")
    monkeypatch.setenv("LABFORK_MAX_SAVED_DAYS", "3.5")
    policy = Policy.from_env()
    assert (policy.max_saved_labs, policy.max_saved_days) == (20, 3.5)
    assert (Policy().max_saved_labs, Policy().max_saved_days) == (2, 7)
