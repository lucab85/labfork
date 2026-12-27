#!/bin/bash
# Install OKD, or Red Hat OpenShift, on a single node in a Virtax efi machine. Run on the Virtax host, in the folder that holds openshift-install,
# oc, key.pub and this folder as openshift/. Needs VIRTAX_API and VIRTAX_API_KEY, and python with the virtax SDK as $PY.
#
# The machine has two disks: an empty one, first, and the live image, second. The firmware finds nothing to boot on
# the first and boots the live image, which installs the node on the first disk and restarts; the firmware then boots
# the first disk. No QEMU and no second hypervisor take part.
#
# OpenShift: use openshift-install and oc of Red Hat's release, and PULL_SECRET=FILE with your own pull secret. Its
# cloud.openshift.com entry is left out, so the cluster sends no telemetry (KEEP_TELEMETRY=1 keeps it). The secret ends
# up in sno/, on the node's disk and in every point of it: remove them all, and publish none of them.
set -eu
umask 077
PY=${PY:-python3}
VX="$PY openshift/vx.py"
CPUS=${CPUS:-8} MEMORY_GIB=${MEMORY_GIB:-24} DISK_GIB=${DISK_GIB:-100}
say() { echo "$(date -u +%T) $*"; }

[ -e sno ] && mv sno "sno.$(date +%s)"
mkdir -m 700 sno
sed "s|SSH_PUBLIC_KEY|$(cat key.pub)|" openshift/install-config.yaml > sno/install-config.yaml
if [ -n "${PULL_SECRET:-}" ]; then
    python3 - "$PULL_SECRET" sno/install-config.yaml <<'PY'
import json, os, pathlib, sys
secret = json.loads(pathlib.Path(sys.argv[1]).read_text())
if not os.environ.get("KEEP_TELEMETRY"):
    secret["auths"].pop("cloud.openshift.com", None)
config = pathlib.Path(sys.argv[2])
lines = [line for line in config.read_text().splitlines() if not line.startswith("pullSecret:")]
config.write_text("\n".join([*lines, "pullSecret: " + json.dumps(json.dumps(secret))]) + "\n")
PY
fi
./openshift-install create manifests --dir sno
python3 openshift/ignition.py machineconfig > sno/openshift/99-master-labnet.yaml
./openshift-install create single-node-ignition-config --dir sno
python3 openshift/ignition.py patch sno/bootstrap-in-place-for-live-iso.ign > sno/live.ign
say "config made: $(wc -c < sno/live.ign) bytes"

ISO=$(./openshift-install coreos print-stream-json | jq -r '.architectures.x86_64.artifacts.metal.formats.iso.disk.location')
$VX network okd >/dev/null 2>&1 || true
$VX disk-url okd-iso "$ISO"
$VX embed okd-iso sno/live.ign console=ttyS0,115200n8
$VX disk-new okd-boot "$DISK_GIB"
$VX efi okd okd-boot "$CPUS" "$MEMORY_GIB" okd iso=okd-iso | tee sno/machine.txt
say "machine started"
