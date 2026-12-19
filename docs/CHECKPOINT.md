# CHECKPOINT — wl-xhub

Rewritten in place at the end of every session; what moved is in `git log`.

## Where the build is (2026-12-19)
**The design is approved (2026-12-19); nothing is built and nothing is ordered.** The link format v1.1
(design §8) is accepted by wl-sync, whose board firmware is not written yet. The sync box's rev B board,
which receives this hub's link, is still being laid out in wl-sync.

- The design: `docs/superpowers/specs/2026-12-19-wl-xhub-design.md`. The PI's decisions:
  `docs/decisions.md`. Licenses: `LICENSES.md`.

## What is next
1. The build plan, `docs/superpowers/plans/`, for the PI's review.
2. XH-002: write §14's asks of wl-sync, wl-xcon, wl-shook and wl-xpreproc into `docs/asks/`.
3. XH-001: register the package in wl-orchestrator once the GitHub repository exists.
