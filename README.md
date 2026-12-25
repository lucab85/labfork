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
prove only LabFork's own logic. The real run is `scripts/integration.sh`: 66 of 66 checks passed on Virtax 0.1.20, with steps made to
fail and the process killed on purpose (`docs/evidence/integration-4`). It ran on an emulated host, so **its timings are not
benchmarks** of Virtax or of LabFork.

The [demo video](https://github.com/lucab85/labfork/releases/download/v0.1.0/labfork-demo.mp4) (100 s, no sound) shows a real run on that host, made before the last speed-up.

## What it costs today
Ten rounds on the emulated host, none failed ([raw data](docs/evidence/bench-arm64-tcg-fast-health.csv)); seconds until proved healthy and isolated:

| | n | median | min | max |
| - | - | - | - | - |
| Build the same cluster from nothing | 3 | 189 | 181 | 195 |
| Fork | 10 | 34 | 32 | 52 |
| Reset (a fork beside the old lab, then the swap) | 10 | 46 | 41 | 48 |

**There a fork takes less than a fifth of the time of a new build, and a reset about a quarter.** Of a fork's 34 s, the machines take 13 to run,
K3s 13 more to answer from every node, and the new pod that proves the workload 8. Forks right after a new build are the slow ones: their
machines start later. That is one lab at a time. A host with real KVM speed was not measured, so nothing is claimed about one.

How it got there, medians on the same host:

| | Fork | Reset | Why |
| - | - | - | - |
| [First version](docs/evidence/bench-arm64-tcg.csv) | 157 | 255 | K3s started again in every fork |
| [Fixed inner address](docs/evidence/bench-arm64-tcg-fixed-address.csv) ([ADR-003](docs/adr/003-fixed-inner-address.md)) | 65 | 73 | K3s goes on; isolation probes run in parallel |
| [API asked directly](docs/evidence/bench-arm64-tcg-fast-health.csv) ([ADR-004](docs/adr/004-ask-the-api-directly.md)) | 34 | 46 | no `kubectl` started for each question; isolation probed while the pod starts |

More: [architecture](docs/architecture.md), [runbook](docs/runbook.md), [risks](docs/risks.md), [experiments](docs/experiments.md),
[bugs met](BUGS.md), [dependencies and their licences](docs/dependencies.md).

## New work and AI
Everything here was made during the hackathon, with Claude Code: design, code, tests and documents. The owner set the
requirements and decides what is published. Virtax, K3s, Alpine and BusyBox are other people's work, used unmodified.

## Licence
[MIT](LICENSE). Virtax, K3s and the images keep their own licences.
