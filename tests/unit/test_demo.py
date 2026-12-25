import pytest
from test_service import MANIFEST, World, ready, w  # noqa: F401  (fixtures)

from labfork.demo import bench, demo, summary
from labfork.orchestrator.service import Refused


def quiet(_):
    pass


def test_the_demo_proves_itself_but_a_fake_never_passes(ready):  # noqa: F811
    report = demo(ready.s, "k3s-two-node", say=quiet)
    assert report["verdict"].startswith("passed (fake") and report["broken"]["healthy"] is False
    assert {r.kind for r in ready.p.resources.values() if r.labels["generation"] != "2"} == {"point"}  # 2: the warm copy


def test_the_demo_fails_when_reset_does_not_restore(ready, monkeypatch):  # noqa: F811
    monkeypatch.setattr(World, "restart", lambda _: None)
    monkeypatch.setattr(ready.s, "lab_reset", lambda name: ready.s.journal.lab(name))
    report = demo(ready.s, "k3s-two-node", say=quiet)
    assert report["verdict"].startswith("failed") and "Wrong" in report["error"]
    assert not ready.s.journal.labs()  # and it still cleans up


def test_bench_writes_every_attempt(ready, tmp_path):  # noqa: F811
    report = bench(ready.s, "k3s-two-node", 3, tmp_path / "b.csv", "unit test", say=quiet, manifest=MANIFEST, cold=1)
    assert len((tmp_path / "b.csv").read_text().splitlines()) == 11
    assert report["operations"]["cold build"]["n"] == 1
    assert report["operations"]["fork"]["n"] == 3 and report["operations"]["reset"]["failed"] == 0


def test_the_summary_leaves_failures_out_of_the_times_and_counts_them():
    rows = [{"operation": "fork", "ok": ok, "total": t} for ok, t in ((True, 1.0), (True, 3.0), (False, 99.0), (True, 2.0))]
    assert summary(rows)["fork"] == {"n": 4, "failed": 1, "total": {"median": 2.0, "min": 1.0, "max": 3.0, "p95": 3.0}}


def test_the_demo_and_bench_never_take_a_lab_that_exists(ready, tmp_path):  # noqa: F811
    ready.s.lab_fork("demo-b", "k3s-two-node")
    ready.s.lab_fork("bench", "k3s-two-node")
    with pytest.raises(Refused, match="demo-b exists"):
        demo(ready.s, "k3s-two-node", say=quiet)
    with pytest.raises(Refused, match="bench exists"):
        bench(ready.s, "k3s-two-node", 1, tmp_path / "b.csv", "unit test", say=quiet)
    assert len(ready.s.journal.labs()) == 2
