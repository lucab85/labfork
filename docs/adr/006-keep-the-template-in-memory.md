# ADR-006: Keep the newest template in memory, on hosts with slow storage

**Status:** accepted, 25 December 2026.

## Context
With ADR-004 a third of a fork's time went to starting its machines: 12 to 14 s on the emulated host. Virtax's storage log says why.
Each start from a point loads the point's memory again (1.1 GB for the server, 0.6 GB for the agent), unless a machine made from that point
exists already.

`vx point pin` did not change that: four forks of pinned points took 34 to 36 s, their machines 12.5 to 14.2 s.

## Decision
- After a capture LabFork starts one machine from each point and pauses it at once. Forks then find the memory loaded.
- This is not a lab kept ready to hand out. Nobody ever gets these machines, K3s stays frozen in them as it was captured, and
  every fork still makes its own machines, disks and network and is proved like before.
- Only the newest ready version of a template is kept so. A new capture drops the copy of the version before it.
- It is an optimization and never a condition: if the copy cannot be made, the capture still succeeds and forks are only slower.
  Half a copy is removed by the next command; `labfork template warm NAME` makes it again.
- It is off unless `LABFORK_KEEP_WARM=1`: on a host with fast storage it gains nothing (below).
- Apart from this, K3s now starts without two more parts that no lab uses: local-storage, and the Gateway API definitions, which it kept
  trying to apply without success after each fork.

## Consequences
- Emulated host, one lab at a time: fork 33 s to 21 s (five forks). With two labs running beside the fork, nothing: the host's CPU is
  the limit then (reset 80 to 93 s with the copy and without).
- boxd cloud machine: fork 7.0 s with the copy and 7.1 s without; machines run in 0.22 s either way. So it is not the default.
- The copy holds about 1.9 GB of host memory per template. A lab forked beside it took about 0.3 GB more instead of 1.9 GB (measured once).
- `LABFORK_MAX_MEMORY_MIB` does not count the copy. LabFork makes it only if the host has the template's full size free.
- The copy has a network of its own, without internet, like any lab. The isolation probes leave it out: a paused machine answers nobody,
  so a denial would prove nothing.
- A lab that needs the local-path storage class must bring it itself.
