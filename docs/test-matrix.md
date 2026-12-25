# Requirements, tests and evidence
"Real" means run on a Virtax cluster. "Fake" means unit tests on an in-memory provider: they prove LabFork's own logic, never Virtax.
The real runs were made by `scripts/integration.sh`, `labfork demo` and `labfork bench` on an **emulated arm64 host**: results count, timings do not.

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
| FR-12 | Third node, concurrent provisioning | Template of three nodes built; concurrency not built (one operation at a time) | THREE |
| FR-13 | Dashboard | Built: read-only, this computer only, from the journal | `test_dashboard.py` |
| FR-14 | Hibernate and wake | Built | FR14 |
| FR-15 | Fault scenarios | deployment, selector, dns, worker, data | SCENARIOS |
| FR-16 | Point retention | `template prune`; never a version that a lab uses | fake |
| FR-17 | Benchmark | `labfork bench`: raw CSV, cold build, fork, reset | BENCH |
| FR-18 | Guest hooks for quiesce and identity | Quiesce and new addresses built. Certificates and tokens are **not** renewed per lab | T03, T04 |

## Tests
| ID | What must hold | Fake | Real |
| - | - | - | - |
