#!/bin/sh
# Runs as the machine's command on every node.
#
# K3s knows a node by its address, and Virtax gives every fork new ones. So K3s never sees those: it lives on lab0, a VXLAN between
# the nodes of one lab, on which each node has the same address in every lab. This script points lab0 at where the other nodes are
# now, found by their Virtax DNS names. K3s and its connections go on after a fork as if nothing had happened (ADR-003).
#
# It never ends: if it did, the machine would stop and take K3s's log with it.
# While /run/labfork/hold exists K3s is frozen, which is how a capture is quiesced: with its server frozen, nothing writes.
set -eu
. /etc/labfork/node.env            # NAME ROLE ADDRESS SERVER PEERS("name=address …") K3S_TOKEN SERVERS NETPOL
# Go's garbage collector, twice as often as by default. What a lab writes is its own; the rest it shares with all copies. K3s writes its heap
# over and over, so a smaller heap is less memory for each lab: 289 MiB after 5 minutes, not 378, for no more CPU (BUGS.md, B37).
export GOGC="${GOGC:-50}"
export K3S_TOKEN
mountpoint -q /sys/fs/cgroup || mount -t cgroup2 none /sys/fs/cgroup
mkdir -p /run/labfork
mount --make-rshared /
# Virtax's guest kernel has no CONFIG_NFT_LOG, so the nft kind of iptables refuses the NFLOG rules of K3s's network policy
# controller, and policies are silently not enforced (BUGS.md, B13). The legacy kind has all it needs.
mkdir -p /opt/labfork/bin
for tool in iptables iptables-save iptables-restore ip6tables ip6tables-save ip6tables-restore; do
  ln -sf "$(command -v "$(echo $tool | sed 's/tables/tables-legacy/')")" /opt/labfork/bin/$tool
done
export PATH="/opt/labfork/bin:$PATH"
say() { echo "labfork: $(date +%T) $*" >>/var/log/k3s.log; }
ALL=00:00:00:00:00:00

inner() { # lab0, once eth0 is there
  [ ! -e /sys/class/net/lab0 ] || return 0
  mtu=$(cat /sys/class/net/eth0/mtu) || return 1
  ip link add lab0 mtu $((mtu - 50)) type vxlan id 77 dstport 4790 dev eth0 && ip addr add "$ADDRESS/24" dev lab0 && ip link set lab0 up
}
# LabFork says where the peers are when it lets a lab go on (/run/labfork/peers, "name=address" lines): asking DNS right after a
# restore often gets no answer at first, and K3s then waits seconds for nothing. Without that file, as in older versions, ask DNS.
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

pid= known=none frozen= waited=0 proxy=
while true; do
  # held and not told yet: nothing can use lab0, and a lookup that hangs would only delay the release
  if [ -z "$frozen" ] || [ ! -f /run/labfork/hold ] || [ -f /run/labfork/peers ]; then inner && follow || true; fi
  # The API for `wget`, on this machine only. It is captured with the server, so a fork need not start any client.
  if [ "$ROLE" = server ] && [ -s /etc/rancher/k3s/k3s.yaml ] && ! { [ -n "$proxy" ] && kill -0 "$proxy" 2>/dev/null; }; then
    /usr/local/bin/k3s kubectl proxy --address=127.0.0.1 --port=8001 >/dev/null 2>&1 &
    proxy=$!
  fi
  if [ -f /run/labfork/hold ]; then
    if [ -n "$pid" ] && [ -z "$frozen" ]; then kill -STOP "$pid" 2>/dev/null || true; frozen=1; waited=0; rm -f /run/labfork/peers; say "held"; fi  # a point must not carry addresses
    [ -f /run/labfork/held ] || { sync; touch /run/labfork/held; }
  elif [ -n "$pid" ] && [ -z "$frozen" ] && [ -f /run/labfork/restart ]; then
    # A template made from a copy of another (based_on): K3s reads its options, and the kubelet the machine's memory, only as they start.
    say "asked to start again"; kill "$pid" 2>/dev/null || true
    code=0; wait "$pid" || code=$?
    pid=; . /etc/labfork/node.env; rm -f /run/labfork/restart; say "k3s ended with $code"
  elif [ -n "$pid" ] && [ -z "$frozen" ] && ! kill -0 "$pid" 2>/dev/null; then
    code=0; wait "$pid" || code=$?
    pid=; say "k3s ended with $code"; sleep 1
  elif [ -z "$pid" ] || [ -n "$frozen" ]; then
    # let the nodes find each other first, but not for ever: a server must be able to start alone
    if ! met && [ $waited -lt 20 ]; then waited=$((waited + 1)); continue; fi
    rm -f /run/labfork/held
    if [ -n "$frozen" ]; then
      frozen=; say "going on"; kill -CONT "$pid" 2>/dev/null || true
    else
      if [ "$ROLE" = server ]; then
        # without traefik its CRDs are of no use, and K3s would try to install them again and again, in every fork
        mkdir -p /var/lib/rancher/k3s/server/manifests; touch /var/lib/rancher/k3s/server/manifests/gateway-api-crd.yaml.skip
        set -- server --tls-san server --write-kubeconfig-mode 600 --disable traefik,servicelb,metrics-server,local-storage --disable-helm-controller
        if [ "${NETPOL:-1}" = 0 ]; then set -- "$@" --disable-network-policy; fi
        # three or five servers keep their state in etcd, one member each: the first starts it, the others join the first
        if [ "${SERVERS:-1}" -gt 1 ]; then
          if [ "$NAME" = server ]; then set -- "$@" --cluster-init; else set -- "$@" --server "https://$SERVER:6443"; fi
        fi
      else
        set -- agent --server "https://$SERVER:6443"
      fi
      say "starting"
      /usr/local/bin/k3s "$@" --node-name "$NAME" --node-ip "$ADDRESS" --flannel-iface lab0 >>/var/log/k3s.log 2>&1 &
      pid=$!
    fi
  fi
  # Every look costs the host more than the machine: an idle lab is mostly wake-ups, and each is an exit to the host. A hold is only for a capture.
  if [ -n "$frozen" ]; then sleep 0.1; elif [ -z "$pid" ]; then sleep 0.5; else sleep 2; fi
done
