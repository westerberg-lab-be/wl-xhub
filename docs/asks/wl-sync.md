# What wl-xhub needs of wl-sync

wl-sync's breakout rev B board decodes the hub's link and relays its commands. The link format is the
design's §8 (format v1.1), its one source; this file lists work and agreements, not format. Nothing
here changes wl-sync: it records what we need, for wl-sync's own planning. Each item is marked
**Agreed** (with its date), **Asked** (for wl-sync's answer) or **For information**.

Written 2026-12-19, at the build plan's Task 1 (`docs/superpowers/plans/2026-12-19-wl-xhub.md`; its
Calls are numbered there).

## The work (design §14)

1. Implement format v1.1 as §8 writes it in the board's firmware, including the CRC-16/IBM-3740
   check and the 8 ≤ `n_ch` ≤ 16 rule (any other `n_ch` is a bad frame, counted and handled as a CRC
   failure, §8.3).
2. Relay `PD_THRESH` and `PING` from the CM5's I²C as command chunks in the tick byte (§8.5), and
   expose the slow word and the link counters to the CM5.
3. The photodiode waveform-against-edge cross-check on the U78 taps: a clear step in a PD waveform
   above the threshold in force with no edge within 1 ms sets "edge line dead" for that photodiode
   in the board's status to the CM5 (§5.4).
4. Carry the joystick bound as a firmware TARGET: BNC step to the board's DAC settled ≤ 100 µs at
   the 99.9th percentile (§5.3).
5. Fit the 2 Versatile Link and 2 ST spare positions already agreed.
6. Build the reconstruction of §3 to the bandwidths given there.

## Agreed, 2026-12-19

Recorded here so the record and the requests stay apart. The design's §8.7 holds them in full.

- **The CRC is CRC-16/IBM-3740** (Call 3): polynomial 0x1021, initial value 0xFFFF, not reflected in
  or out, no final XOR; check value 0x29B1 over ASCII `123456789`. Sent little-endian; the receiver
  recomputes it over bytes 1 to the one before it and compares. ("CRC-16/CCITT", the name §8.3 used,
  is an alias of CRC-16/KERMIT in the standard catalogue, a different CRC.)
- **The command check** (Call 4): (opcode + the 5-bit data value of every payload chunk) mod 32.
- **A command is judged on the idle chunk that closes its run** (Call 5) and takes effect at the next
  frame boundary; rejections, first match wins: opcode not 1 or 2 → 2; wrong run length → 3; wrong
  check or a nonzero PD_THRESH pad bit → 1. **Any chunk with bit 5 clear is idle**, whatever its data
  bits.
- **The slow word, bit by bit, as the plan's Call 6 lists it** (§8.7's table). Sub-slot 22's high
  byte counts rejected commands of any reason.
- **The golden files:** `golden/link-v1.1/` in this repository (`cases.json`, hex strings and expected
  values, written by the plan's Task 2 from a Python reference made from §8 alone, never from the
  Rust). wl-sync copies them at a named commit; both firmwares reproduce them byte for byte. They
  change only with a new format version.
- **The threshold read-back is the board's job.** The board compares sub-slots 11–12 with the
  PD_THRESH it last sent, **bit 15 (hub default) included**, watches the accepted-command count in
  sub-slot 13, and resends on a mismatch or a count that did not advance. The mod-32 check passes
  some two-bit errors (§8.7 gives one that sets 563 and 2080 for 819 and 2048), so this compare is
  the safeguard. Bit 15 is in it because a setting of exactly 819 equals the default's code. wl-xcon
  sends its setting at session open and on the default flag and runs no second compare.

## Asked

1. **Unit ID `0xFFFF_FFFF`** (Call 9): sub-slots 2–3 read `0xFFFF_FFFF` when the hub has no valid unit
   block in flash (absent or failing its CRC); its Shook input is then uncorrected and sub-slot 4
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

## For information

- **Firmware stack** (Call 2): the hub uses `rp235x-hal`, blocking and close to the registers, not an
  async framework; its PIO programs are `.pio` files assembled by `pio-proc`, so the firmware and the
  host's interpreter load the same words. Since the board's firmware is not written yet, the two
  could share PIO code (§7).
- **The 12.5 MBd fallback** (Call 11): on the hub it is the PIO clock divider of the tick receiver and
  the transmitter (2 instead of 1), from `LINK_BAUD`; nothing else about the format changes.
- **Down, on the hub's side:** the hub counts the link as Down when no tick has come for 5.5 frame
  periods (110 µs); four lost ticks are a break, five are Down (§8.7, the hub's own call).
