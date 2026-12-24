# ADR-002: Stable node identity on an overlay, and two ways to start a fork

**Status:** proposed. The overlay carries traffic between two real machines; a K3s fork over it has not been
reached yet.

## Identity
Virtax gives every net device an address no other in the cluster has, so a fork never gets its source's address, not
even on another network. K3s ties certificates, node objects and etcd or SQLite state to node addresses.

**Decision.** K3s knows only an address on a WireGuard interface inside the guest (`10.99.0.x`), the same in every lab.
After a fork, only the peers' outer endpoints are rewritten (`templates/node-join.sh`). Labs overlap in their inner
addresses and are kept apart by their Virtax networks.

**Cost, stated plainly.** Labs of one template share K3s's certificate authority, token and overlay keys. A credential of
lab A would be accepted by lab B if A could reach B. The Virtax network is what prevents that, and it is tested against a
positive control. Rotating them per lab is future work, and needed before untrusted learners share a cluster.

## Start modes
| Mode | A fork starts from | Carries memory | On our arm64 host |
| - | - | - | - |
| `memory` | the point | yes | blocked by B02 |
| `disk` | copies of the point's frozen disks, booted | no: K3s starts again and rejoins | the doctor passes |

Both use the same points, disks and networks. A report always names its mode, and `disk` can never give a full `go`.

## Consistency
Not a distributed atomic snapshot. K3s is stopped on every node, disks are flushed, then each node is captured. The
promise is a consistent baseline because nothing writes during the capture, not because the captures are simultaneous.
