set -u
# commands must run where systemd runs (its own PID and mount namespaces), or systemctl and kubeadm cannot reach it
if [ -z "${IN_NS:-}" ]; then
  i=0; until pid=$(pgrep -x systemd | head -1) && [ -n "$pid" ]; do i=$((i+1)); [ $i -lt 30 ] || { echo "no systemd"; ps -e | head; exit 1; }; sleep 1; done
  IN_NS=1 exec nsenter -t "$pid" -m -p env IN_NS=1 sh "$0"
fi
# systemctl of this shell cannot reach systemd (it runs in its own mount namespace): ask containerd itself
i=0; until ctr version >/dev/null 2>&1; do i=$((i+1)); [ $i -lt 60 ] || { echo "containerd does not answer"; ps -e | head -20; exit 1; }; sleep 2; done
# a fixed address that a copy keeps: the API server and the kubelet use it, not the machine's own address
ip link add lab0 type dummy 2>/root/dummy.err || ip link add lab0 type bridge 2>>/root/dummy.err || echo "no dummy, no bridge: $(cat /root/dummy.err)"
ip addr add 172.31.255.1/24 dev lab0 && ip link set lab0 up || { ip addr add 172.31.255.1/32 dev lo; echo "address on lo"; }
sysctl -qw net.ipv4.ip_forward=1
cat >/root/kubeadm.yaml <<K
apiVersion: kubeadm.k8s.io/v1beta4
kind: InitConfiguration
localAPIEndpoint: {advertiseAddress: 172.31.255.1}
nodeRegistration:
  kubeletExtraArgs: [{name: node-ip, value: 172.31.255.1}]
---
apiVersion: kubeadm.k8s.io/v1beta4
kind: ClusterConfiguration
kubernetesVersion: $(kubeadm version -o short)
networking: {podSubnet: 10.244.0.0/16}
K
kubeadm init --config /root/kubeadm.yaml --ignore-preflight-errors=all >/root/kubeadm.log 2>&1 || { grep -v '^\s*$' /root/kubeadm.log | grep -i 'error\|warn' | tail -4 | cut -c1-200; echo "== diagnosis"; echo "-- entrypoint"; tail -5 /entrypoint.log 2>&1 | cut -c1-200; echo "-- root cgroup procs: $(wc -l </sys/fs/cgroup/cgroup.procs) $(head -3 /sys/fs/cgroup/cgroup.procs | tr '\n' ' ') ctrl: $(cat /sys/fs/cgroup/cgroup.controllers)"; journalctl -u kubelet --no-pager 2>&1 | grep -v "systemd\[1\]" | tail -4 | cut -c1-300; grep -i "^error" /root/kubeadm.log | cut -c1-300; crictl ps -a 2>/dev/null | awk '{print $(NF-4), $(NF-5), $(NF-3)}' | head -8; for c in kube-apiserver etcd; do id=$(crictl ps -a --name $c -q 2>/dev/null | head -1); echo "-- $c"; crictl logs --tail 6 $id 2>&1 | cut -c1-330; done; exit 1; cat /root/dummy.err | head -3; systemctl is-system-running 2>&1 | head -2; systemctl start kubelet 2>&1 | head -5 | cut -c1-200; systemctl status kubelet 2>&1 | head -6 | cut -c1-200; journalctl -u kubelet --no-pager 2>&1 | tail -6 | cut -c1-260; pgrep -a kubelet | cut -c1-120; ip -4 -o addr | cut -c1-80; exit 1; }
export KUBECONFIG=/etc/kubernetes/admin.conf
sed 's#{{ .PodSubnet }}#10.244.0.0/16#' /kind/manifests/default-cni.yaml | kubectl apply -f - >/dev/null
kubectl taint nodes --all node-role.kubernetes.io/control-plane- >/dev/null
i=0; until kubectl get nodes | grep -q " Ready "; do i=$((i+1)); [ $i -lt 120 ] || { kubectl get nodes; kubectl get pods -A | tail -12; exit 1; }; sleep 2; done
kubectl create deployment hello --image=registry.k8s.io/pause:3.10 --replicas=2 >/dev/null
kubectl rollout status deployment/hello --timeout=300s || { kubectl get pods -A; exit 1; }
kubectl get nodes -o wide; kubectl get pods -A --no-headers | awk '{print $4}' | sort | uniq -c
