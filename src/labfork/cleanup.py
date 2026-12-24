"""Remove exactly what carries the given labels, in dependency order. Repeatable."""

from __future__ import annotations

from .provider.base import Labels, Provider, ProviderError, Resource

ORDER = ("machine", "point", "disk", "network")


def cleanup(provider: Provider, labels: Labels, deadline: float = 60) -> tuple[list[Resource], list[str]]:
    """Answer what was removed and, for whatever is still there, why."""
    removed: list[Resource] = []
    why: dict[str, str] = {}
    found = sorted(provider.inventory(labels), key=lambda r: ORDER.index(r.kind))
    for resource in found:
        try:
            if resource.kind == "machine":
                provider.stop(resource.id, deadline)
            provider.remove(resource)
            removed.append(resource)
        except Exception as error:  # keep going: one stuck resource must not hide the others
            why[resource.id] = f"{type(error).__name__}: {error}"
    left = provider.inventory(labels)
    if not left:
        return removed, []
    gone = {r.id for r in left}
    return [r for r in removed if r.id not in gone], [
        f"{r.kind} {r.id}: {why.get(r.id, 'still listed after removal')}" for r in left
    ]


__all__ = ["ProviderError", "cleanup"]
