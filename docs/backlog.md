# Backlog — wl-xhub

What is open, one line each: `- **XH-NNN** <title> — <date>, <link> — waits on: <what, or nothing>`.
Closing one removes its line in the commit that does the work.

**Next free ID: XH-012.**

## Waiting on another repository
- **XH-001** Register wl-xhub in wl-orchestrator's registry (`scaffolded`, public), as wl-xcamacq is. — 2026-12-19, [wl.yaml](../wl.yaml) — waits on: the repository's creation on GitHub
- **XH-008** Keep or drop the 12.5 MBd fallback with format v1.2. A v1.2 frame of 9 channels is 27 bytes, 21.6 µs at 12.5 MBd (ARITH), so wl-sync's preference (2026-12-19) is recorded in v1.2: the digital word in alternate frames, in the slow word's place, marked by byte 2's layout flag; lever and button timing 40 µs, the lever's position 20 µs. Those frames fill the whole 20 µs with no idle, so test L1 measures that margin and the two clocks' difference (design §4, §8.3). With no idle, a hub slower than the board falls behind (frames are paced by the board's tick). wl-sync's margins (2026-12-19, hub ±100 ppm all-in per §7, board ±65 ppm): 25 MBd 3.22 ns; 12.5 MBd 16.49 ns nominal but accumulating. Options: (a) a fractional divider set +1000 ppm fast, 9.02 ns every byte and 16.7 ns idle a frame (wl-sync's preference and ours); (a′) the last stop bit shortened by one PIO cycle, 3.15 ns on the last byte and 10.0 ns idle, jitter-free; or drop the fallback. — 2026-12-19, [the design](superpowers/specs/2026-12-19-wl-xhub-design.md) — waits on: test L1 (the plan's Task 22), then the choice with wl-sync

- **XH-011** If the 12.5 MBd fallback is kept (XH-008), the hub's side of it: `Hub` sends layout `00` only (the plan's Task 8); with the fallback it alternates layouts `11` and `10`, advances `seq`'s counter only on `10` frames, and steps the booth debounce every frame while sending its word every other one. `SimBoard` already reads both layouts. — 2026-12-19, [hub.rs](../firmware/core/src/hub.rs) — waits on: XH-008

## Facts still to read
- **XH-010** The provisional battery warnings, "critical" 6.60 V and "low" 7.00 V a pack (`battery::PROVISIONAL`, Call 10), are the builder's placeholders, UNVERIFIED: two cells in series at 3.30 and 3.50 V each, read from no data sheet (Sony's NP-F pages returned HTTP 403, 2026-12-19). Read the pack maker's figures if any are published, and check both voltages sit above the packs' protection cut-off and the hub's undervoltage lockout (design §9) before the hub first runs a session on battery. — 2026-12-19, [battery.rs](../firmware/core/src/battery.rs) — waits on: nothing (test P2, the plan's Task 21, replaces the table)
- **XH-003** The ADS8588S's noise (SNR) on the ±5 V range, from TI's data sheet, and the A1 noise budget it implies (design §6, UNVERIFIED); the AD7606 family as the alternative. — 2026-12-19, [the design](superpowers/specs/2026-12-19-wl-xhub-design.md) — waits on: nothing (the plan's Task 12)
- **XH-004** The P12 phantom feed resistors from IEC 61938 itself (design §5.1 says 680 Ω per leg, UNVERIFIED). — 2026-12-19, [the design](superpowers/specs/2026-12-19-wl-xhub-design.md) — waits on: access to the standard (the plan's Task 13)

## Waiting on a later task
- **XH-009** If Task 14 equalizes the mic's analog filter with `tools/design_fir.py --analog <csv>` (Call 15), the FIR alone is no longer flat: `firmware/core/tests/fir.rs`'s tones must then be judged on the FIR times the analog response, as `tests/test_fir_design.py` already is, and the CSV must be committed under a path relative to the repository. — 2026-12-19, [fir.rs](../firmware/core/src/fir.rs) — waits on: the plan's Task 14
- **XH-007** Ship libm's MIT notice with the hub's firmware image whenever one is distributed (libm is compiled into it; `docs/dependencies.md`). — 2026-12-19, [dependencies](dependencies.md) — waits on: the plan's Task 16

## Waiting on the rig
- **XH-005** Fix the case's size after measuring the space behind and under rig 1's screen (design §10). — 2026-12-19, [the design](superpowers/specs/2026-12-19-wl-xhub-design.md) — waits on: a measurement at rig 1
- **XH-006** Choose the wall crossing, continuous fiber through a waveguide tube or a bulkhead coupler, at the first install; test L1 checks the link as installed (design §10). — 2026-12-19, [the design](superpowers/specs/2026-12-19-wl-xhub-design.md) — waits on: the first install
