"""Do two labs forked from the same points find their own nodes by the same DNS names? Real Virtax, disk start."""

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

from labfork.cleanup import cleanup
from labfork.doctor import IMAGE, LISTEN
from labfork.provider.virtax_sdk import VirtaxProvider

run = uuid.uuid4().hex[:8]
labels = {"owner": "labfork", "purpose": "probe-dns", "run": run}
p = VirtaxProvider()
out = {"report": "probe-dns", "run": run, "started": datetime.now(UTC).isoformat(), "start_mode": "disk", "provider": p.version()}


def lookup(machine, name):
    r = p.exec(machine.id, ["sh", "-c", f"nslookup -type=a {name} | awk '/^Name/{{f=1}} f&&/^Address/{{print $NF}}'"], 20)
    return r.stdout.split()


def lab(name, disks):
    net = p.create_network(f"{name}-{run}", labels)
    return {n: p.create_machine(f"{name}-{n}-{run}", disks[n], net, 1, 256, ["sh", "-c", LISTEN], False, labels, 60, dns=(n,))
            for n in ("server", "agent")}


try:
    source = lab("template", {n: p.create_boot_disk(IMAGE, "arm64", f"t-{n}-{run}", labels, 120) for n in ("server", "agent")})
    points = {n: p.wait_point(p.capture_point(m.id, f"{n}-{run}", labels), 60) for n, m in source.items()}
    labs = {"template": source}
    for name in ("a", "b"):
        labs[name] = lab(name, {n: p.copy_disk(points[n].disks["boot"], f"{name}-{n}-{run}", labels, 60) for n in points})
    seen, good = {}, True
    for name, machines in labs.items():
        for asks, wants in (("agent", "server"), ("server", "agent")):
            got, right = lookup(machines[asks], wants), [machines[wants].address]
            reached = "labfork" in p.exec(machines[asks].id, ["sh", "-c", f"nc -w 3 {wants} 8080 </dev/null"], 15).stdout
            seen[f"{name}: {asks} asks for {wants}"] = {"answer": got, "own node": right, "reached by name": reached}
            good &= got == right and reached
    others = [labs[o]["server"].address for o in ("template", "b")]
    denied = [p.exec(labs["a"]["agent"].id, ["sh", "-c", f"nc -w 3 {o} 8080 </dev/null"], 15).stdout == "" for o in others]
    out |= {"lookups": seen, "a cannot reach other labs' servers": denied, "verdict": "passed" if good and all(denied) else "failed"}
except Exception as error:
    out |= {"verdict": "failed", "error": f"{type(error).__name__}: {error}"}
finally:
    out["left_behind"] = cleanup(p, labels)[1]
text = json.dumps(out, indent=2)
print(text)
Path("docs/evidence/probe-dns-disk.json").write_text(text + "\n")
