set -u
export KUBECONFIG=/var/lib/microshift/resources/kubeadmin/kubeconfig
i=0; until [ -s $KUBECONFIG ] && oc get nodes 2>/dev/null | grep -q " Ready "; do i=$((i+1))
  [ $i -lt 300 ] || { ps -e | head -30; ls /run/systemd 2>&1 | head -5; journalctl -u microshift --no-pager 2>&1 | tail -25; exit 1; }; sleep 3; done
i=0; until [ "$(oc get pods -A --no-headers 2>/dev/null | grep -v "^topolvm" | grep -vc " Running \| Completed ")" = 0 ] && [ "$(oc get pods -A --no-headers | wc -l)" -ge 6 ]; do i=$((i+1))
  [ $i -lt 300 ] || { oc get pods -A; exit 1; }; sleep 3; done
oc create deployment hello --image=registry.k8s.io/pause:3.10 -n default >/dev/null; oc -n default rollout status deployment/hello --timeout=180s; oc get nodes -o wide; oc get pods -A; oc version 2>&1 | tail -3; oc api-resources 2>/dev/null | grep -c "openshift.io"
