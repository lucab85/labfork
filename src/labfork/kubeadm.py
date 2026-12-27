"""Distributions whose image boots systemd: kubeadm on the kind project's node image, and MicroShift (the OKD build).

Everything after the install is the K3s guest's code. The nodes get a `k3s` command that hands `kubectl`, `crictl` and `ctr` on,
because LabFork's checks, add-ons and exercises say "k3s kubectl", and busybox's wget and nc, which the checks use.
"""

from __future__ import annotations

import re
import secrets
import shlex
from pathlib import Path

from .domain.policy import registry_mirror
from .k3s import K3sGuest
from .provider.base import ProviderError

BOOT_SCRIPT = Path(__file__).parents[2] / "templates/node-boot-systemd.sh"
POD_SUBNET = "10.244.0.0/16"
SHIM = """#!/bin/sh
# This node does not run K3s. LabFork's checks, add-ons and exercises say "k3s kubectl": hand them on.
. /etc/labfork/node.env
cmd=${1:-}; [ $# -gt 0 ] && shift
case "$cmd" in
  kubectl) KUBECONFIG=${KUBECONFIG:-$ADMIN} exec kubectl "$@" ;;
  crictl) exec crictl "$@" ;;
  ctr) command -v ctr >/dev/null && exec ctr "$@"
       # CRI-O keeps images in containers-storage: the one thing add-ons ask of ctr is a second name for an image
       [ "$3 $4" = "images tag" ] && { [ "$5" = --force ] && shift; exec podman tag "$5" "$6"; }
       echo "no ctr on this node" >&2; exit 2 ;;
  *) echo "this node does not run K3s: no 'k3s $cmd' here" >&2; exit 2 ;;
esac
"""
INSIDE = "nsenter -t \"$(pgrep -x systemd | head -1)\" -m -p --"
"""A command that must reach systemd (systemctl, kubeadm) runs in its namespaces: Virtax starts commands outside them."""


class SystemdGuest(K3sGuest):
    entry = ""
    """A program that the image runs before systemd, if it has one."""
    admin = "/etc/kubernetes/admin.conf"
    log = "/var/log/labfork.log"

    def inside(self, node: str, script: str, deadline: float = 60) -> str:
        return self.sh(node, f"{INSIDE} sh -c {shlex.quote(script)}", deadline)

    def _mirror(self, node: str, mirror: str) -> None:
        """Tell the node's container runtime to pull docker.io's images from `mirror`. Runs before the runtime starts."""

    def _runtime_ready(self, node: str) -> str:
        return self.sh(node, "crictl version >/dev/null 2>&1 && echo ok")

    def _busybox(self, node: str) -> str:
        """Where the workload's image, once pulled, has its busybox."""
        raise NotImplementedError

    def prepare(self, node: str) -> None:
        """systemd up on a node, on lab0, with the tools that the checks use."""
        if self.architecture != "x86-64":
            raise ProviderError(f"{self.manifest.distribution} templates were only run on x86-64")
        machine, roles = self.machines[node].id, {n.name: n.role for n in self.manifest.nodes}
        self.sh(node, "mkdir -p /etc/labfork /opt/labfork /usr/local/bin")
        peers = " ".join(f"{n}={a}" for n, a in self.inner.items() if n != node)
        self.p.write_file(machine, "/etc/labfork/node.env", (
            f"NAME={node}\nROLE={roles[node]}\nADDRESS={self.inner[node]}\nSERVER={self.inner['server']}\n"
            f'PEERS="{peers}"\nENTRY={self.entry}\nADMIN={self.admin}\n').encode(), 0o644)
        self.p.write_file(machine, "/usr/local/bin/k3s", SHIM.encode(), 0o755)
        if mirror := registry_mirror():
            self._mirror(node, mirror)
        self._configure(node)
        self.p.write_file(machine, "/opt/labfork/boot.sh", BOOT_SCRIPT.read_bytes(), 0o755)  # the machine's command waits for it
        self.eventually(f"the container runtime on {node} answers", 240, lambda: self._runtime_ready(node), 1)
        # busybox's wget, nc and ping, which these images lack, from the workload's image: pinned, and needed anyway
        image = self.manifest.workload.image
        self.eventually(f"{node} has the workload's image", 240, lambda: self.sh(node, f"crictl pull {image} >/dev/null && echo ok", 120))
        self.sh(node, f"""set -e
          found={self._busybox(node)}
          [ -n "$found" ] || {{ echo "no busybox in the workload's image" >&2; exit 1; }}
          cp "$found" /usr/local/bin/busybox; chmod 755 /usr/local/bin/busybox
          for tool in wget nc ping nslookup; do command -v $tool >/dev/null || ln -sf busybox /usr/local/bin/$tool; done
          /usr/local/bin/busybox true""", 60)
        if others := [a for n, a in self.inner.items() if n != node]:
            self.eventually(f"{node} sees the other nodes on lab0", 120, lambda: self.sh(
                node, " && ".join(f"ping -c 1 -W 1 {a} >/dev/null" for a in others) + " && echo ok"), 1)

    def _configure(self, node: str) -> None:
        """Files that the distribution reads at its first start. Runs before systemd starts."""

    def diagnose(self) -> dict[str, str]:
        def one(node: str) -> str:
            try:
                text = self.sh(node, f"tail -n 5 {self.log}; {self._journal()}; free -m | sed -n 2p; cat /proc/loadavg", 20)
            except Exception as error:  # noqa: BLE001 - a diagnosis reports what it can
                return f"{type(error).__name__}: {error}"
            return re.sub(r"(?i)(token|password|bearer)([=: ]+)\S+", r"\1\2[removed]", text)[-3500:]
        return self.each(one)

    def _journal(self) -> str:
        return f"{INSIDE} journalctl -u kubelet --no-pager -n 6 2>&1 | cut -c1-300"


class KubeadmGuest(SystemdGuest):
    entry = "/usr/local/bin/entrypoint"
    """kind's own first step: it prepares mounts, iptables and the machine id as it does in a container."""

    def _mirror(self, node: str, mirror: str) -> None:
        hosts = f'server = "https://registry-1.docker.io"\n[host."https://{mirror}"]\n  capabilities = ["pull", "resolve"]\n'
        self.sh(node, "mkdir -p /etc/containerd/certs.d/docker.io")
        self.p.write_file(self.machines[node].id, "/etc/containerd/certs.d/docker.io/hosts.toml", hosts.encode(), 0o644)
        # containerd reads certs.d only if its configuration says so
        self.sh(node, """grep -q config_path /etc/containerd/config.toml || printf '%s\\n' """
                      """'[plugins."io.containerd.cri.v1.images".registry]' '  config_path = "/etc/containerd/certs.d"' """
                      """>>/etc/containerd/config.toml""")

    def _busybox(self, node: str) -> str:
        # the pull unpacked the image: its one layer lies in containerd's snapshot
        return "$(find /var/lib/containerd -type f -path '*/snapshots/*/fs/bin/busybox' 2>/dev/null | head -1)"

    def install(self) -> None:
        """systemd and containerd up on every node, `kubeadm init` on the server, then the others join. Needs egress."""
        token = f"{secrets.token_hex(3)}.{secrets.token_hex(8)}"
        key = secrets.token_hex(32)  # more servers fetch the control plane's certificates with it; kubeadm keeps them two hours
        self.each(self.prepare)
        self.each(lambda node: self.inside(node, "sysctl -qw net.ipv4.ip_forward=1"))
        version = self.sh("server", "kubeadm version -o short")
        me = self.inner["server"]
        self.put("server", "/root/kubeadm.yaml", f"""apiVersion: kubeadm.k8s.io/v1beta4
kind: InitConfiguration
bootstrapTokens: [{{token: "{token}", ttl: 2h0m0s}}]
certificateKey: "{key}"
localAPIEndpoint: {{advertiseAddress: {me}}}
nodeRegistration:
  name: server
  kubeletExtraArgs: [{{name: node-ip, value: {me}}}]
---
apiVersion: kubeadm.k8s.io/v1beta4
kind: ClusterConfiguration
kubernetesVersion: {version}
controlPlaneEndpoint: "{me}:6443"
apiServer: {{certSANs: [server, {me}, 127.0.0.1]}}
networking: {{podSubnet: {POD_SUBNET}}}
""".encode())
        log = "/var/log/kubeadm.log"
        self.inside("server", f"kubeadm init --config /root/kubeadm.yaml --upload-certs --ignore-preflight-errors=all >{log} 2>&1 || "
                              f"{{ grep -i '^error\\|\\[ERROR' {log} | tail -5; exit 1; }}", 420)
        # kind's own CNI: it routes each node's pod subnet through the node's address, which here is the one on lab0
        cni = f"sed 's#{{{{ .PodSubnet }}}}#{POD_SUBNET}#' /kind/manifests/default-cni.yaml"
        self.sh("server", f"{cni} | k3s kubectl apply -f - >/dev/null", 60)

        servers = self.manifest.servers

        def join(node: str) -> None:
            if node == "server":
                return
            plane = (f'controlPlane:\n  localAPIEndpoint: {{advertiseAddress: {self.inner[node]}}}\n  certificateKey: "{key}"\n'
                     if node in servers else "")
            self.put(node, "/root/kubeadm.yaml", f"""apiVersion: kubeadm.k8s.io/v1beta4
kind: JoinConfiguration
discovery:
  bootstrapToken: {{apiServerEndpoint: "{me}:6443", token: "{token}", unsafeSkipCAVerification: true}}
nodeRegistration:
  name: {node}
  kubeletExtraArgs: [{{name: node-ip, value: {self.inner[node]}}}]
{plane}""".encode())
            self.inside(node, f"kubeadm join --config /root/kubeadm.yaml --ignore-preflight-errors=all >{log} 2>&1 || "
                              f"{{ grep -i '^error\\|\\[ERROR' {log} | tail -5; exit 1; }}", 300)

        for node in servers:  # etcd takes one new member at a time
            join(node)
        self.each(lambda node: None if node in servers else join(node))


# MicroShift ends itself when the clock jumps more than 10 s (pkg/sysconfwatch), and a machine started from a point always sees such
# a jump: every fork then waited for a restart of the whole control plane. The watch is a timer that the kernel cancels when the
# clock is set. The call that arms it does nothing here and says it went well; MicroShift has no other use for it.
CLOCK = "[Service]\nSystemCallFilter=~timerfd_settime:0\n"


class MicroShiftGuest(SystemdGuest):
    """MicroShift: the OpenShift API (routes, security context constraints, `oc`) in one node, here the OKD build."""

    admin = "/var/lib/microshift/resources/kubeadmin/kubeconfig"

    def _mirror(self, node: str, mirror: str) -> None:
        conf = f'[[registry]]\nprefix = "docker.io"\nlocation = "docker.io"\n[[registry.mirror]]\nlocation = "{mirror}"\n'
        self.sh(node, "mkdir -p /etc/containers/registries.conf.d")
        self.p.write_file(self.machines[node].id, "/etc/containers/registries.conf.d/labfork-mirror.conf", conf.encode(), 0o644)

    def _configure(self, node: str) -> None:
        # the node's name and address as LabFork knows them. No TopoLVM: it wants a volume group and crash-loops without one;
        # this build ships it as manifests of its own, which `storage.driver: none` does not stop.
        self.sh(node, "mkdir -p /etc/microshift; d=/usr/lib/microshift; "
                      "if [ -d $d/manifests.d/001-microshift-topolvm ]; then mv $d/manifests.d/001-microshift-topolvm $d/topolvm.off; fi")
        self.p.write_file(self.machines[node].id, "/etc/microshift/config.yaml", (
            f"node:\n  hostnameOverride: {node}\n  nodeIP: {self.inner[node]}\n"
            f"apiServer:\n  subjectAltNames: [{node}, {self.inner[node]}]\nstorage:\n  driver: none\n").encode(), 0o644)
        self.sh(node, "mkdir -p /etc/systemd/system/microshift.service.d")
        self.p.write_file(self.machines[node].id, "/etc/systemd/system/microshift.service.d/labfork-clock.conf", CLOCK.encode(), 0o644)

    def _busybox(self, node: str) -> str:
        return f"$(podman image mount {shlex.quote(self.manifest.workload.image)})/bin/busybox"

    def install(self) -> None:
        """systemd up; MicroShift is a unit of the image and starts by itself. Needs egress."""
        self.each(self.prepare)

    def _before_workload(self) -> None:
        # the workload reads a folder of its node and serves on port 80: OpenShift lets no pod do that by default
        self.kubectl("create namespace demo --dry-run=client -o yaml | k3s kubectl apply -f - >/dev/null")
        self.kubectl("label namespace demo --overwrite pod-security.kubernetes.io/enforce=privileged "
                     "security.openshift.io/scc.podSecurityLabelSync=false >/dev/null")
        self.sh("server", f"KUBECONFIG={self.admin} oc adm policy add-scc-to-group privileged system:serviceaccounts:demo >/dev/null", 60)

    def _system_ready(self) -> None:
        def running() -> str | None:
            pods = self.kubectl("get pods -A --no-headers").splitlines()
            own = [p for p in pods if p.startswith("openshift-")]
            waiting = [p.split()[1] for p in own if p.split()[3] not in ("Running", "Completed")]
            if len(own) < 4 or waiting:
                raise ProviderError(f"{len(own)} OpenShift pods, not running: {', '.join(waiting) or 'too few yet'}")
            return "ok"
        self.eventually("MicroShift's own pods run", 600, running, 3)

    def _journal(self) -> str:
        return f"{INSIDE} journalctl -u microshift --no-pager -n 8 2>&1 | cut -c1-300"
