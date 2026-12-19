# What wl-xhub needs of wl-xcon

wl-xcon's console sets the hub's photodiode thresholds, shows the hub's state, and writes the hub's
identity into the session record. It reads the hub only through wl-sync's board and CM5; the link
format is the design's §8, its one source. Nothing here changes wl-xcon: it records what we need, for
wl-xcon's own planning. Written 2026-12-19, at the build plan's Task 1.

## The work (design §14)

1. **A console setting for the PD1 and PD2 thresholds, in volts,** sent at session open and whenever
   the hub reports its default (sub-slots 11–12, bit 15 set). Threshold code t is t × 5.000 V / 4096
   at the TIA output, the waveform channel's code shifted right by 3 (§8.5). The hub's default is
   t = 819, 1.00 V; it keeps no received threshold across a restart.
2. **The console items of §12** (below).
3. **The session record** holds the hub's unit ID, firmware version, delays (tick-to-sample, sub-slot
   4; mic FIR group delay, sub-slot 5) and the thresholds in force.
4. **Online, any hub channel at or below −4.90 V is "not measured".** A not-measured joystick must
   never read as full deflection, and a not-measured photodiode or Shook channel must not read as
   dark or dead.
5. Dead photodiode edge fibers are caught by the session-start flash check (wl-xcon's XC-644).

## What the console shows (design §12)

- **Per pack:** charge estimate and voltage, which bay supplies, low and critical warnings.
- **Link:** up or down; CRC errors and lost ticks since session start; format and firmware version;
  unit ID.
- **PD thresholds in force,** in volts, marked "hub default" until wl-xcon's setting is acked.
- Per channel, "not measured" with its reason (§11: 1 sensor absent, 2 sensor fault, 3 stale
  reading, 4 ADC fault, 5 self-check, 6 phantom fault); each mic's phantom current; USB power present
  (sub-slot 8, bit 8) and temperature warnings. All are warnings, not refusals.

## Values with a meaning of their own

- **Unit ID `0xFFFF_FFFF`** (sub-slots 2–3) is shown as **"unit not set up"**: the hub has no valid
  unit block, so its Shook input is uncorrected and its tick-to-sample delay unknown.
- **Charge `0xFF`** (sub-slot 9, per bay) is shown as **unknown**: there is no measured discharge
  table yet (test P2), or the bay is empty.
- **Tick-to-sample delay `0xFFFF`** (sub-slot 4) is "not yet measured" and is recorded as such, never
  as a delay.

## The threshold read-back (agreed with wl-sync, 2026-12-19)

The board, not wl-xcon, compares the thresholds in force (sub-slots 11–12, bit 15 included) and the
ack count (sub-slot 13) with the PD_THRESH it last sent, and resends (design §8.7). wl-xcon sends its
setting at session open and on the default flag and shows what the hub reports; it runs no second
compare-and-resend loop, so the two layers never resend against each other. A threshold that stays
different from the setting is shown as such.
