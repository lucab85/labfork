# LabFork
Capture a prepared multi-node Kubernetes lab once, then fork and reset it as often as students break it.
Built on [Virtax](https://virtax.dev) for the Virtax Holiday Hackathon, December 2026.

A learner breaks a cluster; rebuilding it takes minutes of installing, joining and seeding. LabFork prepares a K3s cluster once, captures
every node as a Virtax point, and starts each learner's lab from those points: own network, own disks, own addresses. A reset
prepares a replacement beside the broken lab, proves it healthy, and only then swaps.

```mermaid
flowchart LR
  M[template manifest] -->|create| S[source cluster<br>K3s + fixture]
  S -->|capture: K3s held on all nodes| P[(one point per node<br>published together)]
  P -->|fork| A[lab A<br>own network]
  P -->|fork| B[lab B<br>own network]
  A -->|break, reset| A2[lab A, next generation]
  P --> A2
  J[(journal)] -.intent before every call.- S & A & B & A2
```

## Run the demo
Needs [uv](https://docs.astral.sh/uv/), a Virtax 0.1.20 cluster on a KVM host, and about 9 GiB of free worker memory
(two labs of 3 GiB, and a third beside them during the reset).

```bash
export VIRTAX_API=… VIRTAX_API_KEY=…
uv run labfork doctor                 # is this cluster fit? creates, captures, forks, isolates, removes
uv run labfork demo                   # template if needed, two forks, break one, reset it, prove both, clean up
uv run labfork cleanup --all --yes    # remove everything this journal owns
```

`demo` ends with `passed` only if lab A is back at the template's checksum in a new generation, lab B still holds its learner's
work on its old machines, both are isolated, and nothing unreferenced is left.

## Step by step
```bash
uv run labfork template create templates/k3s-two-node.yaml   # --architecture of the worker, --dry-run, --key
uv run labfork template capture k3s-two-node
uv run labfork lab fork ana && uv run labfork lab fork ben
uv run labfork lab exec ana -- k3s kubectl get nodes -o wide
uv run labfork lab break ana --scenario dns                  # deployment, selector, dns, worker, data
uv run labfork lab status ana                                # exit code 1: it says why it is not healthy
uv run labfork lab reset ana
uv run labfork verify
uv run labfork dashboard                                     # read-only, on 127.0.0.1
uv run labfork lab destroy ana
```
Limits come from the environment: `LABFORK_MAX_LABS` (2), `LABFORK_MAX_MEMORY_MIB` (9216), `LABFORK_TTL_MINUTES` (240),
`LABFORK_SLOW` (1; stretches every deadline on slow hosts), `LABFORK_STATE` (`~/.local/state/labfork`).

## What is and is not promised
- **Consistency:** K3s is stopped on every node and disks are flushed, then each node is captured. This is a coordinated capture of a
  quiet cluster. It is **not** a distributed atomic snapshot.
- **Start:** machines resume from memory. K3s itself starts again in a fork, because every fork has new addresses
  ([ADR-002](docs/adr/002-identity-and-start-modes.md)). Running pods are kept.
- **Isolation** is Virtax's network, tested on every fork and reset against a positive control: other labs, the template source, the
  control API, cloud metadata and the internet must be out of reach.
- **Not for hostile tenants yet:** labs of one template share K3s's certificate authority and token. Only the network keeps them apart.
- **No NetworkPolicy** inside a lab: K3s's controller for it cannot survive a fork (B10 in [BUGS.md](BUGS.md)).
- One server node, embedded SQLite, no ingress, no service load balancer.

## What was proved, and where
[docs/test-matrix.md](docs/test-matrix.md) lists every requirement and test with its evidence. Unit tests use a fake provider and
prove only LabFork's own logic. The real run is `scripts/integration.sh`: 63 of 63 checks passed on Virtax 0.1.20, with steps made to
fail and the process killed on purpose (`docs/evidence/integration-2`). It ran on an emulated host, so **its timings are not
benchmarks** of Virtax or of LabFork.

## What it costs today
Ten rounds on the emulated host, none failed ([raw data](docs/evidence/bench-arm64-tcg.csv)); seconds until proved healthy and isolated:

| | n | median | min | max |
| - | - | - | - | - |
| Build the same cluster from nothing | 3 | 202 | 195 | 205 |
| Fork | 10 | 157 | 128 | 237 |
| Reset (a fork beside the old lab, then the swap) | 10 | 255 | 210 | 277 |

**There a fork is only somewhat faster than a new build, and a reset is slower.** Copying the disks takes under 0.1 s and the machines
run 4 to 30 s after the start. The rest is K3s starting, twice, because its nodes have new addresses. That is processor time,
which an emulated host makes very slow. A host with real KVM speed was not measured, so nothing is claimed about one.
What a fork gives in any case: no downloads, the same state every time, and the old lab kept until the new one is proved.
The way to a fast fork is a fixed address inside each lab, so that K3s need not start again ([ADR-002](docs/adr/002-identity-and-start-modes.md)).

More: [architecture](docs/architecture.md), [runbook](docs/runbook.md), [risks](docs/risks.md), [experiments](docs/experiments.md),
[bugs met](BUGS.md), [dependencies and their licences](docs/dependencies.md).

## New work and AI
Everything here was made during the hackathon, with Claude Code: design, code, tests and documents. The owner set the
requirements and decides what is published. Virtax, K3s, Alpine and BusyBox are other people's work, used unmodified.

No licence has been chosen yet: until then all rights are reserved.
