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

from . import checks
from .domain.manifest import Manifest
from .domain.policy import registry_mirror
from .guest import Health, Machines, Mark, Unhealthy
from .provider.base import DeadlineExceeded, ExecResult, Provider, ProviderError

T = TypeVar("T")
BOOT_SCRIPT = Path(__file__).parents[2] / "templates/node-boot.sh"
ASSET = {"arm64": "k3s-arm64", "x86-64": "k3s"}
INNER = "172.31.255."
FORGET = ("PATH=$PATH:/var/lib/rancher/k3s/data/current/bin:/usr/sbin; "
          "if command -v conntrack >/dev/null; then conntrack -D -p tcp --state SYN_SENT >/dev/null 2>&1; fi; true")
"""Forget the connections that got no answer. A check that asked a Service before it had an endpoint leaves an entry without NAT for 120 s,
and in a capture its time stands still: every copy then refused the connections that came from the same source ports (BUGS.md, B41)."""
"""The nodes' addresses as K3s knows them: the same in every lab, on lab0 (templates/node-boot.sh)."""
PROXY = "127.0.0.1:8001"
"""Where templates/node-boot.sh keeps the API within reach of `wget` on the server."""
GIVES_BACK = 20.0
"""Seconds until a guest kernel has reported its free memory to the host: a part of it every 2 s. Measured: 1.1 GiB in 15 s."""
RECORD = "record-0001"
"""The persistent data sentinel: a file on the agent's own disk, outside Kubernetes."""


class K3sGuest:
    # a template's first boot waits here until K3s is installed
    kubectl_command = "k3s kubectl"
    boot = ("sh", "-c", "while [ ! -x /opt/labfork/boot.sh ]; do sleep 0.2; done; exec /opt/labfork/boot.sh")

    def __init__(self, provider: Provider, manifest: Manifest, architecture: str, machines: Machines, slow: float = 1) -> None:
        self.p, self.manifest, self.architecture, self.machines, self.slow = provider, manifest, architecture, machines, slow
        self.slimmed: float | None = None

    @property
    def inner(self) -> dict[str, str]:
        """The first server has 1, the other nodes follow in the manifest's order."""
        return {n.name: f"{INNER}{i}" for i, n in enumerate(self.manifest.nodes, 1)}

    # -- running things -------------------------------------------------------

    def exec(self, node: str, command: list[str], deadline: float) -> ExecResult:
        return self.p.exec(self.machines[node].id, command, deadline * self.slow)

    def put(self, node: str, path: str, data: bytes, mode: int = 0o600) -> None:
        self.p.write_file(self.machines[node].id, path, data, mode)

    def sh(self, node: str, script: str, deadline: float = 60) -> str:
        return self.exec(node, ["sh", "-c", script], deadline).ok().strip()

    def kubectl(self, args: str, deadline: float = 30) -> str:
        return self.sh("server", f"k3s kubectl {args}", deadline)

    def api(self, path: str, post: dict[str, Any] | None = None) -> str:
        """Ask the API through the proxy on the server. `kubectl` takes a second or more to start, on a slow host at every question."""
        body = f"--header 'Content-Type: application/json' --post-data {shlex.quote(json.dumps(post))} " if post else ""
        return self.sh("server", f"wget -q -T 5 -O - {body}{shlex.quote(f'http://{PROXY}{path}')}", 15)

    def each(self, work: Callable[[str], T]) -> dict[str, T]:
        with ThreadPoolExecutor(len(self.machines)) as pool:
            return dict(zip(self.machines, pool.map(work, self.machines), strict=True))

    def eventually(self, what: str, deadline: float, look: Callable[[], T | None], pause: float = 0.2) -> T:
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
        if k3s is None or self.architecture not in k3s.sha256:
            raise ProviderError(f"the template has no K3s checksum for {self.architecture}")
        url = f"https://github.com/k3s-io/k3s/releases/download/{quote(k3s.version)}/{ASSET[self.architecture]}"
        roles = {n.name: n.role for n in self.manifest.nodes}
        packages = shlex.join(self.manifest.bootstrap.packages)

        def one(node: str) -> None:
            self.sh(node, f"""set -e
              apk add --no-cache {packages} >/dev/null
              wget -q -O /usr/local/bin/k3s '{url}'
              echo "{k3s.sha256[self.architecture]}  /usr/local/bin/k3s" | sha256sum -c - >/dev/null
              chmod 755 /usr/local/bin/k3s; mkdir -p /etc/labfork /opt/labfork /etc/rancher/k3s""", 300)
            machine = self.machines[node].id
            if mirror := registry_mirror():  # K3s then pulls its own images and the workload's from there
                self.p.write_file(machine, "/etc/rancher/k3s/registries.yaml",
                                  f'mirrors:\n  docker.io:\n    endpoint: ["https://{mirror}"]\n'.encode())
            peers = " ".join(f"{n}={a}" for n, a in self.inner.items() if n != node)
            self.p.write_file(machine, "/etc/labfork/node.env", (
                f"NAME={node}\nROLE={roles[node]}\nADDRESS={self.inner[node]}\nSERVER={self.inner['server']}\n"
                f'PEERS="{peers}"\nK3S_TOKEN={token}\nSERVERS={len(self.manifest.servers)}\n'
                f"NETPOL={int(self.manifest.k3s.network_policy)}\n").encode())
            self.p.write_file(machine, "/opt/labfork/boot.sh", BOOT_SCRIPT.read_bytes(), 0o755)

        self.each(one)

    def _before_workload(self) -> None:
        """What a distribution needs before the workload's YAML is applied."""

    def seed(self, fixture: str) -> None:
        """Wait for the API and every node, then put the workload in."""
        self.eventually("the API answers", 240, lambda: self.kubectl("get --raw /readyz"))
        image = self.manifest.workload.image
        for node in self.machines:
            self.eventually(f"{node} is registered", 180, lambda n=node: self.kubectl(f"get node {n} -o name"))
        for node in self.manifest.workers:
            self.eventually(f"{node} has the workload's image", 180, lambda n=node: self.sh(
                n, f"k3s crictl pull {image} >/dev/null && echo ok", 120))  # crictl, unlike ctr, follows registries.yaml
        self.sh(self.manifest.workers[0], f"mkdir -p /var/lib/labfork-demo && echo {RECORD} > /var/lib/labfork-demo/record && sync")
        self._before_workload()
        self.p.write_file(self.machines["server"].id, "/root/fixture.yaml", fixture.encode())
        self.kubectl("apply -f /root/fixture.yaml")
        self._system_ready()

    def _system_ready(self) -> None:
        """Kubernetes's own pods run, and every node has their images: after this step the machines have no internet."""
        self.eventually("K3s's own deployments are available", 300, lambda: self.kubectl(
            "get deployment coredns -n kube-system -o name >/dev/null && "
            "k3s kubectl wait --for=condition=Available deployment --all -n kube-system --timeout=10s"))
        # A pod of K3s that moves to another node (a rollout restart of CoreDNS, a drain) must start there without internet
        images = sorted(set(self.kubectl("get pods -n kube-system -o jsonpath='{..image}'").split()))
        if images:
            pulls = " && ".join(f"k3s crictl pull {shlex.quote(i)} >/dev/null" for i in images)
            self.each(lambda node: self.eventually(
                f"{node} has K3s's own images", 300, lambda: self.sh(node, f"{pulls} && echo ok", 240)))

    def adopt(self, base: Manifest) -> None:
        """Make a copy of BASE's template into this manifest's cluster: its packages, its K3s options, its memory. Needs egress.

        K3s reads its options, and the kubelet the machine's memory, only as they start: so K3s starts again on every node when one
        of them changed. The pods go on meanwhile."""
        if self.manifest.k3s is None or base.k3s is None:
            raise ProviderError("only a K3s template can be made from another")
        if more := sorted(set(self.manifest.bootstrap.packages) - set(base.bootstrap.packages)):
            self.each(lambda node: self.sh(node, f"apk add --no-cache {shlex.join(more)} >/dev/null", 300))
        was = {n.name: n for n in base.nodes}
        grown = {n.name: n.memory_mib for n in self.manifest.nodes if n.memory_mib != was[n.name].memory_mib}
        cpus = any(n.cpus != was[n.name].cpus for n in self.manifest.nodes)
        if not grown and not cpus and self.manifest.k3s.network_policy == base.k3s.network_policy:
            return
        netpol = int(self.manifest.k3s.network_policy)
        self.each(lambda node: self.sh(
            node, f"sed -i 's/^NETPOL=.*/NETPOL={netpol}/' /etc/labfork/node.env && touch /run/labfork/restart"))
        self.each(lambda node: self.eventually(f"K3s on {node} was started again", 60, lambda: self.sh(
            node, "[ ! -e /run/labfork/restart ] && echo ok")))
        self.eventually("the API answers", 240, lambda: self.kubectl("get --raw /readyz"))
        for node, mib in grown.items():  # 128 MiB less: the kernel keeps some of a machine's memory for itself
            self.eventually(f"{node} has its {mib} MiB", 180, lambda node=node, mib=mib: "ok" if int(self.kubectl(
                f"get node {node} -o jsonpath='{{.status.capacity.memory}}'").removesuffix("Ki")) >= (mib - 128) * 1024 else None, 2)
        self.eventually("every node is ready", 180, lambda: self.kubectl(
            "wait --for=condition=Ready node --all --timeout=10s >/dev/null && echo ok", 20), 2)

    def addons(self, only: set[str] | None = None) -> dict[str, list[str]]:
        """Install every add-on of the manifest, or only those named, and wait for its expected states. Needs egress."""
        done: dict[str, list[str]] = {}
        for addon in self.manifest.addons:
            if only is not None and addon.name not in only:
                done[addon.name] = self._expected(addon.name, addon.ready)  # it is in the copy already
                continue
            folder, server = f"/opt/labfork/addons/{addon.name}", self.machines["server"].id
            self.sh("server", f"mkdir -p {folder}")
            files = []
            for i, source in enumerate(addon.sources):
                files.append(f"{folder}/{i:02}-source.yaml")
                self.sh("server", f"wget -q -O {files[-1]} {shlex.quote(source.url)} && "
                                  f"echo '{source.sha256}  {files[-1]}' | sha256sum -c - >/dev/null", 300)
            for name in addon.files:
                files.append(f"{folder}/{Path(name).name}")
                self.p.write_file(server, files[-1], addon.texts[name].encode())
            for name, text in addon.tree_texts.items():
                self.sh("server", f"mkdir -p {shlex.quote(str(Path(addon.tree_to, name).parent))}")
                self.p.write_file(server, str(Path(addon.tree_to, name)), text.encode(), 0o755 if text.startswith("#!") else 0o644)
            for image in addon.images:
                name, _, pin = image.partition(" ")
                pull = f"k3s crictl pull {shlex.quote(pin.strip() or name)} >/dev/null"
                if pin.strip():  # the manifests say NAME; what is pulled is the reviewed digest
                    pull += f" && k3s ctr -n k8s.io images tag --force {shlex.quote(pin.strip())} {shlex.quote(name)} >/dev/null"
                self.each(lambda node, image=image, pull=pull: self.eventually(
                    f"{node} has {image}", 600, lambda node=node, pull=pull: self.sh(node, f"{pull} && echo ok", 580), 5))
            space = f"-n {shlex.quote(addon.namespace)} " if addon.namespace else ""
            if addon.namespace:
                self.kubectl(f"create namespace {shlex.quote(addon.namespace)} --dry-run=client -o yaml | k3s kubectl apply -f -")
            for file in files:  # a definition and its first object can be in one file: the object is refused until the definition is known
                self.eventually(f"{Path(file).name} of {addon.name} is applied", 180, lambda file=file, space=space: self.kubectl(
                    f"apply --server-side --force-conflicts {space}-f {file} >/dev/null && echo ok", 120), 5)
            if addon.setup:
                self.p.write_file(server, f"{folder}/setup.sh", addon.setup.encode(), 0o755)
                self.sh("server", f"sh -eu {folder}/setup.sh", 1800)
            done[addon.name] = self._expected(addon.name, addon.ready)
        return done

    def _expected(self, what: str, wanted: tuple[Any, ...]) -> list[str]:
        """Every expected state holds, or the cluster is not healthy. Answers the names of the states."""
        verdicts = checks.evaluate_all(wanted, self.exec, self.kubectl_command, slow=self.slow)
        if wrong := [f"{v.name}: got {v.got!r}, wanted {v.wanted}" for v in verdicts if not v.ok]:
            raise Unhealthy(f"{what}: " + "; ".join(wrong))
        return [v.name for v in verdicts]

    # -- capture --------------------------------------------------------------

    def slim(self) -> None:
        """Drop what the nodes keep of their disks in memory. The host holds a template's memory for its labs, and more than half of
        it was files that only the installation had read. The proof of the baseline comes next: what it reads again is there for all labs.
        """
        self.each(lambda node: self.sh(node, "sync; echo 3 >/proc/sys/vm/drop_caches; echo 1 >/proc/sys/vm/compact_memory; true"))
        self.slimmed = time.monotonic()

    def hold(self) -> None:
        """Freeze K3s on every node and flush: with its server frozen, nothing writes. The server goes last."""
        if self.slimmed is not None:
            # a learner's first command, so that its program is among what all labs share
            self.sh("server", f"{self.kubectl_command} get pods -A >/dev/null")
            time.sleep(max(0.0, self.slimmed + GIVES_BACK - time.monotonic()))
        self.eventually("the check pods are gone", 60, self._no_checks)
        servers = self.manifest.servers  # agents first, then the servers, the first server last
        for node in sorted(self.machines, key=lambda n: (n in servers, n == "server")):
            self.sh(node, f"{FORGET}; rm -f /run/labfork/held; touch /run/labfork/hold")
            self.eventually(f"{node} is held", 40, lambda n=node: self.sh(n, "test -f /run/labfork/held && echo ok"))

    def _no_checks(self) -> bool:
        pods = json.loads(self.api("/api/v1/namespaces/demo/pods"))["items"]
        if left := [p["metadata"]["name"] for p in pods if p["metadata"]["name"].startswith("check-")]:
            raise Unhealthy(f"still there: {', '.join(left)}")
        return True

    def release(self) -> None:
        """Let K3s go on, once the nodes have found each other. Without a hold this changes nothing."""
        def one(node: str) -> str:
            # each node is told where the others are now: right after a restore DNS often has no answer yet (ADR-005)
            peers = "".join(f"{n}={m.address}\n" for n, m in self.machines.items() if n != node and m.address)
            new = "/run/labfork/peers.new"
            tell = f"printf %s {shlex.quote(peers)} >{new} && mv {new} /run/labfork/peers; " if peers else ""
            return self.eventually(f"{node} accepts commands", 60, lambda: self.sh(node, f"{tell}rm -f /run/labfork/hold; echo ok", 15))

        self.each(one)

    # -- health ---------------------------------------------------------------

    def _alive(self, node: str) -> str:
        """The node's own kubelet answers, now, through this lab's API server.

        A restored API server repeats what it knew before the capture, Ready included, and the addresses are the same in every lab.
        """
        if (answer := self.api(f"/api/v1/nodes/{node}/proxy/healthz")) != "ok":
            raise Unhealthy(f"{node}'s kubelet says {answer[:80]!r}")
        return answer

    def _nodes(self) -> dict[str, str]:
        """Exactly the nodes of the manifest, on their addresses, each alive and Ready."""
        for node in self.machines:
            try:
                self._alive(node)
            except ProviderError as error:
                raise Unhealthy(f"not heard from: {node} ({error})") from error
        seen = {}
        for node in json.loads(self.api("/api/v1/nodes"))["items"]:
            if node["metadata"].get("annotations", {}).get("kwok.x-k8s.io/node") == "fake":
                continue  # simulated by the kwok add-on: no machine, and its own expected states
            status = node["status"]
            ready = any(c["type"] == "Ready" and c["status"] == "True" for c in status.get("conditions", []))
            ready = ready or not self.manifest.readiness.nodes_ready  # an exercise took the CNI away on purpose
            address = next((a["address"] for a in status.get("addresses", []) if a["type"] == "InternalIP"), "no address")
            seen[node["metadata"]["name"]] = address if ready else f"{address}, not ready"
        if seen != self.inner:
            raise Unhealthy(f"nodes are {seen}, wanted {self.inner}")
        return seen

    def _ask(self, node: str) -> str:
        """Run a new pod on `node` that asks the workload by its DNS name. Old pods prove nothing.

        A pod's log holds stderr too, so what wget says while it retries is dropped: it would change the checksum.
        """
        name, pods = f"check-{secrets.token_hex(3)}", "/api/v1/namespaces/demo/pods"
        web = "http://web.demo.svc.cluster.local"
        get = f"wget -q -T 4 -O - {web}"
        script = (f"end=$(($(date +%s) + 45)); while [ $(date +%s) -lt $end ]; do a=$({get}/page/index.html 2>/dev/null) && "
                  f"b=$({get}/data/record 2>/dev/null) && echo \"$a $b\" && exit 0; sleep 0.3; done; exit 1")
        self.api(pods, {
            "apiVersion": "v1", "kind": "Pod", "metadata": {"name": name, "namespace": "demo"},
            "spec": {"nodeName": node, "restartPolicy": "Never", "terminationGracePeriodSeconds": 0, "containers": [{
                "name": "check", "image": self.manifest.workload.image, "imagePullPolicy": "Never", "command": ["sh", "-c", script]}]}})
        def answer() -> str | None:
            # the log has the answer seconds before Kubernetes calls the pod finished
            if text := self.api(f"{pods}/{name}/log"):
                return text
            if json.loads(self.api(f"{pods}/{name}"))["status"]["phase"] in ("Succeeded", "Failed"):
                raise Failed
            return None

        class Failed(Exception):
            pass

        try:
            return self.eventually(f"pod {name} on {node} answers", 60, answer)
        except Failed:
            raise Unhealthy(f"a new pod on {node} cannot reach {web} by name") from None
        finally:
            try:
                self._delete(f"{pods}/{name}")
            except ProviderError:
                pass  # what the check found matters more

    def _delete(self, path: str) -> None:
        """Ask for it and do not wait: `hold` sees to it that nothing of ours is captured.

        busybox's wget cannot delete. Its nc can, if its input stays open: the API drops a request whose sender has hung up.
        """
        request = f"DELETE {path} HTTP/1.1\\r\\nHost: localhost\\r\\nConnection: close\\r\\n\\r\\n"
        self.sh("server", f"(printf {shlex.quote(request)}; sleep 20) | nc -w 20 {PROXY.replace(':', ' ')} >/dev/null 2>&1 &", 15)

    def _ask_from_node(self, node: str) -> str:
        """The same question and the same answer as `_ask`, through the cluster's DNS and the Service, but from the node: no new pod.
        It costs a tenth. It does not prove that the node can still start a pod."""
        def address(namespace: str, name: str) -> str:
            return shlex.quote(json.loads(self.api(f"/api/v1/namespaces/{namespace}/services/{name}"))["spec"]["clusterIP"])

        dns, web = address("kube-system", "kube-dns"), address("demo", "web")
        answer = self.sh(node, f"""
          a=$(nslookup -type=a web.demo.svc.cluster.local {dns} 2>/dev/null | awk '/^Name:/{{n=1}} n&&/^Address/{{print $NF; exit}}')
          [ "$a" = {web} ] || {{ echo "NO the cluster's DNS says '$a'"; exit 0; }}
          b=$(wget -q -T 4 -O - http://$a/page/index.html 2>/dev/null) && c=$(wget -q -T 4 -O - http://$a/data/record 2>/dev/null) &&
          echo "$b $c" || echo "NO no answer from the Service" """, 20).strip()
        if answer.startswith("NO "):
            raise Unhealthy(f"{node} cannot reach the workload: {answer[3:]}")
        return answer

    def _workload(self) -> dict[str, Any]:
        deployments = {}
        for d in json.loads(self.api("/apis/apps/v1/namespaces/demo/deployments"))["items"]:
            want, have = d["spec"]["replicas"], d["status"].get("availableReplicas", 0)
            if want != have or d["status"].get("observedGeneration") != d["metadata"]["generation"]:
                raise Unhealthy(f"deployment {d['metadata']['name']}: {have} of {want} replicas available")
            deployments[d["metadata"]["name"]] = {
                "replicas": want, "images": [c["image"] for c in d["spec"]["template"]["spec"]["containers"]]}
        page = json.loads(self.api("/api/v1/namespaces/demo/configmaps/state"))["data"]["index.html"].strip()
        return {"deployments": deployments, "page in the API": page}

    def health(self, mark: Mark = lambda _: None, deadline: float | None = None, addons: bool = True,
               new_pod: bool = True) -> Health:
        most = deadline or self.manifest.readiness.timeout_seconds
        self.eventually("the API is ready", most, lambda: self.api("/readyz"))
        nodes = self.eventually("every node alive and Ready", most, self._nodes)
        mark("kubernetes_ready")
        if not self.manifest.readiness.nodes_ready:  # nothing runs on nodes that are NotReady on purpose
            return Health(nodes, {"deployments": {}, "answers": {}})
        workload = self.eventually("deployments available", most, self._workload)
        if not workload["deployments"]:
            raise Unhealthy("the workload's deployment is gone")
        agents, ask = self.manifest.workers, self._ask if new_pod else self._ask_from_node
        answers: dict[str, str] = {}
        if self.manifest.readiness.workload:
            with ThreadPoolExecutor(len(agents)) as pool:
                answers = dict(zip(agents, pool.map(lambda node: self.eventually(
                    f"{node} reaches the workload", most, lambda: ask(node), 1), agents), strict=True))
        mark("workload_ready")
        if self.manifest.addons and addons:  # a template's first check comes before they are installed
            workload["addons"] = {a.name: self._expected(a.name, a.ready) for a in self.manifest.addons}
            mark("addons_ready")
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
                self.p.stop(self.machines[self.manifest.workers[0]].id, 60 * self.slow)
            case "data":
                self.sh(self.manifest.workers[0], "echo damaged > /var/lib/labfork-demo/record && sync")
            case _:
                raise ValueError(f"no scenario {scenario!r}")

    def reach(self, node: str, host: str, port: int) -> bool:
        return self.exec(node, ["nc", "-z", "-w", "3", host, str(port)], 15).code == 0

    def reach_many(self, node: str, targets: list[tuple[str, int]]) -> list[bool]:
        if not targets:
            return []
        tries = " ".join(f"{host}:{port}" for host, port in targets)
        out = self.sh(node, f'i=0; for t in {tries}; do (nc -z -w 3 "${{t%:*}}" "${{t#*:}}"; echo "$i $?") & i=$((i+1)); done; wait', 30)
        codes = dict(line.split() for line in out.splitlines() if len(line.split()) == 2)
        if len(codes) != len(targets):
            raise ProviderError(f"{node} answered for {len(codes)} of {len(targets)} probes")
        return [codes[str(i)] == "0" for i in range(len(targets))]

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


def guest_for(provider: Provider, manifest: Manifest, architecture: str, machines: Machines, slow: float = 1) -> K3sGuest:
    """The guest code for a manifest's distribution."""
    if manifest.distribution == "k0s":
        from .k0s import K0sGuest

        return K0sGuest(provider, manifest, architecture, machines, slow)
    if manifest.distribution != "k3s":
        from .kubeadm import KubeadmGuest, MicroShiftGuest

        kind = KubeadmGuest if manifest.distribution == "kubeadm" else MicroShiftGuest
        return kind(provider, manifest, architecture, machines, slow)
    return K3sGuest(provider, manifest, architecture, machines, slow)
