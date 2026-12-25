# ADR-004: Ask the API directly

**Status:** accepted, 25 December 2026.

## Context
Proving a fork took about fifteen `k3s kubectl` calls, one after the other. Each starts a large program: 1 s in a warm lab on the emulated host,
2 to 5 s in one that has just been restored. The same question put to the API over HTTP takes 0.03 to 0.2 s.

## Decision
- The server runs `kubectl proxy` on 127.0.0.1:8001 (`templates/node-boot.sh`). It is captured with the server, so a fork starts no client.
  The checks use busybox's `wget` against it.
- A node counts as alive when its own kubelet answers through this lab's API server. That replaces waiting for a renewed lease, which
  comes only every 10 s.
- The new pod's answer is read from its log. Kubernetes calls the pod finished some seconds later.
- Isolation is probed while that pod starts. A lab is still handed over only when both are proved.

## Consequences
- Medians of ten on the emulated host: fork 65 s to 34 s, reset 73 s to 46 s. 66 of 66 integration checks passed (`evidence/integration-4`).
- Whoever has a process on the server machine, or a pod in its host network, reaches the API as administrator without credentials. A learner is
  administrator of the whole lab already; nothing outside the machine reaches the port. Do not copy this to a cluster with several tenants.
- Templates captured before this change have no proxy, so their forks never become healthy: build and capture them again.
- Check pods are deleted without waiting. A capture waits until none is left.
