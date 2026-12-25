#!/bin/sh
# Real runs of the tests that need a Virtax cluster: T01 to T10 of docs/test-matrix.md, and some of the
# optional requirements. Opt-in: it takes well over an hour on a slow host.
# Usage: VIRTAX_API=… VIRTAX_API_KEY=… scripts/integration.sh ARCHITECTURE OUTPUT_FOLDER
# Uses its own state folder, and removes everything it made. Exit code 0 only if every test passed.
set -u
cd "$(dirname "$0")/.."
arch=${1:?arm64 or x86-64}; out=${2:?folder}; mkdir -p "$out"; out=$(cd "$out" && pwd)
LABFORK_STATE=$(mktemp -d); export LABFORK_STATE LABFORK_MAX_LABS=2
lf() { uv run --quiet labfork "$@"; }
# with LABFORK_KEEP_WARM=1 the template has a paused copy: a network, two disks and two machines (ADR-006)
case ${LABFORK_KEEP_WARM:-0} in 1|true|yes|on) warm=5 ;; *) warm=0 ;; esac
T=k3s-two-node; failed=0; : >"$out/summary.txt"
note() { echo "$(date -u +%H:%M:%SZ) $*" | tee -a "$out/summary.txt"; }
# ok NAME COMMAND…: must succeed.  no NAME CODE COMMAND…: must fail with that exit code.
ok() { n=$1; shift; if "$@" >"$out/$n.log" 2>&1; then note "PASS $n"; else note "FAIL $n (exit $?)"; failed=1; fi; }
no() { n=$1; want=$2; shift 2; "$@" >"$out/$n.log" 2>&1; got=$?
  if [ $got = "$want" ]; then note "PASS $n (exit $got, as it must)"; else note "FAIL $n: exit $got, wanted $want"; failed=1; fi; }
owned() { lf cleanup --all | grep -c . || true; }
is() { if [ "$2" = "$3" ]; then note "PASS $1: $2"; else note "FAIL $1: $2, wanted $3"; failed=1; fi; }
field() { python3 -c "import json,sys; d=json.load(open(sys.argv[1])); print(d.get(sys.argv[2]))" "$1" "$2"; }

ok T01-doctor lf doctor --architecture "$arch" --deadline 180 --report "$out/doctor.json"
ok T02-create lf template create templates/$T.yaml --architecture "$arch"
no T06-second-capture-fails 1 env LABFORK_FAULT=fail:capture.agent uv run --quiet labfork template capture $T
no T06-nothing-published 2 lf lab fork early
is T06-only-the-source-is-left "$(owned)" 5
ok T03-capture lf template capture $T
is T03-two-points "$(owned)" $((2 + warm))
[ $warm = 0 ] || ok T03-warm-already lf template warm $T
no T06-disk-copy-fails 1 env LABFORK_FAULT=fail:copy.agent-boot uv run --quiet labfork lab fork a
is T06-no-orphans "$(owned)" $((2 + warm))
no T08-crash-in-fork 137 env LABFORK_FAULT=crash:machines uv run --quiet labfork lab fork a
ok T08-reconcile lf cleanup
is T08-no-orphans "$(owned)" $((2 + warm))
ok T04-fork-a lf lab fork a
ok T04-fork-b lf lab fork b
no T09-third-lab-refused 2 lf lab fork c
ok T04-b-changes lf lab exec b -- k3s kubectl patch configmap state -n demo --type merge -p '{"data":{"index.html":"work of b"}}'
cat >"$out/deny.yaml" <<'Y'
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata: {name: deny, namespace: demo}
spec: {podSelector: {matchLabels: {app: web}}, policyTypes: [Ingress]}
Y
ask() { lf lab exec a --deadline 90 -- k3s kubectl run "$1" -n demo --image="$(sed -n 's/^  image: //p' templates/$T.yaml)" --image-pull-policy=Never \
  --overrides='{"spec":{"nodeName":"agent"}}' --restart=Never --rm -i --quiet -- wget -q -T 5 -O - http://web.demo.svc.cluster.local/page/index.html; }
ok B10-before-the-policy ask before
ok B10-policy lf lab exec a -- sh -c "echo '$(cat "$out/deny.yaml")' | k3s kubectl apply -f -"
sleep 15
no B10-policy-is-enforced 1 ask during
ok T05-break lf lab break a
no T05-seen-broken 1 lf lab status a
before=$(field "$out/T05-seen-broken.log" generation)  # not 1: the forks that failed above took numbers too
no T07-reset-fails 1 env LABFORK_FAULT=fail:reset.verified uv run --quiet labfork lab reset a
is T07-old-generation-stays "$(lf lab status a >"$out/T07-status.log" 2>/dev/null; field "$out/T07-status.log" generation)" "$before"
ok T05-reset lf lab reset a
lf lab status a >"$out/T05-status-a.json" 2>/dev/null; is T05-a-at-baseline "$(field "$out/T05-status-a.json" at_baseline)" True
lf lab status b >"$out/T05-status-b.json" 2>/dev/null; is T05-b-healthy "$(field "$out/T05-status-b.json" healthy)" True
is T05-b-keeps-its-work "$(field "$out/T05-status-b.json" at_baseline)" False
no T08-crash-after-swap 137 env LABFORK_FAULT=crash:reset.swapped uv run --quiet labfork lab reset a
ok T08-reconcile-swap lf cleanup
is T08-two-labs-and-the-template "$(owned)" $((12 + warm))
ok T05-second-reset-a-healthy lf lab status a
ok T04-verify lf verify
ok FR14-hibernate lf lab hibernate b
ok FR14-wake lf lab wake b
lf lab status b >"$out/FR14-status-b.json" 2>/dev/null; is FR14-b-keeps-its-work "$(field "$out/FR14-status-b.json" at_baseline)" False
ok T10-destroy lf lab destroy b
ok T10-destroy-again lf lab destroy b
no T10-template-in-use-kept 2 lf template delete $T
# a class: three labs side by side next to lab a, each proved against the others; the limits are the operator's
ok FR16-class env LABFORK_MAX_LABS=4 LABFORK_MAX_MEMORY_MIB=13000 uv run --quiet labfork lab fork c1 c2 c3
ok FR16-class-verify lf verify
for c in c1 c2 c3; do ok "FR16-class-destroy-$c" lf lab destroy $c; done
for s in selector dns worker data; do
  ok "FR15-$s-break" lf lab break a --scenario $s
  lf lab status a >"$out/FR15-$s-broken.json" 2>/dev/null
  # damaged data leaves a healthy cluster: only the checksum tells
  is "FR15-$s-seen" "$(field "$out/FR15-$s-broken.json" healthy)/$(field "$out/FR15-$s-broken.json" at_baseline)" \
    "$([ $s = data ] && echo True/False || echo False/None)"
  ok "FR15-$s-reset" lf lab reset a
  lf lab status a >"$out/FR15-$s-reset.json" 2>/dev/null; is "FR15-$s-restored" "$(field "$out/FR15-$s-reset.json" at_baseline)" True
done
ok T10-destroy-a lf lab destroy a
ok FR12-three-nodes-create lf template create templates/k3s-three-node.yaml --architecture "$arch"
ok FR12-three-nodes-capture lf template capture k3s-three-node
ok FR12-three-nodes-fork lf lab fork three --template k3s-three-node
ok FR12-three-nodes-verify lf verify
ok FR12-three-nodes-destroy lf lab destroy three
ok FR12-three-nodes-delete lf template delete k3s-three-node
ok T09-short-lab lf lab fork short --ttl 0.02
ok T09-expired-removed lf cleanup
is T09-only-the-template-left "$(owned)" $((2 + warm))
ok T10-teardown lf cleanup --all --yes
is T10-nothing-left "$(owned)" 0
cp -r "$LABFORK_STATE/reports" "$out/reports"
[ $failed = 0 ] && note "verdict: passed" || note "verdict: FAILED"
exit $failed
