# Bug log

Every defect met while building LabFork: ours, Virtax's and the platform's. An entry is closed
only by a real run, never by a mock. "Reported" means the owner approved and sent it.

| ID | Where | Summary | Status |
| - | - | - | - |
| B01 | Virtax 0.1.20 on nested arm64 (Apple M4) | No machine starts: `KVM_RUN` fails with `ENOSYS` | Worked around; reported as [virtax #2030](https://github.com/boxd-sh/virtax/issues/2030), confirmed there and fixed for 0.1.21 |
| B02 | Apple Hypervisor, macOS 27.3 | Starting a machine from a point kills the whole outer VM | **Open.** Avoided with an emulated host, where forks from memory work. Apple's; noted in a [comment on virtax #2030](https://github.com/boxd-sh/virtax/issues/2030) |
| B03 | virtax-install 0.1.20 | `up` fails when the ssh configuration has a ControlMaster open | Worked around; reported as [virtax #2032](https://github.com/boxd-sh/virtax/issues/2032), confirmed there and fixed for 0.1.21 |
| B04 | Virtax 0.1.20 | A crash-looping machine shows no reason | Reported as [virtax #2031](https://github.com/boxd-sh/virtax/issues/2031), confirmed there; the main part is fixed for 0.1.21 |
| B05 | LabFork node boot | K3s was the machine's main command, so its exit ended the machine and hid the log | Fixed with a supervisor loop; seen working through K3s exits in forks (`probe-k3s-arm64-memory.json`) |
| B06 | Nested arm64 on Apple M4 | Guest memory is up to about 1,400 times slower until it has been walked | **Open.** Partly avoided; cause below the worker suspected, not proven; noted in a [comment on virtax #2030](https://github.com/boxd-sh/virtax/issues/2030) |
| B07 | K3s v1.37.4 with new node addresses | K3s ends itself, the agent with exit code 0, until the new addresses are known | Expected behaviour; handled by restarting after any exit (ADR-002) |
| B08 | Virtax 0.1.20 on a 1 GB x86-64 VM (Oracle E2.1.Micro) | Install succeeds, then the whole host stops answering with no machine running | Memory pressure, confirmed by the journals; avoided by not using such hosts. Reported as [virtax #2043](https://github.com/boxd-sh/virtax/issues/2043); a memory check and documented minimum are planned |
| B09 | Oracle kernel 7.0.0-1020 on a 1 GB VM | Kexec HandOver keeps 490 of 952 MiB from kernel allocations; Virtax stalls or is killed with hundreds of MiB "available" | Fixed on the host with `kho=off`. Not a Virtax bug |
| B10 | K3s v1.37.4 in a fork | The network policy controller ends K3s for ever, because no interface has the node's old address | Fixed by a fixed address inside each lab (ADR-003); before that with `--disable-network-policy`. K3s behaviour |
| B13 | Virtax 0.1.20, guest kernel 6.18.66 | `CONFIG_NFT_LOG` is not set: with nft iptables K3s accepts a NetworkPolicy and never enforces it | Worked around with `iptables-legacy`; reported as [virtax #2076](https://github.com/boxd-sh/virtax/issues/2076) |
| B11 | LabFork, check pods | `wget`'s retries on stderr came back with `kubectl logs` and changed the baseline checksum | Fixed: stderr is dropped |
| B12 | LabFork, template create | Egress was taken away before K3s had pulled its own images: CoreDNS never started | Fixed: K3s's deployments must be available first, then egress goes, then the baseline is proved again offline |

| B23 | Virtax 0.1.21, `efi` machines | A machine started from a point has its network card twice, and loses about half of its new connections | Fixed in 0.1.22: seen with 0.1.21, gone with 0.1.22, same probe |
| B24 | Virtax 0.1.21 and 0.1.22, storage | The cleaner of a disk's log fails for ever on some segments, so a busy disk keeps far more of the pool than its data | **Open.** Reported as [virtax #2407](https://github.com/boxd-sh/virtax/issues/2407), confirmed there, fix announced for 0.1.23 |
| B42 | Virtax 0.1.25, storage | A pool on a sparse file keeps on the disk all that it has ever held | **Open.** Reported as [virtax #2814](https://github.com/boxd-sh/virtax/issues/2814) |

Raw evidence: `docs/evidence/virtax-report/`.

## B01: cache maintenance on read-only guest memory
- **Seen:** `vx machine create --wait` never returns; the worker restarts the VMM about every 6 s.
- **Cause (traced with KVM tracepoints):** the guest runs a `DC` instruction on the DAX-mapped `/virtax` image,
  a `KVM_MEM_READONLY` slot (`worker/vmm/src/vm/mod.rs`, `show_readonly`). The abort has ESR `0x92000147`
  (CM=1, WnR=1, no valid syndrome); KVM takes it for a refused write and `KVM_RUN` answers `-ENOSYS`.
- **Workaround:** `hostfix/labfork_kvm_cmo.c`, a kprobe that steps over the instruction. Development host only.
- **Proof:** without the module 0 of 3 machines started, with it 3 of 3 (`docs/evidence/virtax-report/B01/on-off.txt`).
- **Not known:** whether other arm64 hosts are affected. Only this one was tested.

## B02: Apple's virtual GIC traps when a point is resumed
- **Seen:** 2 of 2 memory-start forks ended the outer VM. Plain machines under load, captures and pause/resume did not.
- **Cause:** `com.apple.Virtualization.VirtualMachine` stops in `EmulatedVgic::write_end_of_interrupt_register`
  → `report_fixme_and_trap`: a case Apple has not implemented. Which interrupt state triggers it is not known.
- **Effect:** memory-start forks cannot be tested on this Mac. They need an x86-64 or bare-metal arm64 host.

## B03: installer tunnel and ssh multiplexing
- **Seen:** `ssh tunnel to … exited early (exit status: 0)`.
- **Cause:** with a control master, `ssh -N -L` hands the forward over and exits at once; the installer reads that as failure.
- **Workaround:** an ssh wrapper with `-o ControlMaster=no -o ControlPath=none`: 3 of 3 runs succeed, against 0 of 3 without.

## B04: crash reason not shown
- **Seen:** `vx machine get` has no `Waiting for` or failure line while the VMM crashes again and again.
- **Where the reason is:** `/run/virtax/vmm/*.log` on the worker.

## B05: K3s as the main command
- **Seen:** the first K3s probe lost its server after 175 s: "the machine is ending: it ended itself". Why K3s ended is
  not known, as its log went with the machine. Slow memory (B06) is the likely reason.
- **Fix:** `templates/node-boot.sh` starts K3s again and never ends itself.

## B06: slow guest memory
- **Seen:** `scripts/repro/nested_bench.c` computes as fast in a machine as on its worker (0.84 s and 0.92 s), but 2 million
  random reads over 256 MiB take 6 to 53 s instead of 0.016 s. After some passes they suddenly take 0.013 s.
- **Effect:** K3s did not finish unpacking itself within 180 s.
- **Known:** the worker sees few KVM exits meanwhile, so the time goes where Linux on the worker cannot see it.
- **Partly avoided:** walking the guest's memory first (`scripts/repro/warm.c`, about 41 s for 800 MiB) with the balloon
  detached. K3s then unpacks in 26 s, but slow spells still come back.
- **With it, K3s still fails:** the API server was not ready after 900 s (`docs/evidence/probe-k3s-disk-FAILED.json`; its message
  says 180 s, a mistake in the script, since corrected).
- **Consequence:** no timing from this host may be used as a benchmark.

## B08: a 1 GB host stops answering
- **Seen (2026-12-24):** the installer ended with every node healthy and 241 MiB available. The next ssh command gave no
  answer, and the CI runners on the host went offline until a forced reboot about 40 minutes later. No LabFork machine
  had been created: `doctor` never got to its first check.
- **Cause (journals):** memory pressure. It starts 17 s after the ingress node and never ends: 30 warnings, no OOM kill
  (`docs/evidence/virtax-report/B08/journal.txt`). The ingress service alone peaked at 261 MiB.
- **Not enough:** 1.9 GB zram, no spare VMM, `OOMScoreAdjust=900` on the Virtax services, and our own guard that should
  stop Virtax below 45 MiB available. The guard never acted; why is not known.
- **Cleaned up:** Virtax removed; packages and firewall rules equal to the baseline, runners online.
- **Later:** without an ingress node, with the CI runners stopped and with B09 fixed, the same VM runs `labfork doctor`.
- **Rule:** on 1 GB, no ingress node and nothing else running; the guard (`hostfix/labfork_guard.c`) always on.

## B09: Kexec HandOver takes half of a 1 GB host
- **Seen (2026-12-25, UTC evening of the 24th):** memory pressure near 80 to 90 % with 420 to 440 MiB available, with one small
  machine or none. The worker was then killed 6 times in a row by the OOM killer while 173 MiB were free.
- **Cause:** the kernel's OOM report says `free_cma:162732kB` of `free:173444kB`. `CONFIG_KEXEC_HANDOVER_ENABLE_DEFAULT=y`
  reserves scratch areas (246 + 244 MiB, `/sys/kernel/debug/kho/out/scratch_len`). Only movable pages may use them, so
  the eBPF verifier and maps cannot.
- **Fix:** `kho=off` on the kernel command line. Afterwards 2 of 2 full doctor runs passed, with no OOM kill.
- **Not the cause of B08:** that was on kernel 6.17, which does not turn it on by default.
- **Also needed there:** Oracle's image ends the FORWARD chain with REJECT, so machines have no egress until 10.64.0.0/10
  is let through (`doctor-x86-oracle-micro-memory-0-no-egress.json`).

## B10: K3s ends for ever in a fork
- **Seen (2026-12-25):** the fork's server logs `unable to initialize network policy controller: error getting node subnet: failed to
  find interface with specified node ip` and ends, about every 40 s, never healthy (`probe-k3s-arm64-memory-1-FAILED.json`).
- **Cause:** the controller looks for the interface that has the node's address *as recorded in the cluster*. A fork has a new one, and
  K3s ends before it records it.
- **Fix:** `--disable-network-policy`. With it, 3 of 3 forks of the next run became healthy.
- **Since ADR-003** the controller runs: the recorded address is always there.

## B13: a NetworkPolicy is accepted and not enforced
- **Seen (2026-12-25):** with the controller running again, a policy that denies all ingress left the pod reachable. The agent's log:
  `full sync of network policies failed … RULE_APPEND failed (No such file or directory)`.
- **Cause:** nft iptables turns `-j NFLOG` into an nft log expression, and the guest kernel has `# CONFIG_NFT_LOG is not set`.
- **Workaround:** Alpine's `iptables-legacy` first in K3s's PATH. Then: reachable before the policy, refused with it, reachable after.
- **First test was worthless:** its pod could not start on either side, so "denied" meant nothing. The control before the policy showed it.

## B14: a full storage pool makes machines wait without a word
- **Seen (2026-12-26):** after four templates on a 64 GiB pool, a fork hung for 40 min. The worker's journal: `no segment granted … the
  pool has 434 segments free and keeps 512 for what is new` (`docs/evidence/boxd-x86/templates/pool-full-worker.log`).
- **Cause:** Virtax keeps half of the pool for new disks; a disk that exists gets no segment and its machine waits. Nothing in the API says so.
- **Status:** boxd-sh/virtax#2210, confirmed by the maintainers: the next release keeps a quarter of a pool, not half, and says the
  figures in the machine's `waiting`. LabFork reads `cluster.pool()` and refuses a build or a fork without room (B19).

## B15: a node's disk fills and the kubelet evicts every pod
- **Seen (2026-12-26):** `k3s-ai` with Ollama and Open WebUI. Pods could not reach each other (timeouts), then `web` of the demo was gone.
  Events: `The node was low on resource: ephemeral-storage`, `NodeHasDiskPressure`; the kubelet had also deleted images.
- **Cause:** a boot disk made from an image is 10 GiB; the two images do not fit. Our fault, not Virtax's: the size was never asked for.
- **Fix:** `disk_gib` on a node (the provider grows the disk; the guest's file system grows at its first boot). Built and forked after it.

## B16: a system pod of K3s that moves to another node cannot start
- **Seen (2026-12-26):** after `kubectl rollout restart deployment/coredns` in a lab the new pod stayed in ImagePullBackOff.
- **Cause:** only the node that first ran CoreDNS had its image, and a lab has no internet.
- **Fix:** a build pulls the images of every `kube-system` pod on every node. The exercise that found it passed after it.

## B17: an add-on's checks passed and its page did not work
- **Seen (2026-12-26):** Open WebUI answered `/health` and reached Ollama, but a chat in the page gave "does not support tools".
- **Cause:** Open WebUI sends its built-in tools with every chat; `smollm2:135m` takes none. Found only by opening the page in a browser.
- **Fix:** the add-on pulls `qwen2.5:0.5b` and has a check that sends a chat with a tool.

## B18: one build of `k3s-kwok` in three stopped at 49 of 50 simulated pods
- **Seen (2026-12-26):** `kwok: fifty simulated pods run: got '49'` after 300 s. The builds before and after it passed.
- **Cause:** KWOK's, not Virtax's. Pods that are made while the KWOK controller starts stay Pending until its next pass. Provoked in a
  lab (delete the controller's pod, scale `fleet` to 50 at once): in round 4 of 12, 0 of 50 pods ran after 90 s, and all 50 four
  minutes later. Without the restart, 20 rounds of scaling had 50 pods after 1 to 2 s each. A build applied the fleet with the controller.
- **Fix:** the add-on applies the fleet after the controller is available and the ten nodes are Ready. **Status:** fixed; three builds
  in a row are in `docs/evidence/boxd-x86/distributions/kwok-builds.txt`.

## B19: after the pool filled, LabFork refused every command, the one that frees room included
- **Seen (2026-12-26):** four templates, eight points. A fork hung; its machine could not be stopped (`Conflict: the machine cannot do
  this in the phase it is in`), so `lab destroy` failed. Every later command first tried to finish that delete and failed with it:
  `template delete` too. The points had to be removed with the SDK.
- **Cause:** ours. The reconcile step raised on a lab that it could not delete yet. And nothing checked the pool before a build.
- **Fix:** such a lab stays `deleting` and blocks nothing; a build or a fork is refused when the pool has no room for it; a stop
  that times out says the machine's `waiting`.

## B20: k0s stops after a minute with "context canceled"
- **Seen (2026-12-26):** six runs of `k0s controller --single` on Alpine in a machine.
- **Cause:** k0s writes the kubelet's first kubeconfig under `/run/user/0`; without an init system the folder is not there. Not
  Virtax's fault. **Fix:** the boot script makes it (`templates/node-boot-k0s.sh`).

## B21: MicroShift's forks waited for pods that never start
- **Seen (2026-12-26):** TopoLVM's pods crash-loop in the OKD build: no volume group. `storage.driver: none` did not stop them.
- **Fix:** the driver moves TopoLVM's manifests away before the first start. Build 195 s (was 522), fork 15.5 s (was 29.2).

## B22: Istio ambient takes no pod into the mesh (Virtax's guest kernel)
- **Seen (2026-12-26):** Istio 1.32.1 in ambient mode on a kubeadm template, Virtax 0.1.21, guest kernel 6.18.66. The charts install,
  ztunnel and the CNI agent run, the namespace has its label, and no pod is captured: traffic stays plain.
- **Cause:** Virtax's. The guest kernel has no IPv6 policy routing and no conntrack zones. Proof, in a machine:
  `ip -6 rule add fwmark 1 lookup 100` gives "Rule family not supported"; `iptables -t raw -A PREROUTING -j CT --zone 1` gives
  "Operation not supported", with the legacy and with the nft back end. Istio's CNI agent needs both for its default rules.
- **Workaround:** install the `cni` chart with `--set ambient.ipv6=false --set ambient.dnsCapture=false`. With them the pods are in
  the mesh: ztunnel's log shows the caller's identity, and an AuthorizationPolicy refuses a pod with another identity. Cilium 1.20.5 with Hubble needs no workaround.
- **Status:** reported as https://github.com/boxd-sh/virtax/issues/2371 and confirmed. By the maintainers' answer 0.1.22 has the IPv6
  policy routing (no `ambient.ipv6=false` from there on), and conntrack zones follow in the release after it.
- **Run on 0.1.22 (2026-12-26):** without `ambient.ipv6=false`, with `ambient.dnsCapture=false` kept, the pods are in the mesh and the
  same policy check passes. One run.

## B23: a copy of an `efi` machine has its network card twice
- **Seen (2026-12-26):** OKD on one `efi` machine, Virtax 0.1.21. The copy was healthy for a moment, then its API came and went.
- **Cause:** Virtax's. The copy's kernel showed two cards with one address and 16 queues; what arrived on the second was lost.
- **Proof:** a small `efi` machine, 64 new connections: the original lost 0, its copy lost 31. On 0.1.22 the copy has one card, 8 queues, and lost 0.
- **Not proved:** that this alone made the OKD copy ill. That copy also ran on the wrong disk (our experiment's fault: a copy of the
  machine's live disk, not of the point's frozen one; 0.1.22 refuses it). The small probe did not depend on the disk's content.
- **Status:** fixed in 0.1.22. LabFork's templates start a kernel directly, not through `efi`, and never showed it.

## B24: the cleaner of a disk's log fails on the same segments for ever
- **Seen (2026-12-26):** OKD's disk. The storage journal repeats `cleaning a segment` with an error, 22,969 times in one run on 0.1.22. The disk
  held 51.6 GiB of a 64 GiB pool for about 25 GB of data; below the pool's reserve its writes stopped.
- **Cause:** Virtax's. A run that is not whole 4096-byte blocks is asked of the pool as it is, and the pool takes only whole blocks.
- **Workaround:** a larger pool. With the machine stopped, a restart of `virtax-storage` brought the disk down to 35.6 GiB.
- **Status:** virtax #2407, confirmed by the maintainers; the fix is announced for 0.1.23.

## B25: MicroShift restarted itself in every fork
- **Seen (2026-12-27):** a fork of `microshift` took 14.4 s (median of 5, Virtax 0.1.22), 11.5 s of it until Kubernetes was ready, against about 1 s in a K3s lab.
- **Cause:** MicroShift ends itself when the wall clock jumps more than 10 s (its `pkg/sysconfwatch`), and systemd starts it again. A
  machine started from a point always sees such a jump. It looks every 5 s, so a check could also have passed just before the restart.
- **Proof:** the node's journal: "realtime clock change detected, time drifted 86 seconds, restarting MicroShift"
  (`docs/evidence/boxd-x86/microshift-0.1.22/restart-journal.txt`).
- **Fix:** a drop-in for its unit, `SystemCallFilter=~timerfd_settime:0`: the call that arms the watch does nothing and says it went well.
  Fork 3.5 s, reset 4.0 s (median of 10 each), a hibernated lab awake and healthy in 4.0 s (once), no restart.
- **Not tried:** a point older than MicroShift's certificates. It renews them when it starts, and it no longer starts again in a fork.

## B26: a copy of an OpenShift node is slow for its first minutes
- **Seen (2026-12-27):** Red Hat OpenShift 5.0.6 on one `efi` machine (16 GiB, 8 vCPU), Virtax 0.1.22. The first copy's API answered after
  107 s, the second's after 144 s; a host with no idle processor, the guest's load 73.
- **Cause:** Virtax's, for a part. The first write to a page that the copy has only read so far copies that one 4 KiB page, and for
  that takes it out of every processor's map: 28% of all processor time in a profile of 12 s, and more in waiting for the same lock.
  Before that, about 28 s go by until the machine runs, while the host reads its memory from the pool.
- **Not proved:** how much of it is nested KVM (one profile, not bare metal) and how much the host's lack of memory.
- **Status:** reported as https://github.com/boxd-sh/virtax/issues/2412.
- **Workaround (2026-12-27):** the pods are held before the capture and let go in order (`experiments/openshift/hold.sh`): API 3-9 s
  after the machine runs, against 36-37 s without. It does not cure the lack of memory (B27). LabFork's K3s templates do not need it.

## B27: a copy of a large machine is killed when the host runs out of memory
- **Seen (2026-12-27):** a 16 GiB OpenShift copy alone on a 32 GiB host, Virtax 0.1.22: killed 237 s after the fork.
- **Cause:** Virtax's. A fork holds every layer of the point and a copy of each page it writes; the check for room counts its size once.
- **Workaround:** `put_away` in the worker's configuration: no copy was killed after that, but those with 2 and 3 layers did not
  become healthy. Take the point from a machine that has just started from disk (one layer: healthy twice), on a larger host.
- **Status:** reported as https://github.com/boxd-sh/virtax/issues/2413.

## B28: LabFork refused a lab while the host had room
- **Seen (2026-12-27):** a lab was refused for lack of memory right after another one had ended, with 13 GiB available on the host.
- **Cause:** `free_memory_mib` reads the worker's `memory_in_use`, and Virtax brings that figure up to date about every 10 s (0.1.22).
- **Proof:** `docs/evidence/boxd-x86/memory-figure.txt`, both figures once a second: a lab ends at 34 s, the kernel has 28,634 MiB
  available at 39 s, Virtax still says 13,010 and says 28,636 at 42 s.
- **Workaround:** a service on the host itself can answer from `/proc/meminfo` instead (a subclass of `VirtaxProvider`).
- **Status:** fixed: before it refuses, LabFork waits up to 12 s for the next figure (issue #2).

## B29: LabFork asks for the room of a whole template for every lab
- **Seen (2026-12-27):** the check for room wants the template's full memory free for each new lab, also when labs of that template run.
- **Cause:** copies of one point share the pages that they have not written. Only the first lab brings the template into memory.
- **Proof:** `docs/evidence/boxd-x86/memory-per-lab.txt`: the first lab of a template took 3.1 to 8.8 GiB of the host, each further
  one 0.2 to 1.2 GiB at its start (Virtax 0.1.22, 32 GiB, eight templates).
- **Workaround:** a service that knows its labs can count this itself. It must also count what labs write later.
- **Status:** fixed: a further copy counts with 30% of its template, about twice what was measured at the start (issue #3).

## B30: after the host slept, Virtax has "no worker" for about 1.5 s
- **Seen (2026-12-27, Virtax 0.1.22):** the first fork after a wake fails with "no worker has room for the machine", with 28 GiB free.
- **Cause:** the wall clock jumps, and the control node counts its worker as dead until the next heartbeat.
- **Proof:** `docs/evidence/boxd-x86/after-wake.txt`: `health='dead'`, `NoRoom(why=None, lacks=())`; a machine is created after 1.58 s.
- **Status:** reported, boxd-sh/virtax#2416. LabFork waits up to 15 s for a worker (issue #4).

## B31: labs were started that Virtax had to refuse
- **Seen (2026-12-27):** 20 labs of 5 GiB asked at once on a host of 32 GiB. 12 ran, the others failed with "no worker has room for
  the machine" while 12 GiB were available.
- **Cause:** Virtax keeps the sizes of all machines below `overcommit` (2.0) times the worker's memory, used or not. LabFork looked at
  free memory only. The refusal carries no reason: boxd-sh/virtax#2423.
- **Status:** fixed: LabFork compares with that limit before it makes anything, and passes on `why` and `lacks` (issue #5).

## B32: a template build kept every lab from starting
- **Seen (2026-12-27, 8 vCPU, Virtax 0.1.23):** three labs asked for while another template was being built were ready after 52 s, not
  10 to 20. The other way round, `template capture` failed at once with "all is busy" because a copy was being made.
- **Cause:** a build held the one lock of all changes for its whole run (80 to 160 s), and nobody waits for that lock.
- **Status:** fixed: a build holds it only until its machines run, and then a lock of its own, which the reconciliation respects. A command
  waits up to 60 s for another process (issue #7).

## B33: each new lab was slower than the one before
- **Seen (2026-12-27, 8 vCPU, Virtax 0.1.23):** with 3 labs there a copy of a one-node template took 7 s, with 30 it took 25 to 30 s.
- **Cause:** a new lab was probed against every other lab, both ways. Each probe is a command in a machine, and a denial is a timeout. For a
  class of 100 that is 10,000 probes, also from labs that were asleep and could not answer.
- **Status:** fixed: `LABFORK_ISOLATION_NEIGHBOURS=2` probes two others, chosen at random among those that run. The default is still all, and
  `labfork verify` always probes all.

## B34: copies of a copy got their address 10 s late after an upgrade of Virtax
- **Seen (2026-12-27, Virtax 0.1.23, upgraded from 0.1.22):** an "exercise that is ready" had its cluster and its workload after 2.4 s, and was
  finished after 16 s, with any number of copies at the same time. LabFork's positive control could not reach the lab's own address.
- **Cause:** Virtax. In a copy of a point from an older release init is replaced after a few seconds, and the new init does not know its
  network interface. Whatever is captured from that machine then keeps the source's address for 10 s. Points of 0.1.22: 3 of 3 late (10.4 s);
  points of 0.1.23: 6 of 6 in time (0.2 to 0.6 s). Reported: https://github.com/boxd-sh/virtax/issues/2454
- **Status:** worked around: a template is made from a lab only if the lab's own template was captured with this same Virtax. After an upgrade,
  make the templates again.

## B35: the proof of a copy cost more than the copy
- **Seen (2026-12-27, 8 vCPU, Virtax 0.1.23):** eight copies at the same moment took 24.8 s and 24 CPU seconds each; the host's CPUs were full.
- **Cause:** every copy started a pod of its own to prove that its nodes still can, and that pod costs as much as the cluster's waking up.
- **Status:** an option: with `LABFORK_NEW_POD_CHECK=0` the same question goes through the cluster's DNS and the Service, but from the node.
  Eight copies: 15.5 s, 15 CPU seconds each. The default is still a new pod, and `labfork verify` always starts one. What the option
  gives up: a node that answers but can no longer start pods is not found when the copy is made.
- **Also seen:** more copies at the same moment are slower for all. Copies of one one-node template, paused when ready: 2 at once 31 a minute
  and 10.2 CPU seconds each, 3: 43 and 9.5, 4: 36 and 12.7, 6: 24 and 19.3, 8: 22 and 20.6, 12: 13 and 35.9. On 8 CPUs use
  `LABFORK_FORK_WIDTH=3`. Why a copy costs four times the CPU beside eleven others is not known.

## B36: one copy that did not come up kept all others waiting
- **Seen (2026-12-27, 8 vCPU, 32 GiB, Virtax 0.1.23):** in a class of 100 no lab started any more after the 47th. One copy's Kubernetes
  did not answer for 8 minutes, and the next copies wait until those before them are done.
- **Cause:** a copy had as long as its template says for a cluster that starts from nothing, here 900 s. The machine itself was slow
  because of the host's settings: `put_away` with `keep = "20GiB"` moved memory in use to the disk and back (1,300 reads and 3,100 writes a
  second, 66 of 94 virtual CPUs waiting) while 8.5 GiB of the host were free. And with less than 20 GiB free on the host's own disk,
  Virtax lets the machines' disks wait.
- **Status:** an option: `LABFORK_COPY_READY_SECONDS=60`. The default is still the template's time.

## B37: a lab at rest was not at rest
- **Seen (2026-12-27, 4 vCPU, 16 GiB, Virtax 0.1.24):** a one-node lab that nobody uses costs the host 17 % of a CPU. Fifteen of them take
  2.5 of its 4 CPUs.
- **Cause:** wake-ups, not work: about 2,700 context switches a second, and each is an exit to the host. Three things add to it. The nodes had
  2 virtual CPUs where 1 is enough. `node-boot.sh` looked at its state twice a second and started a process each time. And KVM spins up to
  0.2 ms after each time a virtual CPU goes to sleep (`halt_poll_ns`).
- **Status:** the loop looks every 2 s when nothing is held, without a new process. One virtual CPU instead of 2, copies of one one-node
  template, 5 each: 6.5 CPU seconds a copy instead of 11.6, the same 4.1 s until it is ready, and 12.8 % instead of 16.8 % at rest.
  `halt_poll_ns=0` on the host: 8.0 % instead of 10.2 % (labs settled for 90 s, 8 rounds in turns; the rounds spread from 6 to 15 %). Measured again on
  28 December on 1 vCPU, 24 pairs: 1.4 points less with an error of 1.3, less in 13 of 24. So no effect is proved.
  Leaving out leader election and the cloud controller of K3s changed nothing measurable.
  Memory: with `GOGC=50` for K3s a copy had written 289 MiB after 5 minutes, not 378 (3 copies each, side by side; 300, 300, 268 against
  430, 401, 302). `GOGC=25` gave 268 and `GOGC=300` more than the default. KSM cannot help: a machine's memory is a shared mapping of
  `/dev/virtax-memory`, and KSM merges only anonymous pages.

## B38: with `put_away` and a small `keep` no copy started
- **Seen (2026-12-27, Virtax 0.1.23 and 0.1.24):** on a host of 4 GiB with `keep = "1GiB"` every copy of a 2 GiB machine waited until its
  deadline, without an error.
- **Cause:** Virtax: the memory of a point must fit under `keep`. Reported and confirmed: https://github.com/boxd-sh/virtax/issues/2512
- **Status:** worked around: `keep` is larger than the largest machine of any template.

## B39: a new lab waited for as long as another one slept
- **Seen (2026-12-28, 4 vCPU, Virtax 0.1.24):** the host was nearly idle and a copy took 62.8 s instead of 4. In classes of 20 some copies took
  57 to 128 s. First blamed on the host's neighbours, whose CPU steal was high at that moment.
- **Cause:** ours. To prove the isolation a new lab asks others to try to reach it, chosen among those that run. If one of them is paused
  while it is asked, its command stands still with it. The command's own timeout does not help: Virtax counts it inside, and the machine stands
  still. The copy was finished 0.1 s after the other lab was resumed. Reproduced alone: `inside.exec` with a timeout of 5 s on a machine
  paused for 40 s answered after 42.1 s.
- **Status:** fixed: another lab has 8 s to answer, by the host's clock, and is then "not tested". The new lab's own probes, the ones
  that count, are waited for as before.

## B40: a template carried a gigabyte that no lab used
- **Seen (2026-12-28, Virtax 0.1.24):** the first copy of a one-node K3s template took 2,245 to 2,299 MiB of the host, though its programs use 420.
- **Cause:** ours. The point holds the machine's whole memory, and 1,460 of its 1,970 MiB were files that the kernel had kept after the
  installation. A copy shares them, but the host must hold them.
- **Proof:** five copies one after another, `docs/evidence/boxd-x86/slim-template.txt`: 1,265 MiB for the first instead of 2,245, about 300
  for each further one in both, ready in 3.9 to 4.3 s instead of 4.2 to 7.6, 69 CPU seconds for all instead of 81 to 87.
- **What did not work:** to drop the files after the freeze gave the same gigabyte back, but then each copy read the programs again for
  itself: 90 MiB and 1.5 s more for each lab. To wait only 5 s gave 430 MiB back: the guest kernel reports free memory in parts, every 2 s.
- **Status:** fixed: the files are dropped before the last proof of the baseline, so what the proof reads is there for all labs, and the
  capture begins 20 s after the drop at the earliest. Templates must be made again to gain from it.

## B41: a young copy refused some connections to a Service that was up
- **Seen (2026-12-28, 1 vCPU, Virtax 0.1.24 and 0.1.25):** an exercise that restarts a Deployment under load and allows no lost request failed in
  two of three runs, with 2 of about 950 requests refused or without an answer. In fresh copies 3 to 5 of 16,300 connections to a NodePort were
  refused; in a copy that was six minutes old none of 36,847.
- **Cause:** ours, not Virtax's. While a template is made, a check asks the NodePort once a second until it answers. Before the Service has an
  endpoint, kube-proxy rejects the connection, and Linux keeps an entry for it, without NAT, for 120 s (`SYN_SENT [UNREPLIED]`). The capture came
  sooner and took the entries along. In a copy, a connection from the same source port met the old entry, was not sent on to the pod, and
  the node itself refused it. A slow host has more of these entries: five on 1 vCPU, one on 4 vCPUs.
- **Proof:** `docs/evidence/boxd-x86/inherited-connections.txt`: from the five inherited ports all connections were refused, from three others none;
  after the entries were deleted, all five worked. A packet capture showed both lost connections of one run on two of the five ports.
- **Not explained:** one run lost its two requests to a timeout of 5 s, not to a refusal.
- **Status:** fixed: the entries without an answer are deleted before the capture. A fresh copy then had none, none of 32,446 connections was
  refused, and the exercise passed in eight of eight fresh copies, with no timeout either. Templates must be made again to gain from it.

## B42: a pool on a sparse file never gets smaller
- **Seen (2026-12-28, Virtax 0.1.25):** 68.1 GiB in use in a pool whose file takes 122.2 GiB of the disk; on a second host 31.4 and 38.2 GiB.
- **Cause:** Virtax's, read in its source and not traced: a segment given back is let go of below only when the pool is a bucket.
- **Workaround:** build the pool again on an empty disk. **Status:** open, https://github.com/boxd-sh/virtax/issues/2814

Two requests came from work that LabFork does itself today: to leave the guest's clean page cache out of a point (B40,
https://github.com/boxd-sh/virtax/issues/2815), and a time limit for the SDK's waits (https://github.com/boxd-sh/virtax/issues/2816).

## B43: Virtax's figure for memory in use can be off by 1 GiB
- **Seen (2026-12-28, Virtax 0.1.25, 1 vCPU, 4 GiB):** Virtax counted 1,260 MiB free, the kernel 460. It stayed so until the machine ended.
- **Cause:** Virtax's, read in its source: the figure is recorded again only when it moves by more than 1 GiB. LabFork's check for room reads it.
- **Workaround:** on the host itself read `/proc/meminfo`, as for B28. **Status:** open, https://github.com/boxd-sh/virtax/issues/2823

## B44: a smaller size is recorded for a machine that did not get smaller
- **Seen (2026-12-28, Virtax 0.1.25):** a machine made without `most` was asked to go from 1,280 to 256 MiB. Its record said 256, the worker's
  `memory_given` went down by 1,024 MiB, and the guest still had 1,213 MiB after 87 s. With `most` given, the record stayed at 1,280.
- **Effect:** a host can count memory as free that a guest still holds. LabFork never shrinks a running machine.
- **Status:** open, https://github.com/boxd-sh/virtax/issues/2869

## B45: a copy of a point cannot grow beyond what its source machine could
- **Seen (2026-12-28, Virtax 0.1.25):** `machine.resize` of a copy answered "more than the machine can be grown to". The limit (`most`) is set
  when the first machine is made, defaults to its size, and cannot be given with `FromPoint` or raised later.
- **Workaround:** the manifest fields `memory_most_mib` and `cpus_most` set the limit on the first machine; a template with `based_on` keeps
  them. A base made without them must be made again. **Status:** open, https://github.com/boxd-sh/virtax/issues/2870

## B46: an exercise that removes cluster DNS cannot have a ready template
- **Seen (2026-12-28):** `labfork exercise ready dns` fails: the health check of a template needs DNS, which the fault takes away.
- **Fix (2026-12-29):** an exercise says `breaks_workload: true` (DNS) or `breaks_nodes: true` (no CNI: nodes NotReady), and the health of
  its ready template and of the copies leaves those questions out. Proved on Virtax 0.1.26: `dns` is ready in 5.5 s (22 s before)
  and `cni` in 7.0 s (52 s), and both pass through the gateway. **Status:** fixed, https://github.com/lucab85/labfork/issues/20

## B47: three agents with half the memory never became Ready
- **Seen (2026-12-28, Virtax 0.1.25, 4 vCPUs):** a kubeadm template with 2,048 MiB for the server and 1,024 MiB for each agent waited 900 s
  for the agents and failed. With 3,072 and 1,536 MiB it was ready in 372 s.
- **Cause:** not traced. **Status:** the larger size is the smallest proved one.

## B48: after an upgrade of Virtax, most labs from older templates fail at their first command
- **Seen (2026-12-29, Virtax 0.1.25 to 0.1.26, one host):** 4 of 6 labs started from points taken on 0.1.25 failed with `the machine's
  worker, or init in the machine, does not answer`. Before the upgrade the same points gave 62 of 62.
- **Cause:** a machine from an older point changes its init's library as it starts, and the first call after the change is cut
  (confirmed by the maintainers, fix in the release after 0.1.26).
- **Fix:** the provider makes one call that may be lost after every start and wake (`_answers`), up to three tries. Not yet proved on a
  host with old points: every template was made again on 0.1.26 first (65 minutes), after which no start failed.
  **Status:** https://github.com/boxd-sh/virtax/issues/2962

## B49: templates that no exercise uses stayed in the pool, and a ready template had no record of the exercise it was made for

- **Seen:** 29 December 2026, production host: after ten exercises moved to a merged template, the two old templates held 4.6 GiB
  until each was deleted by hand; `template prune` removes old versions only. And the program in front of LabFork could tell an
  outdated ready template only by file dates, which a new copy of the same files changes (all ready templates counted as old).
- **Fix:** `labfork template prune --unused` also removes templates that no exercise names and none of theirs is made of
  (refused when the exercises directory is empty); a ready template's manifest holds `exercise_digest`, of the exercise's file
  names and content (`exercises.digest`). Proved with the fake provider only (unit tests).
  **Status:** https://github.com/lucab85/labfork/issues/23

## B50: the README named Virtax 0.1.25 while the SDK pin was 0.1.27, and 0.1.27 refuses a host without `nf_conntrack_netlink`

- **Seen:** 30 December 2026. Virtax 0.1.27 did not install on a boxd machine with kernel `6.18.0-boxd6`: `virtax-install up`
  refused in preflight, before it changed anything, because the kernel is built without `CONFIG_NF_CT_NETLINK`. With kernel
  `6.18.0-boxd7` it installed. The README still said that the SDK is pinned to 0.1.25.
- **Fix:** the README names 0.1.27 and the requirement. Proved through a lab service on a boxd machine with 0.1.27 and this
  commit's SDK: 0 templates failed, 62 of 62 exercises in one pass. The integration checks of this repository (`labfork verify`)
  were **not** run on 0.1.27.
  **Status:** https://github.com/boxd-sh/virtax/issues/3104 (closed: boxd's kernel has the driver), https://github.com/lucab85/labfork/issues/26

## B51: `labfork verify` was refused when another process removed a lab while it ran

- **Seen:** 1 January 2027, on the lab service host after its in-place upgrade to Virtax 0.1.30. `labfork verify --wait 90`
  ended with `refused: no lab 'sb25d6b83ec5e'` (exit code 2). The gateway had removed that lab between the moment
  `verify` read the list of labs and the moment it asked for the lab's state.
- **Fix:** a lab that no longer exists when `verify` asks for it is left out of the result; a refusal for a lab that
  still exists is raised as before. Unit test
  `test_verify_leaves_out_a_lab_that_another_process_removed_after_the_list_was_read`. **Not** proved by a real run yet.
  **Status:** https://github.com/lucab85/labfork/issues/34
