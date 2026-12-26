#!/bin/bash
# Install OKD single node in a Virtax efi machine. Run on the Virtax host, in the folder that holds openshift-install,
# oc, key.pub and this folder as openshift/. Needs VIRTAX_API and VIRTAX_API_KEY, and python with the virtax SDK as $PY.
#
# The machine has two disks: an empty one, first, and the live image, second. The firmware finds nothing to boot on
# the first and boots the live image, which installs the node on the first disk and restarts; the firmware then boots
# the first disk. No QEMU and no second hypervisor take part.
set -eu
PY=${PY:-python3}
VX="$PY openshift/vx.py"
CPUS=${CPUS:-8} MEMORY_GIB=${MEMORY_GIB:-24} DISK_GIB=${DISK_GIB:-100}
say() { echo "$(date -u +%T) $*"; }

[ -e sno ] && mv sno "sno.$(date +%s)"
mkdir sno
sed "s|SSH_PUBLIC_KEY|$(cat key.pub)|" openshift/install-config.yaml > sno/install-config.yaml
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
