# Golden files: the hub link, format v1.3

`cases.json` holds byte-exact cases of the fiber link between wl-xmultitap and wl-sync's board, format
v1.3, as the design's §8 defines it (`docs/superpowers/specs/2026-12-19-wl-xmultitap-design.md`: §8.3
to §8.5, §8.7 and §8.8, with the climate and door of §5.5 and the lever and button of §5.6). Both
firmwares must reproduce every case: the hub's (`firmware/link/tests/frame.rs` here) and wl-sync's
board's, which copies this folder at a named commit of this repository.

v1.3 adds to v1.2 (453 cases against 394): slow-word sub-slots 18 and 29-35, the slow bus's mode and the
booth's air, door and spare switch; the command SLOW_BUS, opcode 4; sub-slot 0's `0x13`; and the
`version` kind, the rule by which a receiver takes later minor versions. Nothing else changed: a v1.2
frame's bytes are the same but for the slow words and the CRC. This file stands alone: nothing here needs
the README of v1.1 or v1.2, whose sets are final and unchanged. The hub speaks v1.3 only.

**What wl-sync asked to have held here:** a v1.3 frame accepted, a major 2 frame refused and `0x01`
refused are the `version` cases; every new word measured and not measured are the `slow` cases from
`slow_climate_measured` on.

**Stability: provisional** (`wl.yaml`, `hub-link-golden-v1.3`) until wl-sync's own decoder has matched it.
The version rule is the one agreed with wl-sync (§8.8). No firmware for wl-sync's board exists yet.

## How the file is made

`python3 tools/make_golden.py` writes `cases.json` (and v1.1's and v1.2's, unchanged) from
`tools/linkref.py`, a plain Python reading of §8 written from the text alone, never from the Rust.
Every function there that depends on the format takes the version as a required argument. The
inputs are fixed values in `make_golden.py`: no randomness and no clock, so a rerun writes the same
bytes, and `python3 tools/make_golden.py --check` (run by `tests/test_golden.py`) fails if any
folder is not current. Never edit `cases.json` by hand.

## Format

A JSON list, one case a line. Each case is `{"name", "kind", "hex", "expect"}`:

- `name`: unique, stable; say it when reporting a failure.
- `kind`: `crc`, `tick`, `frame`, `stream`, `command`, `command_stream`, `slow`, `debounce`
  or `version` (below).
- `hex`: the bytes, lowercase hex, two digits a byte, no spaces; `""` is no bytes.
- `expect`: what those bytes mean. Numbers are JSON integers (decimal): a CRC of `0x29B1` is
  `10673`, a slow word of `0x1201` is `4609`, and channel values are signed (`-32768` is `0x8000`,
  "not measured").

### `crc`: the CRC-16

`expect`: `{"crc": c}`, the CRC-16/IBM-3740 of all the bytes (polynomial 0x1021, initial value
0xFFFF, not reflected in or out, no final XOR; §8.7).

### `tick`: the board's tick byte (§8.2)

All 256 bytes. `expect`: `{"frame_lo", "chunk", "idle"}`: `frame_lo` is bits 7..6, `chunk` bits
5..0, and `idle` is true when the chunk's bit 5 (the command flag) is clear, whatever its data bits
(§8.7). Encoding `frame_lo` and `chunk` gives the byte back. Unchanged from v1.1.

### `frame`: one data frame (§8.3)

A frame is `0xA5`; `seq` (counter << 2 | frame_lo); **byte 2**; the first `n_ch` channel words;
the slow word and the digital word, each little-endian and each only if the layout carries it; the
CRC-16 over bytes 1 to the one before it, little-endian.

**Byte 2** is the layout flag in bits 7..6, a zero bit 5, and `n_ch` in bits 4..0:

| Bits 7..6 | Layout | Words after the channels | Length |
|---|---|---|---|
| `00` | `full` | the slow word, then the digital word | 9 + 2·`n_ch` |
| `10` | `slow_only` | the slow word | 7 + 2·`n_ch` |
| `11` | `digital_only` | the digital word | 7 + 2·`n_ch` |
| `01` | none: a bad frame (`bad_layout`) | | |

At 25 MBd the hub sends `full` frames only, with 9 channels: 27 bytes. The other two layouts are
the 12.5 MBd fallback's (§8.3), which alternates them; they are cases here so both sides read them.

The bytes are read as one frame from their start. A good frame's `expect`:

```json
{"ok": true, "counter": 5, "frame_lo": 3, "layout": "full", "n_ch": 9,
 "channels": [0, 1, -1, 32767, -31129, -32768, 100, -100, 16384], "not_measured": [5],
 "slow": 4609, "digital": 0, "inputs": ["released", "released"], "unknown": false}
```

`counter` is `seq` bits 7..2, `frame_lo` `seq` bits 1..0, `channels` the first `n_ch` channel words
(little-endian, two's complement), `not_measured` the indexes of the channels holding `0x8000`.
`slow` and `digital` are the words as received; a word the layout does not carry is `0`, and then
`inputs` is `null`. `inputs` is the lever's and the button's state as a board reads them from the
digital word (below), and `unknown` is true when a reserved bit of it is set.

**Encoding these fields must give the hex exactly**, with two exceptions the hub never sends: a
digital word with a reserved bit set, or with a state bit set under its not-measured bit. Those
cases exist for the board's reading; a hub given such a word sends nothing. (A hub also sends
nothing for a word the layout does not carry that is not 0.)

A bad frame's `expect` is `{"ok": false, "error": e}`, with `e` the first failure in this order:

| `e` | When | Extra fields |
|---|---|---|
| `short` | no byte at all | |
| `no_sync` | the first byte is not `0xA5` | |
| `short` | fewer than 3 bytes | |
| `bad_layout` | byte 2's layout flag is `01`, or its bit 5 is set; judged before `n_ch` and before the length, so 3 bytes are enough | `byte_2`, the whole byte |
| `bad_nch` | `n_ch` (byte 2 bits 4..0) outside 8-16; judged before the length | `n_ch` |
| `short` | fewer bytes than the layout's length | |
| `bad_crc` | the CRC in the frame differs from the CRC recomputed over bytes 1 to the one before it | `got` (in the frame), `want` (recomputed) |

Bytes after the frame's last are not read. Frames with `n_ch` 0, 7, 17 and 31, and byte 2 = 255,
are cases here with a correct CRC: a hub never sends one, and the board must refuse each. A
`bad_layout` frame is handled as a CRC failure is (§8.3).

#### The digital word (§8.8)

| Bit | Meaning |
|---|---|
| 0 | the lever is pressed |
| 1 | the button is pressed |
| 8 | the lever is not measured (it mirrors channel 8's `0x8000`, frame by frame) |
| 9 | the button is not measured |
| 2-7, 10-15 | reserved: the hub sends 0 |

Input k's state is bit k, its not-measured bit k + 8. A set not-measured bit wins: the input reads
`not_measured` whatever its state bit says (the hub sends the state bit as 0 then; cases
`frame_lever_state_bit_under_not_measured` and `frame_button_state_bit_under_not_measured` hold the
board to it anyway). **A set reserved bit is ignored**, never a bad frame: the inputs read as if it
were clear, and the receiver counts it (below). That is how a later minor version can add an input
without breaking an older board.

### `stream`: a byte stream through the receiver

`expect`: `{"results": [...], "resync_candidates": n, "unknown_inputs": u}`: every result the
receiver gives for the stream, in order, each in the `frame` kind's form, its count of failed sync
candidates, and its count of good frames with a reserved digital bit set. **The receiver's rule**
(v1.1's, agreed with wl-sync on 2026-12-19, with byte 2 judged as above):

1. Hunting, every byte other than `0xA5` is skipped (the hub's idle `0x55` among them).
2. A `0xA5` begins a candidate frame. Its third byte, byte 2, is judged at once: a layout flag of
   `01` or bit 5 set fails the candidate (`bad_layout`), then an `n_ch` outside 8-16 (`bad_nch`).
   Otherwise it ends at the layout's length after its `0xA5` and is judged by its CRC: a good
   frame, or a failed candidate (`bad_crc`).
3. After a good frame, hunting resumes after its last byte. After a failed candidate, hunting
   resumes at the byte after its `0xA5`: the candidate's other bytes are scanned again, so a frame
   cut short never swallows the good frame behind it.
4. **`resync_candidates`** counts every candidate that fails, those found while scanning bytes
   again included. It is purely diagnostic. It is **not** the board's bad-frame count:
   `bad_frames` is per tick, at most one per tick period, with a reason code, and is defined in
   §8.7. It needs the tick clock, which a byte stream does not carry, so no golden case holds it.
5. **`unknown_inputs`** counts good frames whose digital word has a reserved bit set, one each,
   however many bits are set. A frame that fails its CRC counts nothing, whatever its word holds.
   The `unknown_inputs` cases pin this receiver's per-frame count; the sync board's own count is
   per tick (§8.8).
6. A candidate still incomplete when the stream ends gives nothing.

The cases: v1.1's seven, in v1.3 frames (idle bytes, two frames, a frame cut short and a good one;
a frame holding `0xA5`; a cut frame holding a false sync; `n_ch` 17 then a good frame; a stray
`0xA5`; frames of 8, 16 and 9 channels; a stream ending mid-frame); frames with reserved bits set
among clean ones; a reserved bit in a frame that fails its CRC; a v1.1 frame (byte 2 = 8, one word)
given to a v1.3 receiver, which reads it as `full`, two bytes longer, takes its CRC from the idle
bytes after it (`bad_crc`) and resyncs; the 12.5
MBd fallback's alternating `slow_only` and `digital_only` frames; a false sync with layout `01`,
then a good frame.

### `command`: one command run (§8.5, §8.7)

`hex` is one run of flagged chunks exactly as the board sends them, one chunk a byte (bits 5..0
of the tick byte; bits 7..6, `frame_lo`, are zero here), without the idle chunks around it.
`expect` is the hub's verdict on the run when an idle chunk precedes and follows it:

```json
{"verdict": "accepted", "op": "PD_THRESH", "pd1": 819, "pd2": 819, "opcode": 1, "check": 2, "result": 0}
{"verdict": "accepted", "op": "PING", "opcode": 2, "check": 2, "result": 0}
{"verdict": "accepted", "op": "LEVER_THRESH", "threshold": 16384, "hysteresis": 1638, "opcode": 3, "check": 13, "result": 0}
{"verdict": "accepted", "op": "SLOW_BUS", "mode": 3, "seconds": 90, "opcode": 4, "check": 24, "result": 0}
{"verdict": "rejected", "why": "bad_length", "opcode": 2, "check": 2, "result": 3}
```

The opcodes:

| Opcode | Command | Payload chunks | Payload bits, first chunk's bit 4 first |
|---|---|---|---|
| 1 | PD_THRESH | 5 | one zero pad bit, then PD1 and PD2, 12 bits each |
| 2 | PING | 0 | |
| 3 | LEVER_THRESH | 6 | threshold, then hysteresis, 15 bits each, no pad |
| 4 | SLOW_BUS (new in v1.3) | 2 | mode, 2 bits (1 running, 2 light sensor only, 3 stopped), then seconds, 8 bits, no pad |

LEVER_THRESH's values are channel 8's codes, 0-32767; the hub's defaults are 16384 and 1638, which
encode as `23 30 20 20 21 33 26 2d`. Every pair is accepted (a hysteresis of 0, or larger than the
threshold, is wl-xcon's warning, not the hub's refusal). It takes effect at the next frame boundary
and shares sub-slot 13's acknowledgement and count with the other commands.

SLOW_BUS quiets the hub's slow bus for the noise test: `SLOW_BUS{3, 90}`, stopped for 90 s, is `24 3a 3a 38`.
It ends by itself, at mode 1 (its seconds are ignored), at 0 seconds or at a restart, so a sender never resends it for having ended;
sub-slot 18 shows it while it lasts. Mode 0 is refused, `bad_check`.

`opcode` and `check` are the data bits (4..0) of the run's first and last chunks (for a run of one
chunk, both are that chunk's), and `result` is the code sub-slot 13 acknowledges: 0 accepted,
1 `bad_check`, 2 `unknown_opcode`, 3 `bad_length`. Rejections are judged in this order, the first
match wins (§8.7): an opcode other than 1 to 4 (0 included) is `unknown_opcode`, whatever the
run's length or check; a run length other than 2 + the opcode's payload chunks is `bad_length`; a
check other than (opcode + every payload chunk's data value) mod 32, a PD_THRESH pad bit not
zero, or a SLOW_BUS mode of 0, is `bad_check`. **For an accepted case, encoding the command must give the hex exactly**:
that is the board's side. The rest are the hub's, and show what the board will read in sub-slot 13.

Two accepted cases are faults on purpose. `command_pd_thresh_819_2048_two_bits_flipped_passes` is
§8.7's example, PD_THRESH(819, 2048) with bit 0 of its second and fifth chunks flipped, which passes
the mod-32 check and sets 563 and 2080. `command_lever_thresh_16384_1638_two_bits_flipped_passes`
does the same to LEVER_THRESH(16384, 1638) and sets 17408 and 614. No hub can refuse either; the
board's read-back of sub-slots 11-12 and 24-25 is what corrects them.

### `command_stream`: tick chunks from power-up

`hex` is a sequence of chunks, one a byte, idle ones (bit 5 clear, any data bits) among them, fed
to a hub from power-up. `expect`: `{"verdicts": [...]}`, every verdict in order, each in the
`command` kind's form. **The hub's rule:** until it has seen an idle chunk it ignores flagged
chunks, so a hub started partway through a command (or at its first chunk) never reads it; after
that, a run of flagged chunks is judged when the idle chunk closing it arrives, and a run the
sequence ends inside gives nothing. One idle chunk between two commands is enough. (A break in the
ticks also discards a command and waits for an idle chunk; a break is not a chunk, so these cases
cannot hold one, and the hub's tests cover it.)

### `slow`: the slow word's 64 sub-slots (§8.4, §8.7)

`hex` is the 64 slow words in sub-slot order, 0 to 63, each little-endian as a frame carries it:
128 bytes, sub-slot k at bytes 2k and 2k + 1. `expect` is the state they report, one field per
item of §8.4 (here `slow_distinct_fields`, with the climate of `slow_climate_measured`):

```json
{"fw": [2, 3, 4], "unit_id": 2309737967, "tick_to_sample_ns": 291, "fir_delay_100ns": 69,
 "bay_mv": [7400, 7210], "power_bits": 421, "charge_pct": [81, 255], "temp_decic": -125,
 "thresholds": [{"code": 819, "default": true}, {"code": 2048, "default": false}],
 "ack": {"opcode": 3, "check": 13, "result": 0, "accepted": 9},
 "amb_exponent": 11, "amb_mantissa": 839905, "amb_conv": 7, "booth_lockout_100us": 37,
 "nm_flags": 289, "clip_flags": 33408, "reasons": [1, 0, 6, 2, 0, 3, 4, 5, 4, 0, 1, 2, 0, 6, 0, 3],
 "lost_ticks": 17, "rejected": 200, "phantom_100ua": [48, 201],
 "lever": {"threshold": 12345, "hysteresis": 999, "default": true},
 "climate": {"bus_mode": 1, "bus_seconds": 0, "temp_centic": 2215, "rh_centipct": 4480, "air_count": 17, "air_age_s": 0, "air_reasons": [0, 0],
             "switches": [{"state": 1, "reason": 0, "openings": 3, "count": 200},
                          {"state": 2, "reason": 0, "openings": 0, "count": 100}]}}
```

| Field | Sub-slot, bits (§8.7) |
|---|---|
| `fw` | major, minor, patch: 0 bits 7..0; 1 bits 15..8 and 7..0 (sub-slot 0's high byte is the format version, `0x13`: major 1 in bits 7..4, minor 3 in 3..0) |
| `unit_id` | 2 (bits 15..0), 3 (bits 31..16); `0xFFFF_FFFF` = no valid unit block |
| `tick_to_sample_ns` | 4; `0xFFFF` = not yet measured |
| `fir_delay_100ns` | 5, 0.1 µs |
| `bay_mv` | 6, 7, mV; 0 = absent |
| `power_bits` | 8 bits 8..0: 0-3 bay A present, supplying, low, critical; 4-7 bay B; 8 USB power |
| `charge_pct` | 9 bits 7..0 bay A, 15..8 bay B; 255 = unknown |
| `temp_decic` | 10, 0.1 °C, two's complement (signed here) |
| `thresholds` | 11, 12: `code` bits 11..0, `default` bit 15 (the hub's own default) |
| `ack` | 13: `opcode` bits 15..11, `check` 10..6, `result` 5..4 (as the `command` kind's), `accepted` 3..0 (mod 16, every opcode's accepts together) |
| `amb_mantissa`, `amb_exponent` | 14 mantissa bits 15..0; 15 bits 3..0 mantissa bits 19..16, bits 7..4 exponent |
| `amb_conv` | 16 bits 3..0 |
| `booth_lockout_100us` | 17, the booth inputs' lockout in force, 0.1 ms (1-1000; a running hub never sends 0) |
| `nm_flags`, `clip_flags` | 16 bits each, bit k = channel k: channels 0-7 in 19 (bits 7..0 and 15..8), channels 8-15 in 26 (the same) |
| `reasons` | 16 entries, channel k's not-measured reason: 20 (channels 0-3), 21 (4-7), 27 (8-11), 28 (12-15), in bits 4(k mod 4)+3..4(k mod 4) |
| `lost_ticks`, `rejected` | 22 bits 7..0 and 15..8 |
| `phantom_100ua` | 23 bits 7..0 mic 1, 15..8 mic 2, 0.1 mA |
| `lever` | 24: `threshold` bits 14..0, `default` bit 15 (the hub's own default, not set by LEVER_THRESH); 25: `hysteresis` bits 14..0, bit 15 zero |

`climate`, new in v1.3 (a reader uses these words only when sub-slot 0 states 1.3 or later). Its first two
entries are of the slow bus, the rest of the booth's air (temperature and humidity) and its two switches,
`switches[0]` the door and `switches[1]` the spare:

| Field | Sub-slot, bits | Not measured |
|---|---|---|
| `bus_mode`, `bus_seconds` | 18 bits 9..8: 1 running, 2 light sensor only, 3 stopped; 7..0 seconds until it runs again, rounded up | the word `0x8000`, read here as mode 0 |
| `temp_centic` | 29, 0.01 °C, two's complement | `0x8000` (-32768) |
| `rh_centipct` | 30, 0.01 %RH, two's complement, not clipped at 0 or 100 | `0x8000` (-32768) |
| `air_count` | 31 bits 7..0, good air readings, 0-254 and round again | 255: none since the hub started |
| `air_age_s` | 31 bits 15..8, seconds since the last good one, stopping at 254 | 255: none since the hub started |
| `air_reasons` | 32 bits 3..0 temperature's, 7..4 humidity's | 0 = measured, else the reason |
| `state` | 33 (door), 34 (spare) bits 3..0: 1 closed, 2 open, 3 lead cut, 4 lead shorted, 5 not known | 15 |
| `reason` | the same words, bits 7..4 | 0 = measured, else the reason |
| `openings` | the same words, bits 15..8: times seen to go from closed to open since the hub started, wrapping | |
| `count` | 35 bits 7..0 door, 15..8 spare: good readings, 0-254 and round again | 255: none since the hub started |

Reasons: 1 absent (no board, one of an older revision, or the sensor unplugged), 2 a fault, 3 stale, 7 the
slow bus quieted by SLOW_BUS, 8 a temperature outside 0 to 50 °C, which is a cut wire and not air. "Cut",
"shorted" and "not known" are neither open nor closed. The door is read 20 times a second, the spare switch
10, the air once; the words go out every 1.28 ms, all eight of one moment. A count that has not moved for
three of its periods (door 150 ms, spare 300 ms, air 3 s) marks a stale value: a healthy hub's readings come
a little over one period apart. After a link drop the hub takes
them anew, though the frame counter runs on unbroken: the board sees a drop as five or more ticks in a row
with no good frame, and then uses these words, and the light's pair 14 and 15, once all of them have come since. After
four or fewer the hub has kept the round's moment.

Every other bit, and sub-slots 36-63, are zero. Each case's fields fit their bits, so the
case holds both ways: the hub's layout of the state gives the hex exactly, and the board's reading
of the hex gives the state, every field of it. Channel 8's not-measured reasons are 1 (sensor
absent: the plug's presence pin open), 2 (sensor fault: plugged in, the lever's line faulty) and 4 (ADC
fault: no reading); each has a case, as has channel 8 clipped.

### `debounce`: the hub's debounce of the lever and the button (§8.8)

`hex` is one record of 3 bytes a frame, frame 0 first, read at each tick's sample instant by a hub
just started: channel 8's code, little-endian (`0080`, i.e. `0x8000`, is no reading this frame),
then a flags byte: bit 0 the button held down (pressed), bit 1 the lever's plug present, bit 2 the
button's plug present, bit 3 the booth supply good, bits 7..4 zero. `expect`:

```json
{"lockout_100us": 1, "threshold": 16384, "hysteresis": 1638,
 "lever_thresh_at": [{"frame": 20, "threshold": 10000, "hysteresis": 500},
                     {"frame": 30, "threshold": 16384, "hysteresis": 1638}],
 "words": [768, 768, 768, 768, 0, 0, ...], "lever_nm": ["absent", "absent", "absent", "absent", null, ...]}
```

`lockout_100us` is the unit block's lockout (0 means the default, 50); `threshold` and
`hysteresis` the lever's at start; `lever_thresh_at` each LEVER_THRESH and the frame it takes
effect at (it applies from that frame's reading on); `words` the digital word sent in each frame;
`lever_nm` channel 8's cause in each frame, `null` when the lever is measured, else `absent`,
`supply_fault` or `no_reading` (reasons 1, 2, 4 above). **The rules**, with N = 5 frames per
0.1 ms of lockout (N = 5 for 1, 250 for the default 50, 5000 for 1000):

1. **The lever's level** is a comparator on channel 8's code: pressed when the code is at or above
   the threshold, released when it is at or below threshold − hysteresis (worked in signed
   arithmetic, so that level may be below 0), unchanged between. The button's level is
   whether it is held down.
2. **Leading edge.** A level that differs from the reported state is a transition, reported in the
   frame it was read in. The input is then not read for the lockout: after a transition in frame
   k, frames k + 1 to k + N − 1 are not read, and frame k + N is. A press shorter than the lockout
   is one press, ending at frame k + N; bounce inside the lockout is one transition. The two inputs
   debounce independently.
3. **Not measured.** An input is not measured in any frame whose presence pin reads open, and both
   are in any frame whose supply is not good. Either stays not measured until the pin and the
   supply have read good for N frames running: a cause seen in frame k holds it through frame
   k + N − 1. The lever is also not measured in a frame with no reading on channel 8, that frame
   alone. While an input is not measured its state bit is 0 and its not-measured bit is set, and
   the lever's comparator rests released.
4. **Measured again.** In the frame an input is measured again, its state is its level in that
   frame, and a lockout starts there, as at a transition.
5. **A hub just started** has both inputs not measured as if a cause had been seen in the frame
   before frame 0: with everything good they are measured from frame N − 1. (Every case rests for
   its first frames before anything happens.)
6. **The lever's cause**: an open presence pin in this frame; else a supply fault seen in this
   frame; else, during the hold after either, the last of them seen (`absent` for a hub just
   started, which has seen no plug yet); else `no_reading`. (Until 2026-12-23 the supply fault came
   first. No case holds both causes in one frame, so no case changed.)

The cases: a button press and release; bounce within the lockout; a press shorter than the
lockout; a release at exactly k + N and one just after; the lever ramped through the threshold and
back; wobbling inside the hysteresis band; recrossing within the lockout; a LEVER_THRESH taking
effect mid-stream; the lever's plug pulled while pressed, and pushed home bouncing; a supply fault
(both inputs); a frame with no reading; the lever measured again above its threshold; the button
measured again and opened at once (its lockout holds it pressed to the lockout's end); both inputs
moving at once; the default lockout (250 frames).

The debounce of the 12.5 MBd fallback, which sends the digital word in every other frame, is not
held here: it is the hub's Task 8/9.

### `version`: which hub a receiver reads (§8.8)

`hex` is one good frame of 9 channels carrying sub-slot 0. `expect`: `{"major", "minor", "accepted"}`, from
the slow word's high byte, major in its bits 7..4 and minor in 3..0. **The rule:** a receiver accepts major 1
with a minor of 2 or more, and refuses every other: another major, and `0x01`, the form v1.1 sent. Accepted
here: 1.2, 1.3, 1.4 and 1.15; refused: `0x00`, `0x01`, `0x03`, 1.0, 1.1, 2.0, 2.2, 2.3 and 15.15. Every
one of these frames is a good frame by the `frame` kind's rules; wl-sync's board shows a hub it
refuses, or one that has not yet sent sub-slot 0, as every output at -5.0 V and the inputs not measured, and
passes on the reason and the version byte. Within major 1 the frame's layout and length, the CRC, the layout flag, channels 0-8,
digital bits 0, 1, 8 and 9, slow words 0-28 except 18, and opcodes 1-3 with their acknowledgement never
change; a later minor only gives a meaning to reserved words, bits or opcodes, or appends channels.

## What the hub's tests add

`firmware/link/tests/frame.rs` also feeds 200 runs of 1000 random bytes, each followed by the first
`stream` case, through the receiver and requires the case's results to come out whole and in order
after the garbage's own; `tests/test_golden.py` does the same with the reference.
`firmware/link/tests/digital.rs` tests the debounce and the comparator beyond these cases (random
codes, lockout 0, 1000 and out of range), and `tests/frame.rs` judges all 256 values of byte 2 and checks that
the hub never encodes a reserved bit or a state under its not-measured bit.
