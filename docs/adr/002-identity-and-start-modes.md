# ADR-002: How the nodes of a fork find each other, and two ways to start a fork

**Status:** accepted for disk start; open for memory start until it runs on a supported host. Replaces the first draft,
which put WireGuard first.

## Context
Virtax gives every net device an address no other in the cluster has, so a fork never gets its source's address.
The Virtax team advises internal DNS for the addresses and a new network for each lab (Discord, 24 December 2026).

## Decision
1. **Every lab has its own Virtax network, and nodes find each other by Virtax DNS names** (`server`, `agent`), the same in
   every lab. K3s agents join `https://server:6443`, and the server's certificate carries that name.
2. **K3s is started again after a fork.** It takes up the new addresses by itself, if something restarts it whenever it ends.
3. **WireGuard is not in the first version.** It stays an option for memory start only, to be decided by measurement.

## Evidence
| Question | Answer | Where |
| - | - | - |
| Do forked labs with equal names resolve only their own nodes? | Yes: 6 of 6 lookups in 3 labs; A reaches neither other lab | real Virtax, disk start: `evidence/probe-dns-disk.json` |
| Does K3s take entirely new addresses, from copied state? | Yes, in 2 of 2 forks, about 90 s; data kept, A and B independent | Docker, not Virtax: `evidence/k3s-readdress-docker.txt` |
| Does a *running* K3s follow when its addresses change? | No: after 90 s it still showed the old ones. After a restart, healthy in 80 s | same |

K3s ends itself on the way: kube-proxy exits when its node's address changes, and an agent exits, with code 0, while the
server still has its old address. The agent needed 9 starts under Docker's growing delays, so the 90 s are not a forecast.

## What this means for memory start
A point brings back a running K3s with the old addresses. With DNS alone it must be restarted, which gives up much of what
resuming memory saves. WireGuard would keep the node addresses, so K3s might go on without a restart. That is not proven: only the
overlay itself has carried traffic between two machines. On a supported host, measure both and keep WireGuard only if it is
clearly faster.

## Start modes
| Mode | A fork starts from | Carries memory | On our arm64 host |
| - | - | - | - |
| `memory` | the point | yes | blocked by B02 |
| `disk` | copies of the point's frozen disks, booted | no: K3s starts again | the doctor passes |

A report always names its mode, and `disk` can never give a full `go`.

## Shared credentials
Labs of one template share K3s's certificate authority and token. A credential of lab A would be accepted by lab B if A could
reach B. The Virtax network prevents that. Rotating them per lab is needed before untrusted learners share a cluster.

## Consistency
Not a distributed atomic snapshot. K3s is stopped on every node, disks are flushed, then each node is captured. The baseline is
consistent because nothing writes during the capture, not because the captures are simultaneous.
