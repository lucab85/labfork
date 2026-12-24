**Release:** 0.1.20 (`29f5383`), one node, Ubuntu 26.04.1, kernel 7.0.0-44-generic, arm64.

When the VMM of a machine that is starting crashes, the worker starts it again, and again, and nothing the API answers says so. The machine looks as if it is merely slow to start.

I met this with the crash in #2030, where no machine starts on my host. This issue is about what a user sees while that happens, whatever the crash is.

### What I saw

A machine whose VMM crashed about every 6 seconds, for over 30 seconds:

| Where I looked | What it says |
|---|---|
| `vx machine create --wait`, `vx machine wait` | wait on: over 5 minutes, until I worked around the crash |
| `vx machine get` | `Phase: stopped → running`, with no `Waiting for` line |
| `vx machine get --json` | no field for a reason |
| `vx machine logs` | `error: the machine cannot do this in the phase it is in` |
| `vx cluster events` | `machine-created`, and nothing after it |
| `journalctl -u virtax-worker` | `the machine runs`, then `a vmm is ended`, over and over; nothing about a crash |
| `/run/virtax/vmm/*.log` on the worker | `ERROR … the machine crashed … reason=cannot run a processor: Function not implemented (os error 38)` |

Only the last one has the reason. It takes root on the worker, and `/run` is emptied when the host restarts.

### To reproduce

I only have the crash of #2030 to show it with. With any machine whose VMM crashes as it starts:

```bash
vx cluster events &
M=$(vx machine create "$BOOT" --name t --net "eth0=$NET" --json -- sleep 999 | jq -r .id)
sleep 30; vx machine get "$M"
```

**Expected:** `vx machine get` says that the machine crashed as it started, why, and that it is tried again, as `Waiting for` does for other reasons.

**Actual:** only `stopped → running`.

### Why it matters

The SDKs read the same answer, so a program can't tell a crash loop from a slow start, and the Python SDK's `wait=True` has no time limit of its own. The reason is already in the VMM, at [`orders.rs`](https://github.com/boxd-sh/virtax/blob/v0.1.20/worker/vmm/src/orders.rs#L902).

I found this while testing my hackathon entry, and worked on it with Claude Code. Every output above is from my runs.
