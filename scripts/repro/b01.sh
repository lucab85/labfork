#!/bin/bash
# Do not cut its output with head: the script would end before it removes what it made.
# B01: does a machine start? Run with and without the workaround module on the worker.
NET=$(vx network create --name b01 --json | jq -r .id)
BOOT=$(vx disk from-image docker.io/library/busybox:1.37 --architecture arm64 --name b01 --json | jq -r .id)
vx disk wait "$BOOT" >/dev/null
M=$(vx machine create "$BOOT" --name b01 --net "eth0=$NET" --json -- sleep 999 | jq -r .id)
perl -e 'alarm 45; exec @ARGV' vx machine wait "$M" running; echo "vx machine wait: exit $?"
vx machine get "$M"
[ -n "$1" ] && { echo "--- vx machine logs"; vx machine logs "$M"; echo "--- events"; perl -e 'alarm 5; exec @ARGV' vx events --machine "$M" 2>&1 | tail -20
  echo "--- newest finished VMM log on the worker"; ssh lima-labfork-host "f=\$(sudo grep -l 'machine crashed' /run/virtax/vmm/*.log | xargs ls -t | head -1); sudo sed 's/\x1b\[[0-9;]*m//g' \$f; echo; echo \"VMM logs with the crash: \$(sudo grep -l 'Function not implemented' /run/virtax/vmm/*.log | wc -l)\""; }
vx machine stop "$M" --force --wait >/dev/null; vx machine remove "$M" --disks boot >/dev/null; vx network remove "$NET" >/dev/null
