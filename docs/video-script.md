# Video, three minutes
Only real output. Waiting may be cut, and then the picture says so ("cut: 3 min"). The host is named on screen: if it is the emulated one,
say that its times are not benchmarks. Record with `asciinema` or a screen recorder; no personal data, addresses of real hosts or keys in view.

| Time | Picture | Words |
| - | - | - |
| 0:00 | A terminal: `kubectl get pods` in a broken cluster | A student broke their Kubernetes lab. That is what labs are for. Rebuilding it is the problem: install, join, seed, wait |
| 0:20 | Diagram from the README | LabFork prepares a two-node K3s cluster once, and keeps every node as a Virtax point: memory and disk |
| 0:40 | `labfork template list`, then `labfork lab fork ana`, `labfork lab fork ben` | From those points it starts as many labs as you allow. Each has its own network, machines and disks |
| 1:05 | `labfork lab exec ana -- k3s kubectl get nodes -o wide`, the same for ben | Same names and addresses inside, separate networks outside. Neither can reach the other: LabFork tests that every time |
| 1:25 | Ben's work: patch the ConfigMap. Then `labfork lab break ana --scenario deployment` and `lab status ana` | Ben works. Ana breaks something. The status says what, and never says healthy without having looked |
| 1:50 | `labfork lab reset ana` | A reset builds a replacement beside the broken lab, proves it, and only then swaps. If it fails, Ana keeps what she had |
| 2:15 | `lab status ana`, `lab status ben`, `labfork verify` | Ana is back at the baseline, checksum equal. Ben's work is still there |
| 2:35 | `docs/test-matrix.md`, `BUGS.md` | Every claim has a real run behind it, and what failed is written down too. Five defects went to the Virtax project |
| 2:50 | `labfork cleanup --all --yes`, the repository's address | One command, nothing left behind |

Record with `labfork demo` first as a rehearsal: it runs the same story and says `passed` or why not.
