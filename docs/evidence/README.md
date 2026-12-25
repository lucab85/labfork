# Evidence
Output of real runs, unedited. What failed stays here, named so.

| Files | What | Host |
| - | - | - |
| `integration-2/` | `scripts/integration.sh`, 63 of 63. `summary.txt` first; `reports/` has one JSON per operation with its timings | emulated arm64 |
| `integration-1/` | the run before it, 41 of 42 | emulated arm64 |
| `demo-arm64-tcg-1.json` | `labfork demo`, passed | emulated arm64 |
| `bench-arm64-tcg.*` | `labfork bench`: raw CSV and summary | emulated arm64: **not a benchmark of real hardware** |
| `story-arm64-tcg.cast` | terminal recording of `scripts/record_story.sh`, full waits (`asciinema play`) | emulated arm64 |
| `doctor-*.json` | `labfork doctor`; the name says host, start mode and result | several |
| `probe-*`, `k3s-readdress-docker.txt` | experiments made before the product (`docs/experiments.md`) | several |
| `virtax-report/` | what was sent to the Virtax project with its issues | several |
