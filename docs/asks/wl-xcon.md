# What wl-xhub needs of wl-xcon

wl-xcon's console sets the hub's photodiode and lever thresholds, shows the hub's state, and writes the hub's
identity into the session record. It reads the hub only through wl-sync's board and CM5; the link
format is the design's §8, its one source. Nothing here changes wl-xcon: it records what we need, for
wl-xcon's own planning. Written 2026-12-19, at the build plan's Task 1; the lever (format v1.2) added
at Task 5b, the same day.

## The work (design §14)

1. **A console setting for the PD1 and PD2 thresholds, in volts,** sent at session open and whenever
   the hub reports its default (sub-slots 11–12, bit 15 set). Threshold code t is t × 5.000 V / 4096
   at the TIA output, the waveform channel's code shifted right by 3 (§8.5). The hub's default is
   t = 819, 1.00 V; it keeps no received threshold across a restart.
2. **A console setting for the lever's threshold and hysteresis, in channel 8's ADC codes** (0 to
   32767, design §5.6), sent as `LEVER_THRESH` (§8.5) at session open and whenever the hub reports
   its default (sub-slot 24, bit 15 set). The hub's defaults are 16384 (mid-span) and 1638 (5 % of
   the span), unmeasured until a real lever's travel is. The lever is pressed when channel 8 is at or
   above the threshold and released at or below threshold − hysteresis. **Warn, do not refuse,**
   when the hysteresis is 0 (the comparator can chatter at the threshold, held off only by the
   lockout) or larger than the threshold (the clearing level is below 0 V, which only a negative
   reading reaches); the hub accepts every pair. The board, not wl-xcon, compares the read-back
   (sub-slots 24–25) and resends, as for the photodiodes.
3. **The console items of §12** (below).
4. **The session record** holds the hub's unit ID, firmware version, delays (tick-to-sample, sub-slot
   4; mic FIR group delay, sub-slot 5), the thresholds in force (the photodiodes' and the lever's)
   and the booth inputs' lockout (sub-slot 17, 0.1 ms).
5. **Online, any hub channel at or below −4.90 V is "not measured".** A not-measured joystick must
   never read as full deflection, a not-measured lever position never as full deflection or rest,
   a not-measured photodiode or Shook channel not as dark or dead, and a button at its not-measured
   level not as released.
6. Dead photodiode edge fibers are caught by the session-start flash check (wl-xcon's XC-644).

## What the console shows (design §12)

- **Per pack:** charge estimate and voltage, which bay supplies, low and critical warnings.
- **Link:** up or down; CRC errors and lost ticks since session start; format and firmware version;
  unit ID.
- **PD thresholds in force,** in volts, marked "hub default" until wl-xcon's setting is acked.
- **The lever's threshold and hysteresis in force,** in codes, marked "hub default" the same way
  (sub-slot 24, bit 15), and the booth inputs' lockout (sub-slot 17).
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
