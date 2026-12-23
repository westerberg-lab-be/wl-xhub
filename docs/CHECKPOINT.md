# CHECKPOINT — wl-xhub

One page, rewritten in place at the end of every session. What moved is in `git log`.

## Where the build is (2026-12-23)
The design and the plan are approved (2026-12-19). The build is on branch `build-1`, which now holds the last board pass before the order
(`board-booth-sense`, joined 2026-12-23). **Nothing is ordered, no board exists, and the firmware has never run on a chip.** Nothing has been
measured on hardware.

- **Done:** Tasks 1 to 16 with 5b and 15b to 15j, Task 17, the whole-build review, and the board pass that answers its finding 1:
  the lever's and button's circuit flags the cable's opens and shorts (design §5.6, `docs/hardware/parts.md`, "The booth's inputs").
- **Hardware review 7 is answered but for one choice, the PI's** (below). Two faults still read as a press, unflagged: a leak of 330 Ω to 3.3 kΩ
  from the button's wire to ground, and that wire on the lever's position wire. The harness rule keeps the second out: two cables, two shields.
- **An unplugged lever now says reason 1**, not 2. Reason 1 also covers a broken presence or return wire, which look the same.
- **The firmware holds the booth's three-record rule** (design §5.6): each input is not measured if its own fault line was low in the record
  before, at or after its sample, or if one is missing. Tested on the host only. Firmware built before this must not run with a booth cable.
- **Old 8-pin booth cables must not be used:** J901 has 9 pins and a new pin-out (parts.md, "The booth connector").
- **Boards:** the hub (258 × 115 mm, six layers), the ambient sensor's board and the stand-in's adapter are routed and
  DRC-clean. Their files for PCBWay are in `hardware/{hub,amb,standin}/fab/`.
- **Firmware:** `firmware/link` (the link's format), `core` (the hub's logic), `pio`, `sim`, `hub` and `standin`. It builds for
  the RP2354A and is tested on the host. Both cores' loops are in the library and run against a simulated chip and I²C parts
  (`firmware/hub/tests/cores.rs`); `main.rs` keeps the register writes, which only the build and the bench cover (XH-110 to XH-114); its pin set-up is held as text by `tests/test_pin_setup.py`.
- **Link:** format v1.2 only (design §8), confirmed by wl-sync on 2026-12-23 against `golden/link-v1.2/`. wl-sync's board
  firmware is not written, and its rev B board is still being laid out.
- **Case:** Takachi AUPE66-36-16, with a circuit-board front panel. Cut nothing before XH-084's figures are checked on the case.
- **Bench:** `tools/` has one script per bench test. [bring-up.md](bring-up.md) is the runbook for Tasks 18 to 23. P1, P2 and L1 read
  recordings of any length as a stream; A1 and A2 need the runbook's test plug (XH-093).

## What to read
| For | Read |
|---|---|
| what the hub is and must do | `docs/superpowers/specs/2026-12-19-wl-xhub-design.md` |
| the case, panel and battery cable | `docs/superpowers/specs/2026-12-20-hub-case-design.md` |
| the tasks | `docs/superpowers/plans/2026-12-19-wl-xhub.md` |
| what the PI decided | `docs/decisions.md` |
| what is open | `docs/backlog.md` |
| every part, its data sheet and the sums | `docs/hardware/parts.md` |
| licenses; what we ask of neighbors | `docs/dependencies.md`, `LICENSES.md`; `docs/asks/` |

## The checks
From the root, in one chain before every commit, with rustup's `cargo` on `PATH`:

`set -o pipefail; cargo test 2>&1 | grep "test result" && cargo build --release -p xhub-fw -p xhub-standin --target thumbv8m.main-none-eabihf 2>&1 | tail -2 && XHUB_REQUIRE_TOOLS=1 pytest -q 2>&1 | tail -5 && python3 tools/make_golden.py --check && wl-check . && python3 hardware/gen/gen_hub.py --check && python3 hardware/spice/gen_benches.py --check && python3 hardware/gen/gen_fab.py --check && python3 hardware/gen/coupling.py`

After any change of a board or a part, run `gen_fab.py` and `assembly_drawing.py` in `hardware/gen/` again.

## What is next
1. The merge ask to the PI, with the fab package.
2. Before the order: stock (XH-100), the booth's panel connector (XH-104, XH-116), the battery cable's joints (XH-117) and when the front
   panel is ordered (XH-118).
3. At the first push: CI's ngspice version and TI's model downloads (XH-033, XH-034).
4. Register the package once the GitHub repository exists (XH-001).
5. Tasks 18 to 23 wait for the boards the PI orders. Task 22 also waits for wl-sync's rev B board.

## Open with the PI
- **The button's contact:** a wet leak can read as a press. A normally closed contact, new values for three resistors, or leave it:
  [asks/button-contact.md](asks/button-contact.md). **Before the order**, since the second changes the board's parts.
- **The booth's connector:** the drawn part is not sold singly and takes 14 weeks (XH-104). One plug for both inputs, or a split cable (XH-116)?
- **The lever's sensor** is not chosen; it must be ratiometric (XH-103).
- **Batteries.** The hub may take a pack down to 5.11 V, which some cells' makers allow and others do not. A stopped hub
  still drains its pack. So: only packs with stated over-discharge protection, stop at "critical", take the pack out
  after a stop (XH-010, XH-090). Which pack to buy is his choice.
- **A pack under about 7.1 V (7.43 V at worst) does not start a stopped hub**, though it carries a running one. Tell him at the
  merge ask.
- **Freerouting is GPL-3.0.** May it route a committed board? Asked with Task 15b; a trial only until he answers.
- **To tell at the merge ask:** the joystick budget, about 73 µs of 100 (XH-021); the microphones' noise budget, 2.78 µV of 2.8
  at the worst, both calculated; the hub speaks v1.2, and design §8.7 holds the details agreed with wl-sync.
- **Later:** the ground strap, after test B2. The 12.5 MBd fallback, with wl-sync, after test L1 (XH-008).
