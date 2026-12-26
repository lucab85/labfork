#!/bin/bash
# Fork the installed OKD node from a point and say, with times, whether the copy is healthy.
# Run where install.sh ran. fork-check.sh POINT COPY [hibernate]: with "hibernate" the original is put away first, so
# that a small host does not have to hold two nodes' memory; with "reuse" an earlier point is forked again.
set -u
PY=${PY:-python3}
VX="$PY openshift/vx.py"
POINT=$1 COPY=$2
export KUBECONFIG=sno/auth/kubeconfig
say() { echo "$(date -u +%T) +$(( $(date +%s) - START ))s $*"; }
START=$(date +%s)

if [ "${3:-}" != reuse ]; then # "reuse": the point is there already
    $VX capture okd "$POINT" | sed 's/^/capture: /'
    [ "${3:-}" = hibernate ] && $VX hibernate okd | sed 's/^/original: /'
fi
FORK=$(date +%s)
$VX fork "$POINT" "$COPY" okd > "sno/$COPY.txt"; sed 's/^/fork: /' "sno/$COPY.txt"
A=$(awk '/net eth0/{print $4}' "sno/$COPY.txt")
[ -n "$A" ] || { say "FAILED: there is no copy"; exit 1; }
START=$FORK
say "the copy runs at $A"
START=$FORK bash openshift/health.sh "$A" 900 || say "FAILED: the copy is not healthy"

S="timeout 40 ssh -i key -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=8 -o LogLevel=ERROR core@$A"
$S "uptime; journalctl -u labnet-follow --no-pager | grep 'labnet:' | tail -2; ip -br addr show br-ex; sudo ip -n wan -br addr | grep '^w'"
if ./oc create deployment "hello-$COPY" --image=registry.k8s.io/pause:3.10 -n default &&
    timeout 180 ./oc rollout status "deployment/hello-$COPY" -n default; then
    say "a new deployment is rolled out (image pulled from the internet through the copy's own address)"
else
    say "FAILED: the new deployment is not rolled out"
fi
echo "console route: HTTP $(curl -sk -o /dev/null -m 15 -w '%{http_code}' https://console-openshift-console.apps.sno.okd.test)"
./oc get nodes -o wide; ./oc get clusterversion; ./oc get co
./oc get pods -A --no-headers | awk '{print $4}' | sort | uniq -c
