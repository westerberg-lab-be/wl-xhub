# Backlog — wl-xhub

What is open, one line each: `- **XH-NNN** <title> — <date>, <link> — waits on: <what, or nothing>`.
Closing one removes its line in the commit that does the work.

**Next free ID: XH-009.**

## Waiting on another repository
- **XH-001** Register wl-xhub in wl-orchestrator's registry (`scaffolded`, public), as wl-xcamacq is. — 2026-12-19, [wl.yaml](../wl.yaml) — waits on: the repository's creation on GitHub
- **XH-008** The 12.5 MBd fallback with format v1.2: its 25-byte frame takes 20.0 µs there, the whole frame period (ARITH), so the one-line fallback no longer fits; settle with wl-sync how to fall back (design §4, §8.3). — 2026-12-19, [the design](superpowers/specs/2026-12-19-wl-xhub-design.md) — waits on: wl-sync's view; needed only if test L1 (the plan's Task 22) finds 25 MBd marginal

## Facts still to read
- **XH-003** The ADS8588S's noise (SNR) on the ±5 V range, from TI's data sheet, and the A1 noise budget it implies (design §6, UNVERIFIED); the AD7606 family as the alternative. — 2026-12-19, [the design](superpowers/specs/2026-12-19-wl-xhub-design.md) — waits on: nothing (the plan's Task 12)
- **XH-004** The P12 phantom feed resistors from IEC 61938 itself (design §5.1 says 680 Ω per leg, UNVERIFIED). — 2026-12-19, [the design](superpowers/specs/2026-12-19-wl-xhub-design.md) — waits on: access to the standard (the plan's Task 13)

## Waiting on a later task
- **XH-007** Ship libm's MIT notice with the hub's firmware image whenever one is distributed (libm is compiled into it; `docs/dependencies.md`). — 2026-12-19, [dependencies](dependencies.md) — waits on: the plan's Task 16

## Waiting on the rig
- **XH-005** Fix the case's size after measuring the space behind and under rig 1's screen (design §10). — 2026-12-19, [the design](superpowers/specs/2026-12-19-wl-xhub-design.md) — waits on: a measurement at rig 1
- **XH-006** Choose the wall crossing, continuous fiber through a waveguide tube or a bulkhead coupler, at the first install; test L1 checks the link as installed (design §10). — 2026-12-19, [the design](superpowers/specs/2026-12-19-wl-xhub-design.md) — waits on: the first install
