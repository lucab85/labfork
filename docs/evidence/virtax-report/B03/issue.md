**Release:** `virtax-install` 0.1.20 (`29f5383`) on macOS 27.3 (Apple silicon), installing one node from `init --example single-node`.

When the host's entry in the ssh configuration uses `ControlMaster` and a master connection is already open, `virtax-install up` fails as it opens its tunnel to the control node. ssh reports no error: its exit status is 0.

### To reproduce

In `~/.ssh/config`, for the host that `cluster.toml` names:

```text
Host virtax-one
  ControlMaster auto
  ControlPath ~/.ssh/%C.sock
  ControlPersist yes
```

```bash
ssh virtax-one true                 # leaves a master connection open
./virtax-install up cluster.toml
```

My entry was the one Lima writes for its VMs, which has these three settings with a path of its own.

**Expected:** `up` goes on.

**Actual:** the checks over SSH pass, and then:

```text
ERROR virtax_install: ssh tunnel to lima-labfork-host (10.255.255.251:7400) exited early (exit status: 0):
```

On a new host this comes after the control node is installed and before the worker is added, so the cluster is left half made. Running `up` again fails in the same place.

### Cause

[`Tunnel::open`](https://github.com/boxd-sh/virtax/blob/v0.1.20/installer/src/ssh.rs#L174) runs `ssh -N -L …` and takes the end of that process for a failure. With a master open, ssh hands the forward to the master and exits with 0 at once. The installer gives a `ControlPath` of its own to its other ssh calls ([`ssh.rs`](https://github.com/boxd-sh/virtax/blob/v0.1.20/installer/src/ssh.rs#L20)), but the tunnel's arguments have none, so it uses the one in the user's configuration.

### What cured it here

The same `up` on the same host, with an `ssh` wrapper first in `PATH`, master open each time:

| ssh is called with | `up` succeeded |
|---|---|
| the user's configuration | 0 of 3 |
| `-o ControlMaster=no -o ControlPath=none` added | 3 of 3 |

Those two options in the tunnel's arguments should do the same. I have not built the installer with that change.

I found this while testing my hackathon entry, and worked on it with Claude Code. Every output above is from my runs.
