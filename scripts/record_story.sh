#!/bin/bash
# The story of docs/video-script.md, for a recording. Every line on screen is the real output of the command above it.
# Needs a captured template. Labs "ana" and "ben" must not exist.
# For a narrated video: D01..D10 are the lengths of the narration clips in seconds; each section then lasts at least that long,
# and LABFORK_STORY_MARKS gets the second at which each section started.
cd "$(dirname "$0")/.." || exit 1
PATH="$PWD/.venv/bin:$PATH"
STATE=${LABFORK_STATE:-$HOME/.local/state/labfork}
MARKS=${LABFORK_STORY_MARKS:-/dev/null}
bold=$'\e[1m' dim=$'\e[2m' off=$'\e[0m'
now() { date +%s.%N; }
T0=$(now); ends=$T0
section() {  # NUMBER TITLE
  local n=$1 wait; shift
  wait=$(awk -v a="$ends" -v b="$(now)" 'BEGIN { d = a - b; print (d > 0 ? d : 0) + 0.8 }')
  [ "$n" = 01 ] || sleep "$wait"
  [ "$n" = end ] && return
  local d=D$n start; start=$(now)
  ends=$(awk -v s="$start" -v d="${!d:-0}" 'BEGIN { printf "%.3f", s + d }')
  awk -v n="$n" -v s="$start" -v z="$T0" 'BEGIN { printf "%s %.2f\n", n, s - z }' >>"$MARKS"
  printf '\e[2J\e[H%s# %s%s\n\n' "$bold" "$*" "$off"; sleep 1
}
run() {  # the command line on screen is $SHOWN when it is set: wrappers of this script are not part of the command
  printf '%s$%s %s\n' "$dim" "$off" "${SHOWN:-$*}"; SHOWN=; sleep 0.7
  local t; t=$(now); "$@"
  awk -v a="$t" -v b="$(now)" -v d="$dim" -v o="$off" 'BEGIN { printf "%s(%.1f s)%s\n\n", d, b - a, o }'; sleep 1
}
quiet() { "$@" 2>/dev/null; }
short() { python3 -c 'import json,sys; d=json.load(sys.stdin); print({k: d[k] for k in ("lab","generation","healthy","at_baseline","why") if k in d})'; }
ready() { python3 -c 'import json,sys; d=json.load(sys.stdin); print(d["lab"], d["state"] + ", generation", d["generation"], "- nodes", d["nodes"])'; }
fork() { SHOWN="labfork lab fork $1"; run eval "labfork lab fork $1 | ready"; }
reset() { SHOWN="labfork lab reset $1"; run eval "labfork lab reset $1 | ready"; }
lf() { SHOWN="labfork $*"; run quiet labfork "$@"; }
status() { printf '%s$%s labfork lab status %s\n' "$dim" "$off" "$1"; labfork lab status "$1" 2>/dev/null | short; echo; sleep 1; }
kube() { local lab=$1; shift; lf lab exec "$lab" -- k3s kubectl "$@"; }
timings() {  # the newest report of a fork of this lab
  python3 - "$STATE" "$1" <<'P'
import json, pathlib, sys
last = sorted(pathlib.Path(sys.argv[1]).rglob(f"*-lab-fork-{sys.argv[2]}-*.json"))[-1]
before = 0.0
for step, at in json.loads(last.read_text())["timings"].items():
    print(f"  {step.replace('_', ' '):<18} at {at:5.2f} s   (+{at - before:.2f})"); before = at
P
}
COLUMNS_SHOWN='custom-columns=NODE:.metadata.name,INNER-ADDRESS:.status.addresses[0].address'

section 01 "LabFork: a two-node Kubernetes lab, captured once as Virtax points"
echo "host: ${LABFORK_HOST_NOTE:-}"; echo
lf template list
section 02 "Two learners, two forks: own machines, own disks, own network"
fork ana
fork ben
section 03 "Inside they look the same, and K3s is the same process as in the template"
kube ana get nodes -o "$COLUMNS_SHOWN"
kube ben get nodes -o "$COLUMNS_SHOWN"
lf lab exec ben -- grep labfork: /var/log/k3s.log
section 04 "Where the seconds of a fork go"
printf '%s$%s timings in the report of the fork of ben\n' "$dim" "$off"
timings ben
section 05 "Ben works. Ana breaks the lab"
kube ben patch configmap state -n demo --type merge -p '{"data":{"index.html":"work of ben"}}'
lf lab break ana --scenario deployment
status ana
section 06 "Reset: a replacement is built beside it, proved, and only then swapped in"
reset ana
status ana
section 07 "Ben noticed nothing"
status ben
kube ben get configmap state -n demo -o 'jsonpath={.data}{"\n"}'
section 08 "Every lab healthy and isolated, nothing left over"
printf '%s$%s labfork verify\n' "$dim" "$off"
labfork verify 2>/dev/null | python3 -c 'import json,sys
d=json.load(sys.stdin)
for n,l in d["labs"].items(): print(n, "verified:", l["verified"]); [print("   ", k+":", v) for k,v in l.get("isolation",{}).items()]
print("left over:", d["unreferenced_resources"])'
if [ -n "${LABFORK_SCALE_FILE:-}" ]; then
  section 09 "Ten labs side by side, measured on this host a moment before"
  printf '%s$%s cat scale.txt\n' "$dim" "$off"
  cat "$LABFORK_SCALE_FILE"
fi
section 10 "${LABFORK_EVIDENCE_NOTE:-The evidence is in the repository}"
if [ -n "${LABFORK_EVIDENCE_SUMMARY:-}" ]; then
  printf '%s$%s grep -c PASS summary.txt; grep -c FAIL summary.txt; tail -n 1 summary.txt\n' "$dim" "$off"
  grep -c PASS "$LABFORK_EVIDENCE_SUMMARY"; grep -c FAIL "$LABFORK_EVIDENCE_SUMMARY"; tail -n 1 "$LABFORK_EVIDENCE_SUMMARY"; echo
fi
lf lab destroy ana
lf lab destroy ben
printf '%sgithub.com/lucab85/labfork%s  (MIT)\n' "$bold" "$off"
section end ""
