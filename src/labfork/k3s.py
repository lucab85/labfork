"""K3s inside the machines of a lab: install it, quiesce it, and prove that a cluster is healthy."""

from __future__ import annotations

import json
import re
import secrets
import shlex
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import quote

from .domain.manifest import Manifest
from .guest import Health, Machines, Mark, Unhealthy
from .provider.base import DeadlineExceeded, ExecResult, Provider, ProviderError

T = TypeVar("T")
BOOT_SCRIPT = Path(__file__).parents[2] / "templates/node-boot.sh"
ASSET = {"arm64": "k3s-arm64", "x86-64": "k3s"}
INNER = "172.31.255."
"""The nodes' addresses as K3s knows them: the same in every lab, on lab0 (templates/node-boot.sh)."""
RECORD = "record-0001"
"""The persistent data sentinel: a file on the agent's own disk, outside Kubernetes."""


class K3sGuest:
    # a template's first boot waits here until K3s is installed
    boot = ("sh", "-c", "while [ ! -x /opt/labfork/boot.sh ]; do sleep 0.2; done; exec /opt/labfork/boot.sh")

    def __init__(self, provider: Provider, manifest: Manifest, architecture: str, machines: Machines, slow: float = 1) -> None:
        self.p, self.manifest, self.architecture, self.machines, self.slow = provider, manifest, architecture, machines, slow

    @property
    def inner(self) -> dict[str, str]:
        """The server has 1, the agents follow in the manifest's order."""
        return {n: f"{INNER}{i}" for i, n in enumerate(("server", *self.manifest.agents), 1)}

    # -- running things -------------------------------------------------------

    def exec(self, node: str, command: list[str], deadline: float) -> ExecResult:
        return self.p.exec(self.machines[node].id, command, deadline * self.slow)

    def sh(self, node: str, script: str, deadline: float = 60) -> str:
        return self.exec(node, ["sh", "-c", script], deadline).ok().strip()

    def kubectl(self, args: str, deadline: float = 30) -> str:
        return self.sh("server", f"k3s kubectl {args}", deadline)

    def each(self, work: Callable[[str], T]) -> dict[str, T]:
        with ThreadPoolExecutor(len(self.machines)) as pool:
            return dict(zip(self.machines, pool.map(work, self.machines), strict=True))

    def eventually(self, what: str, deadline: float, look: Callable[[], T | None], pause: float = 0.5) -> T:
        end, last = time.monotonic() + deadline * self.slow, "it never answered"
        while time.monotonic() < end:
            try:
                if (answer := look()) is not None:
                    return answer
            except (ProviderError, Unhealthy) as error:
                last = str(error)
            time.sleep(pause)
        raise DeadlineExceeded(f"{what}: not within {deadline * self.slow:.0f}s (last: {last})")

    # -- template -------------------------------------------------------------

    def install(self) -> None:
        """Checksum-verified K3s and LabFork's supervisor on every node. Needs egress."""
        token, k3s = secrets.token_hex(16), self.manifest.k3s
        if self.architecture not in k3s.sha256:
            raise ProviderError(f"the template has no K3s checksum for {self.architecture}")
        url = f"https://github.com/k3s-io/k3s/releases/download/{quote(k3s.version)}/{ASSET[self.architecture]}"
        roles = {n.name: n.role for n in self.manifest.nodes}
        packages = shlex.join(self.manifest.bootstrap.packages)

        def one(node: str) -> None:
            self.sh(node, f"""set -e
              apk add --no-cache {packages} >/dev/null
              wget -q -O /usr/local/bin/k3s '{url}'
              echo "{k3s.sha256[self.architecture]}  /usr/local/bin/k3s" | sha256sum -c - >/dev/null
              chmod 755 /usr/local/bin/k3s; mkdir -p /etc/labfork /opt/labfork""", 300)
            machine = self.machines[node].id
            peers = " ".join(f"{n}={a}" for n, a in self.inner.items() if n != node)
            self.p.write_file(machine, "/etc/labfork/node.env", (
                f"NAME={node}\nROLE={roles[node]}\nADDRESS={self.inner[node]}\nSERVER={self.inner['server']}\n"
                f'PEERS="{peers}"\nK3S_TOKEN={token}\n').encode())
            self.p.write_file(machine, "/opt/labfork/boot.sh", BOOT_SCRIPT.read_bytes(), 0o755)

        self.each(one)

    def seed(self, fixture: str) -> None:
        """Wait for the API and every node, then put the workload in."""
        self.eventually("the API answers", 240, lambda: self.kubectl("get --raw /readyz"))
        image = self.manifest.workload.image
        for node in self.machines:
            self.eventually(f"{node} is registered", 180, lambda n=node: self.kubectl(f"get node {n} -o name"))
        for node in self.manifest.agents:
            self.eventually(f"{node} has the workload's image", 180, lambda n=node: self.sh(
                n, f"k3s ctr images pull {image} >/dev/null && echo ok", 120))
        self.sh(self.manifest.agents[0], f"mkdir -p /var/lib/labfork-demo && echo {RECORD} > /var/lib/labfork-demo/record && sync")
        self.p.write_file(self.machines["server"].id, "/root/fixture.yaml", fixture.encode())
        self.kubectl("apply -f /root/fixture.yaml")
        # K3s's own images come from the internet, and after this step the machines have none
        self.eventually("K3s's own deployments are available", 300, lambda: self.kubectl(
            "get deployment coredns -n kube-system -o name >/dev/null && "
            "k3s kubectl wait --for=condition=Available deployment --all -n kube-system --timeout=10s"))

    # -- capture --------------------------------------------------------------

    def hold(self) -> None:
        """Freeze K3s on every node and flush: with its server frozen, nothing writes. The server goes last."""
        for node in sorted(self.machines, key=lambda n: n == "server"):
            self.sh(node, "rm -f /run/labfork/held; touch /run/labfork/hold")
            self.eventually(f"{node} is held", 40, lambda n=node: self.sh(n, "test -f /run/labfork/held && echo ok"))

    def release(self) -> None:
        """Let K3s go on, once the nodes have found each other. Without a hold this changes nothing."""
        self.each(lambda node: self.eventually(
            f"{node} accepts commands", 60, lambda: self.sh(node, "rm -f /run/labfork/hold; echo ok", 15)))

    # -- health ---------------------------------------------------------------

    def _renewals(self) -> dict[str, str]:
        leases = json.loads(self.kubectl("get leases -n kube-node-lease -o json"))["items"]
        return {lease["metadata"]["name"]: lease["spec"].get("renewTime", "") for lease in leases}

    def _nodes(self, before: dict[str, str]) -> dict[str, str]:
        """Exactly the nodes of the manifest, Ready, and each heard from since `before`.

        A restored API server repeats what it knew before the capture, Ready included, and the addresses are the same in every lab.
        Only a lease that was renewed meanwhile shows that a node lives.
        """
        seen = {}
        for node in json.loads(self.kubectl("get nodes -o json"))["items"]:
            status = node["status"]
            ready = any(c["type"] == "Ready" and c["status"] == "True" for c in status.get("conditions", []))
            address = next((a["address"] for a in status.get("addresses", []) if a["type"] == "InternalIP"), "no address")
            seen[node["metadata"]["name"]] = address if ready else f"{address}, not ready"
        if seen != self.inner:
            raise Unhealthy(f"nodes are {seen}, wanted {self.inner}")
        now = self._renewals()
        if silent := [n for n in seen if not now.get(n) or now[n] == before.get(n)]:
            raise Unhealthy(f"not heard from yet: {', '.join(silent)}")
        return seen

    def _ask(self, node: str) -> str:
        """Run a new pod on `node` that asks the workload by its DNS name. Old pods prove nothing.

        A pod's log holds stderr too, so what wget says while it retries is dropped: it would change the checksum.
        """
        name, image = f"check-{secrets.token_hex(3)}", self.manifest.workload.image
        overrides = json.dumps({"spec": {"nodeName": node, "terminationGracePeriodSeconds": 0}})
        web = "http://web.demo.svc.cluster.local"
        get = f"wget -q -T 4 -O - {web}"
        script = (f"for i in 1 2 3 4 5 6 7 8; do a=$({get}/page/index.html 2>/dev/null) && b=$({get}/data/record 2>/dev/null) "
                  "&& echo \"$a $b\" && exit 0; sleep 2; done; exit 1")
        self.kubectl(f"run {name} -n demo --image={image} --image-pull-policy=Never --restart=Never "
                     f"--overrides={shlex.quote(overrides)} -- sh -c {shlex.quote(script)} >/dev/null")
        try:
            phase = self.eventually(f"pod {name} on {node} ends", 60, lambda: {"Succeeded": "ok", "Failed": "failed"}.get(
                self.kubectl(f"get pod {name} -n demo -o jsonpath='{{.status.phase}}'")))
            if phase != "ok":
                raise Unhealthy(f"a new pod on {node} cannot reach {web} by name")
            return self.kubectl(f"logs {name} -n demo")
        finally:
            try:
                self.kubectl(f"delete pod {name} -n demo --now --wait=false >/dev/null")
            except ProviderError:
                pass  # what the check found matters more

    def _workload(self) -> dict[str, Any]:
        deployments = {}
        for d in json.loads(self.kubectl("get deployments -n demo -o json"))["items"]:
            want, have = d["spec"]["replicas"], d["status"].get("availableReplicas", 0)
            if want != have or d["status"].get("observedGeneration") != d["metadata"]["generation"]:
                raise Unhealthy(f"deployment {d['metadata']['name']}: {have} of {want} replicas available")
            deployments[d["metadata"]["name"]] = {
                "replicas": want, "images": [c["image"] for c in d["spec"]["template"]["spec"]["containers"]]}
        page = self.kubectl("get configmap state -n demo -o jsonpath='{.data.index\\.html}'")
        return {"deployments": deployments, "page in the API": page}

    def health(self, mark: Mark = lambda _: None, deadline: float | None = None) -> Health:
        most = deadline or self.manifest.readiness.timeout_seconds
        self.eventually("the API is ready", most, lambda: self.kubectl("get --raw /readyz"))
        before = self.eventually("the nodes' leases can be read", most, self._renewals)
        nodes = self.eventually("every node Ready and heard from", most, lambda: self._nodes(before))
        mark("kubernetes_ready")
        workload = self.eventually("deployments available", most, self._workload)
        if not workload["deployments"]:
            raise Unhealthy("the workload's deployment is gone")
        answers = {node: self.eventually(f"{node} reaches the workload", most, lambda n=node: self._ask(n), 1)
                   for node in self.manifest.agents}
        mark("workload_ready")
        return Health(nodes, workload | {"answers": answers})

    # -- what learners and the demo do to a lab --------------------------------

    def change(self, text: str) -> None:
        patch = shlex.quote(json.dumps({"data": {"index.html": text}}))
        self.kubectl(f"patch configmap state -n demo --type merge -p {patch}")

    def state(self) -> str:
        return self.kubectl("get configmap state -n demo -o jsonpath='{.data.index\\.html}'")

    def damage(self, scenario: str) -> None:
        match scenario:
            case "deployment":
                self.kubectl("delete deployment web -n demo", 60)
            case "selector":
                self.kubectl("""patch service web -n demo -p '{"spec":{"selector":{"app":"nobody"}}}'""")
            case "dns":
                self.kubectl("scale deployment coredns -n kube-system --replicas=0")
                self.kubectl("wait --for=delete pod -l k8s-app=kube-dns -n kube-system --timeout=60s", 90)
            case "worker":
                self.p.stop(self.machines[self.manifest.agents[0]].id, 60 * self.slow)
            case "data":
                self.sh(self.manifest.agents[0], "echo damaged > /var/lib/labfork-demo/record && sync")
            case _:
                raise ValueError(f"no scenario {scenario!r}")

    def reach(self, node: str, host: str, port: int) -> bool:
        return self.exec(node, ["nc", "-z", "-w", "3", host, str(port)], 15).code == 0

    def diagnose(self) -> dict[str, str]:
        """The end of each node's log, for a report after a failure. Credentials are taken out."""
        def one(node: str) -> str:
            try:
                text = self.sh(node, "grep -E 'level=(fatal|error)|labfork:' /var/log/k3s.log | tail -n 12; "
                                     "tail -n 6 /var/log/k3s.log; free -m | sed -n 2p; cat /proc/loadavg", 20)
            except Exception as error:
                return f"{type(error).__name__}: {error}"
            return re.sub(r"(?i)(token|password|bearer)([=: ]+)\S+", r"\1\2[removed]", text)[-3500:]
        return self.each(one)
