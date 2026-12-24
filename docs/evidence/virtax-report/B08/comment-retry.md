A correction and an update: I did try again on the same VM after all, and it now works.

What changed:

- **No `[[ingress]]` node.** Control and worker alone left about 200 to 280 MiB available.
- **The host's other services were stopped.**
- **`kho=off` on the kernel command line.** The reboot had moved the host from kernel 6.17 to 7.0.0-1020-oracle, which has `CONFIG_KEXEC_HANDOVER_ENABLE_DEFAULT=y`. Kexec HandOver then reserves scratch areas, here 490 of 952 MiB, that only movable pages may use. The worker was OOM-killed 6 times in a row while loading its eBPF programs, with `free:173444kB` but `free_cma:162732kB` in the kernel's report. `MemAvailable` does not show this.

With all three, making machines of 128 MiB, capturing a point and starting two machines from it in memory passed in 2 of 2 runs.

The Kexec HandOver part is not what I first reported here: that was on 6.17, which does not turn it on by default. It is also not a fault in Virtax. It may still be worth knowing for a memory check in the preflight, since a small host on such a kernel has far less for eBPF than `MemTotal` or `MemAvailable` says.

The request stays the same: a check or a documented minimum for the host's memory.
