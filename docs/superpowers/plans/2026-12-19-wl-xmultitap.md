# wl-xmultitap: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or
> superpowers:executing-plans to implement this plan task by task. Steps use checkbox (`- [ ]`) syntax for tracking.
> The PI's process rule governs (2026-11-07): "a plan is a design and a list of tests, built once"; **a fresh builder per
> task**, no per-task review, **one whole-build review at the end** (Task 17). A builder sees its own task, this header,
> Global Constraints, Review Focus, Calls, the design, and the Interfaces blocks of earlier tasks. No complete code is
> given here; the tests are the specification.

**Status: approved by the PI 2026-12-19 ("Approve, with adapter"); amended the same day for link format v1.2, the lever
and the button (design §5.6, §8.8): Task 5b, and additions to Tasks 8, 9, 11, 13, 15, 16, 20 and 22. Amended again
the same day, before v1.2 was built, for the PI's "Position + pressed bit": the lever's position is channel 8 (n_ch 9),
its pressed bit comes from that position, and the command LEVER_THRESH sets its threshold (Tasks 5b, 8, 9, 11-14, 16,
20, 22).**

**Goal:** the booth sensor hub, built in the order the design's §13 allows: the firmware on the host against a simulated
link, the link's golden files for wl-sync, the stand-in board's firmware and the bench tools, then the three boards in
KiCad with ERC, DRC and simulation as their tests, then the hub's firmware for its own board, ready for the PI to order;
then, once boards exist, the bring-up stages of §13, each a **HARDWARE** task.

**Architecture:** a Rust workspace. Two `no_std` crates hold everything that can be decided without silicon and are
tested on the host: `xmultitap-link` (the format of §8: CRC, tick byte, data frame, command chunks, slow word) and `xmultitap-core`
(channel values, the mic decimator, battery logic, link states, and `Hub`, which turns ticks into frames). `xmultitap-sim`
(std) is the simulated board of wl-sync's rules; whole sessions run there. `xmultitap-pio` holds the PIO programs, run on the
host by a cycle-level interpreter. Two target crates link the rest: `xmultitap-fw` (the hub, RP2354A) and `xmultitap-standin` (the
bench stand-in, a Pico 2 board). Python holds an independent reference of §8, the golden files, the FIR design tool, the
bench tools and the hardware checks. The boards are generated from Python into KiCad, as wl-xtilt's and wl-sync's are.

**Tech Stack:** Rust stable, pinned in `rust-toolchain.toml`, targets host and `thumbv8m.main-none-eabihf`; `rp235x-hal`,
`pio` and `pio-proc` (Task 9); `libm` (Task 5); `serde_json` as a dev-dependency. Python ≥3.11, pytest, numpy; scipy
(Task 6, the FIR tool only). KiCad 10.0.5 (`kicad-cli`), ngspice. `cargo-mutants` (developer tool). Each enters with the
task that first needs it, under the dependency rule.

**Spec:** `docs/superpowers/specs/2026-12-19-wl-xmultitap-design.md`, approved 2026-12-19 (§N below are its sections). **§8 is
the one source of the link format**; where this plan pins a detail §8 leaves open, it is a Call below, and Task 1 writes
it into `docs/asks/wl-sync.md` for wl-sync's agreement.

**Where:** branch `build-1` off `main`; tasks that may run side by side each get a worktree and merge into `build-1` in
task order. Ledger, git-ignored: `.superpowers/sdd/2026-12-19-wl-xhub/`; **each builder's scratch folder is `task-<N>/`
inside it**, never a shared one.

## Order, and what waits on what

| Task | Needs | May run beside | Waits on something outside |
|---|---|---|---|
| 1 Skeleton, CRC-16, the asks | nothing | | |
| 2 Frame codec, the reference, golden files | 1 | 3, 4, 5, 6, 7 | wl-sync's agreement to Calls 3-5 (asked in Task 1; nothing here waits) |
| 3 Command chunks | 1 | 2, 4-7 | |
| 4 The slow word | 1 | 2, 3, 5-7 | |
| 5 Channel values | 1 | 2-4, 6, 7 | |
| **5b Link v1.2: the digital word, channel 8, LEVER_THRESH** | 2-5 | | wl-sync's agreement to v1.2 (given 2026-12-19; the layout flag's place in byte 2 is ours, told to wl-sync) |
| 6 Mic decimation | 1 | 2-5, 7 | |
| 7 Battery | 1 | 2-6 | |
| **8 Link states, `Hub`, the simulated session** | 2-7, 5b | 9 | |
| 9 PIO programs on the interpreter | 1 | 2-8 | |
| 10 The stand-in's firmware | 2, 9 | 11, 12 | |
| 11 The bench tools | 8, 10 | 12, 13 | |
| 12 Schematic I: parts, power, MCU, ADC, link, edges, adapter | 1 | 2-11 | |
| 13 Schematic II: front ends, sensor board | 12 | 8-11 | IEC 61938 for the phantom feed (XH-004) |
| 14 Analog and power in simulation | 6, 13 | 15 | |
| 15 Layout of the three boards | 13 | 14, 16 | |
| **16 The hub firmware for its board** | 8, 9, 13 | 15 | |
| **17 Fab package, panel, runbook; the whole-build review** | all above | | The case (XH-005), for the panel drawing only |
| 18 **HARDWARE** Unit 1 alive | 17; boards made | | **The PI orders** (PCBWay, 5 boards, 1 assembled) |
| 19 **HARDWARE** A1, A2 microphones | 18 | 20, 21 | |
| 20 **HARDWARE** A3 Tilt, A4 photodiodes, A6 lever and button | 18 | 19, 21 | |
| 21 **HARDWARE** P1, P2 power | 18 | 19, 20 | |
| 22 **HARDWARE** L1-L4 with the rev B board | 19-21 | | **wl-sync's rev B board, built, with format v1.2 in its firmware** |
| 23 **HARDWARE** A5 and B1-B3 in the booth | 22 | | Rig 1's booth; the case (XH-005); the wall crossing (XH-006) |

## Global Constraints

- **The link format is §8 v1.2, byte for byte, from Task 5b** (Tasks 1-5 built v1.1, frozen in `golden/link-v1.1/`).
  `LINK_BAUD = 25_000_000`, a named constant; 12.5 MBd is the PIO divider (Call 11) plus v1.2's alternate-frame layout
  (design §8.3), kept or dropped after L1 (XH-008). `F = 50_000` frames/s. Data frame 9 + 2·n_ch bytes (v1.1:
  7 + 2·n_ch), **n_ch = 9** (27 bytes), the digital word between the slow word and the CRC; byte 2 holds n_ch in bits
  4..0 and the layout flag in bits 7..6 (`00` at 25 MBd); `0xA5` sync; `0x8000` = not measured;
  real samples ≥ −31129 (`0x8667`). Channel order: 0 mic 1, 1 mic 2, 2 Tilt, 3 joystick X, 4 joystick Y, 5 PD1, 6 PD2,
  7 ambient, 8 lever position. A change to the format is a new version in §8, agreed with wl-sync, and new golden files; never one alone.
- **Every speed, latency, noise and runtime is a TARGET or ARITH** until its script has a record (the table below).
  Host tests assert behavior on a simulated clock, never a time on real hardware.
- **A value that is not known is never sent as known.** `0x8000` only from the not-measured path, always with a reason;
  a real sample never leaves as `0x8000`.
- **Hot path**, tick to sent frame: no allocation (the `no_std` crates have no allocator), no logging, no lock the other
  core can hold, no unbounded loop. Frames are queued by firmware each frame, never by a free-running DMA loop (§7).
- **No welfare-critical function.** Nothing here touches reward, fluid or stimulation. A task that finds itself near
  one stops and says so.
- **Agents never order and never contact a vendor.** Fab outputs are prepared for PCBWay, 5 boards with 1 assembled (the
  lab standard), and the PI orders. A data sheet is read from the maker's own site, with revision and date.
- **No home paths, personal names, e-mail addresses or machine names in any file**; `tests/test_public.py` (Task 1)
  catches paths, addresses and retired navies; names are the builder's to catch. A measurement names its unit by number
  and its instruments by model.
- **Neighbors are not changed.** What we need of wl-sync, wl-xcon, wl-xtilt and wl-xpreproc goes in `docs/asks/<repo>.md`.
  Files copied from a neighbor are declared under `tools:` in `wl.yaml` with `forked_from` at the full SHA copied.
- **Dependencies:** a one-line reason where declared, a `third_party` entry in `wl.yaml`, a line in
  `docs/dependencies.md` with the license read from the project's own files and the date, else UNVERIFIED. Copyleft or
  closed licenses need the PI's yes.
- **KiCad and ngspice tests never pass by skipping.** In CI, and in the commit chain, `XMULTITAP_REQUIRE_TOOLS=1` turns a
  missing `kicad-cli` or `ngspice` into a failure (Task 1's `conftest.py`).
- **Commit only behind every suite, in one chain**, from the task's worktree:
  ```bash
  set -o pipefail; cargo test 2>&1 | tail -3 && cargo build --release -p xmultitap-fw -p xmultitap-standin \
    --target thumbv8m.main-none-eabihf 2>&1 | tail -2 && XMULTITAP_REQUIRE_TOOLS=1 pytest -q 2>&1 | tail -5 \
    && wl-check . && git add <files> && git commit -F <message file>
  ```
  The target build names only the target crates that exist: `xmultitap-standin` from Task 10, `xmultitap-fw` from Task 16. Read the last lines, not the exit code.
  Messages are imperative and end with the session's attribution lines.
- **Docs in the same commit** where a task changes what one says; `docs/CHECKPOINT.md` rewritten at each task's end; a
  backlog line (`XH-NNN`) for anything deferred.
- **Nothing is pushed by a builder. Never `git stash`.** The full check runs once, before the merge ask.

## Review Focus

1. **A loud sound sent as "not measured".** A mic driven past full scale gives the ADC code −32768, which is `0x8000`.
   It must leave as −31129 with its clip flag, never as the sentinel. Task 5's
   `test_negative_full_scale_is_clamped_never_the_sentinel`; Task 6's `test_a_clipped_burst_stays_a_clipped_sound`.
2. **A broken command applied.** A tick lost, doubled or corrupted mid-command must discard it, never apply part of it.
   Task 3's `test_no_single_bit_error_in_a_command_applies_a_different_threshold`; Task 8's
   `test_a_command_cut_by_a_tick_gap_is_discarded_and_the_resend_applies`. (A two-bit error can pass the mod-32 check;
   the sender's guard, comparing sub-slots 11-12 with what it sent, is asked of wl-sync and wl-xcon in Task 1.)
3. **Four lost ticks that look like none.** `frame_lo` wraps every 4 ticks, so 4 lost ticks read as continuity. The
   hub's 1.5-frame timer must call it a break. Task 8's `test_four_lost_ticks_are_a_break_though_frame_lo_matches`.
4. **A stale frame.** A frame builder that stops must never let an old frame be sent again; the board must reach the
   sentinel. Task 8's `test_a_stalled_frame_builder_sends_nothing_stale`.
5. **A pack swap that flaps or resets.** A pack pulled and reseated, or one hovering at a threshold, must not flap the
   warnings; pulling the supplying pack must not reset the hub. Task 7's `test_a_pack_at_a_threshold_does_not_flap`;
   Task 14's `test_pulling_the_supplying_pack_keeps_every_rail_up`.

## Calls taken in this plan

1. **Crates:** `firmware/link` (`xmultitap-link`, `no_std`), `firmware/core` (`xmultitap-core`, `no_std`), `firmware/sim`
   (`xmultitap-sim`), `firmware/pio` (`xmultitap-pio`), `firmware/hub` (`xmultitap-fw`), `firmware/standin` (`xmultitap-standin`). The root
   `Cargo.toml`'s `default-members` are the four host crates, so `cargo test` never builds a target crate.
2. **`rp235x-hal`**, blocking and close to the registers, not an async framework: the frame path is one loop per tick.
   PIO programs live in `.pio` files and are assembled by `pio-proc`, so the firmware and the interpreter load the same
   words. wl-sync's board has no firmware yet; Task 1 tells wl-sync this choice so the two may share PIO code (§7).
3. **"CRC-16/CCITT" is CRC-16/IBM-3740** (also called CCITT-FALSE): polynomial 0x1021, init 0xFFFF, not reflected in or
   out, xorout 0x0000; check value 0x29B1 over ASCII `123456789`. Python's `binascii.crc_hqx(data, 0xFFFF)` computes the
   same and is the independent reference. Firmware uses a table-driven software CRC, the same code on host and target;
   the DMA sniffer (§8.3) is an optimization only if Task 18's budget shows the need (its mode is UNVERIFIED).
4. **The command check is the sum of chunk values:** check = (opcode + the 5-bit data value of every payload chunk)
   mod 32.
5. **A command is judged when the idle chunk that closes its run arrives** (the earliest point its length is known),
   and takes effect at the next frame boundary. Rejections, first match wins: opcode not 1 or 2 (opcode 0 included;
   from v1.2, not 1, 2 or 3) → 2 unknown opcode; run length ≠ 2 + payload chunks → 3 bad length; check wrong, or
   PD_THRESH's pad bit not zero → 1 bad check. **Any chunk with bit 5 clear is idle**, whatever its data bits.
   v1.2's opcode 3, LEVER_THRESH, carries 6 payload chunks (design §8.5).
6. **The slow word, bit by bit** (where §8.4 leaves it open). Multi-byte values low part first.

   | Sub | Bits |
   |---|---|
   | 0 | 15..8 format version `1` (v1.2: `0x12`, design §8.8, from Task 5b); 7..0 firmware major |
   | 1 | 15..8 firmware minor; 7..0 patch |
   | 2, 3 | unit ID bits 15..0, 31..16; `0xFFFF_FFFF` = no valid unit block (Call 9) |
   | 4 | tick-to-sample delay, ns; `0xFFFF` = not yet measured |
   | 5 | mic FIR group delay, 0.1 µs |
   | 6, 7 | bay A, bay B voltage, mV; 0 = absent |
   | 8 | bits 0-3 bay A present, supplying, low, critical; bits 4-7 bay B the same; bit 8 USB power present; rest 0 |
   | 9 | 7..0 bay A charge %, 15..8 bay B; `0xFF` = unknown (absent, or no measured table yet, Call 10) |
   | 10 | hub temperature, 0.1 °C, two's complement |
   | 11, 12 | 11..0 PD1, PD2 threshold in force; 14..12 zero; 15 = 1 hub default |
   | 13 | as §8.4; all zero before the first command (opcode 0 is never a command) |
   | 14 | ambient mantissa bits 15..0 |
   | 15 | 3..0 ambient mantissa bits 19..16; 7..4 exponent; 15..8 zero |
   | 16 | 3..0 the OPT4001's conversion-time field as written to it; rest 0 |
   | 19 | 7..0 not-measured flags, 15..8 clip flags, bit k = channel k; **latched** since sub-slot 19 last went out |
   | 20, 21 | 4-bit reason of channels 0-3 and 4-7, channel k (mod 4) in bits 4k+3..4k: the latest reason since last sent, 0 if none |
   | 22 | 7..0 lost or doubled ticks; 15..8 **rejected commands of any reason**; both wrapping |
   | 23 | 7..0 mic 1 phantom current, 15..8 mic 2, 0.1 mA, saturating at 255 |
   | 17 | v1.2 (Task 5b): the booth-input lockout in force, 0.1 ms units (design §8.8); `0x0000` in v1.1 |
   | 24, 25 | v1.2 (Task 5b): 14..0 the lever's threshold in force, 15 = 1 hub default; 14..0 its hysteresis, 15 zero |
   | 26 | v1.2 (Task 5b): as 19 for channels 8-15 (bit k = channel 8 + k), latched since 26 last went out |
   | 27, 28 | v1.2 (Task 5b): as 20, 21 for channels 8-11 and 12-15 |
   | 18, 29-63 (v1.1: 18, 24-63) | `0x0000` |
7. **A real sample is clamped, never flagged as the sentinel:** an ADC code below −31129, −32768 included, leaves as
   −31129 with its clip flag; a code at either ADC rail sets the clip flag.
8. **Golden files are made by a Python reference written from §8 alone** (`tools/linkref.py`), never from the Rust;
   both sides must reproduce them byte for byte. JSON, hex strings, in `golden/link-v1.1/`, declared in `wl.yaml` as
   `hub-link-golden`, frozen; v1.2's in `golden/link-v1.2/`, `hub-link-golden-v1.2` (Task 5b). wl-sync copies them at a
   commit.
9. **A unit block in flash** (unit ID, Tilt calibration, tick-to-sample delay) with a CRC-16 (Call 3). Absent or corrupt:
   unit ID `0xFFFF_FFFF`, Tilt uncorrected, delay `0xFFFF`; the console shows "unit not set up" (asked of wl-xcon).
10. **Battery warnings before P2:** charge reads `0xFF` (unknown) until P2's measured table is committed; until then
    "low" and "critical" come from a voltage pair in a table marked `PROVISIONAL`, which Task 21 replaces. Absent below
    2.0 V; flags clear only 2 percentage points (or 50 mV, provisional table) past where they set.
11. **The fallback rate is the PIO clock divider.** At 150 MHz every program runs 6 cycles a bit; 12.5 MBd is the
    divider 2. `pio_divider(LINK_BAUD)` is the one line for the rate. A full v1.2 frame (27 bytes) takes 21.6 µs at
    12.5 MBd (ARITH), so the fallback also switches the hub to v1.2's alternate-frame layout (design §8.3), whose
    25-byte frames fill the whole 20 µs. Its encoding is Task 5b's; the hub's alternation is built only if the fallback
    is kept after L1 (XH-008).
12. **Idle bytes:** in Starting and Down (§8.6) one `0x55` every 100 µs; in Up the line idles lit between frames. The
    transmitter idles lit when its FIFO is empty and makes no filler of its own. If ticks arrive but no frame has been
    queued for 5 frame periods, core 1 sends idle bytes as in Down and the watchdog resets the hub.
13. **CONVST comes at least 3 PIO cycles after the start edge,** after the start bit is confirmed at its middle, so a
    glitch shorter than half a bit samples nothing. The delay is a constant, measured per unit in L2.
14. **Phantom judgment:** below 1.0 mA → reason 1 (absent); 1.0-3.0 mA or above 7.0 mA → reason 6 (phantom fault); the
    M23 G2 draws 4.8 mA at P12 (Earthworks' sheet, read 2026-12-19).
15. **The mic FIR may equalize the analog filter's droop.** Task 6 builds `tools/design_fir.py` with an `--analog <csv>`
    input; Task 14 uses it if the analog filter alone misses A2's band.
16. **The bench stand-in is a Pico 2 on a small adapter board of ours** (AFBR-1624Z, AFBR-2624Z, two HFBR-2412TZ), so the
    hub floats on the bench as in the booth. It is the third KiCad project, ordered like the others (a question below).
17. **KiCad 10.0.5, as wl-xtilt pins it,** so fab outputs compare byte for byte. The generators `kicad_sch.py`,
    `kicad_pcb.py`, `export_fab.py` and `silk_art.py` are copied from wl-sync's `hardware/gen/`.
18. **The whole-build review is Task 17's**, over everything a builder wrote, before the fab ask. Hardware tasks are
    measurements; their records go to the PI as they come.
19. **Commands are parsed on core 0, inside `Hub`,** not on core 1 as §7 divides the work: a command takes effect at a
    frame boundary, which core 0 owns, and parsing one chunk a tick is a few instructions. Core 1 keeps the ambient
    sensor, the packs, the temperature and the phantom currents, and `Watch`.

## Speeds and other figures: every one a TARGET, its script, its record

Records go to `docs/measurements/unit-<n>/<date>-<test>.md` with the raw data beside, naming the unit, the firmware's
commit and the instruments by model.

| TARGET (§) | Script | Task |
|---|---|---|
| Sample-instant jitter against the tick edge ≤ 10 ns rms (§6) | `tools/l2_sample_delay.py` | 22 |
| Joystick and lever position, input step to the board's DAC settled ≤ 100 µs at the 99.9th percentile (§5.3, §5.6) | `tools/l4_joystick_latency.py` | 22 |
| Sentinel on all 9 within 5 ms of a pulled fiber (§8.3, the board's hardware) | `tools/l3_fiber_pull.py` | 22 |
| Zero CRC errors in 8 h at 25 MBd as installed (§13 L1) | `tools/l1_link_margin.py` | 22 |
| Mic input-referred noise ≤ 2.8 µV rms, A-weighted (§13 A1) | `tools/a1_mic_noise.py` | 19 |
| Tilt error ≤ 2 mV at the link (§5.2) | `tools/a3_tilt_dc.py` | 20 |
| Core 0's work per frame inside 20 µs with the chosen R | `tools/frame_budget.py` | 18 |
| Runtime per pack, ~20 h ARITH (§9) | `tools/p2_discharge.py` | 21 |

## File structure

| File | Task | Responsibility |
|---|---|---|
| `Cargo.toml`, `rust-toolchain.toml`, `pyproject.toml`, `conftest.py`, `.github/workflows/ci.yml`, `tests/test_public.py`, `docs/dependencies.md`, `docs/asks/*.md` | 1 | the skeleton |
| `firmware/link/src/{lib,consts,crc}.rs`, `tests/test_crc.py` | 1 | constants, CRC-16 |
| `firmware/link/src/frame.rs`, `tools/linkref.py`, `tools/make_golden.py`, `golden/link-v1.1/` | 2 | tick byte, data frame, golden files |
| `firmware/link/src/command.rs` | 3 | command chunks |
| `firmware/link/src/slow.rs` | 4 | the slow word |
| `firmware/core/src/{sample,ambient,tilt,phantom,unit}.rs` | 5 | channel values, the unit block |
| `firmware/link/src/digital.rs`, `golden/link-v1.2/` | 5b | link v1.2: channel 8, the layout flag, the digital word, the lever's comparator, its debounce, LEVER_THRESH, golden files |
| `tools/design_fir.py`, `firmware/core/src/{fir,fir_coeffs}.rs` | 6 | mic decimation |
| `firmware/core/src/battery.rs` | 7 | packs and warnings |
| `firmware/core/src/{link_state,hub}.rs`, `firmware/sim/` | 8 | `Hub`; the simulated board and sessions |
| `firmware/pio/`, `tests/piosim.py`, `tests/test_pio.py` | 9 | PIO programs and their interpreter |
| `firmware/standin/`, `tools/standin.py` | 10 | the bench stand-in |
| `tools/{a1..a6,l1..l4,p1,p2,b1..b3}_*.py`, `tools/frame_budget.py`, `tools/bench.py` | 11 | bench tools |
| `hardware/gen/`, `hardware/hub/`, `hardware/standin/`, `docs/hardware/parts.md`, `hardware/hub/pinmap.toml` | 12 | schematic I |
| `hardware/amb/`, more of `hardware/hub/` | 13 | schematic II |
| `hardware/spice/`, `tests/test_spice.py` | 14 | simulation |
| `hardware/*/` boards, `tests/test_layout.py` | 15 | layout |
| `firmware/hub/` | 16 | the hub's firmware |
| `hardware/*/fab/`, `hardware/case/`, `docs/bring-up.md` | 17 | fab package, panel, runbook |

## Steps, the same in every task

- [ ] **Step 1:** write the task's tests; run them; see them fail for the right reason (a missing symbol proves nothing).
- [ ] **Step 2:** implement to the Interfaces block.
- [ ] **Step 3:** run the task's tests. Break each new check by hand once, see the test name it, put it back; then
  `cargo mutants -p <crate> -f <new files>` (Rust) and read its output: every surviving mutant is killed by a test or
  named in the commit body with the reason it cannot matter.
- [ ] **Step 4:** the docs the task names, `docs/CHECKPOINT.md`, then the Global Constraints chain and the commit.

A **HARDWARE** task replaces these with: the runbook's steps in `docs/bring-up.md`, its script, its record, and its
pass line. A failure that §13 sends to the PI (A1, A5) goes to him as a question, with the record.

---

# Phase A: the firmware on the host

### Task 1: The skeleton, CRC-16, and the asks (§8.3, §14)

**Files:** create `Cargo.toml` (workspace, Call 1), `rust-toolchain.toml` (a stable version, the builder's, with targets
host and `thumbv8m.main-none-eabihf`), `firmware/link/{Cargo.toml,src/lib.rs,src/consts.rs,src/crc.rs}`,
`pyproject.toml`, `conftest.py`, `.github/workflows/ci.yml`, `tests/test_public.py`, `tests/test_crc.py`,
`docs/dependencies.md`, `docs/asks/{wl-sync,wl-xcon,wl-xtilt,wl-xpreproc}.md`. Modify `wl.yaml` (`third_party`: rust,
python, pytest; `builds_on` unchanged), `docs/backlog.md` (closes XH-002).

**Interfaces — Produces:** in `xmultitap_link::consts`: `LINK_BAUD: u32 = 25_000_000`, `FRAME_RATE_HZ: u32 = 50_000`,
`SYNC: u8 = 0xA5`, `IDLE: u8 = 0x55`, `N_CH: usize = 8`, `N_CH_MAX: usize = 16`, `NOT_MEASURED: i16 = i16::MIN`,
`CLAMP_MIN: i16 = -31129`, `FORMAT_VERSION: u8 = 1`, `FRAME_MAX: usize = 39`. In `xmultitap_link::crc`:
`pub fn crc16(data: &[u8]) -> u16`; `pub struct Crc16` with `new() -> Self`, `update(&mut self, data: &[u8])`,
`finish(&self) -> u16`. `conftest.py`: markers `kicad`, `ngspice`; with `XMULTITAP_REQUIRE_TOOLS=1` a missing tool fails.

**CI** (`ci.yml`, on push and pull request, `ubuntu-24.04`): `cargo test`; from Task 10, the target build; pytest with
`XMULTITAP_REQUIRE_TOOLS=1` once KiCad 10.0.5 and ngspice are installed by the job (Tasks 12, 14 add the installs).

**The asks.** `wl-sync.md`: §14's list; Calls 3, 4, 5, 6, 9, 10, 12 and 13 for its agreement; the golden files' path
and that they are copied at a commit; that the sender of PD_THRESH compares sub-slots 11-12 with what it sent, since the
mod-32 check passes some two-bit errors; Call 2. `wl-xcon.md`: §14's list and §12's console items; unit ID
`0xFFFF_FFFF` shown as "unit not set up"; charge `0xFF` shown as unknown; the same threshold comparison.
`wl-xtilt.md` and `wl-xpreproc.md`: §14's lines.

**Tests:**
- `test_crc16_check_value`: `crc16(b"123456789") == 0x29B1`; `crc16(b"") == 0xFFFF`.
- `test_crc16_streaming_equals_one_shot`: any split of the input into `update` calls gives the same `finish`.
- `test_crc16_matches_python_crc_hqx` (`tests/test_crc.py`, via a tiny `cargo run -p xmultitap-link --example crc` over
  stdin): 1000 random lengths 0-64 agree with `binascii.crc_hqx(data, 0xFFFF)`.
- `test_every_one_two_and_three_bit_error_in_a_frame_is_caught`: in the frame
  `a5 17 08 00 00 01 00 ff ff ff 7f 67 86 00 80 64 00 9c ff 00 01 a9 9f` (CRC `0x9FA9` over bytes 1-20), every 1- and
  2-bit flip and 100,000 random 3-bit flips within bytes 1-22 (the checked bytes and the CRC) make the check fail.
- `test_public.py`: no file holds a path into a user's home folder (macOS, Linux or Windows), an e-mail address, or a
  retired navy (the patterns and the lab's list are written in the test only, since it scans this plan too).

**Commit:** `Set up the workspace with the link's constants and its CRC-16, and write the asks`

### Task 2: The tick byte, the data frame, and the golden files (§8.2, §8.3)

**Files:** create `firmware/link/src/frame.rs`, `tools/linkref.py`, `tools/make_golden.py`,
`golden/link-v1.1/{cases.json,README.md}`, `tests/test_golden.py`. Modify `wl.yaml` (publishes `hub-link-golden`, at
`golden/link-v1.1/`, `provisional`).

**Interfaces — Consumes:** Task 1's consts and `crc16`. **Produces** in `xmultitap_link::frame`:
- `pub struct Tick { pub frame_lo: u8, pub chunk: u8 }` (`chunk` = bits 5..0); `Tick::from_byte(u8) -> Tick`,
  `Tick::to_byte(self) -> u8`.
- `pub struct DataFrame { pub counter: u8, pub frame_lo: u8, pub n_ch: u8, pub channels: [i16; N_CH_MAX], pub slow: u16 }`
  (`counter` 0-63 = `seq` bits 7..2).
- `pub fn encode_frame(f: &DataFrame, out: &mut [u8; FRAME_MAX]) -> usize`.
- `pub fn decode_frame(bytes: &[u8]) -> Result<DataFrame, FrameError>`;
  `pub enum FrameError { NoSync, Short, BadNch(u8), BadCrc { got: u16, want: u16 } }`.
- `pub struct FrameReceiver` with `new()` and `push(&mut self, byte: u8) -> Option<Result<DataFrame, FrameError>>`: the
  board side's byte-stream parser, used by the simulated board and the stand-in. It skips idle bytes outside a frame,
  and after a bad frame resumes at the next `0xA5`.

**`tools/linkref.py`** is written from §8 and the Calls alone, without reading the Rust: `encode_tick`, `encode_frame`,
`decode_frame`, `encode_command` (Calls 4, 5), `slow_word` (Call 6). `make_golden.py` writes `cases.json`: a list of
`{"name", "kind", "hex", "expect"}`, kinds `crc`, `tick`, `frame`, `stream`, `command`.

**The cases** (at least): the frame of Task 1 (`expect`: counter 5, frame_lo 3, channels `[0, 1, -1, 32767, -31129,
not measured, 100, -100]`, slow `0x0100`); all channels not measured; n_ch = 16 (39 bytes, good); n_ch = 7 and 17 (bad);
one bit of the CRC flipped (bad); a stream of `0x55` idle bytes, then two frames back to back, then a frame cut short,
then a good one (the receiver yields good, good, error, good); a payload that holds `0xA5` (still one frame); every tick
byte's split for `frame_lo` 0-3 with chunks `0x00`, `0x1F` (idle, Call 5) and `0x20`-`0x3F`; the commands of Task 3.

**Tests:**
- `test_rust_reproduces_every_golden_case` (Rust, reads `cases.json`): encode gives the hex, decode gives the expect.
- `test_reference_reproduces_every_golden_case` (Python) and `test_golden_files_are_current`: rerunning
  `make_golden.py` changes no byte.
- `test_frame_is_7_plus_2_n_ch_bytes`: 23 for 8, 39 for 16.
- `test_n_ch_outside_8_to_16_is_bad`: 0-7 and 17-255 give `BadNch`.
- `test_receiver_resyncs_after_garbage`: 1000 random bytes then the golden stream yields exactly the stream's frames.

**Commit:** `Encode and decode the link's frames, with golden files made from an independent reference`

### Task 3: Command chunks (§8.5)

**Files:** create `firmware/link/src/command.rs`; add the command cases to `make_golden.py` and `cases.json`.

**Interfaces — Produces** in `xmultitap_link::command`:
- `pub enum Command { PdThresh { pd1: u16, pd2: u16 }, Ping }`;
  `pub fn encode_command(c: Command, out: &mut [u8; 8]) -> usize` (the flagged 6-bit chunks, without the idle around).
- `pub enum Reject { BadCheck = 1, UnknownOpcode = 2, BadLength = 3 }`;
  `pub enum Verdict { Accepted { cmd: Command, check: u8 }, Rejected { opcode: u8, check: u8, why: Reject } }`.
- `pub struct CommandParser` with `new()` (starts waiting for an idle chunk), `on_chunk(&mut self, chunk: u8) ->
  Option<Verdict>` (a verdict only on the closing idle chunk, Call 5) and `on_break(&mut self)` (discard; wait for idle).

**Pinned encodings** (also golden): `PdThresh{4095, 4095}` → `21 2f 3f 3f 3f 3f 2c`; `PdThresh{819, 819}` →
`21 23 26 2c 39 33 22`; `PdThresh{64, 0}` → `21 20 28 20 20 20 29`; `Ping` → `22 22`.

**Tests:**
- `test_pinned_encodings`, and `test_every_pd_thresh_round_trips`: all 4096 PD1 values with PD2 = 4095 - PD1.
- `test_flagged_chunks_never_look_idle`: no command's chunk has bit 5 clear.
- `test_a_command_needs_idle_before_it`: a parser started (or broken) mid-command yields nothing for that command and
  accepts the next one.
- `test_rejections_in_order`: opcode 0 and 3-31 → `UnknownOpcode`; PING with a payload chunk, PD_THRESH with 4 or 6 →
  `BadLength`; wrong check, and a pad bit of 1 → `BadCheck`; an opcode-0 run of the wrong length is still
  `UnknownOpcode`.
- **`test_no_single_bit_error_in_a_command_applies_a_different_threshold`**: `PdThresh{819, 2048}` with three idle
  chunks before and after; each of the 13 chunks × 6 bits flipped in turn: no verdict accepts a `PdThresh` with values
  other than 819 and 2048 (rejections, no verdict and an accepted `Ping` are all allowed).
- `test_a_break_discards`: `on_break` between any two chunks of a command: no `Accepted`.

**Commit:** `Parse and encode the link's commands, discarding any that are broken`

### Task 4: The slow word (§8.4)

**Files:** create `firmware/link/src/slow.rs`; add slow-word cases to the golden files.

**Interfaces — Consumes:** `Verdict`, `Reject` (Task 3). **Produces** in `xmultitap_link::slow`:
- `pub struct Threshold { pub code: u16, pub default: bool }`; `pub struct Ack { pub opcode: u8, pub check: u8,
  pub result: u8, pub accepted: u8 }` with `Ack::record(&mut self, v: &Verdict)` (accepted counts mod 16).
- `pub struct SlowState { pub fw: [u8; 3], pub unit_id: u32, pub tick_to_sample_ns: u16, pub fir_delay_100ns: u16,
  pub bay_mv: [u16; 2], pub power_bits: u16, pub charge_pct: [u8; 2], pub temp_decic: i16, pub thresholds:
  [Threshold; 2], pub ack: Ack, pub amb_exponent: u8, pub amb_mantissa: u32, pub amb_conv: u8, pub nm_flags: u8,
  pub clip_flags: u8, pub reasons: [u8; 8], pub lost_ticks: u8, pub rejected: u8, pub phantom_100ua: [u8; 2] }`.
- `pub fn slow_word(s: &SlowState, sub: u8) -> u16` (Call 6); `pub fn read_slow(words: &[u16; 64]) -> SlowState`.

**Tests:**
- `test_layout_pinned`: for a state with distinct values in every field, each sub-slot's word equals the value Call 6
  gives (the expected words written out in the test); sub-slot 0 is `0x01xx`.
- `test_read_slow_inverts_slow_word`: 1000 random states round-trip.
- `test_reserved_slots_are_zero`: 17, 18, 24-63 are `0x0000` for every state.
- `test_ack_counts_accepted_mod_16`: 17 accepts read 1; a reject leaves the count and records its reason.
- `test_reference_agrees` (Python): `linkref.slow_word` gives the same 64 words for the golden states.

**Commit:** `Lay out the slow word's 64 sub-slots`

### Task 5: Channel values and the unit block (§5, §8.3, §11)

**Files:** create `firmware/core/{Cargo.toml,src/lib.rs,src/sample.rs,src/ambient.rs,src/tilt.rs,src/phantom.rs,
src/unit.rs}`. Modify `wl.yaml`, `docs/dependencies.md` (`libm`).

**Interfaces — Consumes:** Task 1's consts, `crc16`. **Produces** in `xmultitap_core`:
- `pub enum Reason { Absent = 1, Fault = 2, Stale = 3, AdcFault = 4, SelfCheck = 5, Phantom = 6 }`;
  `pub enum Sample { Value(i16), NotMeasured(Reason) }`; `pub struct WireValue { pub code: i16, pub clip: bool,
  pub nm: Option<Reason> }`; `pub fn to_wire(s: Sample) -> WireValue` (Call 7).
- `ambient`: `pub fn lux(exponent: u8, mantissa: u32) -> f32` (the SOT-5X3's lux per count from SBOS993A, the passage
  quoted in a comment with page); `pub fn ambient_code(lux: f32) -> i16` (§5.5: V = 0.5 × (log10 lux + 4), 0-5 V,
  code = round(V × 32768 / 5), capped at 32767); `pub struct Ambient` with `on_reading(&mut self, now_ns: u64,
  r: Result<(u8, u32), SensorError>)` and `sample(&self, now_ns: u64) -> Sample`, stale after 3 conversion periods.
- `tilt`: `pub struct TiltCal`; `TiltCal::from_points(raw_at_0v125: i16, raw_at_4v000: i16) -> TiltCal`;
  `TiltCal::IDENTITY`; `apply(&self, raw: i16) -> i16`.
- `phantom`: `pub fn phantom_reason(current_100ua: u16) -> Option<Reason>` (Call 14).
- `unit`: `pub struct UnitBlock { pub unit_id: u32, pub tilt: TiltCal, pub tick_to_sample_ns: u16 }`;
  `to_bytes(&self) -> [u8; 32]`; `from_bytes(b: &[u8; 32]) -> Option<UnitBlock>`; `UnitBlock::DEFAULT` (Call 9).

**Tests:**
- **`test_negative_full_scale_is_clamped_never_the_sentinel`**: `to_wire(Value(-32768))` is code −31129, clip set,
  `nm` none; `Value(-31130)` → −31129; `Value(-31129)` → −31129, clip clear; `Value(32767)` → 32767, clip set.
- `test_only_not_measured_is_the_sentinel`: every `NotMeasured(r)` → code `0x8000` with its reason; no `Value` of the
  65,536 maps to `0x8000`.
- `test_ambient_scale`: `ambient_code(1e-4) == 0`, `ambient_code(0.0) == 0`, `ambient_code(1.0) == 13107`,
  `ambient_code(117_000.0) == 29714`, `ambient_code(1e7) == 32767`; monotonic over 1e-5 to 2e5 lux.
- `test_ambient_goes_stale`: with 6.5 ms conversions, a reading 19.4 ms old is a value, 19.6 ms old is `Stale`; a sensor
  error is `Fault`; never read is `Absent`.
- `test_tilt_two_points`: with raw codes 830 at 0.125 V and 26180 at 4.000 V, `apply` gives 819 and 26214 exactly, and
  is within one code of the line between them for every raw code; `IDENTITY` changes nothing; an open input's 0 stays
  within 1 code of 0.
- `test_phantom_reasons`: 0.5 mA → `Absent`; 2.0 mA → `Phantom`; 4.8 mA → none; 7.5 mA → `Phantom`.
- `test_unit_block`: round-trips; any one flipped byte gives `None`; all-`0xFF` (erased flash) gives `None`.

**Commit:** `Turn each channel's reading into its wire value, with reasons, clamping and the unit block`

### Task 5b: Link format v1.2: channel 8, the digital word, its debounce, LEVER_THRESH, and the golden files (§5.6, §8.3-§8.5, §8.7, §8.8)

Added 2026-12-19, after Task 5, for the PI's lever and button (design §5.6); grown the same day, before it was built, for
his "Position + pressed bit": the lever's position is channel 8, its pressed bit comes from that position, and
LEVER_THRESH sets the threshold. Later tasks keep their numbers.

**Files:** create `firmware/link/src/digital.rs`, `firmware/link/tests/digital.rs`,
`golden/link-v1.2/{cases.json,README.md}`. Modify `firmware/link/src/{lib,consts,frame,command,slow}.rs`,
`firmware/link/tests/{consts,frame,command,slow}.rs` (the golden test reads `golden/link-v1.2/`), `tools/linkref.py`,
`tools/make_golden.py`, `tests/test_golden.py`, `wl.yaml` (publishes `hub-link-golden-v1.2` at `golden/link-v1.2/`,
`provisional`; `hub-link-format` names v1.2; serde_json's `why` names the v1.2 folder), `docs/asks/wl-sync.md` (the
v1.2 folder, `unknown_inputs`, channel 8, the layout flag, LEVER_THRESH and its read-back), `docs/asks/wl-xcon.md` (the
lever's threshold and hysteresis as a console setting, with its warnings, design §14), `docs/asks/wl-xpreproc.md` (nine
channels, the lever's position among them), `golden/link-v1.1/README.md` (one line pointing to v1.2; its `cases.json` is
not touched). `hub-link-golden` (v1.1) stays `stable` and frozen.

**Interfaces — Consumes:** Tasks 1-4. **Produces** (changes and additions in `xmultitap_link`):
- `consts`: `FORMAT_VERSION: u8 = 0x12` (§8.8: major in bits 7..4, minor in 3..0); **`N_CH: usize = 9`** (`N_CH_MIN`
  stays 8, `N_CH_MAX` 16); `FRAME_MAX: usize = 41` (9 + 2·`N_CH_MAX`); `LOCKOUT_DEFAULT_100US: u16 = 50`;
  `LOCKOUT_MAX_100US: u16 = 1000`; `LEVER_CODE_MAX: u16 = 32767` (15 bits); `LEVER_THRESH_DEFAULT: u16 = 16384`;
  `LEVER_HYST_DEFAULT: u16 = 1638` (design §5.6, [call], unmeasured).
- `frame`: `pub enum Layout { Full, SlowOnly, DigitalOnly }` (byte 2 bits 7..6 = `00`, `10`, `11`, design §8.3).
  `DataFrame` gains `pub layout: Layout` and `pub digital: u16`. `encode_frame` writes byte 2 as n_ch with the layout
  bits, the slow word and the digital word as the layout says, and returns 9 + 2·n_ch (`Full`) or 7 + 2·n_ch (the
  others), or 0 for a word the hub must never send (a reserved bit set, or a state bit set under its not-measured
  bit). `decode_frame` returns the word as received, reserved bits included, and never fails on them; a word the layout
  does not carry decodes as 0 and is not read. `FrameError` gains `BadLayout(u8)`: bits 7..6 = `01`, or bit 5 set,
  judged at byte 2 with `BadNch` (three bytes are enough), and the receiver's resync rule refuses such a candidate at
  once. `FrameReceiver::unknown_inputs(&self) -> u32`: valid frames with any reserved bit set, one count each (one frame
  answers one tick, so at most one per tick); such a frame is yielded as `Ok`.
- `command`: `Command::LeverThresh { threshold: u16, hysteresis: u16 }`, opcode 3, 6 payload chunks: the threshold's 15
  bits, then the hysteresis's, most significant first, no pad (design §8.5); `encode_command` returns 0 for a value
  above `LEVER_CODE_MAX`; the parser accepts opcode 3 and rejects it by Call 5's order. Every pair is accepted (the
  design's warnings are wl-xcon's).
- `digital`: `LEVER: u16 = 1 << 0`, `BUTTON: u16 = 1 << 1`, `LEVER_NM: u16 = 1 << 8`, `BUTTON_NM: u16 = 1 << 9`,
  `DEFINED: u16 = 0x0303`; `pub enum Input { Released, Pressed, NotMeasured }`;
  `pub fn read_inputs(word: u16) -> [Input; 2]` (a state bit under its not-measured bit reads `NotMeasured`);
  `pub fn unknown_bits(word: u16) -> u16` (`word & !DEFINED`).
- `digital::LeverThresh { pub threshold: u16, pub hysteresis: u16 }` with `DEFAULT` (16384, 1638), and
  `digital::Comparator` (design §5.6), pure: `new()` (released); `step(&mut self, code: i16, t: LeverThresh) -> bool`:
  pressed once `code ≥ threshold`, released once `code ≤ threshold − hysteresis` (in `i32`, so the clearing level may be
  below 0), unchanged between; `reset(&mut self)` (back to released).
- `digital::Debounce` (§8.8, the hub's side, pure and allocation-free, called once per tick by Task 8's `Hub`):
  `pub struct BoothRaw { pub lever_code: Option<i16>, pub button_closed: bool, pub present: [bool; 2], pub supply_ok:
  bool }` (index 0 lever, 1 button; `lever_code` is channel 8's conversion at this tick, `None` when the ADC gave none;
  `button_closed` = contact made = pressed); `Debounce::new(lockout_100us: u16, lever: LeverThresh) -> Self` (0 → the
  default 50; N = 5 frames per 0.1 ms); `set_lever(&mut self, t: LeverThresh)` (a LEVER_THRESH taking effect at a frame
  boundary); `step(&mut self, raw: &BoothRaw) -> u16` (the word for this frame; the lever's reading is its
  `Comparator`'s output, reset while the lever is not measured); `lever_not_measured(&self) -> Option<LeverNm>` with
  `pub enum LeverNm { Absent, SupplyFault, NoReading }` (Task 8's `Hub` makes them channel 8's reasons 1, 2 and 4, so
  channel 8 and bit 8 are not measured in exactly the same frames); `lockout_100us(&self) -> u16` (in force, never 0).
  A new `Debounce` starts with both inputs not measured.
- `slow`: `SlowState` gains `pub booth_lockout_100us: u16` (sub-slot 17) and `pub lever: LeverThreshold`
  (`{ threshold, hysteresis, default: bool }`, sub-slots 24-25); `nm_flags` and `clip_flags` widen to `u16` and
  `reasons` to `[u8; 16]`, bit or index k = channel k, channels 8-15 in sub-slots 26-28 in 19-21's layout; sub-slot 0's
  high byte is `FORMAT_VERSION`.

**`tools/linkref.py`**, written from §8.3-§8.8 without reading the Rust: `encode_frame`, `decode_frame`, `receive`,
`encode_command`, the command parser, `slow_word` and `read_slow` take `version="1.1"` or `"1.2"` (explicit, no
default; under `"1.1"` opcode 3 stays unknown, as the frozen v1.1 cases say); `read_inputs`, `comparator(t, h, codes)`,
`debounce(lockout, thresh, raws) -> (words, lever_nm)`. **`make_golden.py`** writes both folders; `--check` checks both,
so v1.1's bytes are proved unchanged.

**The v1.2 cases** (at least), each kind of v1.1 remade for v1.2 so the folder stands alone (`crc`, `tick`, `frame`,
`stream`, `command`, `command_stream`, `slow`), plus:
- `frame`: a 9-channel frame with digital word 0 (27 bytes); Task 1's 8-channel frame with digital word 0 (25 bytes,
  good: no channel 8); channel 8 at 0, 16384, 32767, −31129 and not measured (with bit 8); n_ch = 16 (41 bytes, good);
  n_ch = 7 and 17 (bad); a CRC bit flipped (bad); **layout `10` and `11`** with 9 channels (25 bytes each, good; the
  absent word reads 0), **layout `01` and byte 2's bit 5 set** (bad, `bad_layout`); **each defined bit alone** (lever
  pressed, button pressed, lever not measured, button not measured), both pressed, both not measured; a state bit under
  its not-measured bit (reads not measured); **each of the 12 reserved bits alone**, and all of them with the lever
  pressed (good frames; `expect` gives the inputs and `unknown: true`).
- `stream`: clean frames and frames with reserved bits interleaved (`expect`: every frame good, `unknown_inputs` = the
  count of the latter); a frame with a reserved bit and a bad CRC (an error, not counted); Task 1's v1.1 frame fed to
  the v1.2 receiver (no good frame); alternating `10` and `11` frames (every one good); a false `0xA5` whose third byte
  has layout `01` (refused at once, the frame behind found).
- `command`: **LEVER_THRESH pinned encodings** `{16384, 1638}` → `23 30 20 20 21 33 26 2d` (the defaults),
  `{32767, 32767}` → `23 3f 3f 3f 3f 3f 3f 3d`, `{0, 0}` → `23 20 20 20 20 20 20 23` (ARITH, design §8.5); opcode 3
  with 5 and 7 payload chunks (bad length); a wrong check (bad check); opcode 4 (unknown).
- `slow`: sub-slot 0 `0x12xx`; sub-slot 17 at 50 (the default) and at 1 and 1000; **sub-slots 24-25** at the defaults
  (`0xC000`, `0x0666`) and at 16384 and 1638 set by command (`0x4000`, `0x0666`: the 819 case of §8.7 again); **sub-slot
  26** with channel 8 not measured and with channel 8 clipped, **27** with channel 8's reason 1, 2 and 4.
- `debounce` (new kind; `hex` three bytes per frame: channel 8's code, little-endian, `0x8000` = no reading, then bit 0
  button closed, 1 lever present, 2 button present, 3 supply good; `expect`: `{"lockout_100us", "threshold",
  "hysteresis", "words", "lever_nm"}`, one word and one `lever_nm` per frame): a clean button press and release; a
  contact bouncing within the lockout (one transition); a press shorter than the lockout (released at frame k + N); a
  transition at exactly frame k + N; **the lever's position ramped up through the threshold and back** (pressed at the
  first code ≥ threshold, held through the band, released at the first code ≤ threshold − hysteresis, each in its
  frame); **a position wobbling inside the band** after a press (no transition); a position crossing the threshold
  again within the lockout (no transition); a LEVER_THRESH taking effect mid-stream; a plug pulled while pressed (not
  measured at once, state 0, `lever_nm` absent); a plug pushed home with its presence pin bouncing (not measured until
  present for a whole lockout); a supply fault (both not measured); no reading on channel 8 (`lever_nm` no reading);
  re-measured with the position above the threshold (pressed in the frame it clears); the default lockout of 250
  frames once; the rest at lockout 1 (5 frames) to stay short.

**Tests:**
- `test_rust_reproduces_every_golden_case` (now on `golden/link-v1.2/`; fails on a kind it has no check for,
  `debounce` included).
- `test_reference_reproduces_every_golden_case` and `test_golden_files_are_current` for both folders.
- **`test_v1_1_golden_is_frozen`** (Python): the SHA-256 of `golden/link-v1.1/cases.json`, pinned in the test from the
  file at this task's start, still holds.
- `test_frame_is_9_plus_2_n_ch_bytes`: 27 for 9, 25 for 8, 41 for 16; the fallback layouts 7 + 2·n_ch, 25 for 9.
- `test_layout_flag_is_judged_at_byte_2`: `01` and bit 5 give `BadLayout` from three bytes, every n_ch; the receiver
  resyncs past them.
- **`test_reserved_bits_are_ignored_and_counted_never_bad`**: each reserved bit alone and all 12 together: the receiver
  yields `Ok`, `read_inputs` gives what the defined bits say, `unknown_inputs` rises by one per frame, and the error
  count does not move.
- `test_not_measured_wins_over_the_state_bit`: `0x0101` → lever `NotMeasured`.
- `test_the_hub_never_encodes_a_reserved_bit_or_a_state_under_not_measured`: `encode_frame` returns 0 for every such
  word (all 65,536 words checked against `DEFINED`).
- **`test_pressed_sets_at_the_threshold_and_clears_at_threshold_minus_hysteresis`**: for thresholds 1, 1638, 16384 and
  32767 and hystereses 0, 1, 1638 and 32767, the codes threshold − 1 and threshold, and threshold − hysteresis and
  one above it, each side of its edge; `test_the_band_holds_the_state` (every code strictly inside the band, from
  either state); `test_the_comparator_rests_released_while_not_measured`.
- **`test_bit_8_mirrors_channel_8`**: over random raw streams, `lever_not_measured()` is `Some` in exactly the frames
  whose word has bit 8 set, and bit 0 is then 0.
- `test_lever_thresh_pinned_encodings`; `test_every_lever_thresh_round_trips` (every threshold with hysteresis
  32767 − threshold); **`test_no_single_bit_error_in_a_lever_thresh_applies_a_different_setting`** (as Task 3's for
  PD_THRESH: `LeverThresh{16384, 1638}` with three idle chunks each side, each of the 14 chunks × 6 bits flipped).
- **`test_debounce_reports_the_first_transition_in_its_frame`**, `test_bounce_within_the_lockout_is_one_transition`,
  `test_a_short_press_ends_at_the_lockout`, `test_not_measured_sets_at_once_and_clears_after_a_lockout`,
  `test_a_supply_fault_sets_both`, `test_lockout_zero_is_the_default_250_frames`, `test_inputs_debounce_independently`.
- `test_slow_sub0_is_0x12_and_sub17_the_lockout`; `test_slow_sub24_25_read_back_the_lever_with_its_default_bit`;
  `test_slow_sub26_to_28_carry_channels_8_to_15_as_19_to_21_carry_0_to_7`; `test_reserved_slots_are_zero` (18,
  29-63); `test_read_slow_inverts_slow_word` extended to the new fields.

**Commit:** `Add link format v1.2: channel 8, the lever and button word, LEVER_THRESH and the golden files`

### Task 6: Mic decimation (§6)

**Files:** create `tools/design_fir.py`, `firmware/core/src/fir.rs`, `firmware/core/src/fir_coeffs.rs` (generated,
committed, with the tool's command line in its header), `tests/test_fir_design.py`. Modify `wl.yaml`,
`docs/dependencies.md` (numpy, scipy).

**Interfaces — Produces:** `pub struct Decimator<const R: usize>` with `new() -> Self` and
`push(&mut self, x: [i16; R]) -> Sample` (Task 5's type; saturating, clip carried); `pub const R: usize` (2, 3 or 4:
Task 12 chooses it from the ADC's readout timing and records why in `parts.md`; Task 16 sets it); `pub fn group_delay_100ns(r: usize) -> u16`. `design_fir.py --r {2,3,4}
[--analog <csv of f, gain dB>]` writes symmetric Q15 (or wider, the builder's) coefficients for every R.

**Requirements:** input rate R × 50 kHz; output 50 kHz; linear phase (symmetric taps); passband 0-20 kHz within
±0.1 dB; stopband 30 kHz to R × 25 kHz ≥ 60 dB down (§6). Group delay = (N − 1) / 2 input samples.

**Tests:**
- `test_designed_response` (Python, on the quantized taps, every R): the passband and stopband limits above.
- `test_tones_through_the_fixed_point_decimator` (Rust, every R): 1 kHz and 19.9 kHz at −6 dBFS come out within
  ±0.1 dB; 30.1 kHz and (R × 25 kHz − 100 Hz) come out ≥ 60 dB down (rms after settling).
- `test_group_delay_reported`: an impulse's peak lands at (N − 1) / 2 input samples, and `group_delay_100ns` equals that
  time rounded to 0.1 µs.
- **`test_a_clipped_burst_stays_a_clipped_sound`**: 5 ms of full-scale square wave in: no output is `0x8000` after
  `to_wire`, the clip flag is set, and the output recovers within N input samples after the burst.
- `test_coeffs_are_current`: rerunning the tool reproduces `fir_coeffs.rs`.

**Commit:** `Decimate the microphones to 50 kS/s with a linear-phase FIR`

### Task 7: Battery (§9)

**Files:** create `firmware/core/src/battery.rs`.

**Interfaces — Produces:** `pub struct ChargeTable { pub points: &'static [(u16, u8)], pub provisional: bool }`;
`pub const PROVISIONAL: ChargeTable` (Call 10: only a "low" and a "critical" voltage, the builder's from the NP-F
pack's published cell figures with source and date, or UNVERIFIED); `pub struct Battery` with
`new(t: &'static ChargeTable) -> Self` and `update(&mut self, bay_mv: [Option<u16>; 2], supplying: [bool; 2],
usb: bool) -> BatteryReport`; `pub struct BatteryReport { pub bay_mv: [u16; 2], pub charge_pct: [u8; 2],
pub bits: u16 }` (Call 6's sub-slots 6-9).

**Tests:**
- `test_absent_below_2v`: 1.9 V reads absent, 0 mV, charge `0xFF`; 6.0 V reads present.
- `test_provisional_table_reports_unknown_charge`: `charge_pct` is `0xFF` for every voltage with `PROVISIONAL`.
- `test_measured_table_interpolates`: with a fixture table `[(6000, 0), (7000, 50), (8000, 100)]`, 6500 mV → 25 %.
- `test_low_and_critical_per_bay`: 15 % and 5 % (fixture table) set "low" and "critical" for that bay only.
- **`test_a_pack_at_a_threshold_does_not_flap`**: a bay at 15.0 % ± 0.5 % of noise for 10,000 updates changes "low" at
  most once; with `PROVISIONAL`, ± 20 mV around its voltage the same.
- `test_pull_and_reseat`: pulling bay A while B supplies: A absent, no flag on B; reseated: A present, flags from its
  voltage.

**Commit:** `Report each pack's charge and warn when low, without flapping`

### Task 8: Link states, `Hub`, and the simulated session (§7, §8.6, §11, §13 stage 1)

**Files:** create `firmware/core/src/link_state.rs`, `firmware/core/src/hub.rs`, `firmware/sim/{Cargo.toml,src/lib.rs,
src/board.rs,src/session.rs}`, `firmware/sim/tests/session.rs`. Modify `firmware/core/src/unit.rs`,
`tools/unit_block.py`, `tests/fixtures/unit-block.json` (the booth-input lockout and the lever's defaults, below).

**Interfaces — Consumes:** Tasks 2-7 and 5b. **Produces:**
- `pub enum LinkState { Starting, Up, Down }`.
- `pub struct Housekeeping { pub battery: BatteryReport, pub temp_decic: i16, pub ambient: (u8, u32, u8),
  pub phantom_100ua: [u8; 2], pub usb: bool }` (core 1's snapshot).
- `UnitBlock` gains `pub booth_lockout_100us: u16` at bytes 16-17 (design §8.8): 0 = the default 5.0 ms, 1-1000
  accepted, anything else makes the block invalid (`None`), as implausible Tilt points do; Task 5's blocks, zero there,
  still read, with the default. It gains `pub lever: LeverThresh` too, the threshold at bytes 18-19 and the hysteresis
  at 20-21 (design §5.6): 0 = the default (16384, 1638), 1-32767 accepted, above that invalid.
  `tools/unit_block.py write --lockout <0.1 ms> --lever-threshold <code> --lever-hysteresis <code>` refuses what the
  firmware refuses.
- `pub struct Hub` with `new(unit: UnitBlock, fw: [u8; 3]) -> Self`; `on_tick(&mut self, now_ns: u64, tick: u8,
  samples: &[Sample; 8], booth: &BoothRaw, hk: &Housekeeping, out: &mut [u8; FRAME_MAX]) -> usize` (bytes of the frame
  answering this tick, or 0; `samples` are channels 0-7; `booth` is the lever's conversion, the button, the presence
  pins and the supply, read at this tick's sample instant, Task 16); `Hub` owns a `Debounce` (Task 5b) made from the
  unit block's lockout and lever defaults, steps it once per tick, puts its word in the frame and the lockout in force
  in sub-slot 17. **Channel 8** is the lever's code from `booth`, through `to_wire` (clamped and clip-flagged as every
  channel), or `0x8000` with reason 1, 2 or 4 whenever `Debounce::lever_not_measured()` says so, in the same frame as
  bit 8; its flags and reason latch into sub-slots 26-27 as channels 0-7's do into 19-21. An accepted LEVER_THRESH
  calls `Debounce::set_lever` at the frame boundary, and sub-slots 24-25 read back what is in force, bit 15 set until
  one is accepted; a new `Hub` is back at the unit block's defaults; `on_timer(&mut self, now_ns: u64) -> Option<u8>` (an idle byte due now); `state(&self) -> LinkState`;
  `thresholds(&self) -> [Threshold; 2]`. `Hub` owns the command parser (Call 19), the ack, the counters, the latches
  and the `seq` counter; it detects breaks: `frame_lo` not advanced by exactly 1, or no tick for 1.5 frames (30 µs).
- `pub struct Watch` (core 1's guard, Call 12) with `on_tick_seen(&mut self, now_ns: u64)`,
  `on_frame_queued(&mut self, now_ns: u64)` and `poll(&mut self, now_ns: u64) -> WatchAction`;
  `pub enum WatchAction { None, SendIdle, StopFeedingWatchdog }`.
- `xmultitap_sim::SimBoard` with `new(seed: u64, faults: Faults) -> Self`; `next_tick(&mut self) -> (u64, u8)`;
  `send(&mut self, c: Command)`; `receive(&mut self, now_ns: u64, bytes: &[u8])`; `outputs(&self, now_ns: u64) ->
  [f64; 9]` (volts at its DACs, channel 8 the lever's analog line; a frame with n_ch = 8 leaves it −5.0 V); `counters(&self) -> BoardCounters`. It applies §8.3's board rules as written: CRC or
  n_ch bad → hold the last good value for at most one frame, then −5.0 V per channel until a good frame; `0x8000` →
  −5.0 V; each channel clamped ≥ −4.75 V; no rising edge on its receiver for 0.5 ms → all −5.0 V within 5 ms; "idle and
  no frames" → link down. **The digital word (§8.8):** `booth(&self, now_ns: u64) -> [Input; 2]`, the lever and button
  as the board would drive them: from the last good frame by `read_inputs`, under the same hold-one-frame rule as the
  channels, and `NotMeasured` past it, on link down and before the first frame (the board's own levels are wl-sync's;
  this models their meaning); reserved bits ignored and counted in `BoardCounters::unknown_inputs`, never in
  `bad_frames`. **LEVER_THRESH read-back (§8.7):** like PD_THRESH's, `SimBoard` compares sub-slots 24-25, bit 15
  included, with the pair it last sent and resends on a mismatch or an ack count that did not advance. **Layout:** it
  parses byte 2's layout flag and handles `10` and `11` frames (Task 5b's encoder makes them for a test; `Hub` sends
  only `00` until XH-008 keeps the fallback). `pub struct Faults { pub drop_tick: f64, pub double_tick: f64, pub flip_tick_bit: f64,
  pub flip_frame_bit: f64, pub gaps: Vec<(u64, u64)> }`.
- `xmultitap_sim::run_session(cfg: &SessionCfg) -> SessionReport`: a board, a hub and simulated sensors (each channel a known
  function of time, with absences scheduled), per frame the true input and the board's output.

**Tests:**
- `test_up_after_three_consistent_ticks`: idle bytes every 100 µs until then; frames from the fourth tick.
- `test_down_after_five_frames_without_ticks`: then only `0x55` every 100 µs; up again as at start; thresholds kept.
- **`test_four_lost_ticks_are_a_break_though_frame_lo_matches`**: a command in progress, then 4 ticks lost (an 80 µs
  gap, short of Down; the next `frame_lo` is the expected one mod 4): the command is discarded, no ack, and the lost
  ticks are counted.
- **`test_a_command_cut_by_a_tick_gap_is_discarded_and_the_resend_applies`**.
- `test_thresholds_survive_a_tick_gap_but_not_a_restart`: a new `Hub` reads 819 with the default flag.
- `test_each_frame_answers_its_tick`: `seq`'s `frame_lo` is the tick's; the counter advances by 1 per frame sent.
- **`test_a_stalled_frame_builder_sends_nothing_stale`**: the sim stops calling `Hub::on_tick` while ticks still reach
  `Watch::on_tick_seen`: no frame is sent again, `Watch` asks for idle bytes within 5 frame periods and stops feeding
  the watchdog, and the board's outputs reach −5.0 V.
- `test_whole_session_never_a_plausible_wrong_value` (10⁶ frames, faults at 10⁻³ each, three gaps, sensor absences, mic
  bursts past full scale, 1000 PD_THRESH commands): at every frame each board output is either the true input
  (within 1 code, after the hub's fixed frame latency) or ≤ −4.90 V, and a held value lasts at most one frame; every
  command is applied exactly once or not at all, and the thresholds in force always equal one sent.
- `test_slow_word_cycles_all_64`: 64 consecutive frames carry sub-slots 0-63 once each.
- `test_a_press_reaches_the_board_in_the_frame_it_was_sampled`: a button closed at tick k reads `Pressed` at the board
  from the frame answering tick k; a bounce after it changes nothing within the lockout.
- **`test_a_pulled_booth_plug_reads_not_measured_never_released`**: presence lost while pressed: the board reads
  `NotMeasured` from that frame, never `Released`; a supply fault does the same for both; so does a link gap.
- `test_reserved_bits_from_a_later_hub_are_counted_not_bad`: frames carrying reserved bits (made by Task 5b's encoder
  for a test, past the hub's refusal) leave the board's inputs and channels as the defined bits say, `bad_frames`
  unchanged, `unknown_inputs` one per frame.
- `test_the_lockout_comes_from_the_unit_block`: a block with 0 runs 250 frames and sends 50 in sub-slot 17; with 10,
  50 frames and 10; `DEFAULT` runs the default; 1001 in a block makes it invalid.
- The whole-session test also scripts the lever's position (ramps, holds inside the band, wobble across the
  threshold), button presses with contact bounce, short presses, plug pulls and 100 LEVER_THRESH commands: at every
  frame channel 8 at the board is the true position or ≤ −4.90 V, as every channel; each input is the debounced truth
  (the lever's from the comparator with the setting in force, after the same fixed latency) or `NotMeasured`; every
  LEVER_THRESH is applied exactly once or not at all, and the setting in force always equals one sent.
- **`test_channel_8_and_bit_8_are_not_measured_in_the_same_frames`**: plug pulls, supply faults and ADC no-readings
  on the lever: in every frame, channel 8 is `0x8000` exactly when bit 8 is set, with reason 1, 2 or 4 in sub-slot 27.
- `test_a_lever_crossing_the_threshold_is_pressed_in_the_frame_it_was_sampled`: a position stepped from 0 to the
  threshold at tick k reads `Pressed` at the board from the frame answering tick k; stepped back to threshold −
  hysteresis + 1, it stays pressed; to threshold − hysteresis after the lockout, released in its frame.
- `test_lever_thresh_survives_a_tick_gap_but_not_a_restart`: a new `Hub` reads the unit block's defaults with bit 15
  set; a two-bit error that passes the check is resent by `SimBoard`'s read-back until the pair sent is in force.
- `test_the_lever_defaults_come_from_the_unit_block`: 0 there gives 16384 and 1638; set values are used and read back
  with bit 15 set; 32768 makes the block invalid.

**Commit:** `Run the hub's link states against a simulated board, whole sessions with faults`

### Task 9: The PIO programs, on an interpreter (§6, §7, §8.1)

**Files:** create `firmware/pio/{Cargo.toml,src/lib.rs,src/bin/pio_words.rs,tick_rx.pio,sample_timer.pio,
link_tx.pio}`, `tests/piosim.py` (copied from wl-sync `tests/piosim.py`, then extended), `tests/test_pio.py`. Modify
`wl.yaml` (`tools:` piosim with `forked_from`; `pio`, `pio-proc` in `third_party`), `docs/dependencies.md`.

**Interfaces — Produces** in `xmultitap_pio`: `pub fn tick_rx() -> pio::Program<32>`, `sample_timer()`, `link_tx()`;
`pub const CYCLES_PER_BIT: u32 = 6`; `pub const CONVST_DELAY_CYCLES: u32` (≥ 3, Call 13);
`pub const fn pio_divider(baud: u32) -> u16` (150 MHz / (6 × baud)); the `pio_words` binary prints JSON
`{name: {words, wrap_target, wrap, side_set, origin}}`. Interpreter extensions model only what these programs use and
raise `Unmodelled` for the rest; the copy's header says what was added.

**The programs:** `tick_rx` waits for the start edge, confirms the start bit at its middle, raises CONVST (and an IRQ to
`sample_timer`) a fixed delay after the edge, samples 8 bits at their middles, checks the stop bit, pushes the byte with
bit 8 set on a framing error. `sample_timer` raises CONVST R − 1 more times, 3000 / R cycles apart. `link_tx` sends
8N1, LSB first, light = 1, and holds the line lit when its FIFO is empty.

**Tests:**
- `test_every_byte_decodes`: 256 values, at each of 6 start phases relative to the PIO clock.
- `test_convst_a_constant_delay_after_the_start_edge`: over 1000 random bytes the delay never varies by more than the
  input synchronizer's one cycle.
- `test_a_glitch_shorter_than_half_a_bit_raises_no_convst_and_no_byte`.
- `test_a_low_stop_bit_is_a_framing_error`.
- `test_sample_timer_spacing`: R = 2, 3, 4 → 1500, 1000, 750 cycles.
- `test_tx_waveform_is_8n1_lsb_first` for every byte; `test_line_stays_lit_when_empty`;
  `test_a_27_byte_frame_takes_1620_cycles` (a v1.2 frame of 9 channels: 270 bits × 6 cycles, 10.8 µs at 150 MHz).
- `test_fallback_is_the_divider`: `pio_divider(25_000_000) == 1`, `pio_divider(12_500_000) == 2`; the words do not
  change; a 25-byte frame of v1.2's fallback layout takes 1500 PIO cycles at divider 2, 3000 system cycles, the whole
  20 µs frame (ARITH, design §8.3).

**Commit:** `Receive ticks, time the samples and send frames in PIO, checked on an interpreter`

### Task 10: The stand-in's firmware (§13 stage 2)

**Files:** create `firmware/standin/` (Pico 2: `tick_tx.pio`, `frame_rx.pio`, `edge_stamp.pio`, `main.rs`), a record
format `firmware/link/src/record.rs`, `tools/standin.py`, `tests/test_record.py`.

**What it does:** sends ticks at 50 kHz from its crystal, with commands queued from the PC; receives frames at 25 MBd
(6 cycles a bit, by `FrameReceiver`); stamps each PD edge input's transitions in PIO cycles; streams over USB CDC a
record per frame (the frame's bytes or its error, its tick's cycle count) and per edge (line, level, cycle count).

**Interfaces — Produces:** `xmultitap_link::record::{Record, encode_record, decode_record}`; in Python
`tools/standin.py`: `open_standin(port) -> Standin` with `frames()`, `edges()`, `send(command)`, and
`read_recording(path)` for files written by `Standin.record(path, seconds)`.

**Tests:** `test_record_round_trips` (Rust and Python agree on the bytes, golden cases added); `test_tick_tx_period`
(3000 cycles exactly, on the interpreter); `test_frame_rx_decodes_link_tx` (the hub's `link_tx` words feed the
stand-in's `frame_rx` words, cycle by cycle, at relative clock offsets of ±100 ppm: every byte of 10,000 frames
arrives); `test_edge_stamp_resolution` (an edge stamped to the cycle it arrived).

**Commit:** `Build the bench stand-in: ticks out, frames and photodiode edges in, recorded over USB`

### Task 11: The bench tools (§13)

**Files:** create `tools/bench.py` (shared: read a recording, A-weighting, rms, percentiles, the record writer) and
one script per test of the Speeds table and §13 (`a1_mic_noise.py`, `a2_mic_band.py`, `a3_tilt_dc.py`,
`a4_photodiodes.py`, `a5_ambient_lamps.py`, `l1_link_margin.py`, `l2_sample_delay.py`, `l3_fiber_pull.py`,
`l4_joystick_latency.py`, `p1_hot_swap.py`, `p2_discharge.py`, `b1_mic_in_situ.py`, `b2_ground_strap.py`,
`b3_session_read.py`, `a6_booth_inputs.py`, `frame_budget.py`), `tests/test_bench_tools.py`.

Each script reads a stand-in recording (or a scope's CSV where §13 says scope), computes §13's quantity, writes the
record with its pass line, and refuses to write "pass" from an empty or short recording. Tests run each on recordings
made by `xmultitap-sim` with a known answer.

**Tests:** `test_a1_recovers_known_noise` (white noise of 2.0 µV rms input-referred in a simulated recording: reports
2.0 µV ± 2 %, A-weighted per IEC 61672's weighting); `test_a2_band_from_tones`; `test_a3_levels_classify` (0, 0.125,
0.250 V through 62 and 187 mV thresholds); `test_l4_percentile` (a known latency distribution); `test_l1_counts_crc`;
`test_a6_counts_transitions` (a simulated recording with scripted button presses, bounces, a lever position swept
through its threshold and plug pulls gives the transitions, the codes at which the lever's bit set and cleared, the
not-measured spans of bits 8 and 9 and channel 8, the lockout from sub-slot 17 and the lever's setting from 24-25);
`test_p2_builds_a_table` (a simulated discharge gives a `ChargeTable` in Task 7's form); **`test_no_tool_passes_an_empty
recording`** for every script.

**Commit:** `Write the bench tools, each proved on a simulated recording with a known answer`

---

# Phase B: the boards

### Task 12: Schematic I: parts, power, MCU, ADC, link, edges, and the stand-in adapter (§3, §6, §7, §9, §10)

**Read first:** wl-xtilt's `docs/lessons-for-future-projects.md` §0-§2a.

**Files:** create `hardware/gen/` (copies per Call 17, declared), `hardware/gen/gen_hub.py` with one module per sheet,
`hardware/hub/hub.{kicad_pro,kicad_sch}` (generated), `hardware/hub/pinmap.toml`, `hardware/standin/`,
`docs/hardware/parts.md`, `tests/test_schematic.py`. Modify `wl.yaml` (KiCad 10.0.5), `ci.yml` (install it),
`docs/backlog.md` (closes XH-003).

**Contents:** two NP-F bays, an ideal-diode controller per bay, bulk capacitance, switching pre-regulators and low-noise
linear regulators (§9), the 12 V phantom boost (its feed resistors in Task 13); bay voltage and USB-present sensing;
RP2354A with SWD, covered USB-C, watchdog; ADS8588S at ±5 V, its interface the builder's (all 8 inputs: channels 0-6
and the lever's position, channel 8, design §6; R conversions per 20 µs, within its data sheet's timing), CONVST from
the pin `tick_rx` drives; AFBR-2624Z (ticks in) and
AFBR-1624Z (frames out); two HFBR-1414TZ edge transmitters, driven only by their comparators, LED current set for the
board's −24.0 to −10.0 dBm window over 1-5 m plus a coupler (ARITH from Broadcom's curves); the expansion header
(CONVST, a data bus, power, §10); a rear status LED switchable off; the star point at the ADC's ground and the case
stud, open (§11). The adapter: AFBR-1624Z, AFBR-2624Z and two HFBR-2412TZ to a Pico 2 header.

**`parts.md`:** each part's maker, MPN, data sheet revision and date read, and every row the design relies on, quoted
with the page: the ADS8588S's SNR at ±5 V and the **A1 noise budget** (ARITH: preamp noise at ×34, ADC noise referred
to the input after R and decimation, quantization) against 2.8 µV rms A-weighted. **If the budget exceeds it, stop: it
goes to the PI** (it trades against his ×34).

**Tests:**
- `test_erc_is_clean` (`kicad-cli sch erc`, JSON): 0 errors; the parser saw every sheet and more than 0 symbols.
- `test_pinmap_matches_the_netlist`: every `pinmap.toml` entry is the MCU pin on that net, and every MCU net is in it.
- `test_edge_transmitters_are_driven_only_by_comparators`; `test_convst_has_one_driver`.
- `test_symbol_pins_match_footprint_pads` for the ADC, the MCU, the AFBR and HFBR parts and the ideal-diode
  controllers, against the pin tables in `parts.md`.
- `test_no_led_but_the_rear_status_led`, and it has one switch.

**Commit:** `Draw the hub's power, MCU, ADC and link, and the stand-in adapter`

### Task 13: Schematic II: the front ends and the sensor board (§5, §11)

**Files:** add front-end sheets to `gen_hub.py`; create `hardware/amb/` (the OPT4001 board); extend `parts.md` and
`tests/test_schematic.py`. Modify `docs/backlog.md` (closes XH-004 if the standard is read; otherwise it stays, and the
feed resistors are marked UNVERIFIED in `parts.md`).

**Contents (§5):** two XLR inputs, P12 phantom per IEC 61938 with a current sense per mic, a low-noise differential
preamp at ×34 (the THAT 1512 the candidate) with its maker's phantom protection, into the mic anti-alias filter; Tilt:
1 MΩ pull-down at the BNC to analog ground, a unity-gain precision buffer, first-order low-pass near 1 kHz; joystick X,
Y: ≥ 100 kΩ single-ended, second-order low-pass, group delay ≤ 20 µs; PD1, PD2: OPA2197 TIA with 180 kΩ, an unfitted
trim position, a second-order low-pass near 20 kHz to the ADC, and a comparator with fixed hysteresis on the TIA output
**before** the filter, its threshold from a 12-bit DAC; ±15 V and ESD protection at every analog connector; the OPT4001
on its own board, joined by a locking cable through a differential I²C buffer at each end. **The lever's position
input (§5.6), beside the joystick's and the same front end:** ≥ 100 kΩ single-ended, second-order low-pass, group
delay ≤ 20 µs, ±15 V and ESD protection, into the ADC's eighth input; the sensor's supply (≤ 5.0 V, the builder's
value) from the booth's current-limited switch. **The booth connector (§5.6), the circuit the builder's [call]:** a
locking connector carrying, for the lever, the sensor's supply, its position, a return and a presence pin; for the
button, the switch contact, a return and a presence pin. The button's contact and both presence pins are protected
digital inputs: a pull-up to a rail fed through the current-limited switch with a fault output, a series resistor to
its MCU pin, and ESD protection at the connector; the fault output to an MCU pin; those four nets added to
`pinmap.toml`. The connector's part and its pinout in `parts.md`.

**Tests:** `test_erc_is_clean` (whole hub and `amb`); `test_tilt_has_1M_pulldown_and_one_load` (the BNC net holds the
1 MΩ to analog ground and the buffer's input only); `test_comparator_watches_the_tia_before_the_filter`;
`test_every_analog_connector_is_protected`; `test_xlr_pin1_and_bnc_shells_meet_the_star_point`;
`test_mic_gain_is_34_within_2_percent` (from the netlist's resistors and the preamp's gain equation in `parts.md`);
`test_phantom_feed_matches_parts_md`; `test_booth_inputs_are_pulled_up_protected_and_in_series` (the button's contact
and the two presence pins: ESD to ground at the connector, a series resistor to its MCU pin, a pull-up to the switched
rail, and no other load); `test_booth_supply_is_current_limited_and_its_fault_reaches_the_mcu` (the lever sensor's
supply among its loads); `test_lever_position_has_the_joystick_front_end` (the same topology and values as joystick X,
into the ADC input `pinmap.toml` names for channel 8); `test_each_booth_input_has_a_presence_pin` (the connector's
pinout in `parts.md` against the netlist).

**Commit:** `Draw the front ends and the ambient sensor's board`

### Task 14: The analog and the power in simulation (§5, §6, §9)

**Files:** create `hardware/spice/` (benches generated from the exported netlists, maker models where they exist, with
their source), `tests/test_spice.py`. Modify `ci.yml` (ngspice), `wl.yaml`, `docs/dependencies.md`.

**Tests:**
- **`test_pulling_the_supplying_pack_keeps_every_rail_up`**: at the full estimated load, bay A removed while supplying:
  every rail stays above its regulator's dropout and the MCU's brown-out level, and the same for B.
- `test_mic_band_with_the_fir`: analog chain × Task 6's FIR at the chosen R: 20 Hz-20 kHz within ±0.5 dB; the analog
  filter ≥ 60 dB down at R × 50 kHz − 20 kHz (if not, the builder raises the order or R, or equalizes per Call 15).
- `test_tilt_dc`: buffer gain 1 within 0.05 %; an open BNC settles ≤ 5 mV (bias current × 1 MΩ plus offset).
- `test_joystick_group_delay`: ≤ 20 µs from DC to 200 Hz, for joystick X, Y and the lever's position.
- `test_pd_comparator_one_edge_on_a_slow_ramp`: a 1 ms ramp through the threshold with the noise of the TIA: one edge.
- `test_phantom_at_4_8_mA`: the voltage at the mic within IEC 61938's P12 limits (as read, or UNVERIFIED).

**Commit:** `Simulate the hub's analog chains and its pack swap`

### Task 15: Layout of the three boards (§10, §11)

**Files:** `hardware/{hub,amb,standin}/*.kicad_pcb`, generated placement as wl-xtilt's; `tests/test_layout.py`.
Routing is the builder's way (KiCad, or a generator); `kicad-cli pcb drc` is the arbiter. If it cannot be finished
clean, the task stops and says what is left; it never reports a partial board as routed.

**Rules:** every connector on one face (2 XLR, 5 BNC, the ambient cable, the booth connector, 2 Versatile Link, 2 ST); the fiber
transmitters enclosed; no LED on a face the animal or the sensors see; switching regulators away from the mic inputs,
analog and digital ground joined only at the star point; the NP-F bays' wiring to one connector.

**Tests:** `test_drc_is_clean` (0 errors, 0 unconnected, **with the board's own rules**: the report's header names the
board's rule file); `test_board_matches_schematic` (wl-xtilt's `board_schematic_diff.py`, copied);
`test_every_panel_connector_on_the_front_edge`; `test_ground_nets_meet_once`; `test_no_front_led`.

**Commit:** `Lay out the hub, the ambient sensor's board and the stand-in adapter`

### Task 16: The hub firmware for its board (§6, §7)

**Files:** create `firmware/hub/` (`main.rs`, `adc.pio`, `build.rs` reading `hardware/hub/pinmap.toml`),
`tests/test_pio.py` additions. Modify `firmware/core/src/fir.rs` (fixes R).

**What it does:** core 0: tick FIFO → ADC readout (PIO, DMA) → `Decimator` → `Hub::on_tick` → the transmitter's FIFO;
the ADC's eighth input, the lever's position, into `BoothRaw::lever_code` (from the tick's own conversion, never
decimated); the button, the presence pins and the booth supply's fault output read at each tick's sample instant (PIO
`in` at CONVST, or core 0 as it takes the tick, the builder's) into `BoothRaw`, debounced inside `Hub::on_tick` (Task
5b's `Debounce`, the lockout from the unit block); core 1: commands' timer, ambient over I²C, bay voltages, phantom
currents, temperature → `Housekeeping`; the watchdog
fed only by core 0's frame loop; the unit block read at start (Call 9). Reason 4 when the ADC's busy line does not
return in time; reason 5 for the start-up check the builder defines from the ADC's data sheet, with its test.

**Tests:** `test_adc_readout_meets_the_data_sheet` (interpreter: every pulse width and setup time the readout makes,
each against its data-sheet minimum, quoted); `test_adc_readout_fits_r_conversions` (the readout of 8 channels, R times,
ends inside 3000 cycles from the first CONVST, on the interpreter, with the ADC's conversion time from its data sheet);
`test_pins_from_the_pinmap` (the build fails on a pin not in `pinmap.toml`, the booth's four included);
`test_booth_pins_read_at_the_sample_instant` (on the interpreter if PIO reads them; otherwise a host test of the tick
path: the levels in `BoothRaw` are those at the tick, never a later read); the target build in the chain.

**Commit:** `Build the hub's firmware for its board`

### Task 17: The fab package, the panel, the runbook, and the whole-build review

**Files:** `hardware/{hub,amb,standin}/fab/` (Gerbers, drill, position files, PCBWay turnkey BOM by MPN with a
Substitutes column, by `export_fab.py`), each `fab/README.md` saying: PCBWay, **5 boards, 1 assembled**, the options
chosen, and never via-in-pad together with resin-filled and capped vias; `hardware/case/` (the panel's drill drawing,
**once XH-005 has fixed the case**; until then a line in the backlog); `docs/bring-up.md` (the runbook of Tasks 18-23);
`tests/test_fab.py`.

**Tests:** `test_fab_outputs_are_current` (regenerated with KiCad 10.0.5, byte for byte); `test_bom_has_no_blank_mpn_or_substitute`; `test_every_bom_mpn_is_in_parts_md`.

**Then:** the full check; **the whole-build review**: a fresh reviewer over `main...build-1` against the design and this
plan; findings fixed or filed as `XH-NNN`; then the merge ask and the fab package go to the PI. **Nothing is ordered.**

**Commit:** `Prepare the fab package and the bring-up runbook`

---

# Phase C: bring-up (each a HARDWARE task; none starts before the PI's boards arrive)

### Task 18: HARDWARE: Unit 1 alive

**Needs:** unit 1 assembled; the adapter and a Pico 2; two NP-F packs; a scope and a multimeter. **Steps:** rails at
their data-sheet values, then current draw (feeds P2's estimate); flash over SWD; idle bytes every 100 µs with no
ticks; link up with the stand-in at 25 MBd; 10 min with 0 CRC errors; PING and PD_THRESH acked; a halted core 0 gives
no frames and a watchdog reset; `tools/frame_budget.py`: core 0's cycles per frame, with R, against 20 µs; the
tick-to-CONVST delay by scope, written to the unit block. **Record:** `unit-1/<date>-alive.md`.

### Task 19: HARDWARE: A1 and A2, the microphones

**A1** (the PI's acceptance test): inputs terminated in 150 Ω, A-weighted, 20 Hz-20 kHz, read from the link:
≤ 2.8 µV rms input-referred, also reported at the NI once the rev B board is there. **A failure goes to the PI.**
**A2:** ×34 within ±2 %; 20 Hz-20 kHz flat within ±0.5 dB; 30-100 kHz tones ≥ 60 dB down; clean clipping at ±5 V
(and −31129, never the sentinel). Scripts `a1_mic_noise.py`, `a2_mic_band.py`.

### Task 20: HARDWARE: A3 Tilt, A4 photodiodes, A6 lever and button

**A3:** a calibrated source at 0.000, 0.125, 0.250, 1.000, 4.000 and 5.000 V: calibrate at 0.125 and 4.000 V into the
unit block, then error ≤ 2 mV at the link, an open BNC ≤ 5 mV, the three levels classify. **A4:** waveform scale;
LED step to the stand-in's edge stamp over 10⁴ steps, fixed part and spread; PD_THRESH round trip; hysteresis recorded
per unit. **A6** (design §13): the lever's input driven by a calibrated source and swept through its threshold, up and
down, at the defaults and after a LEVER_THRESH; a switch on the button, closed and opened, bounced within the lockout,
pressed for less than it; a plug pulled; the booth supply shorted: channel 8, the frame's word and sub-slots 17 and
24-27 as §5.6 and §8.8 say. Scripts
`a3_tilt_dc.py`, `a4_photodiodes.py`, `a6_booth_inputs.py`.

### Task 21: HARDWARE: P1 and P2, power

**P1:** 100 hot swaps under load: no reset, no lost frame (the stand-in's counters). **P2:** a full discharge per pack
type: runtime and the voltage-to-charge table, committed in Task 7's form, replacing `PROVISIONAL` (a firmware change,
through the normal chain). Scripts `p1_hot_swap.py`, `p2_discharge.py`.

### Task 22: HARDWARE: L1-L4, with wl-sync's rev B board

**Needs:** the rev B board built, with format v1.2 and its golden files (`golden/link-v1.2/`) passing in its firmware. **L1:** the eye at
both receivers on the fiber lengths and wall crossing as installed; zero CRC errors in an 8 h run; if marginal,
`LINK_BAUD` to 12.5 MBd at both ends with v1.2's alternate-frame layout (design §8.3) and repeat, measuring the margin
of frames that leave no idle and the two clocks' difference; the fallback is then kept or dropped (XH-008), and only if
kept does `Hub` gain its alternation. **L2:** tick-to-sample delay per unit into the unit block; jitter
against 10 ns rms. **L3:** each fiber pulled: sentinel on all 9 within 5 ms, recovery on reconnect. **L4:** a joystick
step at the BNC, and a step at the lever's input, to the board's DAC settled, ≥ 10⁴ steps each, the 99.9th percentile
against 100 µs. Then the second unit
may be assembled (§3), when the PI orders it.

### Task 23: HARDWARE: A5 and B1-B3, in the booth

**A5** (first unit): in the dark booth, the 850 nm eye lamp and the 940 nm behavior lamps on at session strength,
against all off: a change of at most one resolution step at the conversion time in use, or 1 % of the reading if
larger. **A failure goes to the PI.** **B1:** mic noise in situ, the hub audible or not. **B2:** the ground strap open
versus closed against the neural recording's noise; the stud's state decided from it. **B3:** a full session's record
read by wl-xpreproc. Scripts `a5_ambient_lamps.py`, `b1_*`, `b2_*`, `b3_*`.

---

## Questions for the PI

1. **May the bench stand-in be a Pico 2 on a small adapter board of ours (Call 16)?** It holds the same fiber parts as
   the sync box's board, so the hub is tested on the bench as it will run in the booth: on battery, joined only by
   fiber. It would be a third PCBWay order (5 boards, 1 assembled), small. The alternative is wiring the fiber parts by
   hand on a prototyping board, which saves the order but makes the bench link less like the real one.

## After this plan

The case is chosen when rig 1's space is measured (XH-005); the wall crossing at the first install (XH-006); the
joystick part and the lever's sensor outside this design (the lever's defaults are set again once its travel is
measured, design §5.6). Later channels 9-15 come through the expansion header in a later format version, agreed with
wl-sync. Nothing in this plan orders anything.
