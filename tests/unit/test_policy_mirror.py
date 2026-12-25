from labfork.domain.policy import mirrored

IMAGE = "docker.io/library/alpine@sha256:abc"


def test_without_a_mirror_an_image_keeps_its_name(monkeypatch):
    monkeypatch.delenv("LABFORK_REGISTRY_MIRROR", raising=False)
    assert mirrored(IMAGE) == IMAGE


def test_a_mirror_replaces_docker_hub_only_and_keeps_the_digest(monkeypatch):
    monkeypatch.setenv("LABFORK_REGISTRY_MIRROR", "https://mirror.gcr.io/")
    assert mirrored(IMAGE) == "mirror.gcr.io/library/alpine@sha256:abc"
    assert mirrored("ghcr.io/a/b@sha256:abc") == "ghcr.io/a/b@sha256:abc"
