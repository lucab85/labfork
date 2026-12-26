#!/bin/bash
# Point the cluster's names at ADDRESS (a machine's Virtax address) and wait, with times, until the node is healthy:
# the API answers ready, the node is Ready, and every cluster operator is Available, not Progressing, not Degraded, and
# all of that holds for 60 seconds: in a fresh copy it was true for a moment and the API then went away again.
# After a start from disk, etcd still holds what the operators said before the stop: all of it looked settled while no pod
# had a network. So two things that only a working node can do count too: every pod that should run is running and ready,
# and a new pod starts.
# health.sh ADDRESS [SECONDS]; exit 0 when healthy within SECONDS (900 unless given).
set -u
A=$1
export KUBECONFIG=sno/auth/kubeconfig
START=${START:-$(date +%s)}
say() { echo "$(date -u +%T) +$(( $(date +%s) - START ))s $*"; }
sudo sed -i '/okd.test/d' /etc/hosts
echo "$A api.sno.okd.test oauth-openshift.apps.sno.okd.test console-openshift-console.apps.sno.okd.test" | sudo tee -a /etc/hosts >/dev/null
api='' node='' last='' since=''
while [ $(( $(date +%s) - START )) -lt "${2:-900}" ]; do
    if [ -z "$api" ] && [ "$(timeout 5 ./oc get --raw /readyz 2>/dev/null)" = ok ]; then api=1; say "API answers ready"; fi
    if [ -n "$api" ] && [ -z "$node" ] && timeout 10 ./oc get nodes --no-headers 2>/dev/null | grep -qw Ready; then
        node=1; say "node Ready"
    fi
    bad=''
    if [ -n "$node" ] && seen=$(timeout 20 ./oc get co --no-headers 2>/dev/null) && [ -n "$seen" ]; then
        bad=$(echo "$seen" | awk '$3!="True" || $4!="False" || $5!="False" {print $1}' | tr '\n' ' ')
        waits=$(timeout 20 ./oc get pods -A --no-headers 2>/dev/null | awk '$4!="Completed" && $4!="Error" {n++; split($3,r,"/"); if ($4!="Running" || r[1]!=r[2]) w++}
            END {print n ? w+0 : "?"}')
        [ "$waits" = 0 ] || bad="$bad(pods not ready: $waits)"
        if [ -z "$bad" ]; then
            [ -n "$since" ] || { since=$(date +%s); say "all $(echo "$seen" | wc -l) cluster operators settled"; }
            if [ $(( $(date +%s) - since )) -ge 60 ]; then
                say "settled for 60 s without a break"
                name=probe-$(date +%s)
                if timeout 20 ./oc run "$name" -n default --image=registry.k8s.io/pause:3.10 >/dev/null 2>&1 &&
                    timeout 90 ./oc wait --for=condition=Ready "pod/$name" -n default >/dev/null 2>&1; then
                    say "healthy: a new pod runs"; timeout 60 ./oc delete pod "$name" -n default --wait=false >/dev/null; exit 0
                fi
                say "a new pod does not start"; since=''; continue
            fi
            last=''; sleep 3; continue
        fi
        [ "$bad" = "$last" ] || say "operators not settled: $bad"
        last=$bad
    fi
    [ -z "$since" ] || { say "no longer settled${node:+ (${bad:-the API does not answer})}"; since=''; }
    sleep 3
done
say "NOT healthy within the deadline"
exit 1
