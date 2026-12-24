from labfork.cleanup import cleanup
from labfork.cli import main
from labfork.doctor import Doctor
from labfork.provider.fake import FakeProvider

MINE = {"owner": "labfork", "run": "1"}


def lab(p, labels):
    net = p.create_network("n", labels)
    disk = p.create_boot_disk("i", "arm64", "d", labels, 1)
    return p.create_machine("m", disk, net, 1, 256, [], False, labels, 1)


def test_cleanup_removes_only_what_carries_the_labels_and_repeats():
    p = FakeProvider()
    lab(p, MINE)
    other = lab(p, {"owner": "somebody-else"})
    removed, left = cleanup(p, MINE)
    assert (len(removed), left) == (3, [])
    assert other.id in p.resources and len(p.resources) == 3
    assert cleanup(p, MINE) == ([], [])


def test_cleanup_goes_on_past_a_stuck_resource_and_reports_it():
    p = FakeProvider()
    stuck = lab(p, MINE)
    p.fail_on.add(f"remove {stuck.id}")
    removed, left = cleanup(p, MINE)
    assert len(removed) == 2
    assert len(left) == 1 and stuck.id in left[0] and "injected" in left[0]


def test_doctor_blocks_later_checks_after_a_failure_and_still_cleans_up():
    p = FakeProvider()
    p.fail_on.add("create point")
    report = Doctor(p, "arm64").examine()
    status = {c["check"]: c["status"] for c in report["checks"]}
    assert status["capture point"] == "failed"
    assert status["networks isolate, against a positive control"] == "blocked"
    assert status["cleanup leaves nothing"] == "passed"
    assert report["verdict"] == "blocked" and p.resources == {}


def test_a_fake_can_never_pass_the_doctor():
    report = Doctor(FakeProvider(), "arm64").examine()
    assert report["real_provider"] is False and report["verdict"] == "blocked"


def test_validate_exit_codes(tmp_path):
    assert main(["validate", "templates/k3s-two-node.yaml"]) == 0
    bad = tmp_path / "bad.yaml"
    bad.write_text("schema_version: 1\n")
    assert main(["validate", str(bad)]) == 2
