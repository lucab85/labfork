# Evidence
Output of real runs, unedited. What failed stays here, named so.

| Files | What | Host |
| - | - | - |
| `boxd-x86/` | `class/`: the newest run, `scripts/integration.sh` 71 of 71, and classes of 5 to 30 labs made side by side (its own README). `early-probes/`: `scripts/integration.sh` 66 of 66 with the default settings, `labfork bench`, and `ten-labs/` (ten labs side by side, and the same before a fix). `direct-peers/`: `scripts/integration.sh`, 67 of 67, and `labfork bench` with ADR-005. `dns/`: the benchmark before it, with the paused copy (`bench-warm`) and without (`bench-cold`). `doctor.json`. `docker-hub-429.log`: why the last run stopped | boxd cloud machine, x86-64, nested KVM: **not a benchmark of bare metal** |
| `integration-5/` | `scripts/integration.sh`, 67 of 67, with the template kept in memory (ADR-006) | emulated arm64 |
| `integration-4/` | `scripts/integration.sh`, 66 of 66, with the API asked directly (ADR-004); started by hand | emulated arm64 |
| `integration-3/` | `scripts/integration.sh`, 66 of 66, with the fixed inner address (ADR-003). `summary.txt` first; `reports/` has one JSON per operation with its timings | emulated arm64 |
| `integration-2/` | the same before the fixed address, 63 of 63. `summary.txt` first; `reports/` has one JSON per operation with its timings | emulated arm64 |
| `integration-1/` | the run before it, 41 of 42 | emulated arm64 |
| `demo-arm64-tcg-1.json` | `labfork demo`, passed | emulated arm64 |
| `bench-arm64-tcg-fast-health.*` | `labfork bench` with ADR-004: raw CSV and summary | emulated arm64: **not a benchmark of real hardware** |
| `bench-arm64-tcg-fixed-address.*` | the same before ADR-004 | emulated arm64: **not a benchmark of real hardware** |
| `bench-arm64-tcg.*` | the same before the fixed address | emulated arm64: **not a benchmark of real hardware** |
| `story-arm64-tcg.cast` | terminal recording of `scripts/record_story.sh`, full waits (`asciinema play`) | emulated arm64 |
| `doctor-*.json` | `labfork doctor`; the name says host, start mode and result | several |
| `probe-*`, `k3s-readdress-docker.txt` | experiments made before the product (`docs/experiments.md`) | several |
| `virtax-report/` | what was sent to the Virtax project with its issues | several |
