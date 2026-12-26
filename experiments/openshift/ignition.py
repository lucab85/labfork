#!/usr/bin/env python3
"""The files and units of the node's fixed inner network (labnet.sh), as Ignition and as a MachineConfig.

    ignition.py test KEY.pub                 an Ignition config for a plain live boot: the inner network and an SSH key
    ignition.py patch BOOTSTRAP.ign          add the inner network to the installer's bootstrap-in-place config
    ignition.py machineconfig                the MachineConfig that gives the installed node the same

The node's names: api, api-int and *.apps of CLUSTER.DOMAIN all answer the node's inner address.
"""

import base64
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).parent
CLUSTER, DOMAIN = "sno", "okd.test"
NODE, GATEWAY, HOSTNAME = "192.168.126.10", "192.168.126.1", "okd-sno"

LAB0 = f"""[connection]
id=lab0
type=ethernet
interface-name=lab0
autoconnect=true

[ethernet]
mtu=1450

[ipv4]
method=manual
address1={NODE}/24,{GATEWAY}
dns={NODE};

[ipv6]
method=disabled
"""

WAN = """[connection]
id=wan-dhcp
type=ethernet
autoconnect=true
autoconnect-priority=10
multi-connect=3

[match]
driver=virtio_net;

[ipv4]
method=auto
never-default=true
ignore-auto-dns=true
ignore-auto-routes=true

[ipv6]
method=disabled
"""

# NetworkManager leaves veth cards alone unless told otherwise (its udev rule 85-nm-unmanaged), and lab0 is one.
MANAGED = """[device-lab0]
match-device=interface-name:lab0
managed=1
"""
UDEV = 'SUBSYSTEM=="net", KERNEL=="lab0", ENV{NM_UNMANAGED}="0"\n'

# It listens on every address. Bound to the inner address alone (listen-address with bind-dynamic) it lost its
# listener in two boots of three, when OVN's bridge br-ex took the address over from lab0: no name resolved, no
# image was pulled, and the node stayed empty.
DNSMASQ = f"""# Answers the node's own names with its inner address; everything else goes to Virtax's name servers.
no-hosts
resolv-file=/etc/labnet/resolv.conf
cache-size=1000
address=/apps.{CLUSTER}.{DOMAIN}/{NODE}
address=/api.{CLUSTER}.{DOMAIN}/{NODE}
address=/api-int.{CLUSTER}.{DOMAIN}/{NODE}
"""

# The live image's first target during an install is not multi-user.target (the installer's node-image-overlay.target
# comes first and needs the network), so the units also start with NetworkManager.
UNITS = {
    "labnet.service": """[Unit]
Description=The node's fixed inner network (lab0)
Before=NetworkManager.service network-pre.target
Wants=network-pre.target

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/bin/labnet setup

[Install]
WantedBy=multi-user.target NetworkManager.service
""",
    "labnet-follow.service": """[Unit]
Description=Move the machine's cards into the namespace behind lab0
After=labnet.service NetworkManager.service
Requires=labnet.service

[Service]
ExecStart=/usr/local/bin/labnet follow
Restart=always
RestartSec=1

[Install]
WantedBy=multi-user.target NetworkManager.service
""",
    "labnet-dns.service": """[Unit]
Description=Name server for the node's own names
After=labnet.service
Requires=labnet.service
Before=network-online.target

[Service]
ExecStart=/usr/sbin/dnsmasq -k --conf-file=/etc/labnet/dnsmasq.conf
Restart=always
RestartSec=1

[Install]
WantedBy=multi-user.target NetworkManager.service
""",
}

# After a power cut CRI-O asks Multus for the network's state, Multus is a pod that waits for CRI-O, and the question ends
# only after 60 s: the time of CRI-O's own watchdog, which kills it every time (okd-project/okd#2361).
CRIO = "[Service]\nWatchdogSec=5min\n"


def data(text: str) -> str:
    return "data:text/plain;charset=utf-8;base64," + base64.b64encode(text.encode()).decode()


def files() -> list[dict]:
    wanted = [
        ("/usr/local/bin/labnet", (HERE / "labnet.sh").read_text(), 0o755),
        ("/etc/NetworkManager/system-connections/lab0.nmconnection", LAB0, 0o600),
        ("/etc/NetworkManager/system-connections/wan-dhcp.nmconnection", WAN, 0o600),
        ("/etc/NetworkManager/conf.d/10-labnet.conf", MANAGED, 0o644),
        ("/etc/udev/rules.d/90-labnet.rules", UDEV, 0o644),
        ("/etc/labnet/dnsmasq.conf", DNSMASQ, 0o644),
        ("/etc/hostname", HOSTNAME + "\n", 0o644),
    ]
    return [{"path": path, "mode": mode, "overwrite": True, "contents": {"source": data(text)}}
            for path, text, mode in wanted]


def units() -> list[dict]:
    return [{"name": name, "enabled": True, "contents": text} for name, text in UNITS.items()]


DEBUG = """[Unit]
Description=Show the inner network on the serial console (test config only)
After=labnet.service

[Service]
ExecStart=/bin/bash -c 'while :; do { date; ip -br addr; ip route; ip -n wan -br addr; ip -n wan route; \
nmcli -t -f GENERAL.STATE,DHCP4 device show; nmcli -t connection show; systemctl is-active labnet labnet-follow \
labnet-dns; journalctl -u labnet -u labnet-follow -u labnet-dns -n 12 --no-pager; } > /dev/ttyS0 2>&1; sleep 20; done'

[Install]
WantedBy=multi-user.target
"""


def test(key: str) -> dict:
    return {"ignition": {"version": "3.2.0"},
            "passwd": {"users": [{"name": "core", "sshAuthorizedKeys": [key.strip()]}]},
            "storage": {"files": files()},
            "systemd": {"units": [*units(), {"name": "labnet-debug.service", "enabled": True, "contents": DEBUG}]}}


def patch(path: str) -> dict:
    config = json.loads(pathlib.Path(path).read_text())
    ours = {entry["path"] for entry in files()}
    storage = config.setdefault("storage", {})
    storage["files"] = [entry for entry in storage.get("files", []) if entry["path"] not in ours] + files()
    config.setdefault("systemd", {}).setdefault("units", []).extend(units())
    return config


def machineconfig() -> dict:
    return {"apiVersion": "machineconfiguration.openshift.io/v1", "kind": "MachineConfig",
            "metadata": {"name": "99-master-labnet", "labels": {"machineconfiguration.openshift.io/role": "master"}},
            "spec": {"kernelArguments": ["console=ttyS0,115200n8"],  # Virtax shows the first serial port
                     "config": {"ignition": {"version": "3.2.0"}, "storage": {"files": files()},
                                "systemd": {"units": [*units(), {
                                    "name": "crio.service",
                                    "dropins": [{"name": "99-watchdog.conf", "contents": CRIO}]}]}}}}


def main() -> int:
    match sys.argv[1:]:
        case ["test", key]:
            made = test(pathlib.Path(key).read_text())
        case ["patch", path]:
            made = patch(path)
        case ["machineconfig"]:
            made = machineconfig()
        case _:
            print(__doc__, file=sys.stderr)
            return 2
    json.dump(made, sys.stdout, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
