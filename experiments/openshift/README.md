# OKD with its full control plane in one Virtax machine

The question: does OpenShift, not only MicroShift, run in a Virtax machine, and does a copy of it work? OKD is the open
build of OpenShift; this uses OKD and its public images. Red Hat's OpenShift was **not** run: it needs a Red Hat pull
secret, which is the owner's step.

This is an experiment, not a template of LabFork. The engine makes `oci` machines and runs commands inside them; an OKD
node is an `efi` machine, and nothing of Virtax runs in it (no `lab exec`, so no exercises yet).

## How it works

- The machine starts from an empty disk through UEFI. A second disk holds CentOS Stream CoreOS's live image with the
  installer's bootstrap-in-place config written into it (`vx.py embed`). The firmware finds nothing to boot on the first
  disk and boots the live image, which installs the node on the first disk and restarts. No QEMU and no second
  hypervisor take part.
- A copy of a machine gets a new address, and OpenShift does not take a new address. So the node only knows a card
  `lab0` with a fixed inner address, 192.168.126.10; `labnet.sh` keeps the machine's real card in a network namespace and
  translates (the same idea as LabFork's inner network for K3s and kubeadm). dnsmasq answers the cluster's own names.
- `ignition.py` puts this into the live image and, as a MachineConfig, into the installed node.

## Run it

On a Linux host with Virtax **0.1.22 or later**, 8 processors and 32 GiB, and a storage pool of at least 84 GiB (64 was
too small for the node and a copy, see below). In a folder with
`openshift-install` and `oc` of the same OKD release, an SSH key pair `key`, `key.pub`, and this folder as `openshift/`:

```sh
export VIRTAX_API=… VIRTAX_API_KEY=… PY=/path/to/python-with-virtax-sdk
MEMORY_GIB=16 bash openshift/install.sh
./openshift-install wait-for bootstrap-complete --dir sno
./openshift-install wait-for install-complete --dir sno
bash openshift/health.sh ADDRESS                            # healthy, and for 60 s without a break
bash openshift/fork-check.sh okd-point okd-copy hibernate   # copy it, and prove the copy
bash openshift/open-console.sh HOST ADDRESS                 # on your own computer: the web console over SSH
$PY openshift/vx.py clean                                   # remove all of it
```

The names `*.okd.test` must lead to the machine's address on the host; `health.sh` writes them into `/etc/hosts`.

## Results

26 December 2026, one boxd cloud machine (8 vCPU, 32 GiB, nested KVM, not bare metal), OKD 5.0.0-okd-scos.10, the node with 8 vCPU and
16 GiB. Raw output in `docs/evidence/boxd-x86/openshift/`.

All on Virtax 0.1.22. The last run, with every fix below and a pool of 170 GiB, is in `0.1.22-large-pool/`; one run each.

- **Install, unattended, from nothing:** 51 min 48 s; an earlier run took 46 min 39 s. All 34 cluster operators settled.
- **A copy is healthy.** The machine runs 28 s after the request, its API answers after 137 s, and it stays settled from 207 s on.
  At 271 s it had passed the strict check: 60 s without a break, every pod ready, a new pod started. A new deployment pulled its image
  from the internet through the copy's own address, and the console answered.
- **An operator from the catalog, in the copy:** 300 packages in OKD's community catalog; the Grafana operator was installed 47 s after
  the subscription. The console was opened from another computer with `open-console.sh`, with a sign-in as kubeadmin.
- The copy of a node that had just started from disk (`0.1.22/fork-f.txt`) is not counted: its API answered after 18 s, but its pods were
  still starting, and it was stopped before they were up.
- There is no StorageClass: an operator that asks for a volume waits until you add one.

## What went wrong on the way

- **The name server lost its listener (ours).** dnsmasq was bound to the inner address alone. When OVN's bridge `br-ex`
  took that address over from `lab0`, it stopped listening in two boots of three; no name resolved, no image was pulled, and
  the node stayed empty. It listens on every address now.
- **A copy ran on the wrong disk (ours).** `vx.py fork` copied the disk that the point's shape names: the machine's own, which goes
  on being written until the machine stops. The copy had the memory of one moment and the disk of a later one. The point has
  frozen disks of its own (`point.disks`), and those are the ones to copy. 0.1.22 refuses the wrong one ("the devices do not line up
  with the point", `device='boot'`); 0.1.21 let it through, so every copy made there was unsound.
- **A copy lost half of its connections (Virtax 0.1.21, gone in 0.1.22).** The copy had two network cards on one host
  interface, 16 queues in place of 8, and what the host gave to the second card was lost. A connection worked or not by its
  source port. Shown without OKD: 31 of 64 connections lost to a copy of a bare live image on 0.1.21, none on 0.1.22
  (`small-efi-0.1.21.txt`, `small-efi-0.1.22.txt`). How much of the OKD copy's trouble was this and how much the disk is not known.
- **"Healthy" for a moment is not healthy (ours, twice).** On 0.1.21 all 34 operators were settled 241 s after the copy started, and
  the API then came and went; so `health.sh` asked for 60 s without a break. That was still too weak: after a start from disk
  etcd holds what the operators said before the stop, and all looked settled while 66 pods had no network. It now also wants every
  pod ready and a new pod to start.
- **The disk's log is not cleaned (Virtax, open).** https://github.com/boxd-sh/virtax/issues/2407. The disk of an OKD node
  takes more and more of the pool. For a lab that lives for hours, watch the pool.
  The last run, on a fresh pool of 170 GiB, had no such failure in its hour; why not is not known.
- **The pool was too small for a copy (ours, made worse by the line above).** With 64 GiB the installed node held 51.6 GiB and Virtax
  keeps a quarter of a pool free: writes waited, the original did not hibernate, and the copy was refused. The pool was made
  84 GiB. It cannot grow while machines run.
- **After a power cut the node starts slowly, or not at all (OKD, open).** https://github.com/okd-project/okd/issues/2361. At its
  start CRI-O asks Multus for the state of the network; Multus is a pod and waits for CRI-O; each question ends after 60 s, which is
  also the time of CRI-O's watchdog. Here systemd killed it twice in ten minutes and the API never answered (`crio-loop.txt`).
  With a watchdog of 5 minutes, set by hand, the API answered 4 min 26 s later. Others report a loop without end. The remedy, from that issue, is a watchdog of 5
  minutes: `ignition.py` puts it into the node now. The last install ran with it; the power cut was not repeated there.
- **Two nodes do not fit 32 GiB.** A first copy ended with the host out of memory: the original must hibernate first.

## Not done

- Red Hat OpenShift. More than one node. arm64.
- A template of the engine: `efi` machines, checks without `exec` (over the API or SSH), one node's 16 GiB in the budget.
- Certificates: a node that sleeps longer than its certificates live (the first ones last 24 hours) was not tried.
