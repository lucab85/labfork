#!/bin/bash
# Runs as the machine's command on every node of a template whose image boots systemd (kubeadm on kindest/node, MicroShift).
#
# The same contract as node-boot.sh, for the same reasons (ADR-003): Kubernetes lives on lab0, a VXLAN between the nodes of one lab
# on which each node has the same address in every lab, and this script points lab0 at where the other nodes are now.
# While /run/labfork/hold exists everything under systemd is frozen, which is how a capture is quiesced.
#
# systemd needs to be PID 1 and, for kind's node image, an empty top cgroup. Virtax runs this command beside its own init, in the
# machine's real top cgroup. So systemd gets a PID, a mount and a cgroup namespace, rooted in the cgroup "node". That cgroup is also
# the handle for the hold: its freezer stops systemd, the kubelet, containerd and every container at once.
set -eu
. /etc/labfork/node.env            # NAME ROLE ADDRESS SERVER PEERS("name=address …") ENTRY
mountpoint -q /sys/fs/cgroup || mount -t cgroup2 none /sys/fs/cgroup
mount --make-rshared /
mount -t tmpfs tmpfs /run; mount -t tmpfs tmpfs /tmp
mkdir -p /run/labfork
for c in cpu cpuset memory pids io hugetlb; do echo +$c >/sys/fs/cgroup/cgroup.subtree_control 2>/dev/null || true; done
NODE=/sys/fs/cgroup/node
say() { echo "labfork: $(date +%T) $*" >>/var/log/labfork.log; }
ALL=00:00:00:00:00:00

# The process that enters the cgroup must be PID 1 of the new PID namespace: its parent would stay in the cgroup, and kind's
# kubelet unit refuses to start while the top cgroup (as systemd sees it) has a process.
container=podman unshare --pid --fork --mount-proc sh -c "mkdir -p $NODE; echo 1 >$NODE/cgroup.procs; exec unshare --cgroup sh -c \
  'umount -l /sys/fs/cgroup; mount -t cgroup2 none /sys/fs/cgroup; exec ${ENTRY:-} /sbin/init'" >/var/log/labfork-init.log 2>&1 &
say "systemd starting"

inner() { # lab0, once eth0 is there
  ip link show lab0 >/dev/null 2>&1 && return 0
  mtu=$(cat /sys/class/net/eth0/mtu) || return 1
  ip link add lab0 mtu $((mtu - 50)) type vxlan id 77 dstport 4790 dev eth0 && ip addr add "$ADDRESS/24" dev lab0 && ip link set lab0 up
}
where() {
  if [ -f /run/labfork/peers ]; then sed -n "s/^$1=//p" /run/labfork/peers; return; fi
  getent ahostsv4 "$1" 2>/dev/null | awk '{print $1; exit}'
}
follow() { # send lab0's traffic to where the peers are now
  now=
  for peer in $PEERS; do now="$now $(where "${peer%%=*}" || true)"; done
  [ "$now" != "$known" ] || return 0
  bridge fdb flush dev lab0 2>/dev/null || true
  for at in $now; do bridge fdb append $ALL dev lab0 dst "$at" 2>/dev/null || true; done
  ip neigh flush dev lab0 2>/dev/null || true
  known=$now; say "peers are at$now"
}
# busybox comes with the install; before it nothing is held
met() { for peer in $PEERS; do /usr/local/bin/busybox ping -c 1 -W 1 "${peer##*=}" >/dev/null 2>&1 || return 1; done; }

known=none frozen= waited=0 proxy=
while true; do
  if [ -z "$frozen" ] || [ ! -f /run/labfork/hold ] || [ -f /run/labfork/peers ]; then inner && follow || true; fi
  # The API for `wget`, on this machine only, outside the frozen cgroup: it holds no state.
  if [ "$ROLE" = server ] && [ -s /etc/kubernetes/admin.conf ] && ! { [ -n "$proxy" ] && kill -0 "$proxy" 2>/dev/null; }; then
    kubectl --kubeconfig /etc/kubernetes/admin.conf proxy --address=127.0.0.1 --port=8001 >/dev/null 2>&1 &
    proxy=$!
  fi
  if [ -f /run/labfork/hold ]; then
    if [ -z "$frozen" ]; then echo 1 >$NODE/cgroup.freeze; frozen=1; waited=0; rm -f /run/labfork/peers; say "held"; fi
    [ -f /run/labfork/held ] || { sync; touch /run/labfork/held; }
  elif [ -n "$frozen" ]; then
    if ! met && [ $waited -lt 20 ]; then waited=$((waited + 1)); continue; fi
    rm -f /run/labfork/held
    frozen=; say "going on"; echo 0 >$NODE/cgroup.freeze
  fi
  if [ -n "$frozen" ]; then sleep 0.1; else sleep 0.5; fi
done
