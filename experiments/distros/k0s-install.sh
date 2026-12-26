set -u
apk add --no-cache iproute2 iptables ip6tables ca-certificates >/dev/null
wget -q -O /usr/local/bin/k0s "https://github.com/k0sproject/k0s/releases/download/v1.37.4%2Bk0s.0/k0s-v1.37.4+k0s.0-amd64"
chmod 755 /usr/local/bin/k0s; k0s version
# setsid: the controller must outlive this command's process group
setsid nohup k0s controller --single </dev/null >/var/log/k0s.log 2>&1 &
i=0; until k0s kubectl get nodes 2>/dev/null | grep -q " Ready "; do i=$((i+1))
  pgrep -x k0s >/dev/null || { echo "STOPPED after $((i*2)) s"; echo "-- first causes"; grep -n -i "level=fatal\|^Error\|failed to start\|exited\|panic\|signal\|shutting down\|component is stopping" /var/log/k0s.log | head -8 | cut -c1-330; echo "-- last lines"; tail -6 /var/log/k0s.log | cut -c1-330; exit 1; }
  [ $i -lt 200 ] || { echo "no Ready node after 400 s"; k0s kubectl get nodes 2>&1 | tail -3; grep -i "level=error\|level=warn" /var/log/k0s.log | grep -v "pre-flight\|key material" | tail -10 | cut -c1-350; exit 1; }; sleep 2; done
k0s kubectl create deployment hello --image=registry.k8s.io/pause:3.10 --replicas=2
k0s kubectl rollout status deployment/hello --timeout=300s || exit 1
k0s kubectl get nodes -o wide; k0s kubectl get pods -A
