# CHECKPOINT — wl-xhub

Rewritten in place at the end of every session; what moved is in `git log`.

## Where the build is (2026-12-19)
**The design and the build plan are approved (2026-12-19). The build is on branch `build-1`; Tasks 1
to 3 of 23 are done. Nothing is ordered.** The link format v1.1 (design §8) is accepted by wl-sync, whose
board firmware is not written yet; the details agreed with wl-sync the same day are in the design's §8.7.
The sync box's rev B board, which receives this hub's link, is still being laid out in wl-sync.

- The design: `docs/superpowers/specs/2026-12-19-wl-xhub-design.md`. The plan:
  `docs/superpowers/plans/2026-12-19-wl-xhub.md` (23 tasks: 11 firmware on the host, 6 for the boards, 6 HARDWARE).
  The PI's decisions: `docs/decisions.md`. Licenses: `LICENSES.md`. What we need of neighbors: `docs/asks/`.
  Dependencies and their licenses: `docs/dependencies.md`.
- **Built so far:** the Rust workspace with one crate, `firmware/link` (`xhub-link`, `no_std`): the link's
  constants, its CRC-16/IBM-3740, (Task 2) the tick byte, the data frame's encoder and decoder, and
  `FrameReceiver`, the board side's byte-stream parser, and (Task 3) `command`: `encode_command` and
  `CommandParser`, which judges a command on the idle chunk closing its run, rejects in §8.7's order, and
  after `on_break` or power-up ignores flagged chunks until an idle one. The Python test setup, CI, the
  public-repository scan, the four asks.
- **The golden files** `golden/link-v1.1/` (`cases.json`, 308 cases; `README.md` gives the format, the
  receiver's rule and the command parser's) are written by `tools/make_golden.py` from `tools/linkref.py`,
  the independent Python reading of §8, and published as `hub-link-golden` (provisional). The Rust
  reproduces every case. Their `stream` cases pin the receiver's resync rule and its one count,
  `resync_candidates` (every failed sync candidate, diagnostic), both agreed with wl-sync on 2026-12-19
  (`docs/asks/wl-sync.md`, item 5). The board's `bad_frames` is per tick (§8.7) and is Task 8's to model
  in `SimBoard`. Kinds: `crc`, `tick`, `frame`, `stream`, `command`,
  `command_stream`; the reference already has `slow_word`, whose `slow` cases are Task 4's (preflight
  F2a), and the Rust golden test fails on a kind it has no check for.
- **A two-bit error can pass a command's check** (§8.7): the golden case
  `command_pd_thresh_819_2048_two_bits_flipped_passes` and `test_a_two_bit_error_can_pass_the_check` pin
  it. The guard is the board's read-back of sub-slots 11-12; Task 8's `SimBoard` models it (preflight F3).
- The checks, from the repository's root, in one chain before every commit (with rustup's `cargo` on
  `PATH`; `tests/test_crc.py` runs it too):
  `set -o pipefail; cargo test 2>&1 | tail -3 && XHUB_REQUIRE_TOOLS=1 pytest -q 2>&1 | tail -5 && wl-check .`
  The plan's Global Constraints add the target build once a target crate exists (Task 10).

## What is next
1. Task 4: the slow word. It adds `slow` cases to `make_golden.py` and a check for them to
   `firmware/link/tests/frame.rs`'s golden test, and consumes `Verdict` and `Reject` for sub-slot 13.
2. Tasks 5 to 17 in order, one at a time on `build-1`; the hardware tasks wait for boards the PI orders.
3. XH-001: register the package in wl-orchestrator once the GitHub repository exists.

## Open with the PI
Nothing waits on him now. At the merge ask, tell him the design's §8 gained §8.7, the details agreed with
wl-sync (the CRC named in full as CRC-16/IBM-3740), with no version change.
