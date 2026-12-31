"""The operator's limits. They come from the environment, never from a manifest."""

from __future__ import annotations

import os

from pydantic import Field

from .manifest import Budget, Strict


def registry_mirror() -> str:
    """A mirror of Docker Hub, as a host name: LABFORK_REGISTRY_MIRROR. For hosts whose address Docker Hub limits or does not answer."""
    return os.environ.get("LABFORK_REGISTRY_MIRROR", "").strip().removeprefix("https://").rstrip("/")


def mirrored(image: str) -> str:
    """The same image from the mirror, if there is one. Images are pinned by digest, so what comes is the same."""
    mirror = registry_mirror()
    return mirror + image.removeprefix("docker.io") if mirror and image.startswith("docker.io/") else image


class LimitReached(ValueError):
    """Refused by the operator's policy. Nothing was provisioned."""


class Policy(Strict):
    budget: Budget = Budget()
    max_labs: int = Field(default=2, ge=1, le=256)
    max_total_memory_mib: int = Field(default=9216, ge=512)
    """Memory of all labs, plus the replacement a reset runs beside the old generation."""
    ttl_minutes: float = Field(default=240, gt=0)
    max_saved_labs: int = Field(default=2, ge=0, le=256)
    """Labs that may be saved (hibernated and kept beyond their ttl) at the same time, 0 for none. They take no memory, but each
    keeps on the storage pool what it wrote and the memory it had. They do not count in max_labs."""
    max_saved_days: float = Field(default=7, gt=0, le=90)
    """The longest a saved lab is kept. Then `cleanup` destroys it."""
    slow: float = Field(default=1, ge=1, le=20)
    """Stretches every deadline, for emulated or starved hosts."""
    fork_width: int = Field(default=4, ge=1, le=64)
    """How many labs of a class are made at the same moment. More than the host's CPUs can wake at once makes the whole class slower."""
    isolation_neighbours: int = Field(default=0, ge=0)
    """A new lab is probed against this many others, chosen at random, and against all of them with 0. Two probes for each neighbour
    make a class of 100 cost 10,000. `labfork verify` always probes all."""
    new_pod_check: bool = True
    """Every copy starts a pod of its own to prove that its nodes still can. Without it the same question is asked from the node: a
    third of the CPU less, for hosts that make many copies. A template's own check and `labfork verify` always start one."""
    copy_ready_seconds: float = Field(default=0, ge=0)
    """How long a copy's cluster may take to be ready, 0 for as long as its template says. That time is for a cluster that starts from
    nothing; a copy needs seconds, and whoever waits behind a broken one waits as long."""
    keep_versions: int = Field(default=2, ge=1)
    keep_warm: bool = False
    """Keep the newest version of each template loaded in the host's memory: for hosts with slow storage (ADR-006)."""

    @classmethod
    def from_env(cls) -> Policy:
        names = {"max_labs": "LABFORK_MAX_LABS", "max_total_memory_mib": "LABFORK_MAX_MEMORY_MIB",
                 "ttl_minutes": "LABFORK_TTL_MINUTES", "max_saved_labs": "LABFORK_MAX_SAVED_LABS",
                 "max_saved_days": "LABFORK_MAX_SAVED_DAYS", "slow": "LABFORK_SLOW", "keep_versions": "LABFORK_KEEP_VERSIONS",
                 "keep_warm": "LABFORK_KEEP_WARM", "fork_width": "LABFORK_FORK_WIDTH",
                 "isolation_neighbours": "LABFORK_ISOLATION_NEIGHBOURS", "new_pod_check": "LABFORK_NEW_POD_CHECK",
                 "copy_ready_seconds": "LABFORK_COPY_READY_SECONDS"}
        budget = {"max_nodes": "LABFORK_BUDGET_NODES", "max_cpus": "LABFORK_BUDGET_CPUS", "max_memory_mib": "LABFORK_BUDGET_MEMORY_MIB"}
        asked = {field: os.environ[env] for field, env in budget.items() if env in os.environ}
        return cls.model_validate({field: os.environ[env] for field, env in names.items() if env in os.environ}
                                  | ({"budget": asked} if asked else {}))
