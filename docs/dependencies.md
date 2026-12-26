# Dependencies and licences
From the packages' own metadata, 25 December 2026. Versions are locked in `uv.lock`; images and K3s are pinned by checksum.

| What | Version | Licence | Used |
| - | - | - | - |
| virtax (SDK) | 0.1.22 | Apache-2.0 | run |
| grpcio, protobuf | 1.86.1, 7.37.1 | Apache-2.0, BSD-3-Clause | run, through virtax |
| pydantic, pydantic-core, annotated-types, typing-inspection | 2.14.4, … | MIT | run |
| typing-extensions | 4.16.0 | PSF-2.0 | run |
| PyYAML | 6.0.5 | MIT | run |
| pytest, pluggy, iniconfig, ruff | 9.2.0, … | MIT | development |
| pygments, packaging | 2.21.1, 26.4 | BSD-2-Clause, Apache-2.0 or BSD-2-Clause | development |
| K3s | v1.37.4+k3s1 | Apache-2.0 | downloaded into a template, not in this repository |
| Alpine image | 3.25.1 | several, per package | pulled, not redistributed |
| BusyBox image | 1.37 | GPL-2.0 | pulled, not redistributed |

`hostfix/labfork_kvm_cmo.c` is a kernel module and declares `Dual MIT/GPL`: the kernel functions it uses
require a licence compatible with the GPL. LabFork itself, that file included, is under the [MIT licence](../LICENSE).
