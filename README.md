# LabFork
Capture a prepared multi-node Kubernetes lab once, then fork and reset it as often as students break it.
Built on [Virtax](https://virtax.dev) for the Virtax Holiday Hackathon, December 2026.

**[Watch the demo video](https://github.com/lucab85/labfork/releases/download/v0.1.0/labfork-demo-v7.mp4)** (2 min 58 s, narrated) ·
[What was proved, and where](#what-was-proved-and-where) · [In use](#in-use): the browser labs of 56 lessons on a course site run on
it, on one machine with 4 vCPUs and 16 GiB.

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
Needs [uv](https://docs.astral.sh/uv/), a Virtax 0.1.30 cluster (the SDK is pinned to it; with 0.1.30 the unit tests have run, and on 1 January 2027 a lab service host was upgraded in place from 0.1.29: labs from the templates captured with 0.1.29 started, 13 of 13 exercises passed (one at the second try) and `labfork verify` passed; no template was captured with 0.1.30 and the integration checks were not run on it; every real run named below was on the release it names) on a KVM host whose kernel has `nf_conntrack_netlink` (0.1.27 and later refuse a host without it), and about 9 GiB of free worker memory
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
uv run labfork lab fork ana && uv run labfork lab fork ben   # or a class at once: labfork lab fork ana ben cy dee
uv run labfork lab exec ana -- k3s kubectl get nodes -o wide
uv run labfork lab break ana --scenario dns                  # deployment, selector, dns, worker, data
uv run labfork lab status ana                                # exit code 1: it says why it is not healthy
uv run labfork lab reset ana
uv run labfork verify
uv run labfork dashboard                                     # read-only, on 127.0.0.1
uv run labfork lab save ana --days 3                         # hibernated and kept beyond its ttl: "Save my lab"
uv run labfork lab resume ana                                # awake, proved healthy, a normal ttl again
uv run labfork lab destroy ana
```
Limits come from the environment: `LABFORK_MAX_LABS` (2), `LABFORK_FORK_WIDTH` (4 labs of a class at the same moment), `LABFORK_MAX_MEMORY_MIB` (9216), `LABFORK_TTL_MINUTES` (240),
`LABFORK_MAX_SAVED_LABS` (2) and `LABFORK_MAX_SAVED_DAYS` (7; see "Save a lab" below),
`LABFORK_SLOW` (1; stretches every deadline on slow hosts), `LABFORK_KEEP_WARM` (off; for hosts with slow storage,
[ADR-006](docs/adr/006-keep-the-template-in-memory.md)), `LABFORK_REGISTRY_MIRROR` (none; a mirror of Docker Hub such as `mirror.gcr.io`), `LABFORK_STATE` (`~/.local/state/labfork`).

## Save a lab
A lab lives its ttl and `labfork cleanup` then destroys it. `labfork lab save NAME [--days N]` (in Python `Service.lab_save`) hibernates
the lab and keeps it for N days, `LABFORK_MAX_SAVED_DAYS` at most: its memory goes to the storage pool, it takes no memory and no CPU, and
`cleanup` leaves it alone until the days are over and destroys it after. `labfork lab resume NAME [--ttl MINUTES]` (`Service.lab_resume`)
wakes it, proves it, and gives it a normal ttl from that moment.

- A learner may save a cluster that is broken, by the exercise or by their own hand. `lab save` asks the cluster's health first
  (15 s at most) and records the answer. A cluster that was healthy must be healthy again after the wake, as for `lab wake`; one that
  was not comes back as it was, and only has to answer a command on every node.

- A saved lab does not count in `LABFORK_MAX_LABS`; at most `LABFORK_MAX_SAVED_LABS` are saved at a time, and 0 turns saving off.
- A resume is admitted like a new lab: number of labs and memory are checked first, and a refusal leaves the lab saved.
- A saved lab cannot be saved again (that would get around the days) and is not woken by `lab wake`; a lab that is only hibernated
  keeps its own ttl. A saved lab that does not pass its proof after the wake is `failed` and goes with the next `cleanup`.
- The journal records it as `saved_until` and `saved_healthy` in the lab's record, and only while the lab is saved. A journal written
  by an older LabFork is read as it is; an older LabFork cannot read the record of a saved lab, so resume or destroy saved labs
  before going back to one.
- **Proved on the in-memory provider only.** Not yet run on Virtax: whether a cluster that slept for days wakes healthy (leases and
  certificates have clocks of their own), and whether a lab saved under one Virtax version wakes under the next
  ([docs/risks.md](docs/risks.md)).

## What is and is not promised
- **Consistency:** K3s is frozen on every node and disks are flushed, then each node is captured. This is a coordinated capture of a
  quiet cluster. It is **not** a distributed atomic snapshot.
- **Start:** machines resume from memory, and K3s goes on where it was. Inside every lab the nodes have the same fixed addresses, on a
  network of their own ([ADR-003](docs/adr/003-fixed-inner-address.md)).
- **Isolation** is Virtax's network, tested on every fork and reset against a positive control: other labs, the template source, the
  control API, cloud metadata and the internet must be out of reach.
- **Not for hostile tenants yet:** labs of one template share K3s's certificate authority and token. Only the network keeps them apart.
- The default template has one server node with embedded SQLite. No ingress, no service load balancer.

## More than two nodes: templates, add-ons, exercises
A template can have three servers with etcd, and add-ons that every fork then has running: Argo CD, Headlamp (a web
UI), KWOK (simulated nodes), Ollama with a small model. An exercise puts a fault into a lab and a validator says
whether it is solved; `labfork exercise test` proves the validator in a new lab. On the cloud machine a fork of five
nodes (three servers, two agents) was ready in 5.0 s, one run. [docs/templates.md](docs/templates.md) has the formats,
what was tested and what was not.

A template is not only K3s. `distribution:` in a manifest picks kubeadm (the kind project's node image, one or three
control planes), k0s, or MicroShift, which has the OpenShift API in one node. On the cloud machine their forks were
ready in 12 to 17 s (kubeadm, three nodes), 9.4 s (kubeadm, three control planes), 6.5 s (k0s, three nodes) and
15.5 s (MicroShift), one or two runs each. A fork, a reset and the health check are the same code for all of them.

## What was proved, and where
[docs/test-matrix.md](docs/test-matrix.md) lists every requirement and test with its evidence. Unit tests use a fake provider and
prove only LabFork's own logic. The real run is `scripts/integration.sh`, with steps made to fail and the process killed on
purpose. Every check passed on Virtax 0.1.22 (`docs/evidence/boxd-x86/virtax-0.1.22`, 71 of 71, a cloud machine with nested KVM, x86-64). Before
that it passed on two hosts: an emulated arm64 host with Virtax 0.1.20 (`docs/evidence/integration-5`, 67 of 67), and a
cloud machine with nested KVM, x86-64, with Virtax 0.1.21 (`docs/evidence/boxd-x86/class`, 71 of 71 with the default
settings; `direct-peers`, 67 of 67 with the paused copy). **Neither is bare metal**, so no timing here is a benchmark of Virtax.

The [demo video](https://github.com/lucab85/labfork/releases/download/v0.1.0/labfork-demo-v7.mp4) (2 min 58 s, narrated by the author, with
subtitles; the [one before](https://github.com/lucab85/labfork/releases/download/v0.1.0/labfork-demo-v6.mp4) has the same pictures with a synthetic voice and the figures of 28 December) shows a real run of `scripts/record_story.sh` on that cloud machine with Virtax 0.1.21, then an exercise checked
before and after its fix, a class of simulated students on a machine with 4 vCPUs and 16 GiB, and OKD. The
[version before it](https://github.com/lucab85/labfork/releases/download/v0.1.0/labfork-demo-v4.mp4) shows the other clusters and the
integration checks on 0.1.22; the [third one](https://github.com/lucab85/labfork/releases/download/v0.1.0/labfork-demo-v3.mp4) also explains where the seconds go; the
[first video](https://github.com/lucab85/labfork/releases/download/v0.1.0/labfork-demo.mp4) (100 s, no sound) showed the 65 s version on the emulated host.

## In use

Since 27 December 2026 LabFork runs the browser labs of a course site: 62 exercises in 56 lessons, on one cloud machine with 4 vCPUs
and 16 GiB (nested KVM, Virtax 0.1.29, LabFork 0.3.0). All 62 exercises pass there, each checked before and after its solution. Classes
of simulated learners spread over ten different exercises, each learner with a cluster of their own and 60 to 120 s between commands,
two runs of each size (31 December 2026): 20 learners, no error; 25 learners, no error, with the last labs ready after four to five
minutes; 30 learners, three and four without a lab, because the memory held 26 or 27 labs. The site promises 20. `lab save` is part
of LabFork 0.3.0, but the site has not switched it on for its learners. That machine is not bare metal, so these figures say nothing
about Virtax on its own.

## What it costs today
Ten rounds on a boxd cloud machine (8 vCPU, x86-64, nested KVM, Virtax 0.1.21), none failed
([raw data](docs/evidence/boxd-x86/early-probes/bench.csv)); seconds until proved healthy and isolated:

| | n | median | min | max |
| - | - | - | - | - |
| Build the same cluster from nothing | 1 | 36.7 | 36.7 | 36.7 |
| Fork | 10 | 3.5 | 3.5 | 3.5 |
| Reset (a fork beside the old lab, then the swap) | 10 | 4.1 | 4.0 | 4.2 |

**There a fork takes a tenth of the time of a new build.** Of a fork's 3.5 s, the machines run after 0.3, K3s answers from every node
after 1.1, and the new pod has proved the workload after 2.4. The isolation test runs beside all that, from the moment the nodes are
released: a denied path is a connection that gets no answer within 3 s, so about 3.5 s is the floor. Bare metal was not measured, so
nothing is claimed about it.

**Ten labs side by side** (20 nodes, forked one after the other on the same machine,
[raw data](docs/evidence/boxd-x86/early-probes/ten-labs/scale.txt)): each fork took 3.9 to 4.2 s by the wall clock, a reset with ten labs
running 5.3 s, and the host's available memory fell by about 2 GiB for all ten, because machines made from one point share its memory.
All ten passed `labfork verify`, with 24 isolation probes each. The first try found a defect: from the third lab on, a fork took 6.9 s,
because the probes shared 8 threads ([before the fix](docs/evidence/boxd-x86/early-probes/ten-labs/before-the-fix.txt)).

**A class at once** (`labfork lab fork c1 c2 ...`, [measurements](docs/evidence/boxd-x86/class/README.md)): 5 labs were ready in 8.5 s
instead of about 20, and 10 in 22 to 30 s instead of about 40. With 20 labs on those 8 vCPU nothing was gained: waking a K3s node
costs CPU time, and the host was the limit. Of 30 labs, Virtax refused the machines of 10 for lack of room; LabFork removed those
and the other 20 were ready and verified.

How it got there, medians of ten:

| | Host | Fork | Reset | Why |
| - | - | - | - | - |
| [First version](docs/evidence/bench-arm64-tcg.csv) | emulated | 157 | 255 | K3s started again in every fork |
| [Fixed inner address](docs/evidence/bench-arm64-tcg-fixed-address.csv) ([ADR-003](docs/adr/003-fixed-inner-address.md)) | emulated | 65 | 73 | K3s goes on; isolation probes run in parallel |
| [API asked directly](docs/evidence/bench-arm64-tcg-fast-health.csv) ([ADR-004](docs/adr/004-ask-the-api-directly.md)) | emulated | 34 | 46 | no `kubectl` started for each question |
| [The same on a faster host](docs/evidence/boxd-x86/dns/bench-cold.csv) | nested KVM | 7.1 | 4.8 | each took 4 s or 7 s, nothing between |
| [Nodes told where their peers are](docs/evidence/boxd-x86/direct-peers/bench.csv) ([ADR-005](docs/adr/005-tell-the-nodes-where-their-peers-are.md)) | nested KVM | 4.3 | 5.0 | no DNS lookup right after a restore |
| [Isolation probed from the release on](docs/evidence/boxd-x86/early-probes/bench.csv) | nested KVM | 3.5 | 4.1 | the 3 s of a denial run beside the health checks |

The emulated host (arm64 by QEMU TCG on a Mac) is many times slower than any real one: compare rows only within a host.

More: [architecture](docs/architecture.md), [runbook](docs/runbook.md), [risks](docs/risks.md), [experiments](docs/experiments.md),
[bugs met](BUGS.md), [dependencies and their licences](docs/dependencies.md).

## New work and AI
Everything here was made during the hackathon, with Claude Code: design, code, tests and documents. The owner set the
requirements and decides what is published. Virtax, K3s, Alpine and BusyBox are other people's work, used unmodified.

## Licence
[MIT](LICENSE). Virtax, K3s and the images keep their own licences.
