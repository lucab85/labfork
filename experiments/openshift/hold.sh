#!/bin/bash
# In the node, as root. Everything that wakes at once in a copy starves the network and the API: so freeze the pods and the
# kubelet before the capture, and let them go in order afterwards.
#   hold.sh hold | release
# A held node does nothing until it is released: release the original too when it goes on or wakes. GAP: seconds between ranks (3).
set -u
CG=/sys/fs/cgroup; NOTE=/run/labhold.tsv; t0=$(date +%s%N)
say() { echo "hold: +$(( ($(date +%s%N) - t0) / 1000000 )) ms $*"; }
freeze() { echo "$2" > "$1/cgroup.freeze" 2>/dev/null; }
pods() { # RANK PATH for every running pod
  crictl pods -s Ready -o json | jq -r '.items[]|[.metadata.uid,.metadata.namespace,.metadata.name]|@tsv' | while IFS=$'\t' read -r uid ns name; do
    path=$(find $CG/kubepods.slice -maxdepth 2 -type d -name "*pod${uid//-/_}.slice" | head -1); [ -n "$path" ] || continue
    case "$ns/$name" in
      openshift-etcd/etcd-*|openshift-kube-apiserver/kube-apiserver-*) r=1 ;;
      openshift-ovn-kubernetes/*|openshift-multus/*|openshift-dns/*|openshift-kube-controller-manager/kube-c*|openshift-kube-scheduler/*kube-scheduler-*|openshift-network-node-identity/*) r=2 ;;
      openshift-apiserver/*|openshift-oauth-apiserver/*|openshift-authentication/*|openshift-ingress/*|openshift-console/*|openshift-service-ca/*|openshift-controller-manager/*|openshift-route-controller-manager/*) r=3 ;;
      openshift-monitoring/*|openshift-marketplace/*|openshift-insights/*|openshift-gitops*/*|openshift-cluster-samples-operator/*) r=5 ;;
      *) r=4 ;;
    esac
    printf '%s\t%s\t%s\n' $r "$path" "$ns/$name"
  done
}
case $1 in
hold)
  pods | sort -n > $NOTE; say "$(wc -l < $NOTE) pods"
  freeze $CG/system.slice/kubelet.service 1
  sort -rn $NOTE | while IFS=$'\t' read -r _ path _; do freeze "$path" 1; done
  sync; say held; cut -f1 $NOTE | sort | uniq -c ;;
release)
  go() { awk -F'\t' -v r=$1 '$1==r{print $2}' $NOTE | while read -r path; do freeze "$path" 0; done; say "rank $1 goes on"; }
  go 1
  for _ in $(seq 300); do [ "$(curl -sk -m 2 https://127.0.0.1:6443/readyz)" = ok ] && break; sleep 0.2; done; say "API ready"
  go 2; freeze $CG/system.slice/kubelet.service 0; say "kubelet goes on"; sleep "${GAP:-3}"
  go 3; sleep "${GAP:-3}"; go 4; sleep $(( ${GAP:-3} * 3 )); go 5 ;;
esac
