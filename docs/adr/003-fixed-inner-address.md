# ADR-003: A fixed address inside each lab

**Status:** accepted, 25 December 2026. Replaces the part of ADR-002 in which K3s takes new addresses and starts again.

## Context
Virtax gives every fork new addresses. K3s knows a node by its address, so in a fork it had to start again, twice on each node. That took
most of a fork's 157 s on the emulated host, and it kept the network policy controller from working at all (B10).

## Decision
The nodes of a lab talk over `lab0`, a VXLAN on eth0. On it every node has the same address in every lab: the server 172.31.255.1, the
agents from .2. K3s, flannel and all certificates use only that address. After a fork, `templates/node-boot.sh` looks up where the other
nodes are now by their Virtax DNS names and points `lab0` there.

A capture **freezes** K3s (`SIGSTOP`) on every node instead of stopping it, and a fork lets it go on (`SIGCONT`): same process, same
memory, same addresses. The consistency contract is unchanged. With the server frozen nothing writes to the cluster, but this is still a
coordinated capture of a quiet cluster, not a distributed atomic snapshot.

## Result
On the emulated host, medians of ten: a fork went from 157 s to 65 s and a reset from 255 s to 73 s, while a new build took 202 s and 230 s. The
isolation checks were made parallel in the same change, so not all of it is the address. 66 of 66 integration checks passed
(`evidence/integration-3`), a NetworkPolicy in a fork among them.

## Consequences
- Labs have equal addresses inside. They stay apart because each `lab0` runs in its lab's own Virtax network; the isolation checks go
  against the outer addresses, on which K3s listens too.
- An address no longer shows that a node is alive after a fork. Health asked that each node's lease was renewed since the check began; since ADR-004 it asks each kubelet.
- WireGuard was the other candidate. Nobody else is on a lab's network, so its encryption would guard nothing, and its keys would be copied
  into every fork.
- VXLAN takes 50 bytes of the MTU, and flannel's own VXLAN inside it another 50.
