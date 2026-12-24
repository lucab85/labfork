The host is back after a forced reboot, and I have read its journals. It was memory pressure. The kernel killed nothing.

Times are UTC, all on 24 Dec:

| | |
|---|---|
| 22:22:21 | the worker and storage services start |
| 22:23:29 | the ingress node starts |
| 22:23:46 | first `systemd-journald: Under memory pressure, flushing caches.` |
| 22:24:04 | the last ssh logins that got through |
| 22:24:15 | worker: `the control node did not take the usage in time` |
| 22:24:50 | ingress: `an apply took long, and held the network's lock as long`, with `took_us=27165436` (27 s) |
| 22:25:43 | the last line any Virtax service got into the journal |
| 23:02:32 | the last of 30 `Under memory pressure` lines, then the forced reboot |

- There is no `oom-kill` or `Out of memory` line in that time, although the Virtax services had `OOMScoreAdjust=900` from a drop-in of mine. The host kept swapping instead of ending something, for about 40 minutes.
- A script of mine that should stop Virtax below 45 MiB available never acted either. I don't know whether the threshold was not met or the script could not run.
- At the next boot, systemd gave `261.2M memory peak, 20.6M memory swap peak` for `virtax-ingress.service` alone, with no machines and no public ports in use. I stopped it within about a minute.

So 241 MiB available when `up` ended was not a settled state: the ingress node had only just started. I still have only this one host and one run.

A check of `MemTotal` in the preflight would have been enough here. I have removed Virtax from this host, so I can't try more on it.
