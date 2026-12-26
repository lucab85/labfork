set -eu
i=0; until k0s kubectl get --raw /readyz >/dev/null 2>&1 && k0s kubectl get nodes | grep -q " Ready "; do i=$((i+1)); [ $i -lt 120 ] || { k0s kubectl get nodes 2>&1; tail -5 /var/log/k0s.log; exit 1; }; sleep 1; done
n=check-$(date +%s); k0s kubectl run $n --image=registry.k8s.io/pause:3.10 --restart=Never >/dev/null
k0s kubectl wait --for=condition=Ready pod/$n --timeout=120s
k0s kubectl get nodes -o wide | tail -1; k0s kubectl get deploy hello --no-headers; ip -4 -o addr show eth0 | awk '{print $4}'
