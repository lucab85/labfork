# ADR-001: Python and the official Virtax SDK

**Status:** accepted, 24 December 2026.

**Decision.** The orchestrator is Python 3.13 on the official `virtax` SDK, pinned to the release of the cluster: 0.1.20 at first, 0.1.22 since
26 December 2026.

**Why.** The PRD left Python or TypeScript to what works. The Python SDK 0.1.20 has every operation LabFork needs, and
the doctor ran them on a real cluster: networks, disks from images, machines, exec, file writes, points, disk copies,
egress and labels. Starting from a point is in the SDK too, but has not completed on our host (BUGS.md, B02).

**Consequences.**
- The SDK's waits have no time limit, so `VirtaxProvider` polls with a deadline. Every wait ends.
- TypeScript's helper that copies all disks of a point has no Python twin; `start_from_point` matches devices by name.
- 0.1.20 is the minimum. In 0.1.11 to 0.1.19 a point's disk could be older than its memory (virtax #1987).
- A machine in a crash loop looks like a slow one (B04), so a deadline is the only sign of it.
