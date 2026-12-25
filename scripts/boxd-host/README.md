# Virtax on a boxd cloud machine
What it took on a boxd machine with 8 vCPU and 32 GiB (Ubuntu 24.04, kernel 6.18.0-boxd6, x86-64, `/dev/kvm` present), with Virtax 0.1.21.
Virtax runs nested there, so timings are not those of bare metal.

1. `sudo apt-get install linux-headers-$(uname -r) dkms openssh-server`: the headers come from boxd's own package source.
2. The installer reaches the host over SSH, and `ssh.service` is masked on these machines. Start a second `sshd` for this machine only:
   `sudo mkdir -p /run/sshd && sudo /usr/sbin/sshd -p 2222 -o ListenAddress=127.0.0.1`, with your own key in `~/.ssh/authorized_keys`
   and a `Host` entry for port 2222 in `~/.ssh/config`. Name that entry as `ssh` in `cluster.toml`.
3. `virtax-install init --example single-node`, then set `at`, both `blocks`, `addresses` (the address of `eth0`) and `outside = "eth0"`.
   `virtax-install up cluster.toml` took three minutes.
4. Docker is installed and sets the FORWARD policy to DROP, so machines have no egress and `labfork doctor` says `blocked`. Let them out:
   `iptables -I DOCKER-USER 1 -s 10.64.0.0/10 -o eth0 -j ACCEPT` and
   `iptables -I DOCKER-USER 2 -d 10.64.0.0/10 -i eth0 -m state --state RELATED,ESTABLISHED -j ACCEPT`.
5. `VIRTAX_API` is the address of `eth0`, `VIRTAX_API_KEY` the content of `.virtax-state/api-key`. Then `uv run labfork doctor --architecture x86-64`.
