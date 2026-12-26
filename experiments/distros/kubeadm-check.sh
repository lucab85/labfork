set -u
# commands must run where systemd runs (its own PID and mount namespaces), or systemctl and kubeadm cannot reach it
if [ -z "${IN_NS:-}" ]; then
  i=0; until pid=$(pgrep -x systemd | head -1) && [ -n "$pid" ]; do i=$((i+1)); [ $i -lt 30 ] || { echo "no systemd"; ps -e | head; exit 1; }; sleep 1; done
  IN_NS=1 exec nsenter -t "$pid" -m -p env IN_NS=1 sh "$0"
fi
export KUBECONFIG=/etc/kubernetes/admin.conf
i=0; until kubectl get --raw /readyz >/dev/null 2>&1 && kubectl get nodes | grep -q " Ready "; do i=$((i+1)); [ $i -lt 180 ] || { kubectl get nodes 2>&1 | tail -3; exit 1; }; sleep 1; done
kubectl delete pod -l app=hello --wait=false >/dev/null; sleep 3; kubectl rollout status deployment/hello --timeout=180s || { kubectl get pods -A | tail; exit 1; }
kubectl get nodes -o wide | tail -1; kubectl get pods -A --no-headers | awk '{print $4}' | sort | uniq -c; ip -4 -o addr show | awk '{print $2, $4}' | grep -v "^lo\|veth" | head -4
