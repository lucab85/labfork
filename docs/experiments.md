# Experiment log
One entry per technical question: what was uncertain, what was tried, what came out. Failures stay in.

| # | Date | Uncertainty | Experiment | Outcome |
| - | - | - | - | - |
| E1 | 2026-12-24 | Can Virtax run on arm64 nested on Apple silicon? | Install 0.1.20, trace KVM | Only with a kernel workaround (B01, virtax #2030) |
| E2 | 2026-12-24 | Can a point be resumed there? | `labfork doctor` | No: Apple's hypervisor stops, 2 of 2 (B02) |
| E3 | 2026-12-24 | Is disk start enough to fork and isolate? | `labfork doctor --start disk` | Yes, for single machines |
| E4 | 2026-12-24 | Can K3s run in `oci` machines there? | `scripts/probe_k3s.py`, 3 runs | Not ready after 900 s; guest memory too slow (B06) |
| E5 | 2026-12-24 | Do equal DNS names stay apart in forked labs? | `scripts/probe_dns.py` | Yes |
| E6 | 2026-12-24 | Does K3s survive new addresses without an overlay? | `scripts/probe_k3s_readdress.sh`, 5 runs | Yes, if restarted after every exit. Runs 1 to 4 failed: state not copied, a clash with the run before, no restart, no restart after exit code 0 |
| E7 | 2026-12-24 | Can a 1 GB x86-64 cloud VM with zram run Virtax and one memory fork of 128 MiB machines? | Install 0.1.20 on an Oracle E2.1.Micro, then `labfork doctor --memory 128` | Installs; the host then stops answering before any machine is made (B08). Memory fork on x86-64 still untested |
| E8 | 2026-12-25 | Why does a 1 GB host stall with 400 MiB available, and can it run memory forks at all? | No ingress node, per-second sampling, the kernel's OOM report, `kho=off`, `labfork doctor --memory 128` | Yes: full `go` 2 of 2, forks from memory in 1.1 to 1.9 s. Two wrong guesses on the way: 2 MiB pages in the host module, and the machines' own weight (B09). K3s not tried there |
| E9 | 2026-12-25 | Can this Mac run memory forks without Apple's hypervisor? | The same Virtax host under QEMU's emulation (`scripts/emulated-host`), `labfork doctor` | Yes: `go`, 1 of 1. Neither B01 nor B02 occurs. Slow, so never for timings |
| E10 | 2026-12-25 | Does a two-node K3s cluster, captured and forked from memory, become healthy on new addresses? | Probe script, 2 runs on the emulated host | Run 1: no, for ever (B10). Run 2, without the network policy controller: yes, 3 of 3 forks; B kept its change while A was broken and replaced |
| E11 | 2026-12-25 | Does the whole product hold on real Virtax, also when steps fail or the process is killed? | `scripts/integration.sh`, 2 runs through GitHub Actions on the emulated host | Run 1: 41 of 42, the 42nd check expected a wrong number. Run 2, with scenarios and three nodes: 63 of 63 |
| E12 | 2026-12-25 | Why does K3s end once in every fork? | Read the logs of both nodes in a fork | kube-proxy exits when its node's address changes. Handled by the supervisor; avoiding it needs a fixed address inside the lab (ADR-002) |
| E13 | 2026-12-25 | Is a fork faster than building the cluster again? | `labfork bench`, 10 rounds, 3 cold builds, emulated host | Barely: 157 s against 202 s (medians), and a reset takes 255 s. Disks and machines are ready in seconds; K3s starting twice takes the rest. Next: a fixed address inside the lab, and a host with real speed |
| E14 | 2026-12-25 | Can K3s go on after a fork without starting again? | A VXLAN with fixed addresses between the nodes, K3s frozen for the capture (ADR-003), emulated host | Yes, at the first try: same process, no exit |
| E15 | 2026-12-25 | Does NetworkPolicy work in a fork then? | A deny-all policy, with a control before and after | Not at first: the guest kernel lacks an option (B13, virtax #2076). With `iptables-legacy`: yes |
| E16 | 2026-12-25 | Does the fixed address hold in the whole product, and what does it save? | `scripts/integration.sh` through GitHub Actions, then `labfork bench`, 10 rounds, 3 cold builds, emulated host, nothing else running | 66 of 66. Medians: fork 65 s, reset 73 s, cold build 230 s; 0 failures. Two runs before it do not count: an automatic update of the test host stopped the tests after 13 checks, and the benchmark then ran beside the labs they had left |
