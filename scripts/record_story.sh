#!/bin/bash
# The story of docs/video-script.md, for a recording. Every line on screen is the real output of the command above it.
# Needs a captured template. Labs "ana" and "ben" must not exist.
cd "$(dirname "$0")/.." || exit 1
PATH="$PWD/.venv/bin:$PATH"
bold=$'\e[1m' dim=$'\e[2m' off=$'\e[0m'
title() { printf '\n%s# %s%s\n' "$bold" "$*" "$off"; sleep 3; }
run() { printf '%s$%s %s\n' "$dim" "$off" "$*"; sleep 1; local t=$SECONDS; "$@" 2>/dev/null; printf '%s(%ss)%s\n' "$dim" $((SECONDS - t)) "$off"; sleep 2; }
short() { python3 -c 'import json,sys; d=json.load(sys.stdin); print({k: d[k] for k in ("lab","generation","healthy","at_baseline","why") if k in d})'; }
status() { printf '%s$%s labfork lab status %s\n' "$dim" "$off" "$1"; labfork lab status "$1" 2>/dev/null | short; sleep 2; }
kube() { local lab=$1; shift; run labfork lab exec "$lab" -- k3s kubectl "$@"; }
COLUMNS_SHOWN='custom-columns=NODE:.metadata.name,ADDRESS:.status.addresses[0].address,VERSION:.status.nodeInfo.kubeletVersion'

title "A two-node Kubernetes lab, captured once as Virtax points: ${LABFORK_HOST_NOTE:-}"
run labfork template list
title "Two learners, two forks. Inside they look the same; each has its own network, machines and disks"
run labfork lab fork ana
run labfork lab fork ben
kube ana get nodes -o "$COLUMNS_SHOWN"
kube ben get nodes -o "$COLUMNS_SHOWN"
title "Ben works. Ana breaks the lab"
kube ben patch configmap state -n demo --type merge -p '{"data":{"index.html":"work of ben"}}'
run labfork lab break ana --scenario deployment
status ana
title "Reset: a replacement is built beside it, proved, and only then swapped in"
run labfork lab reset ana
status ana
title "Ben noticed nothing"
status ben
kube ben get configmap state -n demo -o 'jsonpath={.data}'
title "Every lab healthy, isolated, and nothing left over"
labfork verify 2>/dev/null | python3 -c 'import json,sys
d=json.load(sys.stdin)
for n,l in d["labs"].items(): print(n, "verified:", l["verified"]); [print("   ", k+":", v) for k,v in l.get("isolation",{}).items()]
print("left over:", d["unreferenced_resources"])'
sleep 4
run labfork lab destroy ana
run labfork lab destroy ben
