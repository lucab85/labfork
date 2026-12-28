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
| `k3s-ai` | 1 server, 1 agent (4 CPUs, 4 GiB, a disk of 24 GiB) | add-ons `ollama`, `headlamp` and `openwebui` |
| `k3s-localai` | 1 server, 1 agent (4 CPUs, 4 GiB) | add-on `localai` |
| `kubeadm-three-node` | 1 control plane, 2 workers | Kubernetes v1.37.0 as kubeadm installs it, containerd, kindnet |
| `kubeadm-ha` | 3 control planes (each a member of etcd), 1 worker | the same, with a control plane that survives the loss of one server |
| `k0s-three-node` | 1 controller that is a worker too, 2 workers | k0s v1.37.4: etcd, kube-router, konnectivity |
| `microshift` | 1 node (4 CPUs, 6 GiB, a disk of 20 GiB) | the OpenShift API: routes, security context constraints, `oc` (OKD build) |

A manifest may have 1, 3 or 5 servers. The first node is the server named `server`; the others join it. A template
larger than the default budget (3 nodes, 6 CPUs, 6 GiB) needs `LABFORK_BUDGET_NODES`, `LABFORK_BUDGET_CPUS` and
`LABFORK_BUDGET_MEMORY_MIB`.

## Distributions

`distribution:` in a manifest says what runs Kubernetes on the nodes. The default is `k3s`. A fork, a reset, the
health check, add-ons and exercises are the same code for all of them: only the install differs. Each node of another
distribution has a command `k3s` that hands `kubectl`, `crictl` and `ctr` on, because checks and exercises say
`k3s kubectl`.

| `distribution` | Image | How it runs in a Virtax machine | Limits |
|---|---|---|---|
| `k3s` | Alpine | one process, stopped with a signal for a capture | 1, 3 or 5 servers |
| `kubeadm` | the kind project's `kindest/node` (kubelet, kubeadm, containerd, systemd) | systemd in namespaces of its own under a cgroup, which is frozen for a capture; `kubeadm init` and `kubeadm join` on `lab0` | 1 or 3 control planes; x86-64 only |
| `k0s` | Alpine, the k0s program with a checksum (`k0s:` in the manifest) | k0s and what it starts in a cgroup, which is frozen for a capture; the API and etcd on `lab0`; workers join with a token | one controller |
| `microshift` | MicroShift's own image (CentOS Stream, CRI-O, systemd) | as kubeadm; MicroShift is a unit of the image | one node; x86-64 only; no storage add-on (TopoLVM is moved away: it needs a volume group) |

OpenShift or OKD with its full control plane is not a template yet: it needs Red Hat CoreOS
nodes of about 16 GiB each and an installer that owns the machines' boot. `microshift` is the OpenShift API that fits
in a machine.

A node's boot disk is as large as the provider makes it (10 GiB on Virtax). `disk_gib` on a node asks for more, up to
64: large images need it.

`k3s.network_policy: false` starts K3s without its NetworkPolicy controller. With the controller, a pod that calls a
Service without endpoints waits for a timeout, because the controller accepts the packet before kube-proxy's rule can
refuse it. Without it the connection is refused at once, as in a kind cluster, and no NetworkPolicy is enforced.

## A template made of another

A template whose file says `based_on: NAME` is not built from the image. LabFork starts a copy of the template NAME, gives it what this
file has more (memory, packages, add-ons, the NetworkPolicy controller on or off) and captures it. `labfork template create` does all of it;
there is nothing to capture after.

```yaml
name: k3s-traffic
based_on: k3s-std
nodes:
  - { name: server, role: server, cpus: 1, memory_mib: 2304, memory_most_mib: 4096 }
addons: [shop, traffic]
```

- The points hold only what changed in the copy. Labs of both templates share the rest on the host, as labs of one template do.
- A copy can be given more memory or processors only up to the `memory_most_mib` and `cpus_most` of the template it is made of, and Virtax cannot raise them later
  (boxd-sh/virtax#2870). So the first template says how far the others may grow. Linux sees new memory within seconds; the
  kubelet reads it only as it starts, so K3s is started again once on every node, in the copy that becomes the template.
- Image, K3s version, nodes and processors must be the same, and the new file must name every package and add-on of the other.
- An exercise's ready template (`labfork exercise ready`) is made of its template in the same way, so three layers are usual.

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
| `openwebui` | Open WebUI v0.14.3 (slim), a chat page for Ollama's models on port 30082, without sign-in; it adds the model `qwen2.5:0.5b`, which takes the tools that Open WebUI sends. After `ollama`, on a node with `disk_gib: 24` |
| `localai` | LocalAI v5.3.1 with the model `lfm2.5-230m`, an OpenAI-compatible API on port 31808 |

## Expected states

One format says that an add-on is ready and that an exercise is solved:

```yaml
- name: argocd-server is available
  kubectl: get deployment argocd-server -n argocd -o jsonpath={.status.availableReplicas}
  equals: "1"            # or  matches: REGEX   or  at_least: NUMBER
  within_seconds: 600    # the state may take this long to come about
  takes_seconds: 30      # one question may take this long to answer
  alone: true            # asked after the others, by itself: it changes what they read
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
  wait for room without saying so: boxd-sh/virtax#2210. The pool's room can be read (`cluster.pool()`), and LabFork
  now refuses a build or a fork that it has no room for, and says to delete templates.

## What was tested later the same day

Same host, branch `more-templates`. One run each unless it says more.

| What | Result |
|---|---|
| `k3s-localai` | built in about 1.8 min; fork 4.4 s; a chat completion answered in the fork, without internet |
| `k3s-ai` with `openwebui` | built in 3.4 min; forks in 8.6 s and 11.9 s; a chat in the page answered in the fork (seen in a browser) |
| kubeadm, Kubernetes v1.37.0, in one Virtax machine, by hand | node Ready; a copy started from a point on another address was healthy after 5.5 s (`distro-kubeadm.log`, `experiments/distros`) |
| k0s v1.37.4 in one Virtax machine, by hand | did not work in six runs (`distro-k0s.log`) |
| Six more course exercises (private repository) | all proved; one needed a change of its validator, one found the second fault below |
| Integration checks of the engine on this branch, after the changes below | 71 of 71 passed (`integration-summary-more-templates.txt`) |

Three more things these tests found:

- Two large images (Ollama, Open WebUI) fill the 10 GiB of a default boot disk. The kubelet then reports disk
  pressure and evicts every pod of the node; the symptom was a timeout between pods. A node can ask for more:
  `disk_gib`.
- After `kubectl rollout restart`, CoreDNS moved to a node that did not have its image, and stayed in
  ImagePullBackOff, since a lab has no internet. A build now pulls K3s's own images on every node.
- Open WebUI sends its built-in tools with every chat. A model that does not take tools (`smollm2:135m`) answers
  with an error in the page, while the API checks of the add-on passed. The add-on now has a check with a tool.

## What was tested on the third run

Same kind of host, 26 December 2026, branch `more-templates`. Evidence in `docs/evidence/boxd-x86/distributions`.

| What | Result |
|---|---|
| `kubeadm-three-node` through the engine, two builds | built and captured in 267 s and 203 s; forks ready in 17.0 s and 12.1 s, three nodes Ready on their `lab0` addresses; resets in 16.6 s and 15.4 s |
| `kubeadm-ha` through the engine, one build | built and captured in 233 s; fork of all four nodes ready in 9.4 s, three etcd members and three API servers running; reset in 11.9 s |
| `k0s-three-node` through the engine, one build | built and captured in 137 s; fork ready in 6.5 s, three nodes Ready; reset in 7.6 s |
| `microshift` through the engine, with TopoLVM | built in 522 s; fork 29.2 s; reset 39.9 s; OpenShift DNS, router and service-ca running |
| `microshift` through the engine, without TopoLVM | built in 195 s; fork 15.5 s; reset 15.9 s; the same pods running |
| `microshift` on Virtax 0.1.22, 27 December, without its restart on a clock change (B25) | fork 3.5 s, reset 4.0 s (median of 10); two OpenShift exercises (a Route, a security context constraint) proved |
| `k3s-kwok` after the add-on's fix, three builds in a row | all three built, 66 to 68 s each (`kwok-builds.txt`); before it one build in three stopped at 49 of 50 simulated pods |
| k0s by hand, after the cause below was found | installed in 45.5 s; a copy on another address healthy after 6.2 s (`distro-k0s.log`) |
| Integration checks of the engine on this branch, after all changes above | 71 of 71 passed (`integration-summary.txt` in that folder) |

What these runs found:

- **k0s needs `/run/user/0`.** It writes the kubelet's first kubeconfig there. An init system would have made the
  folder; Alpine in a machine has none. Without it the controller starts everything, fails after about a minute, and
  the log says only "context canceled". That was the six failed runs.
- **MicroShift's `storage.driver: none` does not stop TopoLVM in the OKD build**, which ships it as manifests of its
  own. Its pods crash-loop without a volume group and made every fork wait. The driver moves those manifests away.
- **KWOK leaves pods Pending when they are made while its controller starts.** Provoked in a lab, 0 of 50 simulated
  pods ran after 90 s and all 50 four minutes later (`kwok-controller-restart.txt`). A build applied the fleet together
  with the controller. The add-on now applies it after the controller works.
- **The pool filled again** (four templates, eight points). A machine that waits for room cannot be stopped either
  ("the machine cannot do this in the phase it is in"), so the delete of its lab failed, and LabFork then refused
  every later command, the delete of a template included: the one thing that frees room. A lab that cannot be
  deleted yet no longer blocks other commands.

## What was not

- **OpenShift or OKD with its full control plane.** Not a template. OKD on one node
  was installed and copied by hand, outside the engine: [experiments/openshift](../experiments/openshift/README.md). Red Hat's OpenShift was not tried.
  MicroShift is the OpenShift API that fits, and is a template now. Storage in it (TopoLVM) and a multi-node
  MicroShift were not tried.
- **More than one controller with k0s.** K3s and kubeadm have templates of three servers (`k3s-ha`, `kubeadm-ha`).
  In `kubeadm-ha` the loss of a server was not tried: only build, fork and reset.
- **Hibernate and the integration checks on kubeadm, k0s and MicroShift; add-ons and exercises on k0s, add-ons on MicroShift.**
  On a kubeadm template, add-ons (files, images, `tree`, `setup`, `ready`) and exercises with start, checks, solution and
  reset work without a change to the engine: a private template with four add-ons built in about 390 s and its
  exercises ran on forks, Cilium 1.20.5 in place of kindnet among them. Istio ambient needs two chart options there
  (B22 in `BUGS.md`). NetworkPolicy on k0s and MicroShift was not checked.
- **The `openwebui` and `localai` add-ons after a reset or a hibernate**, and Open WebUI's page beyond one chat.
- **Argo CD, Headlamp and Ollama add-ons after a reset or a hibernate.** Only build, capture and one fork were run.
- **Many labs of the large templates at once.** One lab at a time was forked.
- **arm64.** Everything here ran on x86-64.
