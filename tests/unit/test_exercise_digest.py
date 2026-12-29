import os

from labfork import exercises


def test_an_exercise_digest_follows_content_and_names_not_dates(tmp_path, monkeypatch):
    monkeypatch.setenv("LABFORK_EXERCISES", str(tmp_path))
    (tmp_path / "one").mkdir()
    (tmp_path / "one" / "exercise.yaml").write_text("title: x\n")
    first = exercises.digest("one")
    os.utime(tmp_path / "one" / "exercise.yaml", (1, 1))
    assert exercises.digest("one") == first
    (tmp_path / "one" / "exercise.yaml").write_text("title: y\n")
    changed = exercises.digest("one")
    assert changed != first
    (tmp_path / "one" / "extra.sh").write_text("")
    assert exercises.digest("one") != changed
