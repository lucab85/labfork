#!/bin/bash
# Does a two-node K3s cluster survive getting entirely new addresses, with nodes known by name only?
# K3s behaviour only: containers on Docker networks stand in for machines. This is not a Virtax test.
# Run as root on a disposable Linux host with Docker.
set -u
IMG=rancher/k3s:v1.37.4-k3s1; W=/var/tmp/readdress; TOKEN=probe-only; BB=docker.io/library/busybox:1.37
nodes() { docker rm -fv $1-server $1-agent >/dev/null 2>&1; }
trap 'for l in t a b; do nodes $l; docker network rm $l >/dev/null 2>&1; done; rm -rf $W' EXIT
# kube-proxy ends the K3s process when its node's address changes, and an agent ends with exit code 0. K3s must be started again after any end.
# The image declares volumes at exactly these paths: a mount on a parent would be hidden by them.
node() { # lab role args…
  local l=$1 r=$2; shift 2
  docker run -d --restart unless-stopped --privileged --name $l-$r --hostname $r --network $l --network-alias $r --tmpfs /run --tmpfs /var/run \
    -v $W/$l/$r/lib:/var/lib/rancher/k3s -v $W/$l/$r/etc:/etc/rancher -v $W/$l/$r/kubelet:/var/lib/kubelet -e K3S_TOKEN=$TOKEN \
    $IMG "$@" --node-name $r >/dev/null; }
up() { node $1 server server --tls-san server --disable traefik,servicelb,metrics-server; node $1 agent agent --server https://server:6443; }
k() { local l=$1; shift; docker exec $l-server kubectl "$@" 2>&1; }
ip() { docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' $1; }
healthy() { # lab seconds: node objects show the new addresses, and a new pod on the agent reaches the service by name
  local l=$1 end=$((SECONDS+$2)) s=$SECONDS want got n
  want="agent=$(ip $l-agent)=True server=$(ip $l-server)=True"
  while [ $SECONDS -lt $end ]; do
    got=$(k $l get nodes -o jsonpath='{range .items[*]}{.metadata.name}={.status.addresses[?(@.type=="InternalIP")].address}={.status.conditions[?(@.type=="Ready")].status} {end}')
    if [ "$(echo $got)" = "$want" ]; then
      n=c$RANDOM
      k $l run $n --image=$BB --restart=Never --overrides='{"spec":{"nodeName":"agent"}}' -- sh -c 'for i in 1 2 3 4 5; do wget -q -T 3 -O - http://web.demo.svc.cluster.local && exit 0; sleep 2; done; exit 1' >/dev/null
      k $l wait --for=jsonpath='{.status.phase}'=Succeeded pod/$n --timeout=40s >/dev/null && { echo "  healthy after $((SECONDS-s)) s: $got; service answers: $(k $l logs $n | tail -1); K3s restarts: server $(docker inspect -f "{{.RestartCount}}" $l-server), agent $(docker inspect -f "{{.RestartCount}}" $l-agent)"; return 0; }
    fi; sleep 2
  done; echo "  NOT healthy after $2 s: nodes '$got', wanted '$want'"; return 1; }
i=0; for l in t a b; do i=$((i+1)); docker network create --subnet 172.30.$i.0/24 $l >/dev/null; done
docker pull -q $IMG
echo "== 1. template"; up t
until k t get node agent >/dev/null 2>&1; do sleep 2; [ $SECONDS -gt 180 ] && { docker logs --tail 5 t-server; exit 1; }; done
docker exec -i t-server kubectl apply -f - <<Y
{"apiVersion":"v1","kind":"List","items":[
{"apiVersion":"v1","kind":"Namespace","metadata":{"name":"demo"}},
{"apiVersion":"v1","kind":"ConfigMap","metadata":{"name":"state","namespace":"demo"},"data":{"index.html":"baseline"}},
{"apiVersion":"v1","kind":"Service","metadata":{"name":"web","namespace":"demo"},"spec":{"selector":{"app":"web"},"ports":[{"port":80}]}},
{"apiVersion":"apps/v1","kind":"Deployment","metadata":{"name":"web","namespace":"demo"},"spec":{"replicas":1,"selector":{"matchLabels":{"app":"web"}},"template":{"metadata":{"labels":{"app":"web"}},"spec":{"nodeName":"agent","containers":[{"name":"web","image":"$BB","command":["httpd","-f","-p","80","-h","/www"],"volumeMounts":[{"name":"www","mountPath":"/www"}]}],"volumes":[{"name":"www","configMap":{"name":"state"}}]}}}}]}
Y
healthy t 180 || exit 1
echo "== 2. disk forks: K3s stopped, state copied, started on other subnets"
docker stop -t 20 t-agent t-server >/dev/null
for l in a b; do mkdir -p $W/$l; cp -a $W/t/. $W/$l/; done
test -s $W/a/server/lib/server/db/state.db || { echo "  the state was not copied"; exit 1; }
up a; up b
healthy a 240; healthy b 240
k a delete deployment web -n demo; k a patch configmap state -n demo -p '{"data":{"index.html":"broken"}}'
echo "  A: $(k a get cm state -n demo -o jsonpath='{.data.index\.html}'), deployments: $(k a get deploy -n demo -o name | wc -l)  B: $(k b get cm state -n demo -o jsonpath='{.data.index\.html}'), deployments: $(k b get deploy -n demo -o name | wc -l)"
echo "== 3. as in a memory fork: B's addresses change under running K3s"
nodes a; docker network rm a >/dev/null; docker network create --subnet 172.30.9.0/24 a >/dev/null
for r in server agent; do docker network disconnect b b-$r; done; for r in server agent; do docker network connect --alias $r a b-$r; done
echo " left alone:"; healthy b 90
echo " K3s restarted on both nodes:"; docker restart -t 10 b-server b-agent >/dev/null; healthy b 240
