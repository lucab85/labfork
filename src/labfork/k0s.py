"""k0s on the image of the K3s templates: one controller that is a worker too, and workers that join it with a token.

Everything after the install is the K3s guest's code. The nodes get a `k3s` command that hands `kubectl`, `crictl` and `ctr`
on to k0s, because LabFork's checks, add-ons and exercises say "k3s kubectl".
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path
from urllib.parse import quote

from .domain.policy import registry_mirror
from .k3s import K3sGuest
from .provider.base import ProviderError

BOOT_SCRIPT = Path(__file__).parents[2] / "templates/node-boot-k0s.sh"
ASSET = {"arm64": "arm64", "x86-64": "amd64"}
SOCKET = "unix:///run/k0s/containerd.sock"
HOSTS = "/etc/containerd/certs.d"
SHIM = f"""#!/bin/sh
# This node runs k0s, not K3s. LabFork's checks, add-ons and exercises say "k3s kubectl": hand them on.
cmd=${{1:-}}; [ $# -gt 0 ] && shift
case "$cmd" in
  kubectl) exec /usr/local/bin/k0s kubectl "$@" ;;
  ctr) exec /usr/local/bin/k0s ctr "$@" ;;
  crictl) command -v crictl >/dev/null && exec crictl -r {SOCKET} -i {SOCKET} "$@"
          # without the cri-tools package: the one thing asked of crictl is a pull, which ctr does for a full name
          [ "${{1:-}}" = pull ] && exec /usr/local/bin/k0s ctr -n k8s.io images pull --hosts-dir {HOSTS} "$2"
          echo "no crictl on this node" >&2; exit 2 ;;
  *) echo "this node runs k0s: no 'k3s $cmd' here" >&2; exit 2 ;;
esac
"""
LOG = "/var/log/k0s.log"


class K0sGuest(K3sGuest):
    def install(self) -> None:
        """Checksum-verified k0s and LabFork's supervisor on every node; the workers join with a token. Needs egress."""
        k0s = self.manifest.k0s
        if k0s is None or self.architecture not in k0s.sha256:
            raise ProviderError(f"the template has no k0s checksum for {self.architecture}")
        url = (f"https://github.com/k0sproject/k0s/releases/download/{quote(k0s.version)}/"
               f"k0s-{quote(k0s.version)}-{ASSET[self.architecture]}")
        roles = {n.name: n.role for n in self.manifest.nodes}
        packages, me = shlex.join(self.manifest.bootstrap.packages), self.inner["server"]

        def one(node: str) -> None:
            self.sh(node, f"""set -e
              apk add --no-cache {packages} >/dev/null
              wget -q -O /usr/local/bin/k0s '{url}'
              echo "{k0s.sha256[self.architecture]}  /usr/local/bin/k0s" | sha256sum -c - >/dev/null
              chmod 755 /usr/local/bin/k0s; mkdir -p /etc/labfork /opt/labfork /etc/k0s/containerd.d {HOSTS}/docker.io""", 300)
            machine = self.machines[node].id
            if mirror := registry_mirror():  # k0s's containerd reads certs.d only if a file in containerd.d says so
                hosts = f'server = "https://registry-1.docker.io"\n[host."https://{mirror}"]\n  capabilities = ["pull", "resolve"]\n'
                self.p.write_file(machine, f"{HOSTS}/docker.io/hosts.toml", hosts.encode(), 0o644)
                self.p.write_file(machine, "/etc/k0s/containerd.d/labfork-mirror.toml", (
                    f'version = 3\n[plugins."io.containerd.cri.v1.images".registry]\n  config_path = "{HOSTS}"\n').encode(), 0o644)
            self.p.write_file(machine, "/usr/local/bin/k3s", SHIM.encode(), 0o755)
            peers = " ".join(f"{n}={a}" for n, a in self.inner.items() if n != node)
            self.p.write_file(machine, "/etc/labfork/node.env", (
                f"NAME={node}\nROLE={roles[node]}\nADDRESS={self.inner[node]}\nSERVER={me}\n"
                f'PEERS="{peers}"\n').encode())
            if node == "server":
                # the API and etcd on lab0: the token that the workers join with names that address, and a copy keeps it
                self.p.write_file(machine, "/etc/k0s/k0s.yaml", (
                    "apiVersion: k0s.k0sproject.io/v1beta1\nkind: ClusterConfig\nmetadata: {name: k0s}\nspec:\n"
                    f"  api:\n    address: {me}\n    sans: [server, {me}, 127.0.0.1]\n"
                    f"  storage:\n    type: etcd\n    etcd: {{peerAddress: {me}}}\n").encode(), 0o644)
            self.p.write_file(machine, "/opt/labfork/boot.sh", BOOT_SCRIPT.read_bytes(), 0o755)

        self.each(one)
        token = self.eventually("k0s gives a token for the workers", 420, lambda: self.sh(
            "server", "k0s token create --role=worker --expiry=2h 2>/dev/null", 60) or None, 2)
        for node in self.manifest.agents:  # the worker's supervisor waits for this file
            self.put(node, "/etc/labfork/k0s.token.new", token.encode())
            self.sh(node, "mv /etc/labfork/k0s.token.new /etc/labfork/k0s.token")

    def diagnose(self) -> dict[str, str]:
        def one(node: str) -> str:
            try:
                text = self.sh(node, f"grep -E 'level=(fatal|error)|labfork:' {LOG} | tail -n 12 | cut -c1-300; "
                                     f"tail -n 6 {LOG} | cut -c1-300; free -m | sed -n 2p; cat /proc/loadavg", 20)
            except Exception as error:  # noqa: BLE001 - a diagnosis reports what it can
                return f"{type(error).__name__}: {error}"
            return re.sub(r"(?i)(token|password|bearer)([=: ]+)\S+", r"\1\2[removed]", text)[-3500:]
        return self.each(one)
