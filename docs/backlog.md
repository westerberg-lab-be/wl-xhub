# Backlog — wl-xhub

What is open, one line each: `- **XH-NNN** <title> — <date>, <link> — waits on: <what, or nothing>`.
Closing one removes its line in the commit that does the work.

**Next free ID: XH-007.**

## Waiting on another repository
- **XH-001** Register wl-xhub in wl-orchestrator's registry (`scaffolded`, public), as wl-xcamacq is. — 2026-12-19, [wl.yaml](../wl.yaml) — waits on: the repository's creation on GitHub
- **XH-002** Write what the design's §14 asks of each neighbor into `docs/asks/` (wl-sync, wl-xcon, wl-shook, wl-xpreproc), with the link-format details the plan pins (the CRC's parameters, the command check, the golden files). — 2026-12-19, [the design](superpowers/specs/2026-12-19-wl-xhub-design.md) — waits on: nothing (the plan's Task 1)

## Facts still to read
- **XH-003** The ADS8588S's noise (SNR) on the ±5 V range, from TI's data sheet, and the A1 noise budget it implies (design §6, UNVERIFIED); the AD7606 family as the alternative. — 2026-12-19, [the design](superpowers/specs/2026-12-19-wl-xhub-design.md) — waits on: nothing (the plan's Task 11)
- **XH-004** The P12 phantom feed resistors from IEC 61938 itself (design §5.1 says 680 Ω per leg, UNVERIFIED). — 2026-12-19, [the design](superpowers/specs/2026-12-19-wl-xhub-design.md) — waits on: access to the standard (the plan's Task 11)

## Waiting on the rig
- **XH-005** Fix the case's size after measuring the space behind and under rig 1's screen (design §10). — 2026-12-19, [the design](superpowers/specs/2026-12-19-wl-xhub-design.md) — waits on: a measurement at rig 1
- **XH-006** Choose the wall crossing, continuous fiber through a waveguide tube or a bulkhead coupler, at the first install; test L1 checks the link as installed (design §10). — 2026-12-19, [the design](superpowers/specs/2026-12-19-wl-xhub-design.md) — waits on: the first install
