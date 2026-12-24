# What wl-xmultitap needs of wl-xpreproc

The hub's nine channels (format v1.2: the eight of v1.1 and channel 8, the lever's position,
design §5.6) reach the recording NI as analog voltages from wl-sync's board, and the
hub's identity and delays reach the session record through wl-xcon. Nothing here changes
wl-xpreproc. Written 2026-12-19, at the build plan's Task 1; the lever's position added at Task 5b,
the same day.

## The work (design §14)

1. **Read ≤ −4.90 V as "not measured", per channel and per sample, the lever's position included.** Real samples are clamped at
   −4.75 V, so nothing measured reads that low (design §8.3).
2. **Apply the ambient light's log scale** (design §5.5): V = 0.5 V × (log10(lux) + 4), so
   lux = 10^(V / 0.5 V − 4); 0 V means 10⁻⁴ lux or below the sensor's floor.
3. **Take the per-unit delays from the session record:** the tick-to-sample delay (`0xFFFF` = not yet
   measured, never a delay) and the mic FIR group delay, both from the hub's slow word.
4. **Optionally, check each photodiode waveform against its edges** over the whole session: a clear
   step above the threshold in force with no edge nearby is a dead edge line (design §5.4).
