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
Needs [uv](https://docs.astral.sh/uv/), a Virtax 0.1.20 or 0.1.21 cluster on a KVM host, and about 9 GiB of free worker memory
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
`LABFORK_SLOW` (1; stretches every deadline on slow hosts), `LABFORK_KEEP_WARM` (off; for hosts with slow storage,
[ADR-006](docs/adr/006-keep-the-template-in-memory.md)), `LABFORK_REGISTRY_MIRROR` (none; a mirror of Docker Hub such as `mirror.gcr.io`), `LABFORK_STATE` (`~/.local/state/labfork`).

## What is and is not promised
- **Consistency:** K3s is frozen on every node and disks are flushed, then each node is captured. This is a coordinated capture of a
  quiet cluster. It is **not** a distributed atomic snapshot.
- **Start:** machines resume from memory, and K3s goes on where it was. Inside every lab the nodes have the same fixed addresses, on a
  network of their own ([ADR-003](docs/adr/003-fixed-inner-address.md)).
- **Isolation** is Virtax's network, tested on every fork and reset against a positive control: other labs, the template source, the
  control API, cloud metadata and the internet must be out of reach.
- **Not for hostile tenants yet:** labs of one template share K3s's certificate authority and token. Only the network keeps them apart.
- One server node, embedded SQLite, no ingress, no service load balancer.

## What was proved, and where
[docs/test-matrix.md](docs/test-matrix.md) lists every requirement and test with its evidence. Unit tests use a fake provider and
prove only LabFork's own logic. The real run is `scripts/integration.sh`, with steps made to fail and the process killed on
purpose. Every check passed on two hosts: an emulated arm64 host with Virtax 0.1.20 (`docs/evidence/integration-5`, 67 of 67), and a
cloud machine with nested KVM, x86-64, with Virtax 0.1.21 (`docs/evidence/boxd-x86`, 67 of 67). **Neither is bare metal**, so
no timing here is a benchmark of Virtax.

The [demo video](https://github.com/lucab85/labfork/releases/download/v0.1.0/labfork-demo.mp4) (100 s, no sound) shows a real run on the emulated host, made before the last speed-ups.

## What it costs today
Ten rounds on a boxd cloud machine (8 vCPU, x86-64, nested KVM, Virtax 0.1.21), none failed
([raw data](docs/evidence/boxd-x86/direct-peers/bench.csv)); seconds until proved healthy and isolated:

| | n | median | min | max |
| - | - | - | - | - |
| Build the same cluster from nothing | 3 | 38.1 | 37.2 | 51.4 |
| Fork | 10 | 4.3 | 4.2 | 4.4 |
| Reset (a fork beside the old lab, then the swap) | 10 | 5.0 | 4.9 | 5.1 |

**There a fork takes a ninth of the time of a new build.** Of a fork's 4.3 s, the machines run after 0.2, K3s answers from every node
after 1.3, and the new pod has proved the workload after 2.7. The rest is the isolation test: a denied path is a connection that gets no
answer within 3 s. That is one lab at a time, on nested virtualization. Bare metal was not measured, so nothing is claimed about it.

How it got there, medians of ten:

| | Host | Fork | Reset | Why |
| - | - | - | - | - |
| [First version](docs/evidence/bench-arm64-tcg.csv) | emulated | 157 | 255 | K3s started again in every fork |
| [Fixed inner address](docs/evidence/bench-arm64-tcg-fixed-address.csv) ([ADR-003](docs/adr/003-fixed-inner-address.md)) | emulated | 65 | 73 | K3s goes on; isolation probes run in parallel |
| [API asked directly](docs/evidence/bench-arm64-tcg-fast-health.csv) ([ADR-004](docs/adr/004-ask-the-api-directly.md)) | emulated | 34 | 46 | no `kubectl` started for each question |
| [The same on a faster host](docs/evidence/boxd-x86/dns/bench-cold.csv) | nested KVM | 7.1 | 4.8 | each took 4 s or 7 s, nothing between |
| [Nodes told where their peers are](docs/evidence/boxd-x86/direct-peers/bench.csv) ([ADR-005](docs/adr/005-tell-the-nodes-where-their-peers-are.md)) | nested KVM | 4.3 | 5.0 | no DNS lookup right after a restore |

The emulated host (arm64 by QEMU TCG on a Mac) is many times slower than any real one: compare rows only within a host.

More: [architecture](docs/architecture.md), [runbook](docs/runbook.md), [risks](docs/risks.md), [experiments](docs/experiments.md),
[bugs met](BUGS.md), [dependencies and their licences](docs/dependencies.md).

## New work and AI
Everything here was made during the hackathon, with Claude Code: design, code, tests and documents. The owner set the
requirements and decides what is published. Virtax, K3s, Alpine and BusyBox are other people's work, used unmodified.

## Licence
[MIT](LICENSE). Virtax, K3s and the images keep their own licences.
