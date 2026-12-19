# CHECKPOINT — wl-xhub

Rewritten in place at the end of every session; what moved is in `git log`.

## Where the build is (2026-12-19)
**The design and the build plan are approved (2026-12-19). The build is on branch `build-1`; Tasks 1
to 7 and 5b of 24 are done. Nothing is ordered.** The link is format **v1.2** (design §8, agreed with
wl-sync 2026-12-19): v1.1 plus the lever's position as channel 8 (n_ch 9, 27 bytes a frame), a 16-bit
digital word of the lever and button after the slow word, byte 2's layout flag for the 12.5 MBd fallback,
LEVER_THRESH (opcode 3) and slow-word sub-slots 17 and 24-28 (design §5.6, §8.3-§8.5, §8.8). **The code
speaks v1.2 only** (Task 5b); v1.1 survives only as its frozen golden set. wl-sync's board firmware is not
written yet, and its rev B board is still being laid out.

- The design: `docs/superpowers/specs/2026-12-19-wl-xhub-design.md`. The plan:
  `docs/superpowers/plans/2026-12-19-wl-xhub.md` (24 tasks: 12 firmware on the host, 6 for the boards, 6 HARDWARE).
  The PI's decisions: `docs/decisions.md`. Licenses: `LICENSES.md`. What we need of neighbors: `docs/asks/`.
  Dependencies and their licenses: `docs/dependencies.md`.
- **Built so far:** the Rust workspace; its first crate, `firmware/link` (`xhub-link`, `no_std`): the link's
  constants, its CRC-16/IBM-3740, (Task 2) the tick byte, the data frame's encoder and decoder, and
  `FrameReceiver`, the board side's byte-stream parser, (Task 3) `command`: `encode_command` and
  `CommandParser`, which judges a command on the idle chunk closing its run, rejects in §8.7's order, and
  after `on_break` or power-up ignores flagged chunks until an idle one, and (Task 4) `slow`: `SlowState`,
  `slow_word` (§8.7's table; each field masked to its bits; the sub-slot read from the counter's 6 bits),
  `read_slow` (the board's reading), and `Ack::record` for sub-slot 13. The Python test setup, CI, the
  public-repository scan, the four asks. (Task 5b) v1.2 throughout `firmware/link`: `frame::Layout` and
  `DataFrame::{layout, digital}`, `FrameError::BadLayout(byte_2)` judged at the third byte before `n_ch`,
  `FrameReceiver::unknown_inputs`; `Command::LeverThresh`; `SlowState::{booth_lockout_100us, lever}` and
  16 channels' flags and reasons; and `digital`: the word's bits, `read_inputs`, the lever's `Comparator`,
  and `Debounce` (leading edge, lockout N = 5 frames per 0.1 ms, default 250 frames; the not-measured hold;
  channel 8's cause in `lever_not_measured`).
- **(Task 5) `firmware/core` (`xhub-core`, `no_std`, with `libm`):** `to_wire` (Call 7: below −31129, the
  ADC's −32768 included, leaves as −31129 with its clip flag; 32767 clips too; only `NotMeasured(reason)` is
  `0x8000`), `Reason` 1-6 (§11); `ambient` (the OPT4001's lux from SBOS993A eq. 6, p. 19; the §5.5 scale,
  117 klux = 29715 per preflight F4a; `Ambient` holds a reading three conversion periods, then `Stale`;
  `SensorError::NoAck` → `Absent`, `::Fault` → `Fault`; never read → `Absent`); `shook` (`ShookCal`, the
  line through the raw codes at 0.125 V and 4.000 V to 819 and 26214, integer-only in `apply`, rails kept
  as rails so the clip flag survives; points outside ±0.25 V are refused); `phantom_reason` (Call 14);
  `unit` (`UnitBlock`, 32 bytes: `XHUB`, version 1, ID, Shook points, delay, CRC-16; anything wrong, erased
  flash included, is `DEFAULT`, unit `0xFFFF_FFFF`, via `UnitBlock::from_flash`). `tools/unit_block.py`
  writes and reads the block for Tasks 18, 20 and 22 (preflight F8); `tests/fixtures/unit-block.json` holds
  blocks it wrote, which the Rust reproduces.
- **(Task 6) `core::fir`, the mic decimator (design §6):** `Decimator<RATIO>` (`new`, `push([i16; RATIO]) ->
  Sample`, `input_clipped`), `R` (**provisional 3**: Task 12 chooses it, preflight F2d), `group_delay_100ns(r)`
  for sub-slot 5 and `delay_100ns`. The taps are `fir_coeffs.rs`, written by `tools/design_fir.py` (scipy
  `firls`, Q15 rounded, centre tap set so they sum to 32768, shortest design meeting ±0.05 dB and 66 dB, inside
  §6's ±0.1 dB and 60 dB); its header records the command, which `tests/test_fir_design.py` reruns. Computed
  from the quantized taps: R = 2: 37 taps, +0.015/−0.047 dB, 66.98 dB down, 180.0 µs; R = 3: 59 taps,
  +0.012/−0.039 dB, 66.44 dB, 193.3 µs; R = 4: 75 taps, +0.013/−0.040 dB, 66.79 dB, 185.0 µs. The passband stays
  0-20 kHz. `--analog <csv>` equalizes an analog filter's droop (Call 15, for Task 14; XH-009).
- **(Task 7) `core::battery`, the two NP-F bays (design §9; Calls 6 and 10):** `Battery::new(&ChargeTable)`
  (panics on a table `ChargeTable::is_valid` refuses, so the hub will not start on a table it would misread) and
  `update(bay_mv: [Option<u16>; 2], supplying, usb) -> BatteryReport { bay_mv, charge_pct, bits }`, sub-slots 6-9.
  Below 2.0 V or no reading: absent, 0 mV, charge `0xFF`, no bits, flags forgotten (a reseated pack is judged
  afresh). Measured table: charge interpolated, rounded half up, clamped to the end points; "low" sets at 15.0 %,
  "critical" at 5.0 % (judged in 0.1 %), each clears 2 points past (17.0 %, 7.0 %). `PROVISIONAL` (in force until
  P2, Task 21): charge always `0xFF`; "critical" 6.60 V, "low" 7.00 V, clearing 50 mV above. **Those two voltages
  are UNVERIFIED placeholders** (XH-010). Bits: `bay_bit(bay, PRESENT|SUPPLYING|LOW|CRITICAL)`, `USB` = bit 8.
  numpy 2.3.5 and scipy 1.16.3 are now pinned (`pyproject.toml`, `ci.yml`, `wl.yaml`).
- **What `battery` leaves to its callers:** Task 8's `Hub` copies `BatteryReport` into `SlowState`'s `bay_mv`,
  `power_bits` and `charge_pct`, taking USB from `bits` bit 8 only (preflight F8: `Housekeeping.usb` repeats it);
  Task 16 reads each bay's voltage on core 1, maps a failed read to `None`, and calls `update` once per housekeeping
  pass; Task 21 commits P2's measured table in `ChargeTable`'s form and makes it the one `Battery::new` gets.
- **What `core` leaves to its callers:** Task 8's `Hub` takes the clip flag from `to_wire` (Shook through
  `ShookCal::apply` first) and the ambient raw result from `Ambient::raw()`; Task 16 reads the block with
  `UnitBlock::from_flash`, makes the `Ambient` with `conversion_time_ns(DEFAULT_CONVERSION_FIELD)`, maps an
  I²C NACK to `SensorError::NoAck` and a bad CRC or bus error to `Fault`, and ships libm's MIT notice
  (XH-007).
- **What `fir` leaves to its callers:** Task 8's `Hub::on_tick` takes a `clip_in` per channel and ORs
  `Decimator::input_clipped()` into the latched clip flags (preflight F5a), and sends `group_delay_100ns(R)` in
  sub-slot 5; Task 16 runs one `Decimator<R>` per mic on core 0 (no timing on the RP2350 is claimed yet).
- **What `digital` leaves to its callers (Task 8's `Hub`):** calling `Debounce::step` once per tick with
  that tick's `BoothRaw`, putting its word in the frame, sending channel 8 as `0x8000` with reason 1, 2 or
  4 (`Absent`, `SupplyFault`, `NoReading`) exactly when `lever_not_measured()` says so, applying an accepted
  LEVER_THRESH with `set_lever` at the next boundary and clearing sub-slot 24's default bit, and
  sending `lockout_100us()` in sub-slot 17. The 12.5 MBd fallback's debounce (a word every other frame)
  is Task 8/9's.
- **What `slow` leaves to its callers (Task 8's `Hub`):** latching the not-measured and clip flags until
  sub-slots 19 and 26 go out, keeping the latest reason per channel, counting rejected commands (sub-slot 22;
  `Ack::record` counts only accepted ones, mod 16), and saturating the phantom currents at 255 before they
  enter `phantom_100ua` (a byte).
- **The golden files**, both written by `tools/make_golden.py` from `tools/linkref.py`, the independent
  Python reading of §8 (every format-dependent function takes the version, no default):
  `golden/link-v1.2/` (`cases.json`, 394 cases; its `README.md` stands alone and gives every rule the
  cases pin, the debounce's included), which the Rust reproduces, published as `hub-link-golden-v1.2`,
  **provisional** until wl-sync agrees the cases (`docs/asks/wl-sync.md`, Asked item 6); and
  `golden/link-v1.1/` (314 cases), `hub-link-golden`, stable, **frozen byte for byte** (its SHA-256 is in
  `tests/test_golden.py`), held by the Python reference only. Kinds: `crc`, `tick`, `frame`, `stream`,
  `command`, `command_stream`, `slow`, and in v1.2 `debounce`; the Rust golden test fails on a kind it has
  no check for. The `stream` cases pin the receiver's resync rule, `resync_candidates` (diagnostic) and in
  v1.2 `unknown_inputs`; the board's `bad_frames` is per tick (§8.7) and is Task 8's to model in
  `SimBoard`.
- **A two-bit error can pass a command's check** (§8.7): the golden case
  `command_pd_thresh_819_2048_two_bits_flipped_passes` and `test_a_two_bit_error_can_pass_the_check` pin
  it, and `command_lever_thresh_16384_1638_two_bits_flipped_passes` the same for LEVER_THRESH. The guard is
  the board's read-back of sub-slots 11-12 and 24-25, bit 15 included (the golden
  `slow_threshold_819_set_by_command` shows why); Task 8's `SimBoard` models it (preflight F3).
- The checks, from the repository's root, in one chain before every commit (with rustup's `cargo` on
  `PATH`; `tests/test_crc.py` runs it too):
  `set -o pipefail; cargo test 2>&1 | grep "test result" && XHUB_REQUIRE_TOOLS=1 pytest -q 2>&1 | tail -5 && python3 tools/make_golden.py --check && wl-check .`
  The plan's Global Constraints add the target build once a target crate exists (Task 10).

## What is next
1. Task 8: link states, `Hub`, and the simulated session.
2. Tasks 9 to 17 in order, one at a time on `build-1`; the hardware tasks wait for boards the PI orders.
3. XH-001: register the package in wl-orchestrator once the GitHub repository exists.

## Open with the PI
Nothing waits on him now. With wl-sync: the fallback's alternate-frame layout is recorded in v1.2, and
keeping it or dropping it waits on test L1 (XH-008); the v1.2 golden set and the readings it pins (byte 2
judged layout first, `unknown_inputs` per frame, the debounce's rules) are asked of wl-sync in
`docs/asks/wl-sync.md`, Asked item 6, and the set stays provisional until it answers. At the merge ask,
tell him the design's §8 gained §8.7, the details agreed with wl-sync (the CRC named in full as
CRC-16/IBM-3740), and that the hub now speaks v1.2. The design now names it so throughout.
