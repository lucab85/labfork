# Architecture

| Part | Does | Knows nothing of |
| - | - | - |
| `domain/` | manifest, records, states, limits | Virtax, K3s |
| `orchestrator/service.py` | templates, forks, resets, reconcile | the SDK, `kubectl` |
| `provider/base.py` | the contract: networks, disks, machines, points | who implements it |
| `provider/virtax_sdk.py` | the only file that imports `virtax` | labs |
| `guest.py`, `k3s.py` | what a healthy cluster is, how to hold and break one | points, disks |
| `store/journal.py` | SQLite journal, locks, idempotency keys | the provider |
| `provider/fake.py` | in-memory provider and guest for unit tests; `real` is False | |

## A fork
```mermaid
sequenceDiagram
  participant S as service
  participant J as journal
  participant V as Virtax
  participant K as K3s in the lab
  S->>J: lab PROVISIONING, intent for each resource
  S->>V: network, copy of each frozen disk
  S->>V: one machine per point, no egress, DNS names server and agent
  V-->>K: memory resumes with K3s held
  S->>K: release
  K->>K: supervisor points lab0 at the new addresses, K3s goes on
  S->>K: API ready, exact nodes Ready and heard from again, new pod reads the workload by name
  S->>K: checksum equals the template's, isolation holds
  S->>J: READY, with its nodes
```

## A reset
Generation n+1 is provisioned and proved exactly like a fork, beside generation n. One transaction then makes it the active one, and
generation n is removed. Any failure before the transaction removes n+1 and leaves n as it was.

## States
```mermaid
stateDiagram-v2
  [*] --> provisioning
  provisioning --> verifying
  verifying --> ready
  provisioning --> failed
  verifying --> failed
  ready --> resetting
  resetting --> ready
  ready --> hibernated
  hibernated --> verifying
  ready --> deleting
  failed --> resetting
  failed --> provisioning
  failed --> deleting
  deleting --> deleted
```

A saved lab (`lab save`) is `hibernated` with `saved_until` set: `cleanup` reads that time and not `expires_at`. `lab resume` takes it
through `verifying` to `ready` and sets `saved_until` back to 0; it asks for health only if the lab was healthy when it was saved
(`saved_healthy`). Only a hibernated lab counts as saved, so one that failed to wake
never lives for days.

## After a crash
Every operation that changes something takes one lock, held by the operating system, and first reconciles:

| Found | Done |
| - | - |
| lab provisioning or verifying | failed; what it made is removed |
| lab resetting | ready again on its old generation |
| lab deleting | deleting is finished |
| template building | failed; its source is removed |
| template capturing | its points are removed, its source is released and prepared again |
| template ready, its paused copy incomplete | the rest of the copy is removed; forks work without it |
| any resource of this journal that no lab or template refers to | removed |

Resources are found by their labels at the provider (`owner`, `journal`, `for`, `generation`, `op`), not by memory of what was done. So a
machine that was made without an answer is found too, and one from another journal is never touched.
