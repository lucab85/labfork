"""Can two real Virtax machines be a K3s lab that forks and resets? Straight-line proof, native DNS (ADR-002).

usage: probe_k3s.py [--start memory|disk] [--slow N] [--report PATH]
"""

import argparse
import json
import re
import sys
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path

from labfork.cleanup import cleanup
from labfork.domain.manifest import Budget, load
from labfork.k3s import BOOT, Cluster
from labfork.provider.base import ProviderError
from labfork.provider.virtax_sdk import VirtaxProvider

ROOT = Path(__file__).parent.parent
ask = argparse.ArgumentParser()
ask.add_argument("--start", choices=("memory", "disk"), default="memory")
ask.add_argument("--slow", type=float, default=1)
ask.add_argument("--report", type=Path)
args = ask.parse_args()

manifest = load(ROOT / "templates/k3s-two-node.yaml")
manifest.check_budget(Budget())
nodes = {n.name: n for n in manifest.nodes}
run = uuid.uuid4().hex[:8]
labels = {"owner": "labfork", "purpose": "probe-k3s", "run": run}
p, steps, clusters = VirtaxProvider(), [], {}


def step(name, work):
    start, entry = time.monotonic(), {"step": name}
    steps.append(entry)
    try:
        answer = work()
        entry["status"] = "passed"
        return answer
    except Exception as error:
        entry |= {"status": "failed", "reason": f"{type(error).__name__}: {error}"}
        raise
    finally:
        entry["seconds"] = round(time.monotonic() - start, 1)
        print(f"{entry['status']:7}{entry['seconds']:8.1f}s  {name}" + (f"\n        {entry['reason'][:600]}" if "reason" in entry else ""), flush=True)


def lab(name, make):
    with ThreadPoolExecutor(len(nodes)) as pool:
        machines = dict(zip(nodes, pool.map(make, nodes), strict=True))
    clusters[name] = Cluster(p, manifest, machines, args.slow)
    return clusters[name]


def template():
    net = p.create_network(f"template-{run}", labels)
    def make(n):
        disk = p.create_boot_disk(manifest.image, manifest.architecture, f"template-{n}-{run}", labels, 180 * args.slow)
        return p.create_machine(f"template-{n}-{run}", disk, net, nodes[n].cpus, nodes[n].memory_mib, BOOT, True, labels, 90 * args.slow, dns=(n,))
    return lab("template", make)


def fork(name, points):
    net = p.create_network(f"{name}-{run}", labels)
    def make(n):
        copies = {d: p.copy_disk(k, f"{name}-{n}-{d}-{run}", labels, 90 * args.slow) for d, k in points[n].disks.items()}
        if args.start == "memory":
            return p.start_from_point(f"{name}-{n}-{run}", points[n].id, copies, net, False, labels, 90 * args.slow, dns=(n,))
        return p.create_machine(f"{name}-{n}-{run}", copies["boot"], net, nodes[n].cpus, nodes[n].memory_mib, BOOT, False, labels, 90 * args.slow, dns=(n,))
    made = lab(name, make)
    made.release()
    return made


def state(c):
    return c.kubectl("get configmap state -n demo -o jsonpath='{.data.index\\.html}'")


def deployments(c):
    return len(c.kubectl("get deployments -n demo -o name").split())


def set_state(c, text):
    c.kubectl(f"patch configmap state -n demo -p '{{\"data\":{{\"index.html\":\"{text}\"}}}}'")


out = {"report": "probe-k3s", "run": run, "started": datetime.now(UTC).isoformat(), "start_mode": args.start, "slow": args.slow, "provider": p.version(), "steps": steps}
failed = True
try:
    t = step("template: two machines on one network", template)
    step("template: install K3s, checksum verified", t.install)
    step("template: API, both nodes, fixture workload", t.seed)
    out["template"] = step("template: healthy", t.healthy)

    def capture():
        t.hold()
        ids = {n: p.capture_point(m.id, f"{n}-{run}", labels) for n, m in t.machines.items()}
        return {n: p.wait_point(i, 300 * args.slow) for n, i in ids.items()}
    points = step("capture: K3s held on every node, one point each", capture)
    step("template: stopped", lambda: [p.stop(m.id, 90 * args.slow) for m in t.machines.values()])

    a = step("fork A", lambda: fork("a", points))
    out["a"] = step("fork A: healthy on its own addresses", a.healthy)
    b = step("fork B", lambda: fork("b", points))
    out["b"] = step("fork B: healthy on its own addresses", b.healthy)

    def isolated():
        reach = "nc -z -w 3 {} 6443"
        own = p.exec(a.machines["agent"].id, ["sh", "-c", reach.format(a.machines["server"].address)], 20)
        other = p.exec(a.machines["agent"].id, ["sh", "-c", reach.format(b.machines["server"].address)], 20)
        if own.code != 0 or other.code == 0:
            raise ProviderError(f"own API: exit {own.code}; other lab's API: exit {other.code}")
    step("A reaches its own API and not B's", isolated)

    def damage():
        set_state(b, "B was here")
        a.kubectl("delete deployment web -n demo")
        set_state(a, "broken")
        seen = (state(a), deployments(a), state(b), deployments(b))
        if seen != ("broken", 0, "B was here", 1):
            raise ProviderError(str(seen))
    step("break A, change B", damage)

    a2 = step("reset A: replacement from the same points", lambda: fork("a2", points))
    out["a2"] = step("reset A: replacement healthy", a2.healthy)

    def verify():
        seen = {"A": state(a2), "A deployments": deployments(a2), "A answers": out["a2"]["workload answers"], "B": state(b), "B deployments": deployments(b)}
        if seen != {"A": "baseline", "A deployments": 1, "A answers": "baseline", "B": "B was here", "B deployments": 1}:
            raise ProviderError(str(seen))
        return seen
    out["after_reset"] = step("A is at the baseline, B keeps its change", verify)
    failed = False
except Exception as error:
    out["error"] = f"{type(error).__name__}: {error}"
    out["diagnosis"] = {name: c.diagnose() for name, c in list(clusters.items())[-1:]}
    print(json.dumps(out["diagnosis"], indent=1).replace("\\n", "\n"))
finally:
    removed, left = cleanup(p, labels, 120 * args.slow)
    out |= {"removed": dict(Counter(r.kind for r in removed)), "left_behind": left, "finished": datetime.now(UTC).isoformat(),
            "verdict": "failed" if failed or left else "passed"}
    print("cleanup", out["removed"], left)
text = re.sub(r"K3S_TOKEN=\S+", "K3S_TOKEN=[removed]", json.dumps(out, indent=2))
path = args.report or ROOT / f"docs/evidence/probe-k3s-{manifest.architecture}-{args.start}.json"
path.write_text(text + "\n")
print("verdict:", out["verdict"])
sys.exit(1 if failed or left else 0)
