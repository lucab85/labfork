**Release:** 0.1.20 (`29f5383`), a single node (control, worker and ingress on one host), Ubuntu 24.04, kernel 6.17.0-1020-oracle, x86-64. The host is a small cloud VM: Oracle `VM.Standard.E2.1.Micro`, AMD EPYC 7551, 2 vCPUs, **954 MiB of memory**, 1.9 GB of zram swap plus a 2 GB swap file, `/dev/kvm` present.

`virtax-install up` accepts a host with 1 GB of memory and ends with every node healthy. Minutes later the host stopped answering, before I had made any machine.

This is far smaller than any host you describe, and I don't expect it to be useful for machines. The report is about the installer saying yes to it without a warning, on a host that had other work.

### What I did

The worker has `spare = 0`, and a file pool of 32 GiB. Everything else is as in the single-node example. `virtax-install up cluster.toml` ended with:

```text
  worker 'worker-0' is healthy and ready
  …
Virtax 0.1.20 is up!
```

`free -m` on the host just before, during and just after the install:

| | used | available | swap used |
|---|---|---|---|
| before (other services only) | 526 | 427 | about 220 |
| while the control node was installed | 510 | 443 | 246 |
| right after `up` ended | 712 | 241 | 343 |

The next thing I sent was `systemctl stop virtax-console; free -m` over ssh. It never answered. Since then (more than 30 minutes) TCP port 22 is accepted, but sshd sends no banner, and the host's other services are offline.

**Expected:** a refusal or a warning in the preflight when the host has too little memory, and a minimum in the docs.

**Actual:** no word about memory. I found no check of the host's memory in `installer/src`, and no minimum for a host in the docs.

### What I don't know

I have not read the host's logs yet, because it needs a reboot first. Memory exhaustion and thrashing is my guess, not something I have shown: 241 MiB were available when the install ended. I have seen this once, on one host. I will add the kernel's log and the services' journals here when I can read them.

For comparison, on another single node (arm64, 14 GiB, no machines) the services' cgroups held about 970 MiB, of which about 410 MiB was resident in the processes.

I found this while testing my hackathon entry, and worked on it with Claude Code. Every output above is from my runs.
