# CHECKPOINT — wl-xmultitap

One page, rewritten in place at the end of every session. What moved is in `git log`.

## Where the build is (2026-12-25)
The design and the plan are approved (2026-12-19), and the build (`build-1`, with the last board pass before the order) is on `main` since
2026-12-23. **Nothing is ordered, no board exists, and the firmware has never run on a chip.** Nothing has been measured on hardware.

- **Renamed 2026-12-23** from wl-xhub to wl-xmultitap, and the chair sensor's channel from Shook to Tilt (its project is wl-xtilt). The unit
  block's magic is `XMTP`. The link format did not change, and every fab file but the titles is the same byte for byte
  ([decisions.md](decisions.md), [parts.md](hardware/parts.md)).
- **Done:** Tasks 1 to 16 with 5b and 15b to 15j, Task 17, the whole-build review, and the board pass that answers its finding 1:
  the lever's and button's circuit flags the cable's opens and shorts (design §5.6, `docs/hardware/parts.md`, "The booth's inputs").
- **Hardware review 7 is answered.** The PI chose the button that opens when pressed (2026-12-23, [asks/button-contact.md](asks/button-contact.md)): `BUTTON_N` high = pressed, the board
  unchanged. What remains, unflagged: a wet film can hide a press, a corroded contact is a steady press, and the button's open socket, wet, can read as one (cap it).
- **Two sockets, boards first** (the PI, 2026-12-23): lever and button each get their own panel socket, both fed from J901; the front panel is a later order of its own.
- **An unplugged lever now says reason 1**, not 2. Reason 1 also covers a broken presence or return wire, which look the same.
- **The firmware holds the booth's three-record rule** (design §5.6): each input is not measured if its own fault line was low in the record
  before, at or after its sample, or if one is missing. Tested on the host only. Firmware built before this must not run with a booth cable.
- **Old 8-pin booth cables must not be used:** J901 has 9 pins and a new pin-out (parts.md, "The booth connector").
- **Boards:** the hub (258 × 115 mm, six layers), the ambient sensor's board, the air sensor's and the stand-in's adapter are routed and
  DRC-clean. Their files for PCBWay are in `hardware/{hub,amb,air,standin}/fab/`.
- **Booth climate and door (2026-12-25, boards only):** the ambient board's revision B (34 × 50 mm) also reads the door, a spare switch and, on a
  short lead, the air sensor's own small board (12 × 26 mm). It left the hub's board unchanged. **The firmware reads them since 2026-12-25**
  (`core/src/climate.rs`, `hub/src/climate.rs`), in simulation only (XH-125); SLOW_BUS quiets the slow bus for the noise test (XH-121).
- **The expansion header J601 is keyed and carries no ±12 V (2026-12-25):** a box header in the old one's place, pin 11 open, pin 12 a second analog
  ground. Carried into the routed board without a new route (`route_pcb.py --carry`); [parts.md](hardware/parts.md), "The expansion header, J601".
- **The BNCs are Amphenol RF 31-5431 since 2026-12-25,** on the same land: no copper, hole or placement changed ([parts.md](hardware/parts.md), "The BNC sockets").
- **Firmware:** `firmware/link` (the link's format), `core` (the hub's logic), `pio`, `sim`, `hub` and `standin`. It builds for
  the RP2354A and is tested on the host. Both cores' loops are in the library and run against a simulated chip and I²C parts
  (`firmware/hub/tests/cores.rs`); `main.rs` keeps the register writes, which only the build and the bench cover (XH-110 to XH-114); its pin set-up is held as text by `tests/test_pin_setup.py`.
- **Link:** format v1.3 only (design §8; `golden/link-v1.3/`, wl-sync's decoder is not written yet, XH-124). wl-sync confirmed v1.2 on 2026-12-23; its board reads 1.3 by the version rule of §8.8. wl-sync's board
  firmware is not written, and its rev B board is still being laid out.
- **Case:** Takachi AUPE66-36-16, with a circuit-board front panel. Cut nothing before XH-084's figures are checked on the case.
- **Bench:** `tools/` has one script per bench test. [bring-up.md](bring-up.md) is the runbook for Tasks 18 to 23. P1, P2 and L1 read
  recordings of any length as a stream; A1 and A2 need the runbook's test plug (XH-093).

## What to read
| For | Read |
|---|---|
| what the hub is and must do | `docs/superpowers/specs/2026-12-19-wl-xmultitap-design.md` |
| the case, panel and battery cable | `docs/superpowers/specs/2026-12-20-hub-case-design.md` |
| the tasks | `docs/superpowers/plans/2026-12-19-wl-xmultitap.md` |
| what the PI decided | `docs/decisions.md` |
| what is open | `docs/backlog.md` |
| every part, its data sheet and the sums | `docs/hardware/parts.md` |
| licenses; what we ask of neighbors | `docs/dependencies.md`, `LICENSES.md`; `docs/asks/` |

## The checks
From the root, in one chain before every commit, with rustup's `cargo` on `PATH`:

`set -o pipefail; cargo test 2>&1 | grep "test result" && cargo build --release -p xmultitap-fw -p xmultitap-standin --target thumbv8m.main-none-eabihf 2>&1 | tail -2 && XMULTITAP_REQUIRE_TOOLS=1 pytest -q 2>&1 | tail -5 && python3 tools/make_golden.py --check && wl-check . && python3 hardware/gen/gen_hub.py --check && python3 hardware/spice/gen_benches.py --check && python3 hardware/gen/gen_fab.py --check && python3 hardware/gen/coupling.py`

After any change of a board or a part, run `gen_fab.py` and `assembly_drawing.py` in `hardware/gen/` again.

## What is next
1. The rename: once merged, the GitHub repository's new name, then the registry's entry (XH-001).
2. Before the order: [order-2026-12.md](hardware/order-2026-12.md). The PI approved its terms on 2026-12-25; he sees the price before anything is paid. Open: two
   10-minute checks in the lab (S1, S4) and PCBWay's sources (S3). The battery cable's joints (XH-117) come before any battery. The front panel comes later, in its own order
   (XH-118), after its connectors (XH-104) and the case (XH-084) are in hand.
3. Tasks 18 to 23 wait for the boards the PI orders. Task 22 also waits for wl-sync's rev B board.

## Open with the PI
- **Booth climate and door:** the door's switch (XH-123), the air sensor's cover and place (XH-122).
- **The lever's sensor** is not chosen; it must be ratiometric (XH-103).
- **Batteries.** The hub may take a pack down to 5.11 V, which some cells' makers allow and others do not. A stopped hub
  still drains its pack. So: only packs with stated over-discharge protection, stop at "critical", take the pack out
  after a stop (XH-010, XH-090). Which pack to buy is his choice.
- **A pack under about 7.1 V (7.43 V at worst) does not start a stopped hub**, though it carries a running one. Tell him before
  the order.
- **Freerouting is GPL-3.0.** May it route a committed board? Asked with Task 15b; a trial only until he answers.
- **To tell before the order:** the joystick budget, about 73 µs of 100 (XH-021); the microphones' noise budget, 2.78 µV of 2.8
  at the worst, both calculated; the hub speaks v1.3, and design §8.7 holds the details agreed with wl-sync.
- **Later:** the ground strap, after test B2. The 12.5 MBd fallback, with wl-sync, after test L1 (XH-008).
