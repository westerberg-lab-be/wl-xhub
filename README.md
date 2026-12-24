# wl-xmultitap

The lab's booth sensor hub. A battery box inside an experiment rig's electrically shielded booth that
digitizes nine sensor signals (two microphones, the Tilt chair-motion sensor, joystick X and Y, two
photodiode waveforms, ambient light and the monkey's lever position), with the monkey's button, at one
instant per tick sent in from the sync box, wl-sync, and sends them back out over plastic fiber. Each photodiode's "light on" edge travels on a glass fiber of its
own. No copper crosses the booth wall, and the whole record keeps one clock: the recording NI's.

It was named `wl-xhub` until 2026-12-23; dated records still use that name.

The repository holds the board (KiCad), its firmware for an RP2354A (Rust), and the link format the sync
box decodes.

**Status:** design and build plan approved 2026-12-19; the firmware, boards and bench tools are
built and tested on the host; nothing is ordered, and no board exists. Where the build is lives in `docs/CHECKPOINT.md`. The design is
`docs/superpowers/specs/2026-12-19-wl-xmultitap-design.md`; its §8 is the one source of the link format.

License: code and firmware Apache-2.0 (`LICENSE`), board files CERN-OHL-P-2.0 (`LICENSE-HARDWARE`).
`LICENSES.md` says which applies where.
