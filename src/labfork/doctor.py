"""FR-01: prove on the real provider that LabFork's building blocks work, then clean up.

Each check runs the real operation. A check that could not run is `blocked`, never passed.
"""

from __future__ import annotations

import platform
import subprocess
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from .cleanup import cleanup
from .domain.policy import mirrored
from .provider.base import Machine, Provider, ProviderError, Resource

# Alpine 3.25.1, pinned by digest (multi-architecture index)
IMAGE = "docker.io/library/alpine@sha256:deacde40308b959536d03736c06b3d40e090189155a25fe244ec5c606cf9dc2e"
LISTEN = "while true; do echo labfork | nc -l -p 8080; done"  # busybox nc, in every Alpine

HOST_PROBE = r"""
echo "os=$(. /etc/os-release; echo "$PRETTY_NAME")"; echo "arch=$(uname -m)"; echo "kernel=$(uname -r)"
echo "page_size=$(getconf PAGESIZE)"; test -c /dev/kvm && echo kvm=yes || echo kvm=no
test -d /lib/modules/$(uname -r)/build && echo headers=yes || echo headers=no
grep -q '^virtax_host ' /proc/modules && echo virtax_module=yes || echo virtax_module=no
grep -q '^labfork_kvm_cmo ' /proc/modules && echo cmo_workaround=yes || echo cmo_workaround=no
echo "virtualization=$(systemd-detect-virt || true)"; echo "cpus=$(nproc)"
echo "memory_mib=$(free -m | awk '/Mem:/{print $2}')"
"""


class Doctor:
    def __init__(self, provider: Provider, architecture: str, start: str = "memory", deadline: float = 60,
                 memory_mib: int = 256) -> None:
        """`start` is how forks begin: `memory` resumes the point, `disk` boots copies of its frozen disks."""
        self.start, self.memory_mib = start, memory_mib
        self.p, self.arch, self.deadline = provider, architecture, deadline
        self.run = uuid.uuid4().hex[:10]
        self.labels = {"owner": "labfork", "purpose": "doctor", "run": self.run}
        self.checks: list[dict[str, Any]] = []
        self.blocked = False

    def check(self, name: str, work: Callable[[], Any]) -> Any:
        """Run one check. After a failure, later checks are blocked."""
        if self.blocked:
            self.checks.append({"check": name, "status": "blocked"})
            return None
        start = time.monotonic()
        try:
            answer = work()
        except Exception as error:
            self.blocked = True
            self.checks.append({
                "check": name, "status": "failed", "seconds": round(time.monotonic() - start, 3),
                "reason": f"{type(error).__name__}: {error}",
            })
            return None
        entry = {"check": name, "status": "passed", "seconds": round(time.monotonic() - start, 3)}
        if isinstance(answer, (Machine, str, dict)):
            entry["detail"] = answer if not isinstance(answer, Machine) else {"id": answer.id, "address": answer.address}
        self.checks.append(entry)
        return answer

    def host(self, ssh: str) -> dict[str, str]:
        out = subprocess.run(["ssh", ssh, HOST_PROBE], capture_output=True, text=True, timeout=30, check=True).stdout
        facts = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
        kernel = tuple(int(x) for x in facts["kernel"].split("-")[0].split(".")[:2])
        wrong = [k for k in ("kvm", "headers", "virtax_module") if facts.get(k) != "yes"]
        if kernel < (6, 17):
            wrong.append("kernel older than 6.17")
        if facts["page_size"] != "4096":
            wrong.append("page size is not 4 KiB")
        if wrong:
            raise ProviderError(f"host is not fit: {', '.join(wrong)} ({facts})")
        return facts

    def examine(self, ssh: str | None = None) -> dict[str, Any]:
        started = datetime.now(UTC).isoformat()
        try:
            if ssh:
                self.check("host prerequisites", lambda: self.host(ssh))
            self.check("control API answers", self.p.version)
            self.cycle()
        finally:
            left = self.clean()
        passed = all(c["status"] == "passed" for c in self.checks)
        good = "go" if self.start == "memory" else "go-disk-only"
        return {
            "report": "doctor", "run": self.run, "started": started,
            "finished": datetime.now(UTC).isoformat(), "real_provider": self.p.real,
            "client": platform.platform(), "architecture": self.arch,
            "start_mode": self.start, "machine_memory_mib": self.memory_mib,
            "verdict": good if passed and not left else "blocked",
            "checks": self.checks, "left_behind": left,
        }

    def cycle(self) -> None:
        p, d, tag = self.p, self.deadline, self.run
        token, sentinel = uuid.uuid4().hex, uuid.uuid4().hex

        def sh(machine: Machine, script: str) -> str:
            return p.exec(machine.id, ["sh", "-c", script], d).ok().strip()

        home = self.check("create network", lambda: p.create_network(f"doctor-{tag}-home", self.labels))
        away = self.check("create second network", lambda: p.create_network(f"doctor-{tag}-away", self.labels))
        boot = self.check("disk from pinned image", lambda: p.create_boot_disk(
            mirrored(IMAGE), self.arch, f"doctor-{tag}", self.labels, 180))
        source = self.check("create machine", lambda: p.create_machine(
            f"doctor-{tag}-source", boot, home, 1, self.memory_mib, ["sh", "-c", LISTEN], False, self.labels, d))

        def prepare() -> str:
            # /run is a tmpfs: the token exists in the machine's memory only
            return sh(source, f"echo {token} > /run/token; echo {sentinel} > /root/sentinel; sync; uname -rm")

        self.check("exec: write memory token and disk sentinel", prepare)
        point = self.check("capture point", lambda: p.capture_point(source.id, f"doctor-{tag}", self.labels))
        ready = self.check("point is ready", lambda: p.wait_point(point, d).disks and point) and p.wait_point(point, d)

        def fork(name: str, network: str) -> Machine:
            copies = {n: p.copy_disk(k, f"doctor-{tag}-{name}-{n}", self.labels, d) for n, k in ready.disks.items()}
            if self.start == "disk":
                return p.create_machine(
                    f"doctor-{tag}-{name}", copies["boot"], network, 1, self.memory_mib,
                    ["sh", "-c", LISTEN], False, self.labels, d,
                )
            return p.start_from_point(f"doctor-{tag}-{name}", point, copies, network, False, self.labels, d)

        self.check("source changes after the capture", lambda: sh(
            source, "echo changed > /run/token; echo changed > /root/sentinel; sync"))
        inside = self.check("fork into the same network", lambda: fork("inside", home))
        outside = self.check("fork into another network", lambda: fork("outside", away))

        def carried() -> dict[str, str]:
            for machine in (inside, outside):
                if self.start == "memory" and (seen := sh(machine, "cat /run/token")) != token:
                    raise ProviderError(f"{machine.name}: memory token is {seen!r}")
                if (seen := sh(machine, "cat /root/sentinel")) != sentinel:
                    raise ProviderError(f"{machine.name}: disk sentinel is {seen!r}")
            memory = "restored in both forks" if self.start == "memory" else "NOT TESTED: disk start mode"
            return {"memory": memory, "disk": "restored in both forks"}

        self.check(f"forks carry the state of the capture ({self.start} start)", carried)

        def addresses() -> dict[str, str]:
            seen = {m.name or m.id: m.address or "" for m in (source, inside, outside)}
            if len(set(seen.values())) != 3 or "" in seen.values():
                raise ProviderError(f"addresses are not distinct: {seen}")
            return seen

        self.check("each machine has its own address", addresses)

        def isolated() -> dict[str, str]:
            reach = f"nc -w 3 {source.address} 8080 </dev/null"
            control = p.exec(inside.id, ["sh", "-c", reach], 15)
            if "labfork" not in control.stdout:
                raise ProviderError(f"positive control failed: same-network fork cannot reach the source: {control}")
            denied = p.exec(outside.id, ["sh", "-c", reach], 15)
            if "labfork" in denied.stdout or denied.code == 0:
                raise ProviderError(f"NOT ISOLATED: a fork on another network reached the source: {denied}")
            return {"same network": "reached", "other network": f"denied (exit {denied.code})"}

        self.check("networks isolate, against a positive control", isolated)

        def offline() -> str:
            seen = p.exec(outside.id, ["sh", "-c", "nc -w 3 1.1.1.1 443 </dev/null"], 15)
            if seen.code == 0:
                raise ProviderError("egress is not denied")
            p.set_egress(outside.id, True)
            control = p.exec(outside.id, ["sh", "-c", "nc -w 5 -z 1.1.1.1 443"], 15)
            if control.code != 0:
                raise ProviderError(f"positive control failed: no egress even when allowed: {control}")
            return "denied by default, reached once allowed"

        self.check("egress is denied by default", offline)

    def clean(self) -> list[str]:
        start = time.monotonic()
        try:
            removed, left = cleanup(self.p, self.labels, self.deadline)
        except Exception as error:
            removed, left = [], [f"cleanup itself failed: {type(error).__name__}: {error}"]
        self.checks.append({
            "check": "cleanup leaves nothing", "status": "failed" if left else "passed",
            "seconds": round(time.monotonic() - start, 3), "detail": count(removed),
        })
        return left


def count(resources: list[Resource]) -> dict[str, int]:
    kinds = [r.kind for r in resources]
    return {k: kinds.count(k) for k in sorted(set(kinds))}
