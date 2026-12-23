# CHECKPOINT — wl-xhub

Rewritten in place at the end of every session; what moved is in `git log`.

## Where the build is (2026-12-23)
**The design and the build plan are approved (2026-12-19). The build is on branch `build-1`; Tasks 1
to 16, 5b, 15b, 15c, 15d, 15e, 15f, 15g, 15h, 15i and 15j of 24 are done, and Task 17's fab files; all three boards routed and DRC-clean (the hub on six layers, its power on fills), Task 16's firmware
built for the RP2354A but never run (no board exists). Nothing is ordered. The hub's case is chosen (Task 15h, on the PI's "Keep board, wider case" of 2026-12-21): Takachi AUPE66-36-16, a side-profile case, the 258 mm board on standoffs (case spec §5).** The link is format **v1.2** (design §8, agreed with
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
  Sample`, `input_clipped`), `R` (**3**, chosen in Task 12 from the ADC's timing, preflight F2d), `group_delay_100ns(r)`
  for sub-slot 5 and `delay_100ns`. The taps are `fir_coeffs.rs`, written by `tools/design_fir.py` (scipy
  `firls`, Q15 rounded, centre tap set so they sum to 32768, shortest design meeting ±0.05 dB and 66 dB, inside
  §6's ±0.1 dB and 60 dB); its header records the command, which `tests/test_fir_design.py` reruns. **Since
  Task 14 the taps equalize the mic chain as simulated** (`--analog hardware/spice/mic_analog.csv`, Call 15):
  with it, R = 2: 45 taps, +0.007/−0.021 dB, 67.43 dB down, 220.0 µs; R = 3: 69 taps, +0.008/−0.024 dB,
  66.74 dB, 226.7 µs; R = 4: 97 taps, +0.005/−0.012 dB, 67.07 dB, 240.0 µs. `firmware/core/tests/fir.rs`
  judges its passband tones on the FIR times that response, fed at the level the chain hands the ADC.
- **(Task 7) `core::battery`, the two NP-F bays (design §9; Calls 6 and 10):** `Battery::new(&ChargeTable)`
  (panics on a table `ChargeTable::is_valid` refuses, so the hub will not start on a table it would misread) and
  `update(bay_mv: [Option<u16>; 2], supplying, usb) -> BatteryReport { bay_mv, charge_pct, bits }`, sub-slots 6-9.
  Below 2.0 V or no reading: absent, 0 mV, charge `0xFF`, no bits, flags forgotten (a reseated pack is judged
  afresh). Measured table: charge interpolated, rounded half up, clamped to the end points; "low" sets at 15.0 %,
  "critical" at 5.0 % (judged in 0.1 %), each clears 2 points past (17.0 %, 7.0 %). `PROVISIONAL` (in force until
  P2, Task 21): charge always `0xFF`; "critical" 6.60 V, "low" 7.00 V, clearing 50 mV above. **Those two voltages
  are UNVERIFIED placeholders** (XH-010). Bits: `bay_bit(bay, PRESENT|SUPPLYING|LOW|CRITICAL)`, `USB` = bit 8.
  numpy 2.3.5 and scipy 1.16.3 are now pinned (`pyproject.toml`, `ci.yml`, `wl.yaml`).
- **(Task 8) the hub's link states, `Hub`, and the simulated session.** `core::link_state` (`no_std`):
  `Link` (Starting → Up after 3 consistent ticks, frames from the 4th; Down after 5.5 frame periods, 110 µs,
  without a tick, preflight F4c; idle `0x55` every 100 µs while not Up; lost ticks counted from the elapsed
  periods; a `frame_lo` the periods do not predict, or a doubled tick, is a break, counted once and not framed;
  the rules are pinned in design §8.7's hub-side paragraph) and `Watch`, core 1's check on core 0 (preflight
  F5b: 5 ticks after a run's first 3 with no frame queued → idle bytes every 100 µs and stop feeding the
  watchdog). `core::hub::Hub` (`no_std`, no allocation): `on_tick(now, tick, samples, clip_in, booth, hk, out)`
  and `on_timer(now)`; a command judged at one tick takes effect at the next; a break, a Down or lost ticks
  discard a command in progress; PD thresholds start at 819 and the lever at the unit block's values, both
  flagged default, kept across Down and lost with a new `Hub`; rejected commands counted (sub-slot 22); flags
  and reasons latched until their sub-slot goes out; Shook through `ShookCal::apply` before `to_wire`;
  USB from `BatteryReport.bits` bit 8 only; layout `00` only (XH-011). `UnitBlock` gained the booth lockout
  (bytes 16-17) and the lever's default threshold and hysteresis (18-21), raw, 0 meaning the default, still
  layout version 1; `tools/unit_block.py` writes them (`--lockout`, `--lever-threshold`, `--lever-hysteresis`).
  **`firmware/sim` (`xhub-sim`, host only):** `SimBoard` (§8.3's hold-one-frame-then-sentinel, `0x8000` and the
  −4.75 V clamp, bad frames per tick by reason, `unknown_inputs`, the 0.5 ms no-edge rule, both fallback
  layouts, and the read-back of 11-12, 13 and 24-25, bit 15 included, resending until the setting sent is in
  force, preflight F3b), `Rig` (a `Hub`, a `Watch` and a `SimBoard` on one simulated line), and `run_session`.
  The whole-session test runs 10⁶ frames with tick drops, doubles and bit flips at 1e-3 each, three gaps, sensor
  absences, mic bursts, 1000 PD_THRESH and 100 LEVER_THRESH and a booth script: no output the board showed was
  a plausible wrong value (7.7 s in a debug build on the build machine; the sim proves logic, not the RP2350's
  speed). An independent `DebounceModel` checks the hub's digital word.
- **(Task 9) `firmware/pio` (`xhub-pio`, `no_std`, with `pio` 0.4): the hub's PIO programs**, each a `.pio`
  file assembled at compile time by `pio_file!`, so the firmware loads the words the tests run. `tick_rx`
  (14 words): waits for light, then for the start edge; confirms the start bit at its middle (a glitch under
  half a bit samples nothing); raises CONVST and IRQ 0 `CONVST_DELAY_CYCLES` = 4 cycles after it first sees
  the edge (plus the pin's 2-cycle synchronizer), high `CONVST_HIGH_CYCLES` = 4; samples the 8 bits at their
  middles; pushes the byte, bit 8 set (`FRAMING_ERROR`) if the stop bit is dark, then waits for light; resyncs
  on every start bit; `push noblock`, so a full FIFO loses a byte, never a CONVST. `sample_timer` (9 words,
  divider 1 at either rate, preflight F6c): on IRQ 0, R − 1 more CONVSTs 3000 / R system cycles apart, from the
  two words `sample_timer_config(R)` the firmware writes once. `link_tx` (4 words): 8N1, LSB first, light = 1,
  lit while its FIFO is empty, 60 cycles a byte back to back. `CYCLES_PER_BIT` = 6, `pio_divider(baud)`
  (25 MBd → 1, 12.5 MBd → 2) and `LINK_DIVIDER`. The binary `pio_words` prints the programs as JSON, and
  `--config` the constants. **The interpreter:** `tests/piosim.py` is wl-sync's at `74fe837b`, unchanged below
  a header (declared under `tools:`, `forked_from`); `tests/pio_block.py` imports it and models what these
  programs use (several machines, IRQ flags, delays, optional side-set, WAIT, PULL, SET, OUT, integer
  dividers, the synchronizers), each from the RP2350 data sheet's PIO chapter by page, and raises
  `Unmodelled` for the rest. `tests/test_pio.py` runs every byte at six phases and at clock offsets up to
  ±165 ppm (the hub's ±100 and the board's ±65, design §7), the CONVST delay over 1000 bytes, glitches,
  framing errors, R = 2, 3, 4 spacing (1500, 1000, 750), the transmitter's waveform, a 27-byte frame in 1620
  cycles and the fallback at divider 2 (a 25-byte frame in 3000 system cycles). Two facts the interpreter
  cannot settle: the flag's one-cycle latency between machines (XH-012) and the ADC's CONVST timing (XH-013).
- **(Task 16) `adc`**, the fourth hub program (`firmware/pio/adc.pio`, 14 words, side-set CS and SCLK on
  every instruction): per conversion a record of five words, GPIO 7-21 as BUSY rises (the booth's four
  pins, read at the sample instant), then the previous conversion's eight results on DOUTA and DOUTB
  (`xhub_pio::adc_split`). `tests/ads8588s.py` models the ADS8588S's timing for the interpreter; the
  readout meets SBAS642A's minimums at both tCONV corners and its R reads end inside the frame
  (`docs/hardware/parts.md`, "The readout as built").
- **(Task 10) the bench stand-in, a Pico 2 playing wl-sync's board (design §13 stage 2).** Built for
  `thumbv8m.main-none-eabihf`, **never run: no hardware was touched.** Three PIO programs in
  `firmware/standin/`, assembled by `xhub_pio::standin`: `tick_tx` (11 words) sends a tick every 3000 system
  cycles from the Pico's crystal at divider 1 or 2, `pull noblock`, so an empty FIFO sends `0x00` and is
  counted, and pushes each word back one cycle before its start bit, so the ticks are counted exactly
  (`tick_start_cycle`); `frame_rx` (13 words) reads 8N1 with a **59-cycle loop**: the 10,000-frame test at
  −100 ppm caught a 60-cycle copy of `tick_rx` falling a byte behind back-to-back bytes (told to wl-sync in
  `docs/asks/wl-sync.md`); `edge_stamp` (21 words) runs as a pair per line, A looking on odd cycles and B on
  even ones, so each change is stamped to the cycle it reached the pin (look − 2, the synchronizer). The
  interpreter gained IN from Y and `pull noblock` (data sheet §11.4.4, §11.4.7.2); the tests are
  `tests/test_standin_pio.py` (a second clock domain by redrawing a trace at ±100 ppm; the hub's `link_tx`
  feeding `frame_rx` for 10,000 v1.2 frames; the hub's `tick_rx` reading `tick_tx`). **The records**
  (`xhub_link::record`; `tools/standin.py` writes the same from the table, independently): sync `0x5A`, kind,
  length, payload, CRC-16; FRAME (tick cycle, the frame's bytes), BAD_FRAME (why, as `FrameError`, or a dark
  stop bit), EDGE (line, level, cycle), COMMAND (the tick that carried it), LOST (records, underruns, FIFO
  overflows), and SEND from the PC; `RecordReceiver` resyncs as `FrameReceiver` does.
  `tests/fixtures/standin-records.json` (40 cases) is written by `tools/standin.py fixture --write` and read by
  both; `tests/test_record.py` also checks 2,000 random records through `firmware/link/examples/record.rs`.
  **`firmware/standin`** (`xhub-standin`): its `no_std` library (`Ring`, `Ticks`, `EdgeMerge`, `Standin`)
  is everything between the FIFOs and the USB and is tested on the host (`tests/standin.rs`), so it joined
  `default-members` (plan Call 1 named only four host crates; its binary is an empty program on the host and
  its target crates build for the target only). `src/main.rs`: PIO0 `tick_tx` (GP2) and `frame_rx` (GP3),
  PIO1 two `edge_stamp` pairs (GP4 PD1, GP5 PD2), all six enabled in one CTRL write; core 1 serves the FIFOs,
  core 0 the USB serial port. `tools/standin.py`: `open_standin(port)`, `Standin.frames()`, `.edges()`,
  `.send(command)`, `.record(path, seconds)`, `read_recording(path)` (with `complete`), and a CLI. New target
  crates: rp235x-hal 0.4 (with pio 0.3, so `main.rs` converts xhub-pio's 0.4 programs), cortex-m, cortex-m-rt,
  usb-device, usbd-serial; rp-hal's `memory.x` copied, one line changed (`docs/dependencies.md`).
  Its loop speed is unmeasured (XH-015); its VID:PID is a test pair (XH-016). Task 12's adapter uses
  GP2-GP5; GP4 and GP5 are inverted at the pad, since the HFBR-2412TZ pulls low while lit.
- **(Task 11) the bench tools, and the stand-in's capture subset.** Full Speed USB cannot carry a FRAME record
  of every frame (about 2.0 MB/s, ARITH), so by the ruling on XH-014 a test names a **capture subset**
  (`tools/standin.py` `SUBSETS`: the channels and words it reads) and the stand-in sends only those, as
  **SAMPLES** records (kind `0x06`: tick cycle, byte 1, the subset, a count, then per frame the named channels
  and words, up to 242 bytes, so 60 frames of the two mics) of consecutive frames; the PC sets it with a
  **CAPTURE** record (`0x82`). `RECORD_MAX` grew from 54 to 260. A frame lacking a named part, a gap, a bad
  frame, a new capture or two quiet periods closes the batch, and such a frame goes whole. Consecutive frames
  step byte 1 by `next_seq` (counter and `frame_lo` together). By ARITH each subset fits Full Speed bulk
  (taken as 1,216,000 B/s, UNVERIFIED, XH-017) at half or less: mics 215,000 B/s (17.7 %), PD and lever
  322,500 (26.5 %), counter only 3,529 (0.3 %); `tests/standin.rs` drains a second of frames at that rate:
  whole frames lose over 10,000, every subset none. **Any LOST record refuses a run.** `tools/bench.py`
  (reading a recording into frame rows, CSVs, rms, nearest-rank percentiles, A-weighting by IEC 61672-1's
  equations (UNVERIFIED against the standard's text), the record writer naming inputs by name and SHA-256) and
  16 scripts, one per test of §13 and the Speeds table, each `--out` a record ending in `**Result: PASS**`,
  `FAIL`, `REFUSED` or `MEASURED` (exit 0, 1, 2, 0). `firmware/standin/examples/sim_recording.rs` runs the real
  `Hub`, `SimBoard` and stand-in library over a scripted session (inputs, commands, faults, edges, a USB drain,
  the board's outputs as CSV) to make each test's recording with a known answer. B3's input from wl-xpreproc
  is a form we defined (XH-018); A4's PD threshold scale is Task 12's, nominal; every minimum length not in
  §13 is the builder's call, marked UNVERIFIED in its script.
- **(Task 12) schematic I: the hub's power, MCU, ADC, link, edge transmitters and panel, and the stand-in's
  adapter**, generated by `hardware/gen/gen_hub.py` (never edited by hand; `--check` says whether the 16
  files are current) into `hardware/hub/` (root and six sheets: power, mcu, adc, link, edges, panel) and
  `hardware/standin/`, with the parts KiCad lacks in `hardware/lib/` (`hub_lib.py`). Connectivity is by
  global label, as wl-sync's copied `kicad_sch.py` writes it (four files copied unchanged at `a49ee29a`,
  `wl.yaml` `tools:`; `tests/test_hardware_docs.py` holds their bodies to wl-sync's). Every part, its data
  sheet and the rows used, with pages, are in `docs/hardware/parts.md`, with the ARITH: **R = 3** (tCYC 5
  µs and 2.77 µs of acquisition in 6.667 µs; all eight channels read on DOUTA and DOUTB during the next
  conversion, about 3.45 µs in a 3.65 µs window); CONVST's 26.67 ns against 25 ns (XH-013 closed, the
  scope check is XH-029); the threshold DAC's scale, 5.000 V / 4096 at the TIA nominal (XH-019 closed);
  the edge LEDs at 63.6-85.5 mA, received at −22.3 dBm least against −24.0 (coupler assumed, XH-026); and
  the A1 budget (`tools/a1_noise_budget.py`; XH-003 closed). ERC warnings are KiCad's library tables,
  absent from the command line, and seven on the ADC's data pins tied low as its data sheet asks. `tests/test_schematic.py` (8 tests, each hand-broken once) asks kicad-cli for the ERC and
  the netlist and holds them to `pinmap.toml` and to parts.md's pin tables. CI installs KiCad 10.0.5
  (XH-027). Not chosen yet: the NP-F holder, the passives' and connectors' own data sheets (XH-022,
  XH-023; part numbers since Task 15g); the converters run unsynchronized (XH-024).
- **(Task 13) schematic II: the front ends and the ambient sensor's board.** Four more hub sheets
  (`mics`, `analog`, `booth`, `ambient`) and a third project, `hardware/amb/` (OPT4001, PCA9615, its own
  3.3 V), from the same generator; parts, quotes and ARITH in `docs/hardware/parts.md`, "Front ends".
  Mics: XLR, P12 at 680 Ω a leg (UNVERIFIED, the standard unread, XH-004), an INA181 phantom sense each
  on GPIO28/29, THAT 1512 at 33.83 with its maker's phantom protection, a 49.9 kHz Sallen-Key into the
  ADC. Shook: 1 MΩ, follower, 1.06 kHz. **Joystick and lever: no filter of their own; the ADC's is their
  anti-alias (19.9 µs), so wl-sync drops its 20 µs term (XH-021, told).** Photodiodes: TIA 180 kΩ ‖ 10
  pF, 22.9 kHz Q 0.91 Sallen-Key, −0.56 dB at the NI at 10 kHz at the worst corners against the PI's 1
  dB (XH-032 for the ADC's unbounded cutoff). Booth: TPS2553 at 130 mA (enabled by +3V3), three
  protected inputs (GPIO18-20), fault on GPIO21; the ambient cable's own switch, fault on GPIO22.
  `tools/frontend_response.py` computes every path from the drawn values. **The A1 budget: 2.78 µV worst
  case against 2.8, 2.34 µV typical.** ERC: 0 errors on all three projects. `tests/test_schematic.py`
  now 19 tests (the 11 new ones each hand-broken), `tests/test_hardware_docs.py` 5. Parts unread:
  XH-031.
- **(Task 14) the analog chains and the pack swap in ngspice (SIMULATION).** `hardware/spice/`:
  `gen_benches.py` writes eight benches from KiCad's netlist (`netlist.py`; `--check`), each a region of
  the schematic from the nets it names out to the rails, every part on a model or the generator stops;
  `run.py` runs one in a temporary folder and refuses any ngspice error; `models.py` fetches the makers'
  models at test time, held to SHA-256 (OPA2197, THAT 1512, TLV3502, TPS7A4901, TPS7A3001: none may be
  redistributed, none committed); `standins.lib` holds our labeled stand-ins (the ADS8588S's input and
  16 kHz filter, the converters averaged, LM74700, IRLML0030, diodes, ESD2CAN24, INA181's inputs).
  `tests/test_spice.py` (11 tests, each hand-broken): mic with the FIR −0.058/+0.012 dB 20 Hz-20 kHz,
  71.4 dB down at 130 kHz (R = 2 would give 50.6 at 80 kHz, short of 60); phantom 10.367 V at 4.8 mA,
  12.047 open (P12 limits UNVERIFIED, XH-004); Shook gain 0.9999998, open input 17 µV; joystick and
  lever 19.98 µs against 20 (no margin, XH-021); PD one rise and one fall on a 1 ms ramp with 202.9 µV of
  noise against the TIA's own 142.9; the pack pulled at 5.96 W of most-case load, the other at 7.2 V and
  6.6 V, each cable's fuse and resistor in place: bus 6.609/5.943 V, buck EN 1.122/1.009 V against 0.93 (Task 15j's divider), no rail moves 1 %. The mic chain is two
  benches cut at the THAT's output, as ngspice-47 will not solve THAT's and TI's models together
  (XH-036). Figures: `docs/hardware/parts.md`, "Simulation". New: ngspice (`wl.yaml`, `ci.yml`,
  `docs/dependencies.md`; XH-033, XH-034); XH-009 closed; XH-035 the swap's builder figures.
- **(Task 15) the boards' layout.** `hardware/gen/gen_pcb.py` places all three from KiCad's netlist
  (a raster placer round fixed parts: the panel connectors packed on the front edge, mating faces on
  its line; the star point NT301 at the ADC's corner on the AGND/GND split, the case bond NT302 and
  stud H301 beside it; the switchers at the rear right; the LED, USB, bays' connector and expansion
  header on the rear edge); `hardware/gen/route_pcb.py` routes with KiCadRoutingTools at `3235ba66`
  (MIT; `wl.yaml`, XH-038), no rule relaxed, no via in a pad, and refills the zones;
  `hardware/gen/board_rules.py` writes each board's `.kicad_pro` and `.kicad_dru` (via `gen_hub.py`):
  a canary rule naming the file in every DRC report, 0.15 mm clearance, class widths held by DRC with
  necks only inside three fine-pitch parts' courtyards. **The ambient sensor's board and the stand-in's
  adapter are routed and DRC-clean with their own rules**; the hub since Task 15d (below). The bays are wired to one 4-pin connector, J101 (XH-022).
  `tests/test_layout.py` (22 cases, each hand-broken): DRC clean with the board's own rules (refilled,
  with schematic parity), the board is the schematic (wl-shook's `board_schematic_diff.py`, copied),
  parts where the generator put them, routed from the current placement by the pinned router, every
  panel connector on the front edge, the grounds meeting once, no front LED, the switchers away from
  the mics, one bay connector, no via in a pad. Figures: `docs/hardware/parts.md`, "The boards". Open: XH-039 to
  XH-041 (connector drawings, the BNC shells on a metal panel, the stack-up; the BOM's net ties left it in Task 15g).
- **(Task 15b) the hub on power fills**, on four layers (Task 15c's six replace them below) (the PI's ruling of 2026-12-19, superseding "by hand";
  `docs/decisions.md`). `gen_pcb.py` draws In1.Cu as the solid split ground plane (the split now just
  right of the booth header), the supplies as fills (In2.Cu +12V_A, +5V_A, +3V3; B.Cu -12V_A), F.Cu
  fills and fingers at the TPS62913's, TPS65131's and RP2354A's narrow power pins with 0.2 mm spokes
  (`board_rules.SPOKED`), and the analog area as a rule area that DRC closes to digital nets
  (`board_rules.py`'s ANALOG and ASUPPLY classes). `route_pcb.py --freerouting JAR --try FILE` runs
  Freerouting 2.6.0 as a trial. **No router run was DRC-clean**: KiCadRoutingTools 13 open and 16
  narrow tracks (r2), 27 and 5 (r3); Freerouting 44 open (f1); so the hub keeps its expected failures
  and its committed board stayed the placement. New tests: the ANALOG
  class is the analog nets, (a) each analog supply one fill and no digital supply's fill over the
  analog side, (b) no analog trace off its plane, (c) the analog area holds the analog parts and no
  digital pad, and no digital track or via in it, (d) the grounds meet once, In1 only; (b) and (c)'s
  copper half were expected failures on the unrouted hub until Task 15c, each check hand-broken (on trial r3 for the
  copper ones). The EMC check (kicad-happy) on r3: XH-050 to XH-053. LTspice 26.0.2 against ngspice-47
  on the mic and photodiode benches, `tools/ltspice_crosscheck.py` (by hand, not CI): equal to 1.1e-5 dB
  (`docs/hardware/parts.md`). wl-sync's ruling 182 is in design §13 L4 and XH-021.
- **(Task 15c) the hub on six layers, re-placed** (the PI's ruling of 2026-12-19, "Go straight to 6
  layers"; `docs/decisions.md`). PCBWay's six-layer 1.6 mm build (its pages read 2026-12-20, figures in
  `board_rules.py` and `docs/hardware/parts.md`): F.Cu / In1.Cu AGND|GND / In2.Cu signals (digital;
  -12V_A's fill over the analog area, a +3V3 island under the ADC's corner) / In3.Cu supply fills /
  In4.Cu AGND|GND / B.Cu. DRC rules keep the analog classes off In2.Cu and the ADC's digital lines and
  +3V3 off the split but within 6 mm of NT301 (SPLIT_FRONT/SPLIT_REAR). `gen_pcb.hub_plan` re-places it
  (ADC, star point, MCU at (190, 70) turned 270, LDOs, J601, SW601 and D601 moved; outline and front
  connectors as before), ESD parts at their connectors' pins, each decoupling capacitor at its IC's
  supply pin; `hardware/gen/fanout.py` lays locked copper before the router: a via at every plane pad,
  the RP2354A's supplies inside its pin ring, the USB pair whole on F.Cu matched within 0.1 mm (91 ohm
  differential, ARITH, `tools/usb_impedance.py`), the boost's and LDOs' power pins, the booth header's
  escapes. `hardware/gen/fab_layers.py` plots six-layer Gerbers and drills through the pinned
  `export_fab.py`. Ten router trials (KiCadRoutingTools, one at a time): **the best, trial 9, had no DRC
  error and one connection open** (BUTTON_N at the RP2354A's pin 29). New tests: the
  six-layer build, decoupling at its pins, ESD at its connector, the ADC's lines across at the star
  point, the USB pair on one layer and matched, six-layer Gerbers, the USB impedance quoted in parts.md;
  (b), (c)'s copper half and no-via-in-a-pad now hold on the hub too. Each hand-broken. EMC (kicad-happy,
  trial 9): XH-052 and XH-053 closed, XH-050 and XH-051 narrowed to U401/U402/U503/U504 and J1001's
  ESD parts; new XH-054 to XH-056.
- **(Task 15d) the hub routed.** `fanout.py` now lays the RP2354A's whole fan-out (a stub from every
  pin with a net, a via for each signal leaving the MCU's sheet or whose far pads lie outside its
  pin's wedge; pin 30, +3V3, is left to the router), the core regulator's switching node whole from
  pin 48 to L201, the ADC's bus to the MCU fanned to a via a pin, and NT301's pads' plane vias (the
  net tie's pseudo-pad is now its bridge only). `hub_plan` places L201 at pin 48, C220 (the USB ESD
  part's VBUS 100 nF, new in the schematic, ST's figure) at its pin, the fiber LEDs' resistor, FET and
  own 100 nF (C505, C506, new) beside them, J1001's ESD parts within 11.5 mm. A rule area over the
  split's gap keeps the ANALOG class off it ("analog off the split"). Nine router trials, one at a time
  (7, 5, 4, 0, 1, 6, 0, 2, 0 open; trial 4 stood a via in NT301's pad, trial 7 ran JOYY_BUF_IN along
  the gap). **The committed hub is the router's run from the committed generator: DRC with its own
  rules shows no error and no open connection, schematic parity, no via in a pad, class widths held,
  (a) to (d) pass**; its expected failures are gone and `route_pcb.py` writes it. XH-037 and XH-051
  closed; XH-050 narrowed (U503/U504's drive loop 14 mm, C106's via); new XH-057 (11 fan-out vias and 4
  stubs the router did not use, DRC warnings). New tests: the fan-out, the ADC's bus vias, the
  switching node, NT301's plane vias, the local capacitors, J1001's ESD; each hand-broken.
- **(Task 15e) the hardware review's fixes, the hub re-routed.** Every Important of the
  independent hardware review of the main board (I-1 to I-7) fixed through the generators:
  DB0-DB6 on AGND; the ADC's reference and regulator capacitors at their pins with no via, 1 uF at each AVDD/DVDD pin; the TIA U803
  between its BNCs, each summing junction on F.Cu inside an AGND guard; each phantom sense on the
  analog side in its mic's front third; every net crossing the split within 6 mm of NT301 (a
  keep-out elsewhere, J901's pinout re-ordered), the analog LDOs on AGND on the analog side; three
  22 uF at U103 (derating UNVERIFIED, XH-058); C115 at U104's INN pins, C125/C126 at D102. Minors:
  fiducials, test points, the crystal and core regulator per their data sheets, DFLS140-7 diodes,
  an MPN on every passive, one stack-up figure (1.55 mm), panel rails, the BNC/XLR drawings checked,
  and the unused fan-out pruned (XH-057 and XH-055 closed); M-3, M-8, M-12, M-14, M-15 deferred
  (XH-061, XH-054, XH-059, XH-060, XH-062). `route_pcb.py` routes the supplies, then the other
  star-point nets, alone and locked before the rest, prunes narrow taps and dangling copper. Twelve
  trials, the last clean; **the committed hub: DRC no error, no open connection, parity, every
  layout check passing.** EMC 87 findings (15d: 92); new XH-063 (C101 7.5 mm from U101's VCAP).
- **(Task 15f) the second hardware review's fixes, the hub re-routed.** The Blocker and every
  Important fixed through the generators: L102/L103 on TDK's B82462G4 land (and L101, L201 on their
  makers'), the TPS65131's stage laid out again round them; nine vias in the RP2354A's exposed pad
  and six in each TPS7A49/TPS7A30's (their footprints', XH-054 closed); the core regulator as
  Raspberry Pi's reference (`fanout.core_regulator`); each analog LDO's 10 uF input and output at
  pins 8 and 1, F.Cu, no via; the booth on a Switchcraft EN3P9F26X panel receptacle (600 cycles,
  bayonet) on a harness to J901 (now a vertical GH) behind a 28 x 13 mm room, the board 258 mm wide
  and the case spec's cut-outs; the BNC's shoulder confirmed at the edge on the 75 ohm sibling's
  drawing only (-50 UNVERIFIED, XH-031); the inverter's loop closed on F.Cu; C303/C304 0402s at
  their pins, C305 at AVDD pin 48; the comparator nodes 27 and 19 mm (87, 70). Minors: C109, C101/C103
  (XH-063 closed), 1 ohm damping at each AFBR supply inductor; the rest filed (XH-064 to XH-069, and
  in XH-059, XH-061, XH-031). `route_pcb.prune_dangling` now bridges a via the router ran past on one
  layer. Six trials (13, 3, 3, 1, 0, 0 open); **the committed hub: DRC no error, no open connection,
  parity, no dangling copper, every layout check passing;** the stand-in re-routed (its schematic
  changed). EMC 89 findings (15e: 87; the new ones listed in `docs/hardware/parts.md`). Report:
  `.superpowers/sdd/2026-12-19-wl-xhub/task-15f-report.md` (ignored).
- **(Task 15g) the third hardware review's fixes ("Do not order").** BL-1: every fitted part of the
  hub and the ambient board has one orderable part number, a Manufacturer field and notes in a Note
  field; test pads, net ties and the case stud are out of the BOM (`hub_common.MAKERS`, `MPN_FORM`,
  `NOT_BOUGHT`; `test_bom_is_turnkey_ready` on kicad-cli's BOM). New parts: the P12 feed resistors
  Susumu RG3216P-6800-B-T5 (1206, 0.1 %, 1/4 W), CG Panasonic ECE-A1AN471U (470 uF 10 V bipolar,
  10 x 16 mm), connector and switch part numbers (parts.md). IM-1: no stock tube extrusion takes the
  258 mm board; open with the PI (case spec §5, §8). Minors fixed on the board: DVDD's and AVDD pin 1's
  1 uF at their pins on F.Cu (0.80 and 0.52 mm, DVDD's 19.2 mm of track before), U109's and U1001's
  capacitors within 2 mm, the AFBR supplies' second 10 uF, U104's paste windows off its vias (a
  footprint of our own), spacing rules for the raw +-14 V, the TIA outputs and the two mic channels
  (0.5 mm); documented: M-15 cut-outs, M-16 harness parts, M-18 accepted, M-20 kept; deferred:
  XH-075 to XH-082 (M-3, M-2's pins 37/38, M-6, M-10, M-16's drawing, M-14, M-19, M-7) and M-5 in
  XH-061, M-17 in XH-059, XH-066, XH-069, XH-060. XH-028 and XH-042 closed. Four trials (3, 1, 1
  open, then a pre-routed join); **the committed hub: DRC no error, no open connection, parity,
  every layout check passing;** the ambient and stand-in boards re-routed (their fields changed).
  Report: `.superpowers/sdd/2026-12-19-wl-xhub/task-15g-report.md` (ignored).
- **(Task 15h) the case, the feed resistors, the BNC.** The case: Takachi AUPE66-36-16 (inside 353 x 59
  x 146 mm, its drawing read 2026-12-21; case spec §5 rewritten, §8's ask to wl-xeyes names it); the
  board on four standoffs, H301 the one plated and metal, three new unplated M3 holes H1-H3
  (`gen_pcb.MOUNTS`, `test_mounting_holes_fit_the_case`); no side-edge strip needed (47.5 mm to the
  side frames). The P12 feed: each leg two Susumu HRG3216P-3400-B-T1 (340 ohm, 0.1 %, 1 W) in series,
  R727-R730 new, since the -15 V fault (1.04 W a leg, sustained: +12V_PH is always on) exceeded the
  1/4 W RG3216P's 5 s overload rating (parts.md). The BNC B6252HB-NPP3G-50: not at DigiKey, other
  distributors unreadable, Amphenol RF 31-5431 named as the drawn equivalent on the same land
  (parts.md). XH-083 to XH-085 filed. Routed again: CASE's and PD1_CMP's split crossings are
  pre-laid, and `route_pcb._trim_stub` cuts a pre-laid track's loose end; DRC no error, no open
  connection, parity. Report: `.superpowers/sdd/2026-12-19-wl-xhub/task-15h-report.md` (ignored).
- **(Task 15i) the fourth hardware review's fixes.** B-1: the XLR's axis is 12.5 mm above the board, not
  3.6 (its pins' length), so the board stands on **17 mm standoffs** (Würth 970170365 nylon, 970170321
  steel), the XLRs 2.1 mm under the case opening's edge (ARITH); every front connector's height comes from
  `hardware/gen/case_fit.py`, held to the drawings by `tests/test_case.py`; the panel's rear face is 3.5
  mm behind the case's outer front and the rear gap 38 mm (case spec §5; confirm on the received case,
  XH-084). I-1: the mics' four coupling capacitors are bipolar (Würth 865250543005, 22 uF 35 V), and a
  DFLS140 a mic (D715, D716) clamps the feed's node to AGND for the same fault with the hub off. I-2: the
  firmware waits 100 ms for the ADC's supply, then resets and checks it until two tries in a row pass, ten
  at the most (`selfcheck::start`). I-3: a 3 A fuse and 0.39 ohm in each bay's + lead (case spec §7), the
  pack-swap simulation with them. Minors: a 100 nF at U1002's pin 10 (C1005) and at U701's pin 6 (C718
  moved), a test pad on MCU_RUN (TP202), 4.5 mm round H301 for CASE alone (`board_rules.CASE_STUD`), the
  BNC's order notes (parts.md); m-2 filed (XH-087). XH-080 closed: the order's assembly drawing,
  `hardware/hub/fab/hub-assembly.pdf`, by `hardware/gen/assembly_drawing.py`. Routed once: DRC no error,
  no open connection, parity. Report: `.superpowers/sdd/2026-12-19-wl-xhub/task-15i-report.md` (ignored).
- **(Task 15j) the fifth hardware review's fixes, one re-route, and the files for PCBWay.** I-1: a coupling
  check, `hardware/gen/coupling.py` (`tests/test_coupling.py`): the noisy nets, the sensitive nets, 0.5 mm of
  spacing and each group's allowed length stand in `board_rules.py` alone, which writes the same spacing into
  the board's DRC rules, so the router holds it too; it found 16 pairs on the board review 5 read, none now.
  100 pF at each comparator input (C507, C508; 0.7 µs, CALC). m-1: the feeds' clamps stay DFLS140 (the DFLS130L's leakage
  would read as phantom current). m-2, m-3: D103 (+12V_PH to +14V), D104 (-14V to -12V_A), D105 (a 12 V TVS on
  -12V_A), with `mic_fault.cir`. m-4: the undervoltage lockout off at 5.30 V and on at 7.14 V at the bus (ARITH;
  R107, R108, R122 to the buck's PG; parts.md, "The rails"): a pack under about 7.1 V runs a hub but does not
  start one. I-3: a notch over each XLR hole for its PUSH tab (case spec §6), and the board goes into the
  case tilted. I-2: `hardware/gen/gen_fab.py` writes `hardware/{hub,amb,standin}/fab/` through the pinned
  `export_fab.py`, the BOM from the schematic's part numbers and `hardware/gen/parts_bought.csv`; two part numbers
  were wrong (parts.md, "What PCBWay buys"). Report:
  `.superpowers/sdd/2026-12-19-wl-xhub/task-15j-report.md` (ignored).
- **(Task 16) the hub's firmware, `firmware/hub` (`xhub-fw`).** Built for `thumbv8m.main-none-eabihf`,
  **never run.** `build.rs` takes every pin from `hardware/hub/pinmap.toml` (a missing net, the booth's
  four included, or a pin a PIO program cannot read fails the build). The library (`no_std`, host-tested
  in `tests/hub_fw.rs`): `record` (a record's inputs, the booth's active-low pins), `ring` (a DMA ring's
  count), `front` (each tick's conversion, waited or chained; its records k − 1 to k + 1; channels 2-6 and
  the lever from the tick's own conversion, the booth from its own record, the mics' decimators over
  conversions k − 2 to k, stale until 69 unbroken; reason 4 when the record is late, `RECORD_WAIT_NS`
  12.174 µs ARITH), `selfcheck` (the ADC's reset and one-conversion check, 100 ms after start and until two in a row pass, ten tries, reason 5; `Hub` sends channel 8
  as reason 5 after it fails), `mailbox` (core 1 to core 0, lock-free) and `house` (bays, phantom,
  temperature, OPT4001, MCP4728). `src/main.rs`: PIO0 `tick_rx` + `sample_timer`, PIO1 `adc` + `link_tx`,
  DMA rings for records and ticks, a DMA transfer per frame; core 0 frames, core 1 housekeeps and feeds
  the watchdog through `Watch` (preflight F5b). The unit block is the flash's last 4 KiB sector
  (`UNIT_BLOCK_ADDR`). Open: XH-043 to XH-049 (association and core 0's time unmeasured, loading the unit
  block, the I²C drivers unrun, the supplying bay inferred, framing-error ticks, the status LED); XH-007
  says how the notices ship.
- **The golden files**, both written by `tools/make_golden.py` from `tools/linkref.py`, the independent
  Python reading of §8 (every format-dependent function takes the version, no default):
  `golden/link-v1.2/` (`cases.json`, 394 cases; its `README.md` stands alone and gives every rule the
  cases pin, the debounce's included), which the Rust reproduces, published as `hub-link-golden-v1.2`,
  stable: wl-sync confirmed the format on 2026-12-23 (394 of 394 cases at `ebb8856`, its own decoder; no board
  firmware yet; `docs/asks/wl-sync.md`, Asked item 6); and
  `golden/link-v1.1/` (314 cases), `hub-link-golden`, stable, **frozen byte for byte** (its SHA-256 is in
  `tests/test_golden.py`), held by the Python reference only. Kinds: `crc`, `tick`, `frame`, `stream`,
  `command`, `command_stream`, `slow`, and in v1.2 `debounce`; the Rust golden test fails on a kind it has
  no check for. The `stream` cases pin the receiver's resync rule, `resync_candidates` (diagnostic) and in
  v1.2 `unknown_inputs`; the board's `bad_frames` is per tick (§8.7) and `SimBoard` models it (Task 8).
- **A two-bit error can pass a command's check** (§8.7): the golden case
  `command_pd_thresh_819_2048_two_bits_flipped_passes` and `test_a_two_bit_error_can_pass_the_check` pin
  it, and `command_lever_thresh_16384_1638_two_bits_flipped_passes` the same for LEVER_THRESH. The guard is
  the board's read-back of sub-slots 11-12 and 24-25, bit 15 included (the golden
  `slow_threshold_819_set_by_command` shows why); `SimBoard` models it and the session tests it (preflight F3b).
- The checks, from the repository's root, in one chain before every commit (with rustup's `cargo` on
  `PATH`; `tests/test_crc.py` runs it too):
  `set -o pipefail; cargo test 2>&1 | grep "test result" && cargo build --release -p xhub-fw -p xhub-standin --target thumbv8m.main-none-eabihf 2>&1 | tail -2 && XHUB_REQUIRE_TOOLS=1 pytest -q 2>&1 | tail -5 && python3 tools/make_golden.py --check && wl-check . && python3 hardware/gen/gen_hub.py --check && python3 hardware/spice/gen_benches.py --check && python3 hardware/gen/gen_fab.py --check && python3 hardware/gen/coupling.py`
  CI runs the same target build. `cargo test` includes the hub firmware's host tests (`xhub-fw` is a
  default member).

## What is next
1. The rest of Task 17 on `build-1`: `docs/bring-up.md` and the whole-build review (the fab files are done; after any
   change of a board or a part, `python3 hardware/gen/gen_fab.py` and `assembly_drawing.py`); review 4 let XH-075 to XH-078, XH-081 to XH-083 and XH-085 stay open for the
   first order. The case's panel and cover are cut only after XH-084's figures are confirmed on the
   received case, and no pack goes into unit 1 without the fused cable (case spec §7); bring it up first
   on a current-limited supply. XH-050 and XH-064 to XH-068 if the PI wants them first. The hardware tasks wait for boards the PI
   orders, and Task 18 runs Task 16's firmware for the first time (XH-043 to XH-046 are its checks).
2. At the first push, read CI's ngspice version and whether TI's site serves its model fetches
   (XH-033, XH-034).
3. XH-001: register the package in wl-orchestrator once the GitHub repository exists.

## Open with the PI
**A pack under about 7.1 V (7.43 V at worst) will not start a stopped hub**, though it still carries a running one
(Task 15j): the price of never restarting on an empty pack. Tell him with the merge ask.
**Freerouting is GPL-3.0** (its repository's `LICENSE`, read 2026-12-20): asked with Task 15b's report whether it may route a committed board; until then it runs as a trial only (`docs/dependencies.md`). LTspice (closed) is used at his direction, by hand only.
ngspice's license was approved by the PI on 2026-12-19 ("Approve"; `docs/decisions.md`). **XH-020 is decided** (the PI,
2026-12-19): the mics stay on ±5 V and the FIR equalizes the ADC's filter per hub from A2 (Task 14 built
the design's taps from the simulated chain; each hub's own from A2 are still to do); the A1 budget with it is 2.78 µV of 2.8 on paper, bench A1/A2 to confirm before a second
board is ordered. With wl-sync: the fallback's alternate-frame layout is recorded in v1.2, and
keeping it or dropping it waits on test L1 (XH-008); the v1.2 golden set and the readings it pins (byte 2
judged layout first, `unknown_inputs` per frame, the debounce's rules) are asked of wl-sync in
`docs/asks/wl-sync.md`, Asked item 6; wl-sync confirmed the format against the set on 2026-12-23. At the merge ask,
tell him the joystick budget's hub terms (XH-021: about 73 µs of 100 by
wl-sync's earlier sum, once it drops the 20 µs anti-alias term Task 13 removed; told to it), and that the design's §8 gained §8.7, the details agreed with wl-sync (the CRC named in full as
CRC-16/IBM-3740), and that the hub now speaks v1.2. The design now names it so throughout.
