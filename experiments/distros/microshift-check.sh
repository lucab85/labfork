set -u
export KUBECONFIG=/var/lib/microshift/resources/kubeadmin/kubeconfig
i=0; until oc get --raw /readyz >/dev/null 2>&1 && oc get nodes | grep -q " Ready "; do i=$((i+1)); [ $i -lt 240 ] || { oc get nodes 2>&1 | tail -3; journalctl -u microshift --no-pager 2>&1 | tail -8; exit 1; }; sleep 1; done
oc -n default delete pod -l app=hello --wait=false >/dev/null; sleep 3; oc -n default rollout status deployment/hello --timeout=180s || exit 1; oc get nodes -o wide | tail -1; oc get pods -A --no-headers | awk '{print $4}' | sort | uniq -c; oc api-resources 2>/dev/null | grep -c "openshift.io"; ip -4 -o addr show | awk '{print $2, $4}' | grep -v "^lo" | head -3
