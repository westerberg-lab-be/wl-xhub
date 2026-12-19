# CHECKPOINT — wl-xhub

Rewritten in place at the end of every session; what moved is in `git log`.

## Where the build is (2026-12-19)
**The design and the build plan are approved (2026-12-19). The build is on branch `build-1`; Task 1 of 23
is done. Nothing is ordered.** The link format v1.1 (design §8) is accepted by wl-sync, whose board
firmware is not written yet; the details agreed with wl-sync the same day are in the design's §8.7. The
sync box's rev B board, which receives this hub's link, is still being laid out in wl-sync.

- The design: `docs/superpowers/specs/2026-12-19-wl-xhub-design.md`. The plan:
  `docs/superpowers/plans/2026-12-19-wl-xhub.md` (23 tasks: 11 firmware on the host, 6 for the boards, 6 HARDWARE).
  The PI's decisions: `docs/decisions.md`. Licenses: `LICENSES.md`. What we need of neighbors: `docs/asks/`.
  Dependencies and their licenses: `docs/dependencies.md`.
- **Task 1 built:** the Rust workspace (one crate so far, `firmware/link`, `xhub-link`: the link's constants
  and its CRC-16/IBM-3740), the Python test setup (`pyproject.toml`; `conftest.py` with the `kicad` and
  `ngspice` markers), CI (`.github/workflows/ci.yml`), the public-repository scan (`tests/test_public.py`),
  and the four asks. Rust 1.100.0 is pinned in `rust-toolchain.toml`.
- The checks, from the repository's root, in one chain before every commit:
  `set -o pipefail; cargo test 2>&1 | tail -3 && XHUB_REQUIRE_TOOLS=1 pytest -q 2>&1 | tail -5 && wl-check .`
  The plan's Global Constraints add the target build once a target crate exists (Task 10).

## What is next
1. Task 2: the tick byte, the data frame, the Python reference and the golden files. Read the plan's header,
   Global Constraints, Calls and Task 2, and the design's §8 with §8.7.
2. Tasks 3 to 17 in order, one at a time on `build-1`; the hardware tasks wait for boards the PI orders.
3. XH-001: register the package in wl-orchestrator once the GitHub repository exists.

## Open with the PI
Nothing waits on him now. At the merge ask, tell him the design's §8 gained §8.7, the details agreed with
wl-sync (the CRC named in full as CRC-16/IBM-3740), with no version change.
