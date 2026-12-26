"""kubeadm inside the machines of a lab: the kind project's node image, which has the kubelet, kubeadm and containerd of one version.

Everything after the install is the K3s guest's code: the nodes get a `k3s` command that hands `kubectl`, `crictl` and `ctr` on,
and busybox's wget and nc, which the checks use.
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
# This node runs kubeadm. LabFork's checks, add-ons and exercises say "k3s kubectl": hand them on.
cmd=${1:-}; [ $# -gt 0 ] && shift
case "$cmd" in
  kubectl) KUBECONFIG=${KUBECONFIG:-/etc/kubernetes/admin.conf} exec kubectl "$@" ;;
  crictl|ctr) exec "$cmd" "$@" ;;
  *) echo "this node runs kubeadm, not K3s: no 'k3s $cmd' here" >&2; exit 2 ;;
esac
"""
INSIDE = "nsenter -t \"$(pgrep -x systemd | head -1)\" -m -p --"
"""A command that must reach systemd (systemctl, kubeadm) runs in its namespaces: Virtax starts commands outside them."""


class KubeadmGuest(K3sGuest):
    entry = "/usr/local/bin/entrypoint"
    """kind's own first step: it prepares mounts, iptables and the machine id as it does in a container."""

    def inside(self, node: str, script: str, deadline: float = 60) -> str:
        return self.sh(node, f"{INSIDE} sh -c {shlex.quote(script)}", deadline)

    def install(self) -> None:
        """systemd and containerd up on every node, `kubeadm init` on the server, then the others join. Needs egress."""
        if self.architecture != "x86-64":
            raise ProviderError("kubeadm templates were only run on x86-64")
        if len(self.manifest.servers) != 1:
            raise ProviderError("a kubeadm template has one server: more control planes were not tried")
        roles = {n.name: n.role for n in self.manifest.nodes}
        token = f"{secrets.token_hex(3)}.{secrets.token_hex(8)}"
        image, mirror = self.manifest.workload.image, registry_mirror()

        def prepare(node: str) -> None:
            machine = self.machines[node].id
            self.sh(node, "mkdir -p /etc/labfork /opt/labfork /usr/local/bin /etc/containerd/certs.d/docker.io")
            peers = " ".join(f"{n}={a}" for n, a in self.inner.items() if n != node)
            self.p.write_file(machine, "/etc/labfork/node.env", (
                f"NAME={node}\nROLE={roles[node]}\nADDRESS={self.inner[node]}\nSERVER={self.inner['server']}\n"
                f'PEERS="{peers}"\nENTRY={self.entry}\n').encode())
            self.p.write_file(machine, "/usr/local/bin/k3s", SHIM.encode(), 0o755)
            if mirror:
                hosts = f'server = "https://registry-1.docker.io"\n[host."https://{mirror}"]\n  capabilities = ["pull", "resolve"]\n'
                self.p.write_file(machine, "/etc/containerd/certs.d/docker.io/hosts.toml", hosts.encode())
            # containerd reads certs.d only if its configuration says so; it has not started yet
            self.sh(node, """grep -q config_path /etc/containerd/config.toml || printf '%s\\n' """
                          """'[plugins."io.containerd.cri.v1.images".registry]' '  config_path = "/etc/containerd/certs.d"' """
                          """>>/etc/containerd/config.toml""")
            self.p.write_file(machine, "/opt/labfork/boot.sh", BOOT_SCRIPT.read_bytes(), 0o755)  # the machine's command waits for it
            self.eventually(f"containerd on {node} answers", 180, lambda: self.sh(node, "ctr version >/dev/null 2>&1 && echo ok"), 1)
            # busybox's wget, nc and ping, which this image lacks, from the workload's image: pinned, and needed anyway
            self.eventually(f"{node} has the workload's image", 180,
                            lambda: self.sh(node, f"crictl pull {image} >/dev/null && echo ok", 120))
            stored = shlex.quote(self._stored(node, image))
            self.sh(node, f"""set -e; mkdir -p /mnt/busybox; ctr -n k8s.io images mount {stored} /mnt/busybox >/dev/null
              cp /mnt/busybox/bin/busybox /usr/local/bin/busybox; ctr -n k8s.io images unmount /mnt/busybox >/dev/null
              for tool in wget nc ping nslookup; do command -v $tool >/dev/null || ln -sf busybox /usr/local/bin/$tool; done
              /usr/local/bin/busybox true""", 60)
            self.eventually(f"{node} sees the other nodes on lab0", 120, lambda: self.sh(
                node, " && ".join(f"busybox ping -c 1 -W 1 {a} >/dev/null" for n, a in self.inner.items() if n != node) + " && echo ok"), 1)
            self.inside(node, "sysctl -qw net.ipv4.ip_forward=1")

        self.each(prepare)
        version = self.sh("server", "kubeadm version -o short")
        me = self.inner["server"]
        self.put("server", "/root/kubeadm.yaml", f"""apiVersion: kubeadm.k8s.io/v1beta4
kind: InitConfiguration
bootstrapTokens: [{{token: "{token}", ttl: 2h0m0s}}]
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
        self.inside("server", f"kubeadm init --config /root/kubeadm.yaml --ignore-preflight-errors=all >{log} 2>&1 || "
                              f"{{ grep -i '^error\\|\\[ERROR' {log} | tail -5; exit 1; }}", 420)
        # kind's own CNI: it routes each node's pod subnet through the node's address, which here is the one on lab0
        cni = f"sed 's#{{{{ .PodSubnet }}}}#{POD_SUBNET}#' /kind/manifests/default-cni.yaml"
        self.sh("server", f"{cni} | k3s kubectl apply -f - >/dev/null", 60)

        def join(node: str) -> None:
            if node == "server":
                return
            self.put(node, "/root/kubeadm.yaml", f"""apiVersion: kubeadm.k8s.io/v1beta4
kind: JoinConfiguration
discovery:
  bootstrapToken: {{apiServerEndpoint: "{me}:6443", token: "{token}", unsafeSkipCAVerification: true}}
nodeRegistration:
  name: {node}
  kubeletExtraArgs: [{{name: node-ip, value: {self.inner[node]}}}]
""".encode())
            self.inside(node, f"kubeadm join --config /root/kubeadm.yaml --ignore-preflight-errors=all >{log} 2>&1 || "
                              f"{{ grep -i '^error\\|\\[ERROR' {log} | tail -5; exit 1; }}", 300)

        self.each(join)

    def _stored(self, node: str, image: str) -> str:
        """The name containerd keeps for an image that was pulled by digest through a mirror."""
        digest = image.rsplit("@", 1)[-1]
        names = self.sh(node, "ctr -n k8s.io images ls -q").split()
        if found := [n for n in names if n.endswith(digest) and not n.startswith("sha256:")]:
            return found[0]
        raise ProviderError(f"{node}: {image} is not among containerd's images")

    def diagnose(self) -> dict[str, str]:
        def one(node: str) -> str:
            try:
                text = self.sh(node, "tail -n 5 /var/log/labfork.log; grep -i 'error' /var/log/kubeadm.log | tail -n 6; "
                                     f"{INSIDE} journalctl -u kubelet --no-pager -n 6 2>&1 | cut -c1-300; "
                                     "free -m | sed -n 2p; cat /proc/loadavg", 20)
            except Exception as error:  # noqa: BLE001 - a diagnosis reports what it can
                return f"{type(error).__name__}: {error}"
            return re.sub(r"(?i)(token|password|bearer)([=: ]+)\S+", r"\1\2[removed]", text)[-3500:]
        return self.each(one)
