"""The operator's limits. They come from the environment, never from a manifest."""

from __future__ import annotations

import os

from pydantic import Field

from .manifest import Budget, Strict


class LimitReached(ValueError):
    """Refused by the operator's policy. Nothing was provisioned."""


class Policy(Strict):
    budget: Budget = Budget()
    max_labs: int = Field(default=2, ge=1, le=16)
    max_total_memory_mib: int = Field(default=9216, ge=512)
    """Memory of all labs, plus the replacement a reset runs beside the old generation."""
    ttl_minutes: float = Field(default=240, gt=0)
    slow: float = Field(default=1, ge=1, le=20)
    """Stretches every deadline, for emulated or starved hosts."""
    keep_versions: int = Field(default=2, ge=1)

    @classmethod
    def from_env(cls) -> Policy:
        names = {"max_labs": "LABFORK_MAX_LABS", "max_total_memory_mib": "LABFORK_MAX_MEMORY_MIB",
                 "ttl_minutes": "LABFORK_TTL_MINUTES", "slow": "LABFORK_SLOW", "keep_versions": "LABFORK_KEEP_VERSIONS"}
        return cls.model_validate({field: os.environ[env] for field, env in names.items() if env in os.environ})
