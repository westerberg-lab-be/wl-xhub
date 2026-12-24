# What wl-xmultitap needs of wl-xtilt

**Closed 2026-12-23: answered** by the interface note (`docs/interface-note.md`) at `431b0ed`, in the
repository now named wl-xtilt (github.com/westerberg-lab-be/wl-xtilt). It states the 1 MΩ load, the
pull-down, the −5.0 V "not measured" level apart from 0 V dead, and the shared ground. It quotes the
hub's error targets, not the two calibration points below, which are the hub's own work. Two points
it raised are in the design's §11. The ask below is kept as written, with the names of its day: wl-shook
is wl-xtilt, and its output, then "Shook", is Tilt.

The hub replaces the copper receiver Shook's output was checked against: Shook plugs into the hub's
BNC inside the booth, and the hub sends its voltage over fiber to wl-sync's board. Nothing here
changes wl-shook. Written 2026-12-19, at the build plan's Task 1.

## The work (design §14)

wl-shook's owner rewrites its interface note (`docs/interface-note.md`) for the hub:

- **The input load:** a unity-gain precision buffer behind the BNC, so the hub's 1 MΩ pull-down is
  the only load Shook sees, as in the ~1 MΩ receiver its simulations checked (design §5.2).
- **The pull-down:** 1 MΩ from the input to the hub's analog ground, so an unplugged or broken cable
  reads 0 V, dead, never live.
- **"Not measured" is not "dead":** when the hub cannot measure (its link down, an ADC fault), the
  record reads −5.0 V (at or below −4.90 V) on the Shook channel, distinct from 0 V dead. Shook's own
  levels (0 V dead, 0.125 V swap marker, ≥ 0.250 V live) are unchanged.
- The hub calibrates its own offset and gain per unit at 0.125 V and 4.000 V, so the code it sends
  matches the voltage at the BNC to ≤ 2 mV (a TARGET, checked by test A3), and the Shook's analog
  ground becomes the hub's through the BNC shell (design §11).
