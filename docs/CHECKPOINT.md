# CHECKPOINT — wl-xhub

Rewritten in place at the end of every session; what moved is in `git log`.

## Where the build is (2026-12-19)
**The design is approved (2026-12-19); the build plan is written, for the PI's review; nothing is built and nothing
is ordered.** The link format v1.1 (design §8) is accepted by wl-sync, whose board firmware is not written yet. The
sync box's rev B board, which receives this hub's link, is still being laid out in wl-sync.

- The design: `docs/superpowers/specs/2026-12-19-wl-xhub-design.md`. The plan:
  `docs/superpowers/plans/2026-12-19-wl-xhub.md` (23 tasks: 11 firmware on the host, 6 for the boards, 6 HARDWARE).
  The PI's decisions: `docs/decisions.md`. Licenses: `LICENSES.md`.

## What is next
1. The PI's review of the plan, and his answer to its one question (the stand-in adapter board).
2. On his yes: branch `build-1`, Task 1 (it closes XH-002, the asks).
3. XH-001: register the package in wl-orchestrator once the GitHub repository exists.
