# Other Kubernetes distributions in a Virtax machine, by hand

These were the first step. kubeadm, k0s and MicroShift are templates of the engine now (`distribution:` in a manifest,
`docs/templates.md`). The scripts stay as the shortest way to try one more distribution. They ask one question about another distribution, outside the engine: does a
node of it run in a Virtax machine, and is a copy started from a point healthy on another address? `try.py` makes a
machine from an image, runs an install script and a check in it, turns the internet off, captures a point, starts a
copy on a second network, and runs the check in the copy. It removes what it made and prints one JSON line per step.

```sh
uv run python experiments/distros/try.py kubeadm mirror.gcr.io/kindest/node:v1.37.0 4 4096 \
  "$(grep -v '^#' experiments/distros/boot-kind-node.sh)" \
  experiments/distros/kubeadm-install.sh experiments/distros/kubeadm-check.sh
```

Results on 26 December 2026 (8 vCPU host, nested KVM, Virtax 0.1.21, x86-64, one node each):

| Distribution | Image, boot | Result |
|---|---|---|
| kubeadm, Kubernetes v1.37.0, containerd 2.3.4 | `kindest/node:v1.37.0`, `boot-kind-node.sh` | Worked on the tenth try, one run: installed in 75 s, node Ready, kindnet, a Deployment rolled out; copy on another address healthy 5.5 s after its start (`docs/evidence/boxd-x86/templates/distro-kubeadm.log`) |
| MicroShift, OKD build 5.0, CRI-O | `ghcr.io/microshift-io/microshift`, `boot-systemd.sh` | Worked, one run: OpenShift DNS, router and service-ca running; copy healthy after 16 s. TopoLVM, its storage add-on, has no volume group and does not start |
| k0s v1.37.4 | Alpine, `boot-sleep.sh` | Did not work in six runs: `k0s controller --single` starts its components and shuts down after about a minute with "context canceled". Cause: k0s writes the kubelet's first kubeconfig under `/run/user/0`, which does not exist without an init system. With `mkdir -p /run/user/0`: installed in 45.5 s, copy healthy after 6.2 s (`docs/evidence/boxd-x86/distributions/distro-k0s.log`) |

What made each one work:

- **A fixed address.** As in the K3s templates, the API server and the kubelet use an address on an interface `lab0`
  that the script makes (`172.31.255.1`), not the machine's own address, which a copy does not keep.
- **systemd.** Virtax runs the machine command beside its own init, so systemd needs its own PID namespace
  (`unshare --pid --fork --mount-proc`). A command that Virtax then runs in the machine is outside that namespace:
  `systemctl` answers "Transport endpoint is not connected". The scripts enter the namespaces first (`nsenter -t PID -m -p`).
- **kind's node image.** Its kubelet unit refuses to start while the top cgroup has processes. In a machine the top
  cgroup is the real one, with Virtax's init and kernel threads in it. A cgroup namespace rooted in a child cgroup
  gives the image what it has in a container. The process that enters the child cgroup must be PID 1 of the new PID
  namespace, or its parent stays in that cgroup and the unit still refuses.

The engine's drivers (`src/labfork/kubeadm.py`, `src/labfork/k0s.py`) do the same with more nodes, and add the hold
for a capture: the cgroup that holds the distribution's processes is frozen.
