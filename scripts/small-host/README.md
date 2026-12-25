# Virtax on a 1 GB x86-64 cloud VM
What it took on an Oracle E2.1.Micro (2 vCPU, 952 MiB, kernel 7.0). It runs `labfork doctor --memory 128`, not K3s.

1. Boot the kernel with `kho=off` (B09).
2. Install 0.1.20 from `cluster.example.toml`: no ingress node, no spare VMM.
3. Oracle's firewall rejects forwarded packets. Let the machines out:
   `iptables -I FORWARD 1 -s 10.64.0.0/10 -o ens3 -j ACCEPT` and
   `iptables -I FORWARD 2 -d 10.64.0.0/10 -i ens3 -m state --state RELATED,ESTABLISHED -j ACCEPT`.
4. Run `hostfix/labfork_guard.c` as a service: it stops Virtax before the host stalls.
5. Stop everything else on the host first.

After stopping Virtax by force, delete the links named `virtax-*` and `vx-*` and `/sys/fs/bpf/virtax*`: they keep about 240 MB.
