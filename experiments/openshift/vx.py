#!/usr/bin/env python3
"""What the OpenShift experiment asks of Virtax, by name. Everything it makes carries the label owner=labfork.

    vx.py network NAME
    vx.py disk-url NAME URL               a disk that holds the raw image URL serves
    vx.py disk-new NAME GIB               an empty disk
    vx.py embed DISK IGNITION [KARG ...]  put an Ignition config (and kernel arguments) into a live image on a disk
    vx.py efi NAME BOOT CPUS GIB NETWORK [BLOCK=DISK ...]
    vx.py show NAME                       phase, address, devices
    vx.py console NAME                    the serial port, to standard output, until the machine ends
    vx.py type NAME SECONDS LINE ...      type lines into the serial port and show what it writes for SECONDS
    vx.py capture NAME POINT              a point of the running machine
    vx.py fork POINT NAME NETWORK         a new machine from the point, on copies of its disks
    vx.py stop NAME | start NAME | remove NAME | unplug NAME DEVICE
    vx.py hibernate NAME | wake NAME      put the machine's memory away and free its worker; carry on later
    vx.py pool
    vx.py clean                           remove every machine, point and disk this experiment made
"""

import pathlib
import sys
import time
from datetime import timedelta

import virtax

LABELS = {"owner": "labfork", "experiment": "openshift"}
client = virtax.Client()
G = 2**30


def until(look, seconds, what):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if (seen := look()) is not None:
            return seen
        time.sleep(0.5)
    raise SystemExit(f"timed out after {seconds} s waiting for {what}")


def one(kind, name):
    found = getattr(client, kind).list(name=name, labels={"owner": "labfork"})
    if len(found) != 1:
        raise SystemExit(f"{len(found)} {kind}s are named {name}")
    return found[0]


def disk_ready(disk, seconds=1800):
    def look():
        seen = client.disk.get(disk)
        if seen.failed:
            raise SystemExit(f"disk {disk} failed: {seen.failed}")
        return seen if seen.ready else None
    return until(look, seconds, f"disk {disk}")


def running(machine, seconds=300):
    def look():
        seen = client.machine.get(machine)
        if seen.called_off:
            raise SystemExit(f"machine called off: {seen.called_off.why}")
        return seen if seen.phase == "running" else None
    return until(look, seconds, f"machine {machine} to run")


def placed(create):
    """Right after a machine stops, hibernates or is removed, the worker still counts the memory it has just given
    back: asked at once, the cluster answers "no worker has room for the machine". Ask again until its report has
    caught up."""
    started = time.monotonic()

    def ask():
        try:
            return create()
        except virtax.Exhausted as refused:
            print("not yet:", refused, round(time.monotonic() - started, 1), "s", flush=True)
            time.sleep(2)
            return None
    return until(ask, 180, "a worker with room")


def show(seen):
    print(seen.id, seen.name, seen.phase, "waiting:", getattr(seen, "waiting", None))
    for device in seen.shape.devices:
        if isinstance(device, virtax.NetDevice):
            print("  net", device.name, device.network, device.address)
        else:
            print("  block", device.name, device.disk)


def main(args):
    match args:
        case ["network", name]:
            found = client.network.list(name=name, labels={"owner": "labfork"})
            print(found[0].id if found else client.network.create(name=name, labels=LABELS).id)
        case ["disk-url", name, url]:
            started = time.monotonic()
            disk = disk_ready(client.disk.from_url(url, name=name, labels=LABELS).id)
            print(disk.id, disk.size / G, "GiB", round(time.monotonic() - started, 1), "s")
        case ["disk-new", name, gib]:
            disk = disk_ready(client.disk.create(int(gib) * G, name=name, labels=LABELS).id)
            print(disk.id, disk.size / G, "GiB")
        case ["embed", disk, ignition, *kargs]:
            # A machine cannot fetch from the cluster's own host, and a disk is fetched only from a public address:
            # so the live image comes from its public mirror, and the private config is written into it in a machine.
            tool = client.disk.from_image("quay.io/coreos/coreos-installer:release", name="okd-embed", labels=LABELS)
            boot = disk_ready(tool.id, 300)
            made = client.machine.create(
                virtax.FromOci(disk=boot.id, says=boot.says), name="okd-embed", cpus=2, memory=4 * G,
                command=["sleep", "infinity"], labels=LABELS,
                devices=[virtax.BlockDevice(name="iso", disk=one("disk", disk).id)])
            running(made.id)
            client.fs.write(made.id, "/config.ign", pathlib.Path(ignition).read_bytes(), mode=0o600)
            find = 'for d in /sys/block/vd*; do [ "$(cat $d/serial)" = iso ] && echo /dev/${d##*/}; done'
            # coreos-installer reads a block device as an image of no length: work on a file and write it back
            embed = "dd if=$D of=/dev/shm/live.iso bs=4M status=none && " \
                    "coreos-installer iso ignition embed -f -i /config.ign /dev/shm/live.iso"
            if kargs:
                embed += " && coreos-installer iso kargs modify " + " ".join(f"--append={k}" for k in kargs)
                embed += " /dev/shm/live.iso"
            embed += " && dd if=/dev/shm/live.iso of=$D bs=4M conv=fsync status=none"
            steps = [["sh", "-ec", f"D=$({find}); echo $D; {embed}"]]
            steps.append(["sync"])
            code = 0
            for step in steps:
                with client.inside.exec(made.id, step, timeout=timedelta(seconds=300)) as ran:
                    ran.end()
                    for written in ran:
                        match written:
                            case virtax.Output(bytes=data) | virtax.Errors(bytes=data):
                                sys.stdout.write(data.decode(errors="replace"))
                            case virtax.Exited(code=code):
                                print(step[0], "->", code)
                if code:
                    break
            client.machine.stop(made.id, force=True)
            until(lambda: client.machine.get(made.id).phase == "stopped" or None, 120, "the stop")
            client.machine.remove(made.id, disks="boot")
            return code
        case ["efi", name, boot, cpus, gib, network, *blocks]:
            devices = [virtax.NetDevice(name="eth0", network=one("network", network).id)]
            for block in blocks:
                device, disk = block.split("=")
                devices.append(virtax.BlockDevice(name=device, disk=one("disk", disk).id))
            start = virtax.FromEfi(disk=one("disk", boot).id, architecture="x86-64")
            made = placed(lambda: client.machine.create(start, name=name, cpus=int(cpus), memory=int(gib) * G,
                                                        devices=devices, labels=LABELS))
            show(running(made.id))
        case ["show", name]:
            show(one("machine", name))
        case ["console", name]:
            for chunk in client.machine.console(one("machine", name).id):
                sys.stdout.buffer.write(chunk.bytes)
                sys.stdout.buffer.flush()
        case ["type", name, seconds, *lines]:
            import threading
            stream = client.machine.console(one("machine", name).id)

            def show_all():
                for chunk in stream:
                    sys.stdout.buffer.write(chunk.bytes)
                    sys.stdout.buffer.flush()
            threading.Thread(target=show_all, daemon=True).start()
            for line in lines:
                stream.send(virtax.Chunk(bytes=(line + "\n").encode()))
                time.sleep(1.5)
            time.sleep(float(seconds))
        case ["capture", name, point]:
            started = time.monotonic()
            taken = client.machine.capture(one("machine", name).id, name=point, labels=LABELS)

            def look():
                seen = client.point.get(taken.id)
                if seen.failed:
                    raise SystemExit(f"point failed: {seen.failed}")
                return seen if seen.ready else None
            until(look, 900, "the point")
            print(taken.id, "ready after", round(time.monotonic() - started, 1), "s")
        case ["fork", point, name, network]:
            started = time.monotonic()
            taken = one("point", point)
            # The point's own disks, frozen when it was taken. The shape names the machine's disks, which may have been
            # written since: memory of one moment on a disk of a later one. 0.1.22 refuses that, 0.1.21 did not.
            frozen = {disk.name: disk.disk for disk in taken.disks}
            disks, devices = {}, []
            for device in taken.shape.devices:
                if isinstance(device, virtax.NetDevice):
                    devices.append(virtax.NetDevice(name=device.name, network=one("network", network).id))
                    continue
                copy = client.disk.copy(frozen[device.name], name=f"{name}-{device.name}", labels=LABELS)
                disks[device.name] = disk_ready(copy.id, 120).id
                if device.name != "boot":
                    devices.append(virtax.BlockDevice(name=device.name, disk=disks[device.name]))
            made = placed(lambda: client.machine.create(
                virtax.FromPoint(point=taken.id, disk=disks["boot"]), name=name, devices=devices, labels=LABELS))
            seen = running(made.id)
            print("running after", round(time.monotonic() - started, 1), "s")
            show(seen)
        case ["stop", name]:
            client.machine.stop(one("machine", name).id)
            until(lambda: client.machine.get(one("machine", name).id).phase == "stopped" or None, 120, "the stop")
        case ["start", name]:
            client.machine.start(one("machine", name).id)
            show(running(one("machine", name).id))
        case ["hibernate", name]:
            started = time.monotonic()
            machine = one("machine", name)
            client.machine.hibernate(machine.id)
            until(lambda: client.machine.get(machine.id).phase == "hibernated" or None, 600, "the hibernate")
            print("hibernated after", round(time.monotonic() - started, 1), "s")
        case ["wake", name]:
            started = time.monotonic()
            machine = one("machine", name)
            client.machine.wake(machine.id)
            show(running(machine.id, 600))
            print("running after", round(time.monotonic() - started, 1), "s")
        case ["remove", name]:
            machine = one("machine", name)
            if machine.phase != "stopped":
                client.machine.stop(machine.id, force=True)
                until(lambda: client.machine.get(machine.id).phase == "stopped" or None, 120, "the stop")
            print(client.machine.remove(machine.id, disks="all"))
        case ["unplug", name, device]:
            print(client.machine.unplug(one("machine", name).id, device))
        case ["pool"]:
            pool = client.cluster.pool()
            print("reserve GiB", pool.reserve / G)
            for volume in pool.volumes:
                print(volume.volume, "size", volume.size / G, "used", round(volume.used / G, 2))
        case ["clean"]:
            for machine in client.machine.list(labels=LABELS):
                if machine.phase != "stopped":
                    client.machine.stop(machine.id, force=True)
                    until(lambda m=machine: client.machine.get(m.id).phase == "stopped" or None, 120, "the stop")
                print(client.machine.remove(machine.id))
            for point in client.point.list(labels=LABELS):
                print(client.point.remove(point.id))
            for disk in client.disk.list(labels=LABELS):
                print(client.disk.remove(disk.id))
            for network in client.network.list(labels=LABELS):
                print(client.network.remove(network.id))
        case _:
            print(__doc__, file=sys.stderr)
            return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
