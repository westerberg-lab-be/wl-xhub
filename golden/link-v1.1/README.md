# Golden files: the hub link, format v1.1

`cases.json` holds byte-exact cases of the fiber link between wl-xmultitap and wl-sync's board, format
v1.1, as the design's §8 defines it (`docs/superpowers/specs/2026-12-19-wl-xmultitap-design.md`, with
§8.7, the details agreed with wl-sync on 2026-12-19). Both firmwares must reproduce every case:
the hub's (`firmware/link/tests/frame.rs` here) and wl-sync's board's, which copies this folder
at a named commit of this repository.

**Stability: stable** (`wl.yaml`, `hub-link-golden`). The set is complete for format v1.1: it
holds every kind of the format, the slow word's included, and every rule its cases pin was agreed
with wl-sync on 2026-12-19, the receiver's resync rule and its one count among them
(`docs/asks/wl-sync.md`, item 5). No case changes and none is added. A change to the format is a
new version in §8, agreed with wl-sync, and a new folder (`golden/link-v1.2/`).

**Superseded by v1.2** (`golden/link-v1.2/`, which the hub's firmware now speaks): this folder
stays, byte for byte, as the record of v1.1.

## How the file is made

`python3 tools/make_golden.py` writes `cases.json` from `tools/linkref.py`, a plain Python reading
of §8 written from the text alone, never from the Rust. The inputs are fixed values in
`make_golden.py`: no randomness and no clock, so a rerun writes the same bytes, and
`python3 tools/make_golden.py --check` (run by `tests/test_golden.py`) fails if the file is not
current. Never edit `cases.json` by hand.

## Format

A JSON list, one case a line. Each case is `{"name", "kind", "hex", "expect"}`:

- `name`: unique, stable; say it when reporting a failure.
- `kind`: `crc`, `tick`, `frame`, `stream`, `command`, `command_stream` or `slow` (below).
- `hex`: the bytes, lowercase hex, two digits a byte, no spaces; `""` is no bytes.
- `expect`: what those bytes mean. Numbers are JSON integers (decimal): a CRC of `0x29B1` is
  `10673`, a slow word of `0x0100` is `256`, and channel values are signed (`-32768` is `0x8000`,
  "not measured").

### `crc`: the CRC-16

`expect`: `{"crc": c}`, the CRC-16/IBM-3740 of all the bytes (polynomial 0x1021, initial value
0xFFFF, not reflected in or out, no final XOR; §8.7).

### `tick`: the board's tick byte (§8.2)

All 256 bytes. `expect`: `{"frame_lo", "chunk", "idle"}`: `frame_lo` is bits 7..6, `chunk` bits
5..0, and `idle` is true when the chunk's bit 5 (the command flag) is clear, whatever its data bits
(§8.7). Encoding `frame_lo` and `chunk` gives the byte back.

### `frame`: one data frame (§8.3)

The bytes are read as one frame from their start. A good frame's `expect`:

```json
{"ok": true, "counter": 5, "frame_lo": 3, "n_ch": 8,
 "channels": [0, 1, -1, 32767, -31129, -32768, 100, -100], "not_measured": [5], "slow": 256}
```

`counter` is `seq` bits 7..2, `frame_lo` `seq` bits 1..0, `channels` the first `n_ch` channel words
(little-endian, two's complement), `not_measured` the indexes of the channels holding `0x8000`, and
`slow` the slow word (little-endian). Encoding these fields must give the hex exactly.

A bad frame's `expect` is `{"ok": false, "error": e}`, with `e` the first failure in this order:

| `e` | When | Extra fields |
|---|---|---|
| `short` | no byte at all | |
| `no_sync` | the first byte is not `0xA5` | |
| `short` | fewer than 3 bytes | |
| `bad_nch` | `n_ch` (byte 2) outside 8-16; judged before the length, so 3 bytes are enough | `n_ch` |
| `short` | fewer than 7 + 2·`n_ch` bytes | |
| `bad_crc` | the CRC in the frame differs from the CRC recomputed over bytes 1 to the one before it | `got` (in the frame), `want` (recomputed) |

Bytes after the frame's last are not read. Frames with `n_ch` 0, 7, 17 and 255 are cases here with
a correct CRC: a hub never sends one, and the board must refuse each (§8.3).

### `stream`: a byte stream through the receiver

`expect`: `{"results": [...], "resync_candidates": n}`: every result the receiver gives for the
stream, in order, each in the `frame` kind's form (only `bad_nch` and `bad_crc` occur), and its
count of failed sync candidates. **The receiver's rule** (agreed with wl-sync, 2026-12-19):

1. Hunting, every byte other than `0xA5` is skipped (the hub's idle `0x55` among them).
2. A `0xA5` begins a candidate frame. Its third byte, `n_ch`, is judged at once: outside 8-16 the
   candidate fails (`bad_nch`). Otherwise it ends 7 + 2·`n_ch` bytes after its `0xA5` and is
   judged by its CRC: a good frame, or a failed candidate (`bad_crc`).
3. After a good frame, hunting resumes after its last byte. After a failed candidate, hunting
   resumes at the byte after its `0xA5`: the candidate's other bytes are scanned again, so a frame
   cut short never swallows the good frame behind it.
4. **`resync_candidates`** counts every candidate that fails, those found while scanning bytes
   again included (`stream_cut_frame_holding_a5_then_good` gives two, then the good frame). It is
   purely diagnostic. It is **not** the board's bad-frame count: `bad_frames` is per tick, at most
   one per tick period, with a reason code, and is defined in the design's §8.7. It needs the tick
   clock, which a byte stream does not carry, so no golden case holds it.
5. A candidate still incomplete when the stream ends gives nothing.

The cases: idle bytes, two frames back to back, a frame cut short with no gap after it, and a good
frame (good, good, failed, good); a frame whose bytes hold `0xA5` (one frame); a cut frame holding a
false sync; a frame with `n_ch` 17, then a good one; a stray `0xA5` right before a frame; frames of
8, 16 and 8 channels back to back; a stream that ends mid-frame.

### `command`: one command run (§8.5, §8.7)

`hex` is one run of flagged chunks exactly as the board sends them, one chunk a byte (bits 5..0
of the tick byte; bits 7..6, `frame_lo`, are zero here), without the idle chunks around it.
`expect` is the hub's verdict on the run when an idle chunk precedes and follows it:

```json
{"verdict": "accepted", "op": "PD_THRESH", "pd1": 819, "pd2": 819, "opcode": 1, "check": 2, "result": 0}
{"verdict": "accepted", "op": "PING", "opcode": 2, "check": 2, "result": 0}
{"verdict": "rejected", "why": "bad_length", "opcode": 2, "check": 2, "result": 3}
```

`opcode` and `check` are the data bits (4..0) of the run's first and last chunks (for a run of one
chunk, both are that chunk's), and `result` is the code sub-slot 13 acknowledges: 0 accepted,
1 `bad_check`, 2 `unknown_opcode`, 3 `bad_length`. Rejections are judged in this order, the first
match wins (§8.7): an opcode other than 1 or 2 (0 included) is `unknown_opcode`, whatever the run's
length or check; a run length other than 2 + the opcode's payload chunks (PD_THRESH 5, PING 0) is
`bad_length`; a check other than (opcode + every payload chunk's data value) mod 32, or a PD_THRESH
pad bit not zero, is `bad_check`. **For an accepted case, encoding the command must give the hex
exactly**: that is the board's side. The rest are the hub's, and show what the board will read in
sub-slot 13.

One accepted case is a fault on purpose: `command_pd_thresh_819_2048_two_bits_flipped_passes` is
§8.7's example, PD_THRESH(819, 2048) with bit 0 of its second and fifth chunks flipped, which passes
the mod-32 check and sets 563 and 2080. No hub can refuse it; the board's read-back of sub-slots
11-12 (§8.7) is what corrects it.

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
item of §8.4:

```json
{"fw": [2, 3, 4], "unit_id": 2309737967, "tick_to_sample_ns": 291, "fir_delay_100ns": 69,
 "bay_mv": [7400, 7210], "power_bits": 421, "charge_pct": [81, 255], "temp_decic": -125,
 "thresholds": [{"code": 819, "default": true}, {"code": 2048, "default": false}],
 "ack": {"opcode": 1, "check": 24, "result": 0, "accepted": 9},
 "amb_exponent": 11, "amb_mantissa": 839905, "amb_conv": 7, "nm_flags": 33, "clip_flags": 128,
 "reasons": [1, 0, 6, 2, 0, 3, 4, 5], "lost_ticks": 17, "rejected": 200, "phantom_100ua": [48, 201]}
```

| Field | Sub-slot, bits (§8.7) |
|---|---|
| `fw` | major, minor, patch: 0 bits 7..0; 1 bits 15..8 and 7..0 (sub-slot 0's high byte is the format version, `1`) |
| `unit_id` | 2 (bits 15..0), 3 (bits 31..16); `0xFFFF_FFFF` = no valid unit block |
| `tick_to_sample_ns` | 4; `0xFFFF` = not yet measured |
| `fir_delay_100ns` | 5, 0.1 µs |
| `bay_mv` | 6, 7, mV; 0 = absent |
| `power_bits` | 8 bits 8..0: 0-3 bay A present, supplying, low, critical; 4-7 bay B; 8 USB power |
| `charge_pct` | 9 bits 7..0 bay A, 15..8 bay B; 255 = unknown |
| `temp_decic` | 10, 0.1 °C, two's complement (signed here) |
| `thresholds` | 11, 12: `code` bits 11..0, `default` bit 15 (the hub's own default) |
| `ack` | 13: `opcode` bits 15..11, `check` 10..6, `result` 5..4 (as the `command` kind's), `accepted` 3..0 (mod 16) |
| `amb_mantissa`, `amb_exponent` | 14 mantissa bits 15..0; 15 bits 3..0 mantissa bits 19..16, bits 7..4 exponent |
| `amb_conv` | 16 bits 3..0 |
| `nm_flags`, `clip_flags` | 19 bits 7..0 and 15..8, bit k = channel k |
| `reasons` | 20 (channels 0-3), 21 (4-7): channel k's reason in bits 4(k mod 4)+3..4(k mod 4) |
| `lost_ticks`, `rejected` | 22 bits 7..0 and 15..8 |
| `phantom_100ua` | 23 bits 7..0 mic 1, 15..8 mic 2, 0.1 mA |

Every other bit, and sub-slots 17, 18 and 24-63, are zero. Each case's fields fit their bits, so
the case holds both ways: the hub's layout of the state gives the hex exactly, and the board's
reading of the hex gives the state, every field of it. The cases: a distinct value in every field;
every field zero (only sub-slot 0's format version is set, `0x0100`); every field at the top of its
width; no valid unit block, no measured delay, charge unknown, both thresholds at the hub's default
819 and no command yet; PD_THRESH(819, 819) accepted, the same codes with bit 15 clear (which is
why the board's read-back compares bit 15, §8.7); a rejected command after five accepted, the
coldest temperature the field holds and two channels not measured.

## What the hub's tests add

`firmware/link/tests/frame.rs` also feeds 200 runs of 1000 random bytes, each followed by the first
`stream` case, through the receiver and requires the case's results to come out whole and in order
after the garbage's own; `tests/test_golden.py` does the same with the reference.
