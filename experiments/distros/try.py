"""By-hand feasibility of another Kubernetes distribution in a Virtax machine: install, capture a point, start a copy.

usage: uv run python experiments/distros/try.py NAME IMAGE CPUS MEMORY_MIB 'BOOT COMMAND' INSTALL.sh CHECK.sh
Prints one JSON line per step and writes distro-NAME.json in the current folder.
"""
import json
import sys
import time
import uuid
from pathlib import Path

from labfork.provider.virtax_sdk import VirtaxProvider

name, image, cpus, mem, boot, install, check = sys.argv[1:8]
p = VirtaxProvider()
run = uuid.uuid4().hex[:6]
L = {"owner": "labfork", "for": f"experiment-{name}", "run": run}
report: dict = {"experiment": name, "image": image, "steps": []}
RUN = "sh /root/{0}.sh >/root/{0}.log 2>&1; rc=$?; tail -30 /root/{0}.log; exit $rc"


def finish() -> int:
    for kind in ("machine", "point", "disk", "network"):
        for r in p.inventory(L):
            if r.kind != kind:
                continue
            try:
                if kind == "machine":
                    try:
                        p.stop(r.id, 30)
                    except Exception:  # noqa: BLE001, S110 - a machine that does not stop is removed anyway
                        pass
                p.remove(r)
            except Exception as error:  # noqa: BLE001
                print("left:", r.kind, r.name, str(error)[:200])
    Path(f"distro-{name}.json").write_text(json.dumps(report, indent=1))
    return 0 if all(s["ok"] for s in report["steps"]) else 1


def step(what, work):
    start = time.time()
    try:
        out, ok = work(), True
    except Exception as error:  # noqa: BLE001
        out, ok = f"{type(error).__name__}: {error}", False
    report["steps"].append({"step": what, "ok": ok, "seconds": round(time.time() - start, 1), "seen": str(out)[-3000:]})
    print(json.dumps(report["steps"][-1])[:3400], flush=True)
    if not ok:
        raise SystemExit(finish())
    return out


def sh(machine, script, deadline=600):
    done = p.exec(machine, ["sh", "-c", script], deadline)
    if done.code != 0:
        raise RuntimeError(f"exit {done.code}: {(done.stdout + done.stderr)[-2800:]}")
    return done.stdout.strip()


def put(machine, path, source):
    p.write_file(machine, path, Path(source).read_bytes(), 0o755)


net = step("network", lambda: p.create_network(f"x-{name}-{run}-net", L))
disk = step("boot disk from the image", lambda: p.create_boot_disk(image, "x86-64", f"x-{name}-{run}-boot", L, 300))
m = step("machine", lambda: p.create_machine(
    f"x-{name}-{run}", disk, net, int(cpus), int(mem), ["sh", "-c", boot], True, L, 120, dns=(name,)))
step("install", lambda: (put(m.id, "/root/install.sh", install), sh(m.id, RUN.format("install"), 1500))[1])
step("check on the source", lambda: (put(m.id, "/root/check.sh", check), sh(m.id, RUN.format("check")))[1])
step("egress off", lambda: p.set_egress(m.id, False))
point = step("capture a point", lambda: p.capture_point(m.id, f"x-{name}-{run}-point", L))
frozen = step("point ready", lambda: p.wait_point(point, 300)).disks
net2 = step("second network", lambda: p.create_network(f"x-{name}-{run}-net2", L))
copies = step("copy disks", lambda: {dev: p.copy_disk(d, f"x-{name}-{run}-copy-{dev}", L, 120) for dev, d in frozen.items()})
t0 = time.time()
m2 = step("start a copy from the point", lambda: p.start_from_point(
    f"x-{name}-{run}-copy", point, copies, net2, False, L, 120, dns=(name,)))
report["addresses"] = {"source": m.address, "copy": m2.address}
step("check on the copy", lambda: sh(m2.id, RUN.format("check")))
report["copy_healthy_after_seconds"] = round(time.time() - t0, 1)
print("copy healthy after", report["copy_healthy_after_seconds"], "s", report["addresses"])
raise SystemExit(finish())
