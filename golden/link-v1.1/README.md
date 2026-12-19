# Golden files: the hub link, format v1.1

`cases.json` holds byte-exact cases of the fiber link between wl-xhub and wl-sync's board, format
v1.1, as the design's §8 defines it (`docs/superpowers/specs/2026-12-19-wl-xhub-design.md`, with
§8.7, the details agreed with wl-sync on 2026-12-19). Both firmwares must reproduce every case:
the hub's (`firmware/link/tests/frame.rs` here) and wl-sync's board's, which copies this folder
at a named commit of this repository.

**Stability: provisional** (`wl.yaml`, `hub-link-golden`). One rule the `stream` cases pin, the
receiver's resync below, is asked of wl-sync and not yet agreed (`docs/asks/wl-sync.md`). Until
wl-sync copies the folder, cases may be added, and the `stream` cases change if its answer changes
that rule; once it has copied them, no case changes. A change to the format is a new version in
§8, agreed with wl-sync, and a new folder (`golden/link-v1.2/`).

## How the file is made

`python3 tools/make_golden.py` writes `cases.json` from `tools/linkref.py`, a plain Python reading
of §8 written from the text alone, never from the Rust. The inputs are fixed values in
`make_golden.py`: no randomness and no clock, so a rerun writes the same bytes, and
`python3 tools/make_golden.py --check` (run by `tests/test_golden.py`) fails if the file is not
current. Never edit `cases.json` by hand.

## Format

A JSON list, one case a line. Each case is `{"name", "kind", "hex", "expect"}`:

- `name`: unique, stable; say it when reporting a failure.
- `kind`: `crc`, `tick`, `frame` or `stream` (below). Later tasks of the build add `command`
  (the flagged command chunks, §8.5) and `slow` (the slow word's sub-slots, §8.4).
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

`expect`: `{"results": [...]}`, every result the receiver gives for the stream, in order, each in
the `frame` kind's form (only `bad_nch` and `bad_crc` occur). **The receiver's rule:**

1. Hunting, every byte other than `0xA5` is skipped (the hub's idle `0x55` among them).
2. A `0xA5` begins a candidate frame. Its third byte, `n_ch`, is judged at once: outside 8-16 the
   candidate is a bad frame (`bad_nch`). Otherwise it ends 7 + 2·`n_ch` bytes after its `0xA5`
   and is judged by its CRC: a good frame, or a bad one (`bad_crc`).
3. After a good frame, hunting resumes after its last byte. After a bad frame, hunting resumes at
   the byte after the candidate's `0xA5`: the candidate's other bytes are scanned again, so a frame
   cut short never swallows the good frame behind it.
4. Every candidate that fails is one bad frame, those found while scanning bytes again included
   (`stream_cut_frame_holding_a5_then_good` gives two bad frames, then the good one).
5. A candidate still incomplete when the stream ends gives nothing.

The cases: idle bytes, two frames back to back, a frame cut short with no gap after it, and a good
frame (good, good, bad, good); a frame whose bytes hold `0xA5` (one frame); a cut frame holding a
false sync; a frame with `n_ch` 17, then a good one; a stray `0xA5` right before a frame; frames of
8, 16 and 8 channels back to back; a stream that ends mid-frame.

## What the hub's tests add

`firmware/link/tests/frame.rs` also feeds 200 runs of 1000 random bytes, each followed by the first
`stream` case, through the receiver and requires the case's results to come out whole and in order
after the garbage's own; `tests/test_golden.py` does the same with the reference.
