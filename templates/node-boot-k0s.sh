#!/bin/sh
# Runs as the machine's command on every node of a k0s template. The same idea as node-boot.sh: k0s lives on lab0, a VXLAN
# between the nodes of one lab on which each node has the same address in every lab, and this script points lab0 at where the
# other nodes are now.
#
# What differs from K3s:
# - k0s starts etcd, the API server, the kubelet and containerd as processes of their own. They all sit in the cgroup "node",
#   and a hold freezes that cgroup. Pods have their cgroups beside it and go on, as they do in a K3s template.
# - k0s writes the kubelet's first kubeconfig under /run/user/0, which an init system would have made. Without that folder the
#   controller starts everything, fails after about a minute and says only "context canceled".
# - a worker starts once LabFork has put the token of this cluster in /etc/labfork/k0s.token.
set -eu
. /etc/labfork/node.env            # NAME ROLE ADDRESS SERVER PEERS("name=address …")
mountpoint -q /sys/fs/cgroup || mount -t cgroup2 none /sys/fs/cgroup
mkdir -p /run/labfork /run/user/0 /sys/fs/cgroup/node
mount --make-rshared /
hostname "$NAME"                   # k0s names the node after the host
LOG=/var/log/k0s.log
say() { echo "labfork: $(date +%T) $*" >>$LOG; }
ALL=00:00:00:00:00:00

inner() { # lab0, once eth0 is there
  ip link show lab0 >/dev/null 2>&1 && return 0
  mtu=$(cat /sys/class/net/eth0/mtu) || return 1
  ip link add lab0 mtu $((mtu - 50)) type vxlan id 77 dstport 4790 dev eth0 && ip addr add "$ADDRESS/24" dev lab0 && ip link set lab0 up
}
where() {
  if [ -f /run/labfork/peers ]; then sed -n "s/^$1=//p" /run/labfork/peers; return; fi
  nslookup -type=a "$1" 2>/dev/null | awk '/^Name:/{n=1} n&&/^Address/{print $NF; exit}'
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
met() { for peer in $PEERS; do ping -c 1 -W 1 "${peer##*=}" >/dev/null 2>&1 || return 1; done; }
freeze() { echo "$1" >/sys/fs/cgroup/node/cgroup.freeze; }

pid= known=none frozen= waited=0 proxy=
while true; do
  if [ -z "$frozen" ] || [ ! -f /run/labfork/hold ] || [ -f /run/labfork/peers ]; then inner && follow || true; fi
  # The API for `wget`, on this machine only. It is captured with the server, so a fork need not start any client.
  if [ "$ROLE" = server ] && [ -s /var/lib/k0s/pki/admin.conf ] && ! { [ -n "$proxy" ] && kill -0 "$proxy" 2>/dev/null; }; then
    /usr/local/bin/k0s kubectl proxy --address=127.0.0.1 --port=8001 >/dev/null 2>&1 &
    proxy=$!
  fi
  if [ -f /run/labfork/hold ]; then
    if [ -n "$pid" ] && [ -z "$frozen" ]; then freeze 1; frozen=1; waited=0; rm -f /run/labfork/peers; say "held"; fi  # a point must not carry addresses
    [ -f /run/labfork/held ] || { sync; touch /run/labfork/held; }
  elif [ -n "$pid" ] && [ -z "$frozen" ] && ! kill -0 "$pid" 2>/dev/null; then
    code=0; wait "$pid" || code=$?
    pid=; say "k0s ended with $code"; sleep 1
  elif [ -z "$pid" ] || [ -n "$frozen" ]; then
    # let the nodes find each other first, but not for ever: a controller must be able to start alone
    if ! met && [ $waited -lt 20 ]; then waited=$((waited + 1)); continue; fi
    rm -f /run/labfork/held
    if [ -n "$frozen" ]; then
      frozen=; say "going on"; freeze 0
    elif ip link show lab0 >/dev/null 2>&1; then
      if [ "$ROLE" = server ]; then
        set -- controller --enable-worker --no-taints -c /etc/k0s/k0s.yaml
      elif [ -s /etc/labfork/k0s.token ]; then
        set -- worker --token-file /etc/labfork/k0s.token
      else
        sleep 0.5; continue
      fi
      say "starting"
      # the guest kernel has no CONFIG_NFT_LOG, which kube-router's network policies need of the nft kind (BUGS.md, B13)
      sh -c 'echo $$ >/sys/fs/cgroup/node/cgroup.procs; exec /usr/local/bin/k0s "$@"' k0s "$@" \
        "--kubelet-extra-args=--node-ip=$ADDRESS" --iptables-mode=legacy >>$LOG 2>&1 &
      pid=$!
    fi
  fi
  if [ -n "$frozen" ]; then sleep 0.1; else sleep 0.5; fi
done
