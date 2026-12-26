# Risks

| Risk | State |
| - | - |
| No bare-metal host | **Open.** Measured on an emulated host and on a cloud machine with nested KVM. Bare metal and more than one worker were not tried |
| Speed on bare metal is unknown | **Open.** On nested KVM a fork takes 4.3 s and a new build 38 s (README). Nothing is claimed for bare metal |
| The API answers without credentials on the server machine itself | **Accepted** (ADR-004): on 127.0.0.1 only, and a learner is administrator of the lab anyway |
| A paused copy of the template takes about 1.9 GB of host memory | Off unless asked for (ADR-006): made only if the host has room, one per template |
| Virtax is young, 0.1.x | SDK pinned to 0.1.22, one file uses it, `doctor` checks a cluster before use |
| Labs of a template share cluster credentials | **Open.** Contained by the network, tested on each fork. Rotate before untrusted learners share a host |
| A learner has root in the guest | They may break their own lab. Reset never trusts the broken one: it starts from the points |
| K3s minds being frozen and resumed | K3s version and checksum pinned; every fork is proved before it is ready |
| Reset needs memory for one more lab | Checked before anything is made |
| No daemon: an expired lab stays until `cleanup` runs | Documented in the runbook |
| Self-hosted CI runner | Only while the repository is private. **Remove the runner before publishing** |
| Point files hold K3s keys and the memory of the source | Points stay in the cluster. Never publish one |
