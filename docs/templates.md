# Templates, add-ons and exercises

A template is a cluster that is built once, proved healthy, and captured. Every lab is a fork of it. This page says
what a template can hold, what was tested on a real Virtax host, and what was not.

## Shapes

| Template | Nodes | What it adds |
|---|---|---|
| `k3s-two-node` | 1 server, 1 agent | the demo workload |
| `k3s-ha` | 3 servers (embedded etcd), 2 agents | a control plane that survives the loss of one server |
| `k3s-argocd` | 1 server, 1 agent | add-on `argocd` |
| `k3s-kwok` | 1 server, 1 agent, 10 simulated nodes | add-on `kwok` |
| `k3s-ai` | 1 server, 1 agent (4 CPUs, 4 GiB) | add-ons `ollama` and `headlamp` |

A manifest may have 1, 3 or 5 servers. The first node is the server named `server`; the others join it. A template
larger than the default budget (3 nodes, 6 CPUs, 6 GiB) needs `LABFORK_BUDGET_NODES`, `LABFORK_BUDGET_CPUS` and
`LABFORK_BUDGET_MEMORY_MIB`.

`k3s.network_policy: false` starts K3s without its NetworkPolicy controller. With the controller, a pod that calls a
Service without endpoints waits for a timeout, because the controller accepts the packet before kube-proxy's rule can
refuse it. Without it the connection is refused at once, as in a kind cluster, and no NetworkPolicy is enforced.

## Add-ons

An add-on is a folder `templates/addons/NAME` with `addon.yaml`. A template names the add-ons it wants
(`addons: [argocd, headlamp]`); they are installed while the template still has internet, and every fork has them
running. A lab has no internet, so an add-on pulls everything it will ever need at build time.

| Key | Meaning |
|---|---|
| `sources` | Kubernetes YAML from the internet, each with its `sha256` |
| `files` | Kubernetes YAML beside `addon.yaml`, applied after the sources |
| `namespace` | created first, and given to `kubectl apply` |
| `images` | pulled on every node for pods that start later; `NAME PIN` pulls `PIN` (a digest) and names it `NAME` |
| `tree`, `tree_to` | a folder copied to the server as it is (default `/opt/lab`): scripts and YAML for exercises |
| `setup` | a shell script on the server after the apply, with internet: pull a model, for example |
| `ready` | expected states; a template is captured, and a fork handed over, only when all of them hold |

| Add-on | What a lab gets |
|---|---|
| `argocd` | Argo CD v3.6.4 in the namespace `argocd` |
| `headlamp` | Headlamp v0.47.0, a web UI, on port 30081 of every node; `kubectl create token headlamp-admin -n kube-system` signs in |
| `kwok` | KWOK v0.8.0, ten simulated nodes (32 CPUs, 256 GiB, three zones) and a Deployment `fleet` of fifty simulated pods |
| `ollama` | Ollama 0.40.26 with the model `smollm2:135m`, on port 31434 and as `http://ollama.ollama:11434` |

## Expected states

One format says that an add-on is ready and that an exercise is solved:

```yaml
- name: argocd-server is available
  kubectl: get deployment argocd-server -n argocd -o jsonpath={.status.availableReplicas}
  equals: "1"            # or  matches: REGEX   or  at_least: NUMBER
  within_seconds: 600    # the state may take this long to come about
  takes_seconds: 30      # one question may take this long to answer
```

`sh:` instead of `kubectl:` runs a shell script on `node` (default `server`). A command that fails is never the right
answer, whatever was expected.

## Exercises

An exercise is a folder with `exercise.yaml`; `LABFORK_EXERCISES` names the parent of the folders (default
`./exercises`, which holds three examples on the demo workload).

```yaml
title: The Service selects no pod
template: k3s-two-node        # the template it is made for
needs: []                     # add-ons the template must have
task: |
  What the learner reads.
start: |                      # shell on the server: puts the fault in
  k3s kubectl -n demo patch service web -p '{"spec":{"selector":{"app":"wbe"}}}'
starts_with: [...]            # expected states right after the start: the fault is really there
solved: [...]                 # the validator: expected states of a solved exercise
solution: |                   # the answer key, and the test of the validator
  k3s kubectl -n demo patch service web -p '{"spec":{"selector":{"app":"web"}}}'
```

A file `lib.sh` beside the exercise folders is a bash prelude for every script and every `sh` check.

```sh
labfork exercise list | show NAME
labfork exercise start LAB NAME      # put the exercise into a lab
labfork exercise check LAB NAME      # exit 0 when every expected state holds
labfork exercise solve LAB NAME      # run the solution
labfork exercise test NAME...        # prove the exercise in a new lab
```

`exercise test` forks a lab and proves five things: the template has what the exercise needs; the start puts the
fault in; the validator says "not solved"; after the solution the validator says "solved"; a reset gives the first
state back. A validator that cannot tell a broken lab from a solved one does not pass.

## What was tested

All of this ran on 26 December 2026 on one host: 8 vCPU, 32 GiB, nested KVM, Virtax 0.1.21, K3s v1.37.4+k3s1,
branch `engine-templates`. Every number is one run. The files are in `docs/evidence/boxd-x86/templates`.

| What | Result |
|---|---|
| Integration checks of the engine on this branch | 71 of 71 passed (`integration-summary.txt`) |
| `k3s-ha`: build, capture, fork | built and captured in 1.5 min; a fork of all five nodes was ready in 5.0 s, healthy and at its baseline; three servers with the roles control-plane and etcd (`exec-k3s-ha.txt`) |
| `k3s-argocd` | built in 2.2 min; fork 5.8 s; every Argo CD pod running in the fork |
| `k3s-kwok` | built in 1.2 min; fork 4.5 s; ten simulated nodes Ready, `fleet` scaled from 50 to 200 simulated pods in 20 s |
| `k3s-ai` | built in 2.7 min, the model pulled at build time; fork 8.2 s; the model answered a prompt in the fork, which has no internet; Headlamp answered on its port |
| The three example exercises | all proved by `exercise test`, 11 to 25 s each (`exercises-1.json`) |
| Ten exercises from course scenarios, on a three-node template with the course's app (kept in a private repository) | nine proved, 19 to 196 s each (results with the exercises); the tenth has a validator that measures lost requests under load and passed 1 run in 3 |
| MicroShift (OKD build 5.0, CentOS Stream 10, CRI-O) in one Virtax machine, by hand, outside the engine | node Ready and the OpenShift DNS, router and service-ca pods running 2 min after the start; a point was captured, and a copy started from it on another address was Ready and replaced a deleted pod 16 s later (`distro-microshift.json`) |

Two things the tests found:

- With K3s's NetworkPolicy controller, a call to a Service without endpoints gives a timeout (nginx: 504 after 60 s),
  not a refusal (502). `k3s.network_policy: false` gives the refusal. Both were seen in a lab.
- The host's storage pool (64 GiB as installed) was full after four templates. Virtax then lets machines that exist
  wait for room without saying so: boxd-sh/virtax#2210. Until a pool's free room can be read, keep few templates.

## What was not

- **OpenShift or OKD with its full control plane.** It needs Red Hat CoreOS nodes and about 16 GiB each; not tried.
  MicroShift is the OpenShift API that fits: it worked by hand on one node. It is not a template yet: the engine's guest
  is K3s only (`src/labfork/k3s.py`), MicroShift's storage add-on (TopoLVM) had no volume group and did not start, and
  a multi-node MicroShift was not tried.
- **k0s.** Tried four times on Alpine without an init system: `k0s controller --single` starts its components and
  shuts down after about a minute. The cause was not found.
- **kubeadm.** Not tried.
- **LocalAI and Open WebUI.** Not built: their images are several GiB. The `ollama` add-on shows the pattern.
- **Argo CD, Headlamp and Ollama add-ons after a reset or a hibernate.** Only build, capture and one fork were run.
- **Many labs of the large templates at once.** One lab at a time was forked.
- **arm64.** Everything here ran on x86-64.
