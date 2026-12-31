# Requirements, tests and evidence
"Real" means run on a Virtax cluster. "Fake" means unit tests on an in-memory provider: they prove LabFork's own logic, never Virtax.
The real runs were made by `scripts/integration.sh`, `labfork demo` and `labfork bench` on an **emulated arm64 host** and on a **cloud machine with nested KVM** (x86-64): results count, timings are not those of bare metal.

## Requirements
| ID | Requirement | State | Tests |
| - | - | - | - |
| FR-01 | Preflight and capability probe | Built | T01 |
| FR-02 | Declarative topology, pinned, within budget | Built | T02, `test_manifest.py` |
| FR-03 | Baseline with checksum and provenance | Built | T03 |
| FR-04 | Coordinated capture, published together or not at all | Built | T03, T06 |
| FR-05 | Isolated fork | Built | T04 |
| FR-06 | Controlled access | Built as `lab exec` through the provider; no tunnel, no public API | T04, T11 |
| FR-07 | Reset with a proved replacement | Built | T05, T07 |
| FR-08 | Journal, idempotency keys, locks, reconcile, cleanup | Built | T08, T10 |
| FR-09 | Health and a JSON report per operation | Built | all real runs |
| FR-10 | Limits, TTL, no egress, dry run, teardown | Built. No daemon: expired labs go when `cleanup` runs | T09 |
| FR-11 | CLI and deliverables | CLI, docs, CI built. Video and publication are the owner's | T12 |
| FR-12 | Third node, concurrent provisioning | Template of three nodes built and run; concurrency not built (one operation at a time) | FR12 |
| FR-13 | Dashboard | Built: read-only, this computer only, from the journal | `test_dashboard.py` |
| FR-14 | Hibernate and wake | Built | FR14 |
| FR-15 | Fault scenarios | deployment, selector, dns, worker, data | T05, FR15 |
| FR-16 | Point retention | `template prune`; never a version that a lab uses | fake |
| FR-17 | Benchmark | `labfork bench`: raw CSV, cold build, fork, reset | BENCH |
| FR-18 | Guest hooks for quiesce and identity | Quiesce and new addresses built. Certificates and tokens are **not** renewed per lab | T03, T04 |
| FR-19 | Save a lab beyond its ttl and resume it | Built: `lab save`, `lab resume`, limits on days and number. Real run on 31 Dec 2026 (Virtax 0.1.29, boxd, through the CopyPasteLearn gateway): one-node K3s saved in 1.7 s and back in 5.5 s, three-node kubeadm saved in 3.8 s and back in 8.0 s, the learner's marker there both times; a saved lab came back after 15 minutes and a rebuild of its template. Not run: a lab asleep for a day or more, a Virtax upgrade with saved labs | `test_save.py` |

## Tests
| ID | What must hold | Fake | Real |
| - | - | - | - |
| T01 | Preflight: create, capture, fork from memory, isolate, remove | doctor on a fake never answers `go` | passed on emulated arm64 (`doctor.json`), and on x86-64 (`doctor-x86-oracle-micro-memory-1`, `-2`) |
| T02 | Two nodes Ready on their own addresses, new pods run on the agent | yes | passed |
| T03 | Baseline checksum, two points published | yes | passed |
| T04 | Fork isolation: B's change stays in B; A cannot reach B, the control API, metadata or the internet, but reaches its own API | yes | passed |
| T05 | Reset restores the checksum in a new generation, twice; B unchanged | all 5 scenarios | passed |
| T06 | Second capture fails: nothing published, source usable. Disk copy fails: no orphan | yes | passed |
| T07 | A failed reset keeps the old generation | 4 steps | passed at `reset.verified` |
| T08 | Process killed: the next command reconciles, no orphan, no double | 8 steps | passed in a fork and just after a reset's swap; also `kill -9` during a template build |
| T09 | Third lab refused, expired lab removed, budget refused | yes | passed; the budget refusal only on fakes |
| T10 | Destroy leaves nothing, twice; a template in use is kept | yes | passed |
| T11 | No credentials in the repository or logs; access scoped | redaction | `scripts/secret_scan.sh` over all commits, in CI; both real keys searched for by hand: 0 hits |
| T12 | Clean checkout, pinned dependencies | CI | GitHub checked the repository out on the host and ran everything there (run 51754673224) |
| FR12 | Three nodes | manifest only | passed: create, capture, fork, verify, destroy |
| FR14 | A hibernated lab wakes with the learner's work | yes | passed |
| FR19 | A saved lab outlives its ttl, goes when its days are over, resumes with the learner's work, is bounded in days and number | yes | passed 31 Dec 2026, Virtax 0.1.29 (short sleeps only) |
| FR15 | selector, dns, worker, data: seen as broken, restored by a reset | yes | passed (deployment is T05) |
| B10 | A NetworkPolicy is enforced in a fork: reachable before it, refused with it | no | passed |
| BENCH | Raw CSV and summary | yes | 10 rounds, 0 failures (`boxd-x86/direct-peers/bench.csv`); fork 4.3 s, reset 5.0 s, cold build 38 s, medians on nested KVM. On the emulated host: 34 s, 46 s, 189 s |

Real results are from `docs/evidence/boxd-x86/direct-peers/integration` (x86-64, Virtax 0.1.21) and `docs/evidence/integration-5` (arm64,
Virtax 0.1.20) unless another file is named: one run of `scripts/integration.sh` each, 67 of 67. Both kept the template in memory
(ADR-006), which adds one check; without it there are 66. `integration-4`, 66 of 66, was the version before ADR-005 and ADR-006.
`integration-3`, 66 of 66, was the version before ADR-004, run through GitHub Actions. `integration-2`, 63 of 63, was the same product before the fixed inner address (ADR-003). The first run, `integration-1`, had one failure in 42 checks: the script expected generation 1 after a reset that failed, but two
forks that were made to fail had already used 1 and 2. The product was right and the script was corrected.

The newest run is `docs/evidence/boxd-x86/virtax-0.1.22/integration`: 71 of 71 on Virtax 0.1.22, the default settings. The run before it is
`docs/evidence/boxd-x86/class/integration`: 71 of 71, with five checks for a class of three labs made side by side
(E28). Before that, `docs/evidence/boxd-x86/early-probes/integration`, 66 of 66 on x86-64 with Virtax 0.1.21, the default settings
(no paused copy), images through a registry mirror, and the isolation probes started at the release (E25, E26). Ten labs at once
were forked, reset and verified by hand, not by `scripts/integration.sh` (E27).

Not tested: more than one worker host, two `labfork` processes forking at the same time (the second is refused), bare metal, hostile guests.
