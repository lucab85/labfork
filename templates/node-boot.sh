#!/bin/sh
# Runs as the machine's command on every node. Nodes find each other by Virtax DNS name (ADR-002).
#
# K3s knows a node by its address, and a fork gets a new one. So this script starts K3s on the address
# eth0 has now, and starts it again whenever K3s ends or the address changes. That is all a fork needs.
#
# It never ends: if it did, the machine would stop and take K3s's log with it.
# While /run/labfork/hold exists K3s is kept down, which is how a capture is quiesced.
set -eu
. /etc/labfork/node.env            # NAME ROLE K3S_TOKEN
export K3S_TOKEN
mountpoint -q /sys/fs/cgroup || mount -t cgroup2 none /sys/fs/cgroup
mkdir -p /run/labfork
mount --make-rshared /
say() { echo "labfork: $(date +%T) $*" >>/var/log/k3s.log; }
address() { ip -4 -o addr show dev eth0 scope global | awk '{sub(/\/.*/, "", $4); print $4; exit}'; }

pid=
halt() { # K3s only: the pods' shims stay, and the next K3s adopts them
  [ -n "$pid" ] || return 0
  kill "$pid" 2>/dev/null || true
  i=0; while kill -0 "$pid" 2>/dev/null && [ $i -lt 100 ]; do sleep 0.1; i=$((i + 1)); done
  kill -9 "$pid" 2>/dev/null || true
  wait "$pid" 2>/dev/null || true
  pid=
}

while true; do
  now=$(address || true)
  if [ -f /run/labfork/hold ]; then
    if [ -n "$pid" ]; then say "held"; halt; fi
    rm -f /run/labfork/address; sync; touch /run/labfork/held
  elif [ -n "$pid" ] && ! kill -0 "$pid" 2>/dev/null; then
    code=0; wait "$pid" || code=$?
    pid=; say "k3s ended with $code"; sleep 1
  elif [ -n "$pid" ] && [ -n "$now" ] && [ "$now" != "$used" ]; then
    say "address changed from $used to $now"; halt
  elif [ -z "$pid" ] && [ -n "$now" ]; then
    rm -f /run/labfork/held
    if [ "$ROLE" = server ]; then
      # The network policy controller looks for the node's last recorded address and ends K3s when no interface has it.
      # After a fork none has, and K3s ends before the new address is recorded, for ever (BUGS.md, B10).
      set -- server --tls-san server --write-kubeconfig-mode 600 --disable traefik,servicelb,metrics-server \
        --disable-network-policy --disable-helm-controller
    else
      set -- agent --server https://server:6443
    fi
    used=$now; say "starting on $now"
    /usr/local/bin/k3s "$@" --node-name "$NAME" --node-ip "$now" --flannel-iface eth0 >>/var/log/k3s.log 2>&1 &
    pid=$!; echo "$now" >/run/labfork/address
  fi
  sleep 0.3
done
