# What wl-xmultitap needs of wl-sync

wl-sync's breakout rev B board decodes the hub's link and relays its commands. The link format is the
design's §8 (format v1.3; v1.1 and v1.2 are frozen as their golden sets), its one source; this file lists work and
agreements, not format. Nothing
here changes wl-sync: it records what we need, for wl-sync's own planning. Each item is marked
**Agreed** (with its date), **Asked** (for wl-sync's answer) or **For information**.

Written 2026-12-19, at the build plan's Task 1 (`docs/superpowers/plans/2026-12-19-wl-xmultitap.md`; its
Calls are numbered there); format v1.2 added at Task 5b, the same day.

## The work (design §14)

1. Implement format v1.3 as §8 writes it in the board's firmware, including the CRC-16/IBM-3740
   check, the 8 ≤ `n_ch` ≤ 16 rule and the layout flag in byte 2 (bits 7..6 `00` both words, `10`
   slow word only, `11` digital word only; `01`, or bit 5 set, is a bad frame; any other `n_ch` is a
   bad frame too, counted and handled as a CRC failure, §8.3). The hub sends 9 channels, 27 bytes a
   frame; channel 8 is the lever's position (§5.6).
2. Relay `PD_THRESH`, `LEVER_THRESH` (opcode 3, §8.5) and `PING` from the CM5's I²C as command chunks
   in the tick byte, and expose the slow word and the link counters to the CM5.
3. The photodiode waveform-against-edge cross-check on the U78 taps: a clear step in a PD waveform
   above the threshold in force with no edge within 1 ms sets "edge line dead" for that photodiode
   in the board's status to the CM5 (§5.4).
4. Carry the joystick bound as a firmware TARGET: BNC step to the board's DAC settled ≤ 100 µs at
   the 99.9th percentile (§5.3).
5. Fit the 2 Versatile Link and 2 ST spare positions already agreed.
6. Build the reconstruction of §3 to the bandwidths given there.
7. **Read the digital word** (§8.8): bit 0 lever pressed, bit 1 button pressed, bits 8 and 9 their
   not-measured bits, which win over the state bits. A set reserved bit (2–7, 10–15) is ignored and
   counted in `unknown_inputs` (one per good frame), **never a bad frame**: that is what lets a later
   minor version add an input. Downstream as §8.8 records it: the lever's position to the task PC
   NI's AI6, the button's three-level signal to its AI9, both to the recording NI's J45 AI16 and
   AI17, and the lever-pressed, button and barcode edges logged by the board's MCU.
8. **Carry the lever position's bound** as a firmware TARGET, the joystick's (item 4).

## Agreed, 2026-12-19

Recorded here so the record and the requests stay apart. The design's §8.7 holds them in full.

- **The CRC is CRC-16/IBM-3740** (Call 3): polynomial 0x1021, initial value 0xFFFF, not reflected in
  or out, no final XOR; check value 0x29B1 over ASCII `123456789`. Sent little-endian; the receiver
  recomputes it over bytes 1 to the one before it and compares. ("CRC-16/CCITT", the name v1.1's §8.3 used,
  is an alias of CRC-16/KERMIT in the standard catalogue, a different CRC.)
- **The command check** (Call 4): (opcode + the 5-bit data value of every payload chunk) mod 32.
- **A command is judged on the idle chunk that closes its run** (Call 5) and takes effect at the next
  frame boundary; rejections, first match wins: opcode not 1 or 2 (in v1.2, not 1 to 3; in v1.3, not 1 to 4) → 2; wrong run length → 3; wrong
  check or a nonzero PD_THRESH pad bit → 1. **Any chunk with bit 5 clear is idle**, whatever its data
  bits.
- **The slow word, bit by bit, as the plan's Call 6 lists it** (§8.7's table). Sub-slot 22's high
  byte counts rejected commands of any reason.
- **The golden files:** `golden/link-v1.1/` in this repository (`cases.json`, hex strings and expected
  values, written by the plan's Task 2 from a Python reference made from §8 alone, never from the
  Rust). wl-sync copies them at a named commit; both firmwares reproduce them byte for byte. They
  change only with a new format version.
- **Format v1.2** (design §8, §8.8): channel 8 the lever's position, the digital word after the
  slow word, the layout flag for the 12.5 MBd fallback, `LEVER_THRESH` (opcode 3, 6 payload
  chunks, the defaults 16384 and 1638 sent as `23 30 20 20 21 33 26 2d`), sub-slot 0's format
  version `0x12`, and sub-slots 17 (the booth inputs' lockout, 0.1 ms), 24–25 (the lever's threshold
  and hysteresis in force, bit 15 of 24 = hub default) and 26–28 (channels 8–15's flags and
  reasons, as 19–21). `LEVER_THRESH` shares sub-slot 13's acknowledgement and accepted count.
- **The threshold read-back is the board's job.** The board compares sub-slots 11–12 with the
  PD_THRESH it last sent, **bit 15 (hub default) included**, watches the accepted-command count in
  sub-slot 13, and resends on a mismatch or a count that did not advance. The mod-32 check passes
  some two-bit errors (§8.7 gives one that sets 563 and 2080 for 819 and 2048), so this compare is
  the safeguard. Bit 15 is in it because a setting of exactly 819 equals the default's code. wl-xcon
  sends its setting at session open and on the default flag and runs no second compare. **v1.2:**
  the same for `LEVER_THRESH`: compare sub-slots 24–25 with the pair last sent, sub-slot 24's bit 15
  included, watch the same count, resend on a mismatch. A two-bit error passes its check too
  (`LEVER_THRESH{16384, 1638}` with bit 0 of its second and fifth chunks flipped sets 17408 and
  614; it is a golden case).

## Asked

1. **Unit ID `0xFFFF_FFFF`** (Call 9): sub-slots 2–3 read `0xFFFF_FFFF` when the hub has no valid unit
   block in flash (absent or failing its CRC); its Tilt input is then uncorrected and sub-slot 4
   reads `0xFFFF`. Please pass these through to the CM5 unchanged; wl-xcon shows "unit not set up".
2. **Charge `0xFF`** (Call 10): sub-slot 9 reads `0xFF` per bay (unknown) until the hub has a measured
   discharge table (test P2); low and critical come from a provisional voltage pair until then.
   Please pass it through; wl-xcon shows "unknown".
3. **Idle bytes** (Call 12): in Starting and Down (§8.6) the hub sends one `0x55` every 100 µs; in Up
   the line idles lit between frames, and the hub's transmitter makes no filler of its own. If ticks
   arrive but the hub has queued no frame for 5 frame periods, it sends idle bytes as in Down and its
   watchdog resets it. The board sees "idle and no frames", which §8.6 already calls link down.
4. **The sample instant** (Call 13): the hub raises CONVST at least 3 PIO cycles after the tick's start
   edge, once the start bit is confirmed at its middle, so a glitch shorter than half a bit samples
   nothing. The delay is a constant, measured per unit in test L2 and sent in sub-slot 4.
5. **Settled 2026-12-19. The receiver's resync rule, which the golden `stream` cases pin:** after a
   failed candidate, the receiver rescans the bytes after the false sync for the next `0xA5`, so a
   frame cut short never swallows the good frame behind it, and a bad `n_ch` is refused at the
   third byte. wl-sync's answer settled the counting: the receiver's one count is
   `resync_candidates`, every failed sync candidate (those met while rescanning included), and it
   is purely diagnostic. The board's `bad_frames` is a different count, per tick and the board's
   own: at most one per tick period, with a reason code for the last failure in it, and the
   sentinel rule runs on the same per-tick clock (design §8.7). The rule in full is in
   `golden/link-v1.1/README.md`.
6. **Format v1.2's golden set** (Task 5b): `golden/link-v1.2/` (`cases.json`, 394 cases, and a
   README.md that stands alone), `hub-link-golden-v1.2`; `golden/link-v1.1/` is unchanged and final.
   **Confirmed by wl-sync, 2026-12-23, at this repository's `ebb8856`:** its own decoder, written from
   design §8 and that README, matched 394 of 394 cases. That confirms the format only: no firmware for
   your board exists yet. These are the readings the cases pin and §8 left to the implementer:
   - **Byte 2 is judged at the third byte, the layout flag before `n_ch`**: a `bad_layout` failure
     carries the whole byte; then `bad_nch`; only then the length.
   - **`unknown_inputs`** counts good frames with a reserved digital bit set, one per frame however
     many bits; a frame failing its CRC counts nothing.
   - **The debounce** (the `debounce` kind, rules in that README): a transition is reported in the
     frame it is read in and starts a lockout of N = 5 frames per 0.1 ms; an input not measured (its
     plug's presence pin open, or the booth supply faulty) stays so until both have read good for N
     frames, and the frame it is measured again starts a lockout as a transition does; a hub just
     started is held as if a cause had been seen the frame before its first. The lever is also not
     measured in a frame with no reading on channel 8, that frame alone, and channel 8's reason is
     then 4. (Since 2026-12-23 each input has a fault line of its own, so a cable fault can void either
     input alone; the cases' "supply" bit is a fault of both. Neither the format nor a case changed.)
     **Since the same day the lever's cause has a new order:** an open presence pin first, then the fault line; it was the other way round, and
     an unplugged lever, whose fault line the board also holds low, always said 2. The bytes, the codes and all 394 cases are unchanged: no
     case has both causes in one frame. A copy of the hub's debounce made from §8.8 or the README (rule 6) needs the two swapped; a decoder needs nothing.
     **The button's contact is normally closed since 2026-12-23** (the PI's choice): inside the hub only. Bit 1 set is still "pressed"; no byte, code or case changed. In the README, bit 0
     of a `debounce` case's flags is now called "held down" where it said "contact closed": the same bit, the same meaning. The debounce of the 12.5 MBd fallback is not in the set yet (the hub's Task 8/9).

7. **Format v1.3** (2026-12-25, XH-120): the booth's temperature, humidity, door and spare switch in sub-slots 29–35, the slow bus's mode in 18, and
   the command SLOW_BUS (opcode 4, 2 payload chunks). `golden/link-v1.3/` holds 453 cases and a README.md that stands alone.
   **wl-sync's answers, 2026-12-25:** a hub whose version it refuses, or that has not stated one yet, shows as all outputs at −5.0 V and "not
   measured", with the reason and the version byte for the CM5 (§8.8; the simulated board here does the same); SLOW_BUS is on its list as a service
   command. **Open (XH-124):** its decoder does not exist yet; it will be tested on both golden sets, v1.2's and v1.3's. **To build in:** sub-slots 18 and
   29–35 go to the CM5 unchanged, and SLOW_BUS is **not kept in force**: it ends by itself, so sub-slot 18 at "running" is never a reason to resend.

   **The version rule is §8.8's, as agreed:** major 1 with a minor of 2 or more is accepted, `0x01` and every other major refused. The
   `version` cases hold a v1.3 frame accepted, major 2 refused and `0x01` refused. A v1.2 frame's bytes do not change but for the slow words and
   the CRC, so a decoder written for v1.2 needs only the rule to read this hub.

## For information

- **Firmware stack** (Call 2): the hub uses `rp235x-hal`, blocking and close to the registers, not an
  async framework; its PIO programs are `.pio` files assembled by `pio-proc`, so the firmware and the
  host's interpreter load the same words. Since the board's firmware is not written yet, the two
  could share PIO code (§7).
- **The hub's PIO programs** (Task 9, `firmware/pio/`): `tick_rx.pio` resyncs on every start bit, as
  your link-margin model assumes: it waits for the start edge, confirms the start bit at its middle (a
  glitch under half a bit samples nothing), raises CONVST 4 PIO cycles after it first sees the edge,
  reads each data bit and the stop bit at their middles, and waits for light after a framing error.
  They are tested on your `tests/piosim.py`, copied unchanged at `74fe837b`; what we added (several
  state machines, IRQ flags, delays, side-set, WAIT, PULL, OUT, dividers, the input synchronizers) is
  `tests/pio_block.py`, which imports it, should it help your board's programs. Nothing in your file
  needed a fix.
- **The 12.5 MBd fallback** (Call 11): on the hub it is the PIO clock divider of the tick receiver and
  the transmitter (2 instead of 1), from `LINK_BAUD`; nothing else about the format changes.
- **A receiver of back-to-back bytes must loop in fewer cycles than a byte** (Task 10, found on the
  interpreter): the stand-in's `frame_rx.pio` first copied the hub's `tick_rx`, 60 PIO cycles a byte,
  and at the 12.5 MBd fallback's no-idle frames (or any back-to-back bytes) a transmitter whose clock runs
  100 ppm fast brought each start edge 0.006 cycles early, until the receiver fell a whole byte behind and
  read a framing error. Its loop is now 59 cycles, so it waits for each start edge; your board's frame
  receiver will want the same (`firmware/standin/frame_rx.pio`, `tests/test_standin_pio.py`).
- **Down, on the hub's side:** the hub counts the link as Down when no tick has come for 5.5 frame
  periods (110 µs); four lost ticks are a break, five are Down (§8.7, the hub's own call).
- **The joystick budget's hub terms** (Task 12, `docs/hardware/parts.md`; backlog XH-021): your
  ruling 177 (b) takes 5 µs for "hub conversion and readout to the frame's start" and 20 µs of hub
  anti-alias delay. From the ADS8588S data sheet (SBAS642A, read 2026-12-19): the ADC has its own
  third-order low-pass on every channel, 19 µs of group delay on ±5 V (p.9, typical, no limit
  given), in addition to any filter before it; and with R = 3 conversions a frame and the serial
  read during the next conversion, the tick's sample is in the hub's MCU about 10.1 µs after the
  tick (ARITH: 6.667 µs to the next conversion, then 3.45 µs of reading). Your 68.8 µs total (27-byte
  frames) becomes about 93 µs, before Task 13 decides whether the ADC's own filter can stand for
  the hub's second-order anti-alias on the joystick and lever (which would give back up to 20 µs).
  Test L4 measures it. **Task 13 (2026-12-19): it does.** The joystick's and the lever's front end is
  1 MΩ, 10 kΩ and a unity-gain follower into the ADC, with no filter of its own; the ADC's
  third-order filter (19.9 µs, ARITH; 19 µs typical) is their anti-alias, and it rejects more at
  49 kHz than a 20 µs second-order filter would (−29.2 against −25.6 dB). So drop your 20 µs hub
  anti-alias term and keep the ADC filter's 19 µs and the 10.1 µs readout: about 73 µs of 100 by
  your earlier sum (ARITH). The photodiode waveform's hub delay is 32 µs at 1 kHz (TIA, a 22.9 kHz
  Sallen-Key, and the ADC's filter; ARITH), and at 10 kHz the hub lifts +0.23 dB nominal (+0.10 to
  +0.36 over its corners) against your board path's droop: −0.56 dB at the NI at the worst corners
  together (`docs/hardware/parts.md`, "Front ends").
- **`kicad_sch.py`'s `_find_balanced` counts parentheses inside quoted strings** (found in Task 12 at
  `a49ee29a`): a stock symbol whose text holds an unbalanced "(" or ")" inside a string is cut in
  the wrong place, and the sheet it is flattened into will not load. KiCad's `kicad-cli` then reports
  that child sheet as empty, with no ERC violations. Here it was the stock TPS65131RGE (its
  Description, in KiCad 10.0.5's `Regulator_Switching`, ends "1950mA typ),), 2.7-5.5V": one ")" too many); the hub draws that part from its own library instead and keeps
  your file unchanged. A string-aware scan (skip from `"` to the next unescaped `"`) fixes it.
