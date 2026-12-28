"""Expected states and exercises, against a guest that is a table of answers."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from labfork import checks, exercises
from labfork.domain.manifest import Check, load
from labfork.provider.base import ExecResult

TEMPLATES = Path(__file__).parents[2] / "templates"


def run(answers):
    def one(node, command, deadline):
        for part, (code, out) in answers.items():
            if part in command[-1]:
                return ExecResult(code, out, "")
        return ExecResult(1, "", "not found")
    return one


@pytest.mark.parametrize("check, got, ok", [
    ({"equals": "1"}, "1", True), ({"equals": "1"}, "2", False),
    ({"matches": r"^\d+$"}, "42", True), ({"matches": "Running"}, "Pending", False),
    ({"at_least": 2}, "3", True), ({"at_least": 2}, "1", False), ({"at_least": 2}, "", False),
])
def test_an_answer_is_right_or_wrong(check, got, ok):
    c = Check(name="a state", kubectl="get x", **check)
    assert checks.evaluate(c, run({"get x": (0, got + "\n")}), "kubectl", patience=False).ok is ok


def test_a_command_that_fails_is_a_wrong_answer_and_says_why():
    v = checks.evaluate(Check(name="a state", sh="false", equals=""), run({}), "kubectl", patience=False)
    assert not v.ok and v.got.startswith("(exit 1)")


@pytest.mark.parametrize("bad", [
    {"name": "abc", "equals": "1"}, {"name": "abc", "kubectl": "get x", "sh": "true", "equals": "1"},
    {"name": "abc", "kubectl": "get x"}, {"name": "abc", "kubectl": "get x", "equals": "1", "at_least": 1},
    {"name": "abc", "kubectl": "get x", "matches": "("},
])
def test_a_check_needs_one_question_and_one_answer(bad):
    with pytest.raises((ValidationError, Exception)):
        Check(**bad)


def test_the_templates_with_addons_and_three_servers_are_valid():
    argocd = load(TEMPLATES / "k3s-argocd.yaml")
    assert [a.name for a in argocd.addons] == ["argocd"] and argocd.addons[0].sources[0].sha256
    ha = load(TEMPLATES / "k3s-ha.yaml")
    assert ha.servers == ("server", "server2", "server3") and ha.agents == ("agent", "agent2")
    with pytest.raises(ValueError, match="no add-on"):
        load_with(TEMPLATES / "k3s-two-node.yaml", "nothing-like-this")


def load_with(path, addon):
    from labfork.domain.manifest import load_addon
    return load_addon(path.parent / "addons" / addon)


def test_an_exercise_is_started_checked_and_solved(tmp_path, monkeypatch):
    folder = tmp_path / "broken-thing"
    folder.mkdir()
    (folder / "fault.yaml").write_text("kind: Fault\n")
    (folder / "exercise.yaml").write_text("""
title: A broken thing
task: Make the thing work again, please.
files: [fault.yaml]
start: kubectl apply -f fault.yaml
starts_with: [{name: it is broken, kubectl: get thing, equals: broken}]
solved: [{name: it works, kubectl: get thing, equals: fine, within_seconds: 1}]
solution: kubectl delete -f fault.yaml
""")
    monkeypatch.setenv("LABFORK_EXERCISES", str(tmp_path))
    assert [e.name for e in exercises.every()] == ["broken-thing"]

    class Guest:
        kubectl_command, state, put_files, ran = "kubectl", "fine", {}, []

        def put(self, node, path, data, mode=0o600):
            self.put_files[path] = data

        def exec(self, node, command, deadline):
            self.ran.append(command[-1])
            if "start.sh" in command[-1]:
                self.state = "broken"
            if "solution.sh" in command[-1]:
                self.state = "fine"
            return ExecResult(0, self.state if "get thing" in command[-1] else "", "")

    guest, e = Guest(), exercises.find("broken-thing")
    assert all(v.ok for v in exercises.start(guest, e)) and f"{exercises.HOME}/broken-thing/fault.yaml" in guest.put_files
    assert exercises.check(guest, e, patience=False)["solved"] is False
    exercises.solve(guest, e)
    assert exercises.check(guest, e)["solved"] is True


def test_a_check_that_is_alone_is_asked_after_the_others_and_the_order_of_verdicts_stays():
    asked = []

    def one(node, command, limit):
        asked.append(command[-1])
        return ExecResult(0, "yes", "")

    found = checks.evaluate_all([Check(name="stops fast", sh="stop", equals="yes", alone=True),
                                 Check(name="is up", sh="up", equals="yes")], one, "kubectl", patience=False)
    assert asked == ["up", "stop"]
    assert [v.name for v in found] == ["stops fast", "is up"]
