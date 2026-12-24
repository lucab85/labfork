"""Sprint 0 feasibility probe: can two real Virtax machines be a K3s lab that forks?

Not the product: a straight-line script that answers the go/no-go question with evidence.
Forks start from copies of the points' frozen disks (disk start mode).
"""

from __future__ import annotations

import json
import os
import re
import secrets
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from labfork.cleanup import cleanup
from labfork.doctor import IMAGE, count
from labfork.provider.base import Machine, ProviderError
from labfork.provider.virtax_sdk import VirtaxProvider

ROOT = Path(__file__).parent.parent
K3S = "https://github.com/k3s-io/k3s/releases/download/v1.37.4%2Bk3s1"
K3S_SHA = "01b36617b995c4f796072a711c52eb82631cb7340e0de07884b80ff6125118f0"  # k3s-arm64
WORKLOAD = "docker.io/library/busybox:1.37"
NODES = {"server": "10.99.0.1", "agent": "10.99.0.2"}
SIZE = {"server": (2, 2048), "agent": (1, 1024)}
BOOT = ["sh", "-c", "while [ ! -x /opt/labfork/boot.sh ]; do sleep 0.2; done; exec /opt/labfork/boot.sh"]

run = uuid.uuid4().hex[:8]
labels = {"owner": "labfork", "purpose": "probe-k3s", "run": run}
p = VirtaxProvider()
steps: list[dict] = []


# Nested on Apple silicon only: guest memory is very slow until walked (BUGS.md, B06).
# LABFORK_WARM names a static build of scripts/repro/warm.c; unset, nothing is done.
WARM = os.environ.get("LABFORK_WARM")
SLOW = 5 if WARM else 1


def warm(machine: Machine, memory_mib: int) -> None:
    if WARM:
        p.client.fs.write(machine.id, "/run/warm", Path(WARM).read_bytes(), mode=0o755)
        sh(machine, "cd /sys/bus/virtio/drivers/virtio_balloon && for d in virtio*; do echo $d > unbind; done; "
                    f"/run/warm {memory_mib * 3 // 4} 400 || true", 420)


def step(name, work):
    start = time.monotonic()
    try:
        answer = work()
    except Exception as error:
        steps.append({"step": name, "status": "failed", "seconds": round(time.monotonic() - start, 2), "reason": str(error)})
        print(f"FAILED {time.monotonic() - start:7.2f}s  {name}\n        {error}", flush=True)
        raise
    steps.append({"step": name, "status": "passed", "seconds": round(time.monotonic() - start, 2)})
    print(f"passed {time.monotonic() - start:7.2f}s  {name}", flush=True)
    return answer


def sh(machine: Machine, script: str, deadline: float = 60) -> str:
    return p.exec(machine.id, ["sh", "-c", script], deadline).ok().strip()


def write(machine: Machine, path: str, text: str, mode: int = 0o600) -> None:
    p.client.fs.write(machine.id, path, text.encode(), mode=mode)


def eventually(what: str, deadline: float, look):
    end, last = time.monotonic() + deadline * SLOW, None
    while time.monotonic() < end:
        try:
            if (answer := look()) is not None:
                return answer
        except ProviderError as error:
            last = error
        time.sleep(1)
    raise ProviderError(f"{what}: not within {deadline * SLOW}s (last: {last})")


def both(work):
    with ThreadPoolExecutor(2) as pool:
        return dict(zip(NODES, pool.map(work, NODES), strict=True))


def install(node: str, machine: Machine, token: str) -> str:
    sh(machine, f"""set -e
      apk add --no-cache wireguard-tools-wg iproute2 iptables ip6tables ca-certificates >/dev/null
      wget -q -O /usr/local/bin/k3s {K3S}/k3s-arm64
      echo "{K3S_SHA}  /usr/local/bin/k3s" | sha256sum -c - >/dev/null
      chmod 755 /usr/local/bin/k3s; mkdir -p /etc/labfork /opt/labfork
      umask 077; wg genkey > /etc/labfork/wg.key""", 300)
    write(machine, "/etc/labfork/node.env",
          f"NAME={node}\nROLE={node}\nIDENTITY_IP={NODES[node]}\nSERVER_IP={NODES['server']}\nPREFIX=24\nK3S_TOKEN={token}\n")
    write(machine, "/opt/labfork/join.sh", (ROOT / "templates/node-join.sh").read_text(), 0o755)
    write(machine, "/opt/labfork/boot.sh", (ROOT / "templates/node-boot.sh").read_text(), 0o755)
    return sh(machine, "wg pubkey < /etc/labfork/wg.key")


def join(machines: dict[str, Machine], keys: dict[str, str]) -> None:
    for node, machine in machines.items():
        peers = "".join(f"{keys[o]} {NODES[o]} {machines[o].address}\n" for o in NODES if o != node)
        eventually(f"{node} accepts files", 30, lambda m=machine: sh(m, "mkdir -p /run/labfork && echo ok"))
        write(machine, "/run/labfork/join.new", peers)
        sh(machine, "mv /run/labfork/join.new /run/labfork/join")


def kubectl(machines, args: str, deadline: float = 60 * SLOW) -> str:
    return sh(machines["server"], f"k3s kubectl {args}", deadline)


def healthy(machines, since: float | None = None) -> str:
    """Exactly two Ready nodes seen fresh, the workload available and answering from the worker."""
    def nodes():
        seen = json.loads(kubectl(machines, "get nodes -o json"))["items"]
        ready = [n["metadata"]["name"] for n in seen for c in n["status"]["conditions"]
                 if c["type"] == "Ready" and c["status"] == "True"]
        return sorted(ready) if sorted(ready) == sorted(NODES) and len(seen) == 2 else None

    eventually("two Ready nodes", 240, nodes)
    # A restored API server repeats the state of the capture: only a new pod proves the agent is back
    name = f"check-{secrets.token_hex(3)}"
    overrides = json.dumps({"spec": {"nodeName": "agent"}})
    kubectl(machines, f"run {name} --image={WORKLOAD} --image-pull-policy=Never --restart=Never --overrides='{overrides}' "
                      "-- sh -c 'wget -q -T 5 -O - http://web.demo.svc.cluster.local'")
    def answered():
        phase = kubectl(machines, f"get pod {name} -o jsonpath='{{.status.phase}}'")
        if phase == "Failed":
            kubectl(machines, f"delete pod {name} --now")
            kubectl(machines, f"run {name} --image={WORKLOAD} --image-pull-policy=Never --restart=Never --overrides='{overrides}' "
                              "-- sh -c 'wget -q -T 5 -O - http://web.demo.svc.cluster.local'")
        return kubectl(machines, f"logs {name}") if phase == "Succeeded" else None
    answer = eventually("a new pod on the agent reaches the service by DNS", 180, answered)
    kubectl(machines, f"delete pod {name} --now")
    return answer


FIXTURE = f"""
apiVersion: v1
kind: Namespace
metadata: {{name: demo}}
---
apiVersion: v1
kind: ConfigMap
metadata: {{name: state, namespace: demo}}
data: {{index.html: "baseline"}}
---
apiVersion: apps/v1
kind: Deployment
metadata: {{name: web, namespace: demo}}
spec:
  replicas: 1
  selector: {{matchLabels: {{app: web}}}}
  template:
    metadata: {{labels: {{app: web}}}}
    spec:
      nodeName: agent
      containers:
      - name: web
        image: {WORKLOAD}
        imagePullPolicy: IfNotPresent
        command: [httpd, -f, -p, "80", -h, /www]
        volumeMounts: [{{name: www, mountPath: /www}}]
      volumes: [{{name: www, configMap: {{name: state}}}}]
---
apiVersion: v1
kind: Service
metadata: {{name: web, namespace: demo}}
spec: {{selector: {{app: web}}, ports: [{{port: 80}}]}}
"""


def fork(name: str, points, keys) -> dict[str, Machine]:
    network = p.create_network(f"{name}-{run}", labels)
    def start(node):
        cpus, memory = SIZE[node]
        disk = p.copy_disk(points[node].disks["boot"], f"{name}-{node}-{run}", labels, 60)
        machine = p.create_machine(f"{name}-{node}-{run}", disk, network, cpus, memory, BOOT, False, labels, 60)
        warm(machine, memory)
        return machine
    machines = both(start)
    join(machines, keys)
    return machines


def main() -> int:
    out: dict = {"report": "probe-k3s", "run": run, "started": datetime.now(UTC).isoformat(), "start_mode": "disk", "warmed": bool(WARM),
                 "provider": p.version(), "steps": steps}
    code = 1
    try:
        token = secrets.token_hex(16)
        net = p.create_network(f"template-{run}", labels)
        def create(node):
            disk = p.create_boot_disk(IMAGE, "arm64", f"template-{node}-{run}", labels, 120)
            machine = p.create_machine(f"template-{node}-{run}", disk, net, *SIZE[node], BOOT, True, labels, 60)
            warm(machine, SIZE[node][1])
            return machine
        source = step("two machines on one network", lambda: both(create))
        keys = step("install K3s (checksum verified) and overlay keys", lambda: both(lambda n: install(n, source[n], token)))
        def bootstrap():
            join(source, keys)
            eventually("API", 180, lambda: kubectl(source, "get --raw /readyz"))
            eventually("agent registered", 120, lambda: kubectl(source, "get node agent -o name"))
            p.exec(source["agent"].id, ["k3s", "ctr", "images", "pull", WORKLOAD], 120 * SLOW).ok()
            write(source["server"], "/root/fixture.yaml", FIXTURE)
            kubectl(source, "apply -f /root/fixture.yaml")
            return healthy(source)
        out["baseline_answer"] = step("cold bootstrap to two Ready nodes and an answering workload", bootstrap)
        out["nodes"] = kubectl(source, "get nodes -o wide")

        def capture():
            for m in source.values():  # quiesce: stop K3s and its containers, then flush
                sh(m, "touch /run/labfork/hold; pkill -TERM -x k3s-server; pkill -TERM -x k3s-agent; sleep 3; "
                      "pkill -KILL containerd-shim; ! pgrep -x 'k3s-server|k3s-agent' && sync", 30)
            ids = both(lambda n: p.capture_point(source[n].id, f"{n}-{run}", labels))
            return both(lambda n: p.wait_point(ids[n], 120))
        points = step("quiesce and capture one point per node, all ready", capture)
        def drop():
            for m in source.values():
                p.stop(m.id, 60)
        step("stop the template machines", drop)

        a = step("fork lab A", lambda: fork("a", points, keys))
        step("lab A healthy", lambda: healthy(a))
        b = step("fork lab B", lambda: fork("b", points, keys))
        step("lab B healthy", lambda: healthy(b))

        def isolate():
            own = p.exec(a["agent"].id, ["sh", "-c", f"nc -z -w 3 {a['server'].address} 6443"], 15)
            other = p.exec(a["agent"].id, ["sh", "-c", f"nc -z -w 3 {b['server'].address} 6443"], 15)
            if own.code != 0 or other.code == 0:
                raise ProviderError(f"own API exit {own.code}, other lab's API exit {other.code}")
        step("A reaches its own API and not B's", isolate)

        def state(lab):
            return kubectl(lab, "get configmap state -n demo -o jsonpath='{.data.index\\.html}'")
        def damage():
            kubectl(b, "patch configmap state -n demo -p '{\"data\":{\"index.html\":\"B was here\"}}'")
            kubectl(a, "delete deployment web -n demo")
            kubectl(a, "patch configmap state -n demo -p '{\"data\":{\"index.html\":\"broken\"}}'")
        step("change B, break A", damage)
        a2 = step("replacement for A from the same points", lambda: fork("a2", points, keys))
        answer = step("replacement healthy", lambda: healthy(a2))
        def verify():
            seen = {"A replaced": state(a2), "A replaced answers": answer, "B": state(b)}
            if seen != {"A replaced": "baseline", "A replaced answers": "baseline", "B": "B was here"}:
                raise ProviderError(str(seen))
            return seen
        step("A is back at the baseline, B keeps its own change", verify)
        code = 0
    except Exception as error:
        out["error"] = str(error)
        for r in p.inventory(labels):
            if r.kind == "machine":
                try:
                    print(r.name, p.exec(r.id, ["sh", "-c", "grep -E \"level=(fatal|error)|labfork:\" /var/log/k3s.log | tail -n 8; tail -n 6 /var/log/k3s.log; free -m; wg show wg0 latest-handshakes"], 10).stdout[-2500:])
                except Exception as e:
                    print(r.name, e)
    finally:
        start = time.monotonic()
        removed, left = cleanup(p, labels)
        steps.append({"step": "cleanup leaves nothing", "status": "failed" if left else "passed",
                      "seconds": round(time.monotonic() - start, 2), "removed": count(removed), "left": left})
        print("cleanup", count(removed), left)
    out |= {"finished": datetime.now(UTC).isoformat(), "verdict": "failed" if code or left else "passed"}
    text = re.sub(r"K3S_TOKEN=\S+", "K3S_TOKEN=[removed]", json.dumps(out, indent=2))
    (ROOT / "docs/evidence/probe-k3s-disk.json").write_text(text + "\n")
    print("verdict:", out["verdict"])
    return 1 if left else code


sys.exit(main())
