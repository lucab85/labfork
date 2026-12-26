#!/bin/bash
# The fixed inner network of an OKD node in a Virtax efi machine.
#
# OpenShift sees one card, lab0, with the address 192.168.126.10 and the gateway 192.168.126.1: the same in every copy
# of the machine. The machine's real cards (virtio) end up in the network namespace "wan", which translates between
# lab0 and the address Virtax gave. NetworkManager asks Virtax for that address by DHCP (connection "wan-dhcp", which
# takes no default route and no name servers); the loop below reads the answer, moves the card into "wan" and sets the
# address there. A copy started from a point gets a new card with a new address: the same loop takes it, and nothing
# OpenShift knows changes.
#
#   labnet setup    make the namespace and lab0 (once, before NetworkManager)
#   labnet follow   move every virtio card that has an answer into the namespace (runs for ever)
set -u
NODE=192.168.126.10
GATEWAY=192.168.126.1
mkdir -p /run/labnet /etc/labnet
[ -f /etc/labnet/resolv.conf ] || : > /etc/labnet/resolv.conf

setup() {
    ip netns list | grep -q '^wan' && return 0
    ip netns add wan
    ip link add lab0 mtu 1450 address 02:00:c0:a8:7e:0a type veth peer name lab1 mtu 1450 address 02:00:c0:a8:7e:01
    ip link set lab1 netns wan
    ip -n wan link set lo up
    ip -n wan addr add "$GATEWAY/24" dev lab1
    ip -n wan link set lab1 up
    ip netns exec wan sysctl -qw net.ipv4.ip_forward=1
    ip netns exec wan nft -f - <<RULES
table ip labnet {
    chain in { type nat hook prerouting priority dstnat; iifname != "lab1" meta l4proto tcp dnat to $NODE; }
    chain out { type nat hook postrouting priority srcnat; oifname != "lab1" masquerade; }
}
RULES
}

option() { # option CARD NAME: one value of the card's DHCP answer, as NetworkManager has it
    nmcli -t -f DHCP4 device show "$1" 2>/dev/null | sed -n "s/^DHCP4\.OPTION\[[0-9]*\]:$2 = //p" | head -n 1
}

follow() {
    while :; do
        for path in /sys/class/net/*; do
            card=${path##*/}
            driver=$(readlink -f "$path/device/driver" 2>/dev/null)
            [ "${driver##*/}" = virtio_net ] || continue
            address=$(option "$card" ip_address)
            [ -n "$address" ] || continue
            router=$(option "$card" routers | cut -d' ' -f1)
            servers=$(option "$card" domain_name_servers)
            inner="w$(date +%s | tail -c 6)"
            for old in $(ip -n wan -o link show | awk -F': ' '{print $2}' | cut -d@ -f1 | grep '^w'); do
                ip -n wan addr flush dev "$old" # the card of the machine this one was copied from, if it is still there
                ip -n wan link set "$old" down
            done
            ip link set "$card" netns wan name "$inner" || continue
            # the card's other names (enp0s3, ens3) stay with it, and the next card has the same ones: a move would
            # then fail with "File exists"
            for other in $(ip -n wan link show dev "$inner" | awk '/altname/ {print $2}'); do
                ip -n wan link property del dev "$inner" altname "$other"
            done
            ip -n wan link set "$inner" up
            ip -n wan addr add "$address/32" dev "$inner"
            ip -n wan route replace "$router" dev "$inner"
            ip -n wan route replace default via "$router" dev "$inner"
            for server in $servers; do echo "nameserver $server"; done > /etc/labnet/resolv.conf.new
            mv /etc/labnet/resolv.conf.new /etc/labnet/resolv.conf
            echo "$address" > /run/labnet/address
            echo "labnet: $card is $inner in wan with $address, gateway $router, name servers $servers"
        done
        sleep 1
    done
}

case ${1:-} in
setup) setup ;;
follow) follow ;;
*) echo "usage: labnet setup|follow" >&2; exit 2 ;;
esac
