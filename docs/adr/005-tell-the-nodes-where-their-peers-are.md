# ADR-005: Tell the nodes where their peers are

**Status:** proposed, 25 December 2026.

## Context
On the first host with real speed (a boxd cloud machine, nested KVM) a fork took 4.1 s or 7.1 s, and nothing between. Timing every step
showed one call waiting 3 s in six forks of eight: the question whether the agent's kubelet answers.

After a restore each node asked Virtax's DNS where the other nodes are now, to point the lab's inner network (ADR-003) at them. Right
after a restore the first answer is often empty. The agent then waited and asked again, and K3s on it went on about 3 s after the server.

## Decision
- LabFork knows the addresses of a lab's machines as soon as they run. When it lets a lab go on it writes them to `/run/labfork/peers` on
  each node, in the same command that ends the hold. The supervisor (`templates/node-boot.sh`) reads that file and asks DNS only without it.
- A node that is held and not told yet does not look anything up.
- The file is deleted when a node is held for a capture, so a point never carries addresses.

## Consequences
- Medians of ten on that host: fork 7.0 s to 4.3 s (4.2 to 4.4), reset 7.8 s to 5.0 s. 67 of 67 integration checks passed
  (`evidence/boxd-x86/direct-peers`). That run kept the template in memory (ADR-006), which was the default until the next commit.
- Of a fork's 4.3 s, K3s answers from every node after 1.3 s and the new pod proves the workload after 2.7 s. The rest is waiting for
  the isolation probes: a denied path is a connection that gets no answer within 3 s.
- Templates captured before this change still work: their supervisor asks DNS, as before.
