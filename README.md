# LabFork
Capture a prepared multi-node Kubernetes lab once, then fork and reset it as often as students break it.
Built on [Virtax](https://virtax.dev) for the Virtax Holiday Hackathon, December 2026.

**Status: Sprint 0, feasibility.** Forking whole Kubernetes labs is not built yet. What works is in
[docs/requirements.md](docs/requirements.md), what does not is in [BUGS.md](BUGS.md).

## Run
Needs [uv](https://docs.astral.sh/uv/) and a Virtax 0.1.20 cluster.

```bash
export VIRTAX_API=… VIRTAX_API_KEY=…
uv run labfork validate templates/k3s-two-node.yaml
uv run labfork doctor --architecture x86-64          # create, capture, fork from memory, isolate, remove
uv run labfork doctor --start disk                   # forks boot from the captured disks instead
uv run labfork cleanup                               # list what LabFork owns; --yes removes it
```

`hostfix/` is only for a development host nested on Apple silicon (B01).

## New work and AI
Everything here was made during the hackathon, with Claude Code.
