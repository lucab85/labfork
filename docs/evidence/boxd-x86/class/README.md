# A class of labs at once, on boxd

boxd cloud machine, 8 vCPU, 32 GiB, x86-64, nested KVM, Virtax 0.1.21, one host. `labfork lab fork c1 c2 ...`, commit 9c44c7d
(`class-5`, `class-10`, `class-20`, `class-30`: the commit before it, which made all labs at the same moment). Not bare metal.

| Labs | One after the other | All at the same moment | In waves (`LABFORK_FORK_WIDTH`) |
| - | - | - | - |
| 5 | about 20 s (3.9 s each) | 8.5 s | |
| 10 | about 40 s | 22.5 s | 36.2 s (3), 29.7 s (5) |
| 20 | about 80 s | 111.7 s | 79.5 s (4), 83.4 s (6) |
| 30 | | 20 ready; Virtax refused the machines of 10: "no worker has room" | |

Every lab that became ready passed `labfork verify` afterwards. The labs Virtax refused were removed and nothing was left over.

What it says: making labs side by side helps while the host has free CPUs. Waking a K3s node costs CPU time, and labs that
run idle take CPU too. With 20 labs on 8 vCPU the host is the limit and side by side gains nothing. `integration/`:
`scripts/integration.sh` on this commit, 71 of 71 (the 66 of before, and 5 for a class of three).
