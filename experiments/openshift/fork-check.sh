#!/bin/bash
# Fork the installed OKD node from a point and say, with times, whether the copy is healthy.
# Run where install.sh ran. fork-check.sh POINT COPY [hibernate]: with "hibernate" the original is put away first, so
# that a small host does not have to hold two nodes' memory; with "reuse" an earlier point is forked again.
# The point is taken with the pods held (hold.sh), and the copy lets them go in order: see "A faster copy" in the README.
set -u
PY=${PY:-python3}
VX="$PY openshift/vx.py"
POINT=$1 COPY=$2
export KUBECONFIG=sno/auth/kubeconfig
say() { echo "$(date -u +%T) +$(( $(date +%s) - START ))s $*"; }
node() { local at=$1; shift; timeout 90 ssh -i key -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o ConnectTimeout=2 -o LogLevel=ERROR "core@$at" "$@"; }
release() { # ADDRESS: wait for SSH (3 minutes at most), then let the pods go
    for _ in $(seq 90); do node "$1" true 2>/dev/null && break; sleep 0.5; done
    node "$1" "sudo GAP=${GAP:-3} /usr/local/bin/labhold release"
}
START=$(date +%s)

if [ "${3:-}" != reuse ]; then # "reuse": the point is there already
    O=$($VX show okd | awk '/net eth0/{print $4}')
    node "$O" 'cat > /tmp/labhold && sudo install -m 755 /tmp/labhold /usr/local/bin/labhold && sudo /usr/local/bin/labhold hold' \
        < openshift/hold.sh || { say "FAILED: the original is not held"; release "$O"; exit 1; }
    $VX capture okd "$POINT" | sed 's/^/capture: /'
    release "$O" | sed 's/^/original: /'
    [ "${3:-}" = hibernate ] && $VX hibernate okd | sed 's/^/original: /'
fi
FORK=$(date +%s)
$VX fork "$POINT" "$COPY" okd > "sno/$COPY.txt"; sed 's/^/fork: /' "sno/$COPY.txt"
A=$(awk '/net eth0/{print $4}' "sno/$COPY.txt")
[ -n "$A" ] || { say "FAILED: there is no copy"; exit 1; }
START=$FORK
say "the copy runs at $A"
release "$A" | sed 's/^/copy: /' &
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
