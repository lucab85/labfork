# Sprint 0: go/no-go, 24 December 2026
**Virtax and the SDK: go. This Mac as the host: no-go. A different host is needed before Sprint 1 can pass its gate.**

| Gate | Result |
| - | - |
| Real Virtax 0.1.20 installed | Passed: Lima VM, Ubuntu 26.04, kernel 7.0, nested on an M4 Pro, with the B01 workaround |
| Create, exec, capture, copy, remove | Passed |
| Fork in disk start mode, isolation, egress denied, nothing left | Passed: `go-disk-only` |
| Fork from memory | **Failed**, 2 of 2: Apple's hypervisor stops (B02) |
| Two-node K3s | **Failed**: not ready after 900 s; guest memory too slow (B06) |
| Unit tests | 18 passed, on a fake provider |

## What the next host needs
x86-64 with KVM (bare metal or nested Intel), kernel 6.17 or later, about 16 vCPUs and 32 GiB, an SSD.
The first command there is `labfork doctor --architecture x86-64`; then the K3s probe, which still names arm64 downloads.

## Findings that change the plan
- Virtax addresses are unique in the whole cluster: a fork can never keep its address. Native DNS names solve this (ADR-002).
- `efi` guests do not exist on arm64, so that fallback needs x86-64.
- Release 0.1.20, with the fix for points whose disk was older than their memory, is out.
- The Virtax team does not support macOS under a cluster and recommends Linux, also for arm64. Boxd has no bare metal to lend.
