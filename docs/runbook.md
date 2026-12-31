# Runbook

| You see | Do |
| - | - |
| `failed: all is busy` | Another labfork process works. Wait. The lock goes when that process ends, however it ends |
| `refused: … MiB in use` | `labfork lab list`, then destroy, or raise `LABFORK_MAX_MEMORY_MIB` if the host has room. A reset needs room for one more lab |
| a command was interrupted | Nothing, or `labfork cleanup`: the next command undoes it |
| `reset failed, generation N stays` | The old lab is untouched. The report in `$LABFORK_STATE/reports` has the end of each node's K3s log |
| forks of an old template never become healthy | It was captured before ADR-004: `labfork template create` and `capture` again |
| machines take seconds to start from a point | Storage is slow. `LABFORK_KEEP_WARM=1` keeps the template in the host's memory (ADR-006); after a restart of the host, `labfork template warm k3s-two-node` |
| a paused machine that belongs to no lab | It keeps the template in memory. Without `LABFORK_KEEP_WARM=1`, `labfork cleanup` removes it |
| a disk from the image never gets ready, or `429 Too Many Requests` while a template is built | Docker Hub limits or does not answer the host's address. `LABFORK_REGISTRY_MIRROR=mirror.gcr.io`: the images are pinned by digest, so they are the same |
| `lab status` says not healthy | `why` names the first check that failed. `labfork lab exec NAME -- tail -50 /var/log/k3s.log` |
| a lab is `deleting` and stays so | `labfork cleanup` tries again and names what will not go |
| the state directory is lost | `labfork cleanup --strays` lists everything labelled `owner=labfork`; with `--yes` it removes it, whoever's it is |
| everything must go | `labfork cleanup --all --yes` |
| slow host | `LABFORK_SLOW=3` stretches every deadline. Ready checks do not get weaker |

Expired labs, and saved labs whose days are over, go when `labfork cleanup` runs. Put it in cron or a timer: LabFork has no daemon.

## Break it on purpose
`LABFORK_FAULT=fail:STEP` makes a step fail, `LABFORK_FAULT=crash:STEP` ends the process there without any cleanup. Steps:
`capture.<node>`, `capture.publish`, `copy.<node>-boot`, `warm.<node>`, `machines`, `fork.verify`, `reset.verify`, `reset.verified`, `reset.swapped`, `destroy`.

## Hosts that were used
- 1 GB x86-64 cloud VM: `scripts/small-host/`. Enough for `doctor`, not for K3s.
- Emulated arm64 on an Apple silicon Mac: `scripts/emulated-host/`. Runs everything, slowly.
- boxd cloud machine, 8 vCPU, x86-64, nested KVM: `scripts/boxd-host/`. Runs everything; Virtax is up in three minutes.
- `hostfix/`: kernel workarounds for a host nested in Apple's hypervisor, and the memory guard for the 1 GB host.
