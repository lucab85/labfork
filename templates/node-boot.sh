#!/bin/sh
# Runs as the machine's command on every node. Its state is on the boot disk, so a machine
# started from a copy of a captured disk comes back as the same Kubernetes node.
#
# K3s is bound to a stable address on wg0. The provider's address differs in every lab, so a
# start waits (quarantined) until the orchestrator writes this lab's peers to /run/labfork.
#
# This script never ends: if it did, the machine would stop and take K3s's log with it.
# While /run/labfork/hold exists K3s is kept down, which is how a capture is quiesced.
set -eu
. /etc/labfork/node.env            # NAME ROLE IDENTITY_IP SERVER_IP PREFIX K3S_TOKEN
mountpoint -q /sys/fs/cgroup || mount -t cgroup2 none /sys/fs/cgroup
mkdir -p /run/labfork
mount --make-rshared /
while [ ! -f /run/labfork/join ]; do sleep 0.1; done
/opt/labfork/join.sh
if [ "$ROLE" = server ]; then
  set -- server --tls-san "$IDENTITY_IP" --write-kubeconfig-mode 600 \
    --disable traefik,servicelb,metrics-server
else
  set -- agent --server "https://$SERVER_IP:6443"
fi
export K3S_TOKEN
while true; do
  if [ -f /run/labfork/hold ]; then sleep 0.2; continue; fi
  code=0
  /usr/local/bin/k3s "$@" --node-name "$NAME" --node-ip "$IDENTITY_IP" --flannel-iface wg0 \
    >>/var/log/k3s.log 2>&1 || code=$?
  echo "labfork: k3s ended with $code" >>/var/log/k3s.log
  sleep 1
done
