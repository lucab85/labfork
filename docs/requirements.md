# Requirements and evidence

"Real" means run on a Virtax cluster. Unit tests use a fake provider and never count as evidence for a requirement.

| ID | Requirement | State | Evidence |
| - | - | - | - |
| FR-01 | Preflight and capability probe | Built. Disk start passes; memory start blocked by B02 | `docs/evidence/doctor-*.json` |
| FR-02 | Declarative topology | Schema, pinning and budget checks built; provisioning not built | unit tests |
| FR-03 | Baseline | Probe failed on this host: K3s never became ready (B06) | `docs/evidence/probe-k3s-disk-FAILED.json` |
| FR-04 | Coordinated capture | Written in the probe, never reached | |
| FR-05 | Isolated fork | Single machines pass in disk mode; a K3s fork was not reached | doctor |
| FR-06 | Controlled access | Not built | |
| FR-07 | Reset | Not built | |
| FR-08 | Journal, reconciliation, cleanup | Cleanup by label built; journal not built | doctor, unit tests |
| FR-09 | Health and evidence | JSON report for the doctor only | doctor |
| FR-10 | Safety and budget | Budget refusal and no egress by default; caps and TTL not built | unit tests, doctor |
| FR-11 | CLI | `doctor`, `validate`, `cleanup` | |
