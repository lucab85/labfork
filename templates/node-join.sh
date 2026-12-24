#!/bin/sh
# Point this node's overlay at the peers of the lab it is in now. Repeatable, and safe while
# K3s runs. /run/labfork/join has one line per peer: <public key> <identity ip> <address>
set -eu
. /etc/labfork/node.env
if ! ip link show wg0 >/dev/null 2>&1; then
  ip link add wg0 type wireguard
  ip addr add "$IDENTITY_IP/$PREFIX" dev wg0
  ip link set wg0 mtu 1380 up
fi
wg set wg0 private-key /etc/labfork/wg.key listen-port 51820
while read -r key identity address; do
  wg set wg0 peer "$key" allowed-ips "$identity/32" endpoint "$address:51820" persistent-keepalive 15
done </run/labfork/join
