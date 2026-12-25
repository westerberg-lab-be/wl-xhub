# wl-xmultitap: the booth sensor hub — design

**Status:** APPROVED by the PI, 2026-12-19 ("Approve, write the plan"). Moved into this repository,
then named wl-xhub, the same day; the build plan is `docs/superpowers/plans/2026-12-19-wl-xmultitap.md`.
**Amended 2026-12-19:** two monkey inputs, a lever and a button (the PI's decision, relayed by
wl-sync), and with them link format v1.2 (§5.6, §8.8), agreed with wl-sync the same day.
**Amended again 2026-12-19, before v1.2 was built:** the lever is a position sensor with a pressed
bit (PI, "Position + pressed bit", via wl-sync). Its position is channel 8, so a v1.2 frame carries 9
channels, and its threshold travels in a new command, LEVER_THRESH (§5.6, §8.3–§8.5, §8.8). Since no
v1.2 frame has been sent, these changes go into v1.2 itself.
**Amended 2026-12-19 (Task 13, the front ends drawn):** the mics' band decided by the PI (§6, XH-020);
the joystick's and lever's anti-alias is the ADC's own filter (§5.3, §5.6); the photodiodes' TIA and
filter values and the whole path's response at 10 kHz (§5.4). Details in `docs/hardware/parts.md`,
"Front ends".
**Amended 2026-12-23 (the whole-build review's findings 2 to 10):** what the firmware does when the converter,
the I²C bus, the threshold DAC or the clock fails (§5.5, §7, §8.5, §11). The link format is unchanged.
**Amended 2026-12-23 (the final review's finding 1):** the lever's and button's circuit (§5.6): each input is
watched for its own cable's faults, so a fault of one no longer voids the other (§8.8, §11). The firmware holds the rule. The link's format is
unchanged.
**Amended 2026-12-25 (XH-120): link format v1.3.** The booth's air, door and spare switch in the slow word (§5.5, §8.4, §8.7), the command
SLOW_BUS for the noise test (§8.5), and the rule for later versions agreed with wl-sync (§8.8). wl-sync's decoder is not written yet (XH-124).
**Sources:** the PI's decisions in the 2026-12-19 brainstorm, the link format v0 as checked by
wl-sync's designer that day, the input requirements collected since 2026-12-14, Earthworks' M23 G2
data sheet, TI's OPT4001 data sheet, and the booth-fiber survey of 2026-12-14.

**Marks.** *PI* is a decision the PI made; his words are quoted. **[call]** is this document's own
engineering choice, which the builder may revisit with a reason. **ARITH** is arithmetic, not a
measurement. **TARGET** is a goal to be measured. **UNVERIFIED** means not checked against a primary
source. A maker's figure carries its source and the date it was read. **No speed, latency or noise
figure here is a claim about the built hub**; each becomes one only when a script in the repository's
`tools/` measures it and the result is committed under `docs/measurements/`.

---

## 1. Intent

The hub is a battery box inside the electrically shielded booth. It digitizes nine sensor signals,
the monkey's lever position among them, reads the monkey's button, and sends them out over fiber. Two reasons drive it:

1. **No copper across the booth wall.** The PI ruled on 2026-12-14 that every crossing except the
   Intan and Neuropixels cables is fiber, the microphones included. A dielectric fiber keeps the
   shield; a copper conductor through the wall turns the waveguide into a coaxial feed.
2. **One clock for the whole record: the NI's.** The hub never chooses when to sample. Every sample
   is taken at an instant set by a tick sent in from the sync box (wl-sync), and the sync box turns
   the samples back into analog voltages that the NI records. The board's frames run on its MCU's
   crystal and the NI on its own timebase, **not locked** (wl-sync's ruling, 2026-12-19: the
   recording NI's D GND is deliberately unconnected, rule G-16, and the NI stays the lab's master).
   So:
   - **event timing does not drift:** every signal reaches the NI with a fixed latency and is
     timestamped on the NI's clock;
   - **the phase between the DAC staircase and the NI's samples slides** by up to one frame (20 µs)
     of jitter, which does not accumulate.

This is the pattern of the battery EEG amplifiers used inside MRI scanners: digitize inside, fiber
out, clock from outside (Brain Products BrainAmp MR with its SyncBox; TDT PZ5. Maker pages, read
2026-12-14).

## 2. Goals, non-goals, anti-goals

**Goals**
- Eight channels, all at the full frame rate (50,000 frames/s), all sampled at one instant per frame:
  mic 1, mic 2, Tilt, joystick X, joystick Y, photodiode 1 waveform, photodiode 2 waveform, ambient
  light (PI, 2026-12-19).
- Two monkey inputs in the booth, a **lever** and a **button**, on a booth connector each, each sent as
  one bit per frame with its own "not measured" bit (PI, 2026-12-19, via wl-sync; §5.6, §8.8). The
  **lever is a position sensor** (a potentiometer or a Hall sensor; the part is not chosen): its
  position is a ninth channel, **channel 8**, at the full frame rate, and its pressed bit is derived
  from that position in the hub (PI, "Position + pressed bit", 2026-12-19, via wl-sync). The button
  is a plain switch. They are inputs only: the hub decides nothing from them.
- Four fibers: clock and commands in, data out, PD1 "light on" edge, PD2 "light on" edge (PI).
- A failure always reads as "not measured" at the sync box, never as a plausible wrong value or a
  wrong onset time. (The booth's cable meets this but for a few cases; §5.6 names them, "Not covered".)
- A session never stops for a battery: two hot-swap packs (PI).
- Room to add sensor channels later without a new link format or new fibers (the reason the PI gave
  for 25 MBd).

**Non-goals** (PI, 2026-12-19): the Juicer (its three lines stay separate fibers), the speakers
(their own mains receiver), the eye box, the cameras. The hub carries no stimulus and no reward.

**Anti-goals**
- No clock of the hub's own deciding when samples happen.
- No mains connection, ever, and no USB cable connected during a session.
- No welfare-critical function. If a later channel would make the hub part of reward, fluid or
  stimulation, that is a new design and a welfare review.
- No light visible to the animal from the hub.

## 3. Constraints

- **Inside the shielded booth, on battery.** Sony NP-F-type packs, port-less, or with nothing ever
  plugged into a seated pack's port: a USB cable bonds the pack's negative to the cable's ground
  (wl-xtilt's grounding note).
- **The sync box's side is settled** (wl-sync amendment 2 and its rev B checks, 2026-12-19): eight
  TI DAC81404 channels at ±5 V; on link loss every channel is driven to the **−5.0 V sentinel**
  within 5 ms by hardware; real samples are clamped to ≥ −4.75 V; any reading ≤ −4.90 V means **not
  measured**. The board's firmware runs on an RP2354A and decodes the link in PIO.
- **Reconstruction on the board** (Sync, 2026-12-19, rev B netlist; the link format is unchanged by
  it): firmware 2× interpolation, so the DACs update at 100 kS/s and images sit at 100 kHz ± f; a
  2-pole reconstruction filter added on each channel that has none today (Tilt, joystick and
  ambient pass through an INA105 with no filter); PD1 and PD2 keep their 14.6 kHz pole, with a check
  on whether they need a second; the mics keep their 20 kHz filters. The NI scans each channel at
  60,000 S/s (the PI's choice; 16 × 60 k = 0.96 MS/s). Bandwidths given to Sync:

  | Channel | Bandwidth |
  |---|---|
  | Tilt | ~10 Hz (DC levels matter) |
  | Joystick | 100 Hz (200 Hz edge) |
  | Ambient | ≤ 50 Hz |
  | PD waveforms | ~10 kHz |
  | Mics | 20 kHz |
  | Lever position (channel 8) | 100 Hz, as the joystick (§5.6) |
  | Button | switch (one bit per frame in the digital word, §8.8; not a DAC channel) |

  The lever's position reaches the NIs as an analog line, like the other channels; the button as a
  three-level signal; the lever's pressed bit as edges logged by the board's MCU. All three are
  wl-sync's (§8.8, "Downstream").
- **Hardware link-lost obligation** (wl-sync): the hub must put a rising edge on the board's
  receiver at least every 0.5 ms, or the board's one-shot declares the link lost.
- **Output polarity on three channels** (wl-sync): PD1, PD2 and ambient are unipolar positive
  (0 V and up), so −5.0 V is never a real reading on them. The joystick and the lever's position
  also stay above −4.75 V.
- **Tilt's contract** (wl-xtilt interface note at 649a59d): 0 V dead, 0.125 V swap marker,
  ≥ 0.250 V live, thresholds near 62 and 187 mV; a pulled cable must read dead.
- **Licenses** (PI: "wl-xhub, public"): code Apache-2.0, board CERN-OHL-P.
- **Units:** boards from PCBWay, 5 made with 1 assembled (lab standard). The first assembled hub is
  rig 1's; the second is assembled after the first passes stages L1–L4 (§13). The schedule follows
  the availability of wl-sync's rev B board and is not dated here.
- **Fiber runs [call]:** as the copper runs were (wl-sync §5.6), about 2–3 m from the sensors to the
  wall and 1–2 m from the wall to the sync box. Plastic fiber loses up to 0.27 dB/m (Sync's worst
  case, 2026-12-19), at most about 1.4 dB over 5 m (ARITH), plus any wall coupler.
- **Real-time code in a compiled language** (lab rule): the hub firmware is Rust, like the board's.

## 4. Approaches considered

| Approach | What it is | Trade-off | Outcome |
|---|---|---|---|
| **A. 5 MBd ST link, mixed rates** | The board's existing HFBR-1414TZ / HFBR-2412TZ pair on glass fiber, 8N1 | One optical family, fail-safe open-collector receivers. But 8N1 at 5 MBd carries 4 Mb/s, and 8 × 50 kS/s × 16 b is 6.4 Mb/s (ARITH), so channels must share: mics 48 kS/s, PD waveforms 24 kS/s, a slow shared slot. Two rate classes complicate the format and the DACs, and leave no room to grow. | Fallback only; the PI had seen it. |
| **B. 50 MBd Versatile Link pair** | Broadcom AFBR-1624Z (Tx) and AFBR-2624Z (Rx), 1 mm plastic fiber, NRZ 8N1 | All 8 channels at full rate with room to spare. Costs a second optical family on the board, and the receiver is push-pull with no published unpowered level, so it is unfit for edge lines (those stay on ST). Faster bits mean tighter decode timing. | **Chosen.** The PI: "Ask Sync, swap if it fits"; Sync made the swap (rated DC–50 MBd, per Sync, 2026-12-19). |
| C. Commercial audio over fiber | MADI / ADAT / Dante interfaces, or an analog link such as Sescom SES-X-FA2 | Digital audio links bring a **second clock domain** and a recorder outside the NI. Analog links keep one clock but supply no phantom, run about 4 h on a 9 V battery, and put a receiver box outside rather than on the board. Covers only the mics. | Rejected 2026-12-14. |

**Line rate within B.** Sync proposed 12.5 MBd, judging it enough: the 21-byte v0 frame used 84 %
of it. The PI chose **25 MBd** ("Hub link at 25 MBd", 2026-12-19) for headroom, so that later
sensor channels fit in the same frame. Sync confirmed 25 MBd on the RP2354 the same day. The board's
hardware is unchanged: the rate is a firmware constant. The cost is bit timing: 6× PIO oversampling
at 150 MHz gives a 40 ns bit with about 5 ns of margin at bit center (Sync's arithmetic), workable
but tighter than 12.5 MBd's 12×. **The line rate is a named constant in both firmwares**, so falling
back to 12.5 MBd is a one-line change at each end (§13, test L1). **Format v1.2 strains that
fallback:** its frame of 9 channels is 27 bytes, 21.6 µs at 12.5 MBd, longer than the 20 µs frame
(ARITH, §8.3). wl-sync's preference (2026-12-19) is to keep the fallback by sending the digital word
in alternate frames, in the slow word's place, each frame marked by a layout flag (§8.3). Whether to
keep that fallback or drop it is decided after test L1 (XH-008).

## 5. Inputs and front ends

The hub's front ends condition each sensor so that the 16-bit code it sends is the voltage the board
should recreate (§8.3). Every analog input is protected against ±15 V and ESD at its connector **[call]**.
Since Task 15j that holds for the mic inputs with the hub off too (either sign), and for −15 V put suddenly on
every mic pin at once, but for some 25 µs outside one regulator's rating (SIMULATION; `docs/hardware/parts.md`, "The
phantom feed and its sense").

### 5.1 Microphones 1 and 2 (XLR)
- **Decided (PI):** XLR, balanced all the way into the hub; **"12 V phantom in hub"**; fixed gain
  **"x34, clip ~114 dB"**; the mics bought must be the **Earthworks M23 G2**.
- **Why G2 only:** Earthworks' own G2 data sheet (11/2025, read 2026-12-19) specifies P12 at 4.8 mA
  and P48 at 7.2 mA, max SPL 133 dB at P12 (140 at P48), "audio performance is not otherwise
  affected". The earlier M23 is specified at 24–48 V only and cannot be used.
- **Mic facts (same sheet):** 10 mV/Pa ±2 dB at 1 kHz; self-noise 23 dBA; 5 Hz–23 kHz ±1 dB; minimum
  load 1 kΩ; output impedance not published (UNVERIFIED).
- **Levels (ARITH):** ±5 V at ×34 clips at 14.7 Pa peak, 114.3 dB SPL; the −4.75 V clamp makes the
  negative clip 113.9 dB. One 16-bit step (153 µV over ±5 V) has 44 µV rms quantization noise, about
  16 dB SPL at the mic, below its 23 dBA self-noise (2.8 µV at the mic, 96 µV after ×34).
- **Left to the builder:**
  - the phantom supply: a small boost from the pack bus to 12 V, filtered, with feed resistors per
    IEC 61938 P12 (680 Ω per leg, UNVERIFIED here; the builder reads the standard). *Task 13:* drawn
    at 680 Ω 0.1 % from +12V_PH, still UNVERIFIED: the standard could not be read (XH-004);
  - the preamp: a low-noise differential stage with phantom-blocking capacitors and the input
    protection its maker's phantom note shows. The THAT 1512 was the candidate on 2026-12-16
    **[call]**. Its output drives the ADC's anti-alias filter directly, with no line driver. *Task 13:*
    THAT 1512 with its maker's Figure 5 phantom circuit, RG 150 Ω, gain 33.83 (−0.49 % from ×34,
    ARITH), its T-bias raised to 10 kΩ legs so the mic sees at least 1 kΩ;
  - **phantom current sense per mic [call]:** a mic drawing far below 4.8 mA (absent or open) makes
    that channel "not measured" (§11), and the current is reported in the slow word.

### 5.2 Tilt (BNC)
- **Required (wl-xtilt):** range 0.250 V rest to 5.000 V full scale; three levels survive end to
  end; Tilt's output clamps to +5.5 V; only a ~1 MΩ receiver has been checked in its simulations.
- **[call] A unity-gain precision buffer** behind the BNC, so the 1 MΩ pull-down below is the only
  load Tilt sees, as in its checked case. (The ADC's own 1 MΩ input in parallel would halve it.)
- **Must:** a 1 MΩ pull-down from the input to hub analog ground, so an unplugged or broken cable
  reads 0 V, dead, never live (wl-xtilt).
- **DC accuracy:** the swap-marker window is ±25 mV and the booth-fiber survey set ≤ ~5 mV end to
  end. **[call]** The hub calibrates its own offset and gain per unit (constants in flash, two points,
  0.125 V and 4.000 V) so the sent code matches the voltage at the BNC to ≤ 2 mV; the board calibrates
  its DAC. Anti-alias: a first-order low-pass near 1 kHz **[call]** (Tilt's content is ~10 Hz).
- A Tilt pack swap and a hub pack swap are independent; the hub's packs obey Tilt's port rule.

### 5.3 Joystick X and Y (BNC)
- **[call] BNC analog inputs only.** The joystick brings its own battery, as wl-sync's breakout
  design lists it (battery-powered, in the booth; ~1 kHz, its §9.3); the hub does not power it. The
  part is chosen later, outside this design; the hub asks only that its output stay within −4.75 V
  to +5.0 V.
- **[call]** Input impedance ≥ 100 kΩ, single-ended, referred to hub ground. Anti-alias: second
  order, group delay ≤ 1 frame (20 µs), as the v0 bound assumes. **Task 13 [call]: the ADC's own
  third-order low-pass is the anti-alias filter, and no second filter is fitted.** It is in every
  channel's path and cannot be bypassed, it alone is 19.9 µs of group delay (ARITH; 19 µs typical,
  TI SBAS642A p.9), and it rejects more than a 20 µs second-order filter would (−29.2 against −25.6 dB
  at 49 kHz, ARITH, `tools/frontend_response.py`). So the hub's anti-alias term in the joystick's
  budget is that filter's, already counted in XH-021; wl-sync's separate 20 µs term goes. Its cutoff
  has no limits: 10 % low would be 22.1 µs (ARITH), which test L4 would show. The front end: 1 MΩ to
  ground, 10 kΩ into a unity-gain follower that drives the ADC.
- Task-facing: the bound from sample instant to the board's DAC settled is **≤ 100 µs at the 99.9th
  percentile, TARGET** (agreed with Sync; it carries it as a firmware target).

### 5.4 Photodiodes 1 and 2 (BNC): amplifier, waveform and edge
- **Decided (PI, 2026-12-14):** amplified in the hub; waveform in the stream; each photodiode's
  "light on" edge on **its own ST fiber**, not through the stream. Sensors: Thorlabs FDS100 (bare Si,
  13 mm², photovoltaic) at the screen patches, PD1 the task patch, PD2 the flip patch.
- **The amplifier moves in from the sync board unchanged:** OPA2197 transimpedance, 180 kΩ feedback
  for about 2.0 V at peak white, with a trim position left unpopulated (wl-sync's design).
- **Waveform path:** the TIA output, low-passed near 20 kHz (second order **[call]**), to the ADC.
  Unipolar: 0 V dark, positive with light. *Task 13:* the TIA's feedback capacitor is 10 pF, not
  wl-sync's 22 pF (its pole moves from 40 to 88 kHz), and the filter is a Sallen-Key at 22.9 kHz,
  Q 0.91, which lifts 10 kHz by +0.23 dB against the board's droop (ARITH). **The whole path at the
  NI at 10 kHz** (Task 13's ruling, the PI's "Make it flatter": within 1 dB at the worst corner): hub
  +0.10 dB at its worst corner and board −0.66 dB at its worst mixed corner (wl-sync breakout-rev-b
  9fd0a1d), −0.56 dB together; −0.77 dB if the ADC's cutoff, which has no limits, is 10 % low;
  about −0.2 dB nominally. The hub's waveform delay is 32 µs at 1 kHz, the ADC's filter included
  (ARITH, `docs/hardware/parts.md`).
- **Edge path [call]:** the comparator watches the TIA output **before** the anti-alias filter, so the
  edge carries no filter delay. 100 pF at the comparator's input, against the clock lines' kicks,
  delays both edges by **0.7 µs (CALC**, Task 15j; the HFBR parts add their own, below), inside the edge
  delay test A4 measures and far under the 1 ms edge-dead window. Fixed hysteresis, chosen so a slow edge cannot chatter, and recorded
  per unit. Its threshold comes from a 12-bit DAC set by `PD_THRESH` (§8.5).
- **Edge transmitter:** HFBR-1414TZ, 820 nm, threaded ST, 50/125 µm glass fiber. **Fiber lit = light
  above threshold**, so a dark fiber reads "no light" at the board, as wl-sync's rev B specifies. The
  board's HFBR-2412TZ lit window is −24.0 to −10.0 dBm (wl-sync); the builder sets the LED current so
  the received power sits inside that window over the fiber lengths used, not higher than needed.
- **Maker figures:** the HFBR parts add 50–140 ns (typical to maximum) and up to 30 ns of pulse-width
  distortion; fiber adds about 5 ns/m (Broadcom AV02-0176EN, AV02-1501EN, read 2026-12-14).
- The edge lines keep working while the clock link is down: they need no tick.
- **A dead or pulled edge fiber gives a missing onset, never a wrong one:** it reads "no light" at
  the board and carries no flag of its own. (Pulled while lit, it makes one false "light off" edge.)
  **[call] No hardware change to the hub; three checks catch it:**
  1. the board taps the PD1 and PD2 edge lines on spare U78 pins (Sync, 2026-12-19), so its firmware
     cross-checks each PD waveform against its edge line: a clear step in the
     waveform above the threshold in force, with no edge within a set window (1 ms **[call]**), sets
     "edge line dead" for that photodiode in the board's status to the CM5 (wl-sync to implement);
  2. wl-xcon's session-start flash check (its backlog XC-644) catches it before any trial;
  3. offline, wl-xpreproc can run the same waveform-against-edge check over the whole session.

### 5.5 Ambient light (digital)
- **Decided (PI, 2026-12-14 and 2026-12-19):** a digital lux sensor, not BNC; calibrated lux from
  starlight to daylight; the 850 nm and 940 nm lamps must not read as light; mounted at the animal's
  head height, facing as the animal faces; "ambient light in hub is fine"; at least 40 readings/s,
  100/s preferred. **Part (PI, 2026-12-19): "OPT4001 if IR-blind"**: TI's fast, eye-matched OPT4001,
  with no separate IR channel, provided its data sheet shows negligible response at 850 and 940 nm.
- **What TI's data sheet shows** (SBOS993A, Dec 2022 revision, read 2026-12-19):
  - "Infrared response, 850nm Near Infrared": **0.2 % typical**, no minimum or maximum, and the table
    does not say what the 0.2 % is relative to (§7.5, p. 6);
  - **no figure at 940 nm.** Figure 7-1 (spectral response, linear scale, 300–1000 nm, p. 8) reads at
    zero from about 750 nm on, within what a linear plot can show (about 1 %);
  - whether this is negligible depends on the lamps' irradiance at the sensor. If the 0.2 % is
    relative to the 550 nm peak, 1 W/m² of 850 nm light would read about 1.4 lux (ARITH:
    0.002 × 683 lm/W), which matters in a dark booth.
  - **PI, 2026-12-19: the data sheet's IR figure "is good enough".** No figure is asked of TI;
    test A5 still checks the first unit with the lamps on.
- **Rate and resolution** (same sheet, Table 8-6, SOT-5X3): conversion time 0.6 ms to 800 ms in 12
  steps. **[call] 6.5 ms by default** for 100 readings/s; its finest step is then **0.056 lux**.
  Finer steps need longer conversions (0.0035 lux at 100 ms, 10/s), so starlight levels are not
  resolved at 100/s; **PI, 2026-12-19: 0.056 lux steps at 100/s are "Fine".** The conversion time is a hub setting reported in the slow word.
- **[call]** The sensor sits on a small board on a cable from the hub, on I²C through a differential
  I²C buffer, since head height and the hub's place differ. *Task 13:* NXP PCA9615 at each end,
  shielded Cat 5 with latching RJ45 plugs, its 5 V from the hub through a current-limited switch
  whose fault the MCU reads (GPIO22); the board is `hardware/amb/` (OPT4001 at address 0x44, its own
  3.3 V regulator).
- **Scale on the link [call]:** V = 0.5 V × (log10(lux) + 4), clamped to 0–5 V: 0 V at 10⁻⁴ lux or
  below the sensor's floor, 0.5 V per decade, 4.53 V at 117 klux (ARITH). Between readings the hub
  holds the last value; the raw result (exponent and mantissa) and the conversion time travel in the
  slow word, both parts of one reading in sub-slots 14 and 15. A reading older than three conversion
  periods makes the channel "not measured".
- **An all-zero result is not a reading.** The sensor's result registers hold 0 from its reset until its
  first conversion ends (SBOS993A §8.6.1.1, §8.6.1.2, §8.3.3.1, read 2026-12-23), with a check that
  passes. The hub passes over such a result. In real darkness only one conversion in 16 gives one (its
  4-bit counter at 0), and the reading before it stands. After four turns with no new conversion the hub
  configures the sensor again **[call]**.

- **Booth climate and door, on the same small board** (the PI, 2026-12-25): temperature, humidity and the door, one spare connector on
  the slow bus and one spare switch input; no light color, CO2 or pressure. The hub's board does not change, and a small board of
  revision A still works with it. The air sensor (HDC3120, analog) sits on a third small board, `hardware/air/`, on a short lead,
  away from the ambient board's warmth. A switch has four readings: closed, open, lead cut, lead shorted; the last two are "not
  known", never open or closed. The spare bus connector's two signal links stay unfitted until something uses it. No light source on
  either board. Circuit, addresses and bands: [parts.md](../../hardware/parts.md), "The booth's switches and air".
- **What the firmware makes of them (v1.3).** The door is read 20 times a second, the spare switch 10, the air once **[call]**. A switch's
  state stands once two readings in a row give it; four in a row with no two alike are "not known", as is a voltage between the bands. Each
  change from closed to open is counted, so an opening the record's reader did not catch is still seen; one shorter than two readings is not. A value older than three of its
  periods, or whose converter does not answer, is not measured (§11, reasons 1 to 3). Neither temperature nor humidity is measured when
  any of three is off: the sensor's supply outside 3.00 to 3.40 V **[call]** (3.13 to 3.36 V is what its parts can give, ARITH); the humidity's share
  of that supply outside **9 to 91 %**, because the sensor's own scale puts 0 %RH at 10 % and 100 %RH at 90 %, so real air never leaves
  that band; or the temperature outside **0 to 50 °C [call]**, a share outside 0.306 to 0.534 (ARITH), which has a reason of its own (8). The bands
  are what tells a cut wire from air (ARITH, [parts.md](../../hardware/parts.md)): with the ground wire cut the temperature reads 0.69 of the supply or
  more, and with its own wire cut 0.94; both are reason 8, but the ground's can also be 2 or 1, by the humidity, which is then not fixed. The humidity's wire cut, or the supply out of its band, is reason 2. The plug out, the
  temperature near the supply (over 85 % **[call]**) and the humidity near ground (under 5 %) at once, is reason 1. **With the supply wire cut the temperature can look normal**,
  and only the humidity can give it away: about 4.5 % by TI's typical figures, which nothing guarantees, so the limit stands as far off as real
  air allows and bring-up 5.15, which cuts that wire, must pass before the board is used.
- **What the firmware cannot see:** a poor contact in the air sensor's supply or ground wire shifts its readings with no sign of it (100 Ω: about
  0.7 °C low, or 1 °C high, ARITH); its humidity and temperature wires joined read as air; a cut door lead that is wet can read as "open" at 2 to 4 kΩ and as
  "closed" at about 350 to 610 Ω (ARITH).

### 5.6 Lever and button (booth connectors)
- **Decided (PI, 2026-12-19, via wl-sync):** the monkey's lever and button enter at the hub, on a
  booth connector, and travel in the frame's digital word (§8.8), one state bit and one "not
  measured" bit each. **The lever: "Position + pressed bit"** (PI, 2026-12-19, via wl-sync). It has
  a position sensor, a potentiometer or a Hall sensor (the part is not chosen); the hub samples its
  position as **channel 8** and derives the pressed bit (digital word bit 0) from it. **The button**
  is a plain switch (bits 1 and 9).
- **The ADC input is free.** The ADS8588S has eight inputs (§6). Seven carry analog channels: mic 1,
  mic 2, Tilt, joystick X and Y, and the two photodiode waveforms. Channel 7, ambient light, comes
  from the OPT4001 over I²C (§5.5), not from the ADC. So the eighth input is free, and the lever's
  position takes it. With it, every ADC input is used, and later channels come through the expansion
  header (§10).
- **The lever's front end is the joystick's (§5.3) [call]**, single-ended, referred to the hub's analog ground, but for its
  load: **6.8 kΩ, not ≥ 100 kΩ**, so that a broken position wire falls to zero within microseconds; the
  anti-alias is the ADC's own filter, as the joystick's (§5.3,
  Task 13), group delay ≤ 1 frame (20 µs); the
  conversion taken at the tick instant, with no digital filter (§6); protected against ±15 V and
  ESD at the connector. Its output must stay within −4.75 V to +5.0 V, as the joystick's must.
  **[call]** The hub supplies the sensor, from its own regulator (below), at
  no more than 5.0 V, so the position spans at most 0 V to +5.0 V, codes 0 to 32767: the span the
  defaults below assume. **Latency budget:** the joystick's, ≤ 100 µs from the sample instant to the
  board's DAC settled at the 99.9th percentile, through wl-sync's linear interpolator (§3), TARGET,
  test L4.
- **Channel 8 not measured:** `0x8000`, the −5.0 V sentinel, while the lever plug's presence pin
  reads open (reason 1, sensor absent) or, with the plug in, its fault line `BOOTH_FAULT_N` is low (below; reason 2, sensor fault),
  and **[call]** until both have read good for one whole lockout (§8.8), so a plug being pushed home
  does not flicker; also on an ADC fault (reason 4), as for every ADC channel. **What reasons 1 and 2 can and cannot tell.**
  With no lever plugged in the board holds `BOOTH_FAULT_N` low as well, so the presence pin decides: open is reason 1. A
  broken presence wire or a broken return also opens that pin, and no circuit here tells them from a plug that is out. So
  reason 1 means "no lever seen: unplugged, or its presence or return wire broken", and reason 2 "plugged in, but its
  supply, sense or position wire, or its sensor, is faulty". A plug just pushed home reads 2 for one lockout, since its line lets go last.
- **The pressed bit** comes from channel 8's code in each frame, through a comparator with
  hysteresis in firmware: it **sets when the position is at or above the threshold, and clears when
  the position is at or below the threshold minus the hysteresis**; between the two it keeps its
  state. Then §8.8's leading-edge lockout applies, as to the button. While channel 8 is not measured
  the comparator rests at released; its first measured reading sets it if at or above the threshold.
  **Bit 8 mirrors channel 8's not-measured state**, in the same frames. The comparator reads the
  filtered position, so the pressed bit carries the anti-alias filter's group delay (≤ 20 µs), as
  channel 8 does.
- **Threshold and hysteresis** are wl-xcon console settings, in ADC codes (channel 8's code, c ×
  5.000 V / 32768, §8.3). They travel as PD_THRESH does: the command **LEVER_THRESH** (§8.5), read
  back in slow-word **sub-slots 24 and 25** (§8.4), acknowledged in sub-slot 13; wl-sync's board
  resends on a mismatch (§8.7). **Defaults, in the unit block [call], unmeasured:** threshold at
  mid-span, **16384** (2.5 V), and hysteresis 5 % of the span, **1638** (0.25 V; ARITH: 0.05 × 32768 =
  1638.4); a 0 in the block means these. Both are to be set again once a real lever's travel is
  measured.
- **The connectors: two locking, sealed sockets on the hub's face (§10), one for each input** (the PI, 2026-12-23: "Two sockets (Recommended)"), of two kinds that do not fit each other.
  One header on the board feeds both. For the lever: the
  sensor's supply, that supply's sense, its position output, a return, and a **presence pin**. For the button: the switch
  contact, a return, and a presence pin. The button's presence wire joins its return at
  the switch; the lever's presence and sense wires join its return and its supply at the sensor. No plug means **not measured**. A presence pin per input is
  this document's [call], so either plug can be out while the other input stays measured.
- **A failure of the booth's cable reads as not measured, but for the cases under "Not covered" [call]** (§2; the final review's finding 1). The first circuit pulled
  both inputs up to a supply the cable carries, through a current-limited switch whose fault output waits 3 to 11 ms (SLVS841G
  p.7). A shorted or dead supply took the pull-ups down with it and read as a press for that long. **Two ways out were weighed.**
  (A) Keep the pull-ups there and watch that supply with a fast comparator: it catches the supply's faults, and none of the button's
  or the position's wires. (B) Take every input off the rail the cable can reach, and watch each wire for a level that no working sensor
  gives. **B is built:** it covers each fault below, for two comparator chips and a regulator more, and gives the lever a clean supply as well.
  - **The button is a supervised loop** from +3V3: 2.2 kΩ in the hub; at the switch, 732 Ω in series and 5.9 kΩ across the contact.
    **The contact is normally closed: a press opens it** (PI, 2026-12-23, "Button that opens"; `docs/asks/button-contact.md`), so that a wet film to ground
    looks like rest and never like a press. Released is a quarter of +3V3, pressed three quarters. A comparator against the half makes
    `BUTTON_N` (**`BUTTON_N` high = pressed**); two more, against an
    eighth and seven eighths, make `BUTTON_FAULT_N` (low = shorted or open: not measured). A press costs no added time.
    A broken wire also stands on the pressed side, so the fault line and the rule below, not the level, are what keep it from being a press.
  - **The lever's sensor must be ratiometric**, its output 10 to 90 % of its supply. The hub feeds it 4.97 V from a regulator of its own on
    the analog side, behind a resistor that holds a shorted cable to 31 mA. The supply comes back on a sense wire. `BOOTH_FAULT_N`
    is low while the position is outside 7 to 93 % of that, while the sensor's ground is lifted, and while the supply is outside about
    4.4 to 5.5 V or about to fall: one line for the lever, since each means the same.
  - **The rule for the firmware:** an input is not measured in a frame if its fault line reads low in the record of the frame's sample, in the
    record before it, or in the one after it. All three are in hand when the frame is built, so this adds no latency.
    `BUTTON_FAULT_N` concerns the button alone, `BOOTH_FAULT_N` the lever alone. A record that is missing, or whose word cannot
    be one, counts as a fault of both. **With the converter stopped** the firmware applies the same rule to its own reads of the pins
    at three ticks in a row: the last tick's state, with the fault line high in the read before it and in this tick's. So the button
    stays measured, up to two ticks (40 µs) late, and a fault still never reads as a press.
  - **Covered** (SIMULATION, `docs/hardware/parts.md`, "The booth's inputs"): the supply shorted to ground at either end, dead, or open; the
    return, the sense wire or the position wire open; the position on ground or on the supply; the button's wire shorted, open, or on 5 V; its
    return open; a plug pulled, half seated, or pushed in live. In every case no sample the hub uses holds a wrong level. The slowest flag
    for a cable fault comes in 9.9 µs; a dead supply is flagged after 6.4 ms, before the sensor's own supply moves. Test A6 measures it.
  - **Not covered**, each with every fault line high (ARITH, parts.md, "What is left"; nothing measured):
    - **A wet film to ground can hide real presses.** From 330 Ω to 3.3 kΩ (305 Ω to 3.6 kΩ at the worst) across the button's wire, a button
      held down reads as released, for as long as the film is there. Wetter, it reads as not measured. No film to ground is ever a press.
    - **A contact that does not close well is a steady press.** About 2 kΩ or more in the switch (dirt, corrosion, a broken lead between the
      contact and its resistors), or 1.5 to 14.7 kΩ in the wire's joints, reads as a button held down that nobody touches. A knock that opens the contact for
      an instant may read as a short press (UNVERIFIED; it depends on the switch).
    - **The button's wire on the lever's position wire (pins 2 and 9).** The lever's own voltage then stands on the button's wire: a false press while the
      lever is at 33 to 58 % of its supply, a release below that. The circuit cannot see it, so **the harness must
      not let it happen: the button's three wires and the lever's five run in two cables, each with its own jacket and its own
      shield** (parts.md, "The two booth cables"). A cut or crushed cable then meets a grounded shield first, which reads as not measured.
      **No plug holds both wires, so water in a plug cannot join them** (nor pin 2 to the lever's 5 V, where a film of 0.55 to 2.2 kΩ would be a press).
      They still meet at the board's header, inside the case, which is not sealed.
    - **The button's socket left open and wet** can read as a press (parts.md, "What is left"): an unused socket wears its cap. **A wet lever plug** can shift the lever's
      position without a flag; by how much depends on the sensor, which is not chosen.
    - A joint that opens the button's wire for only a microsecond or two, on a sample, could by calculation show the pressed level without its
      flag: one press of one lockout. Not simulated.
- **The input circuit's values** are in `docs/hardware/parts.md`. Each line has a series resistor and ESD protection at the
  connector, and its clamps lead to a rail the cable cannot reach. The sensor, the switch and their cables are insulated from any
  metal the animal touches, so the hub's ground does not reach the animal through them (§11, test
  B2).
- **The button not measured:** bit 9 is set while its presence pin reads open, or while `BUTTON_FAULT_N`
  is low by the rule above. While a not-measured bit is set, its state bit is sent as 0.
- **Sampling and debounce:** §8.8. Each input is read once per frame, at the frame's sample instant
  **[call]**; the lever's position is converted then, with the other ADC channels. An onset is
  therefore timed to the frame, as every analog channel is.

## 6. ADC and anti-aliasing

- **[call] One 8-channel simultaneous-sampling SAR ADC: TI ADS8588S.** TI's product page (read
  2026-12-19): 8 channels sampled simultaneously, 16-bit, 200 kSPS on all channels, ±10 V and ±5 V
  pin-programmable inputs, 1 MΩ input impedance, 5 V analog supply, parallel, byte or SPI interface;
  an on-chip low-pass of unstated cutoff. Its noise (SNR) was not read: UNVERIFIED, and it bears on
  test A1. *Read since (Task 12, SBAS642A):* the on-chip filter is third-order Butterworth, 16 kHz
  typical on ±5 V with no limits given, −6.8 dB at 20 kHz (ARITH); the A1 budget is in
  `docs/hardware/parts.md`. Alternative: the Analog Devices AD7606 family (UNVERIFIED; its page did not answer
  2026-12-19). All channels use the ±5 V range. Its eight inputs: mic 1, mic 2, Tilt, joystick X and
  Y, the PD1 and PD2 waveforms, and the lever's position (§5.6); ambient light is digital (§5.5), so
  no input is spare.
- **Decided (PI, 2026-12-19, XH-020): the mics stay on the ADS8588S's ±5 V range, and the mic FIR
  equalizes the ADC's own low-pass per hub, from that hub's bench measurement (test A2), keeping
  0–20 kHz flat.** A separate audio ADC and the ±10 V range were both declined. The design's taps
  (Task 14, Call 15) equalize the chain as simulated, `hardware/spice/mic_analog.csv`: with them the
  mic is −0.058/+0.012 dB from 20 Hz to 20 kHz (SIMULATION); each hub's own come from test A2 (XH-020). The mics' analog filter (below) is designed with the ADC's filter in
  its response: a unity-gain Sallen-Key at 49.9 kHz, Q 0.74, +0.01 dB at 20 kHz on its own; with the
  ADC's, −6.8 dB at 20 kHz (equalized) and −71.2 dB at 130 kHz, where R = 3's folding band begins
  (ARITH, `tools/frontend_response.py`). The A1 budget with the equalization: 2.78 µV worst case
  against 2.8, 2.34 µV typical (ARITH, `docs/hardware/parts.md`).
- **The sample instant** is the falling edge of the tick byte's start bit. A PIO state machine watches
  the receiver and raises CONVST a fixed number of system-clock cycles after that edge, with no
  firmware in the path. The RP2350's 150 MHz clock is asynchronous to the board's, so the instant is
  quantized to 6.7 ns (ARITH). The tick-to-CONVST delay is measured once per unit and sent in the slow
  word. **Sample-instant jitter against the tick edge: ≤ 10 ns rms, TARGET [call].**
- **Mic anti-aliasing [call]:** oversample. The ADC converts R times per frame (R = 2, 3 or 4, the
  builder's choice once the readout timing is known; R = 4 is the ADC's rated maximum and leaves no
  slack), all conversions timed from the tick edge by the hub's PIO. A modest analog low-pass
  (Butterworth, order chosen for R) protects the oversampled rate, and a linear-phase FIR on the MCU
  decimates the mic channels to 50 kS/s: flat to 20 kHz (±0.1 dB **[call]**), ≥ 60 dB down above
  30 kHz (the band that folds into 0–20 kHz). Its fixed group delay is stated in the slow word. Mics
  are not task-facing, so the delay costs nothing.
- **Other channels** send the conversion taken at the tick instant itself (no digital filter, no
  added delay), behind the analog filters in §5.
- If oversampling does not fit, the fallback is one conversion per frame with a steep analog filter
  (≥ 6th order) on the mic channels; test A2 applies either way.

## 7. The MCU

- **Decided:** the RP2350 family. **[call] RP2354A**, the board's part (2 MB flash in package), so
  the two firmwares share a toolchain and PIO code.
- **Requirement: the hub's clock is a crystal of ≤ ±100 ppm all-in**: initial tolerance, temperature
  stability over the booth's range and aging over the hub's service life, summed from the chosen
  part's datasheet. No ceramic resonator. wl-sync's link-margin model assumes exactly this figure,
  together with the board's ±65 ppm (wl-sync, 2026-12-19: 3.22 ns of margin at 25 MBd, and 16.49 ns
  at 12.5 MBd before the no-idle drift of XH-008). The RP2350's reference crystal, Abracon
  ABM8-272-T3, is the starting candidate; Task 12 checks its datasheet's sum against this bound and
  records it. A part that exceeds the bound goes back to wl-sync to re-run the margins before it is
  chosen.
- **[call] Division of work:** PIO for the tick receiver and CONVST, the ADC readout, and the 25 MBd
  transmitter; DMA between them. Core 0 builds frames and runs the mic FIR, and parses commands and
  builds the slow word inside the frame builder (the plan's Call 19); core 1 does housekeeping
  (ambient sensor, battery and temperature, the threshold DAC). Nothing in the frame path allocates
  or logs. As built (Task 16, `firmware/hub/src/main.rs`): PIO0 holds `tick_rx` and
  `sample_timer`, PIO1 `adc` and `link_tx`; DMA rings carry the ADC's records and the tick words,
  and one DMA transfer per frame queues it.
- A watchdog resets a hung hub. Frames are queued by firmware each frame, never by a free-running DMA
  loop, so a dead core sends no stale frames: the PIO sends idle bytes, the board sees no frames and
  writes the sentinel. **Who feeds it** (preflight F5b, Call 12): core 1, through `Watch`, and only
  while core 0 keeps queuing a frame for the ticks that come; once core 0 stops while ticks still
  come, core 1 writes the idle byte and stops feeding, and the watchdog resets the hub (50 ms,
  TARGET). A core 1 that hangs stops feeding it too. **A tick core 0 is right to refuse counts as answered**
  (a dark stop bit, a doubled or out-of-step tick, a link not up), and ticks from before the watch began are
  not counted; the tick receiver starts last. So a bad clock line costs frames, never a restart.
- **The I²C bus** (the threshold DAC, the ambient sensor) is driven by core 1 as two open-drain pins, not by the
  chip's I²C block, whose HAL waits without a limit. Each transfer, freeing the bus included, ends within
  0.6 ms **[call]**, at most one to a pass of core 1's loop. The bus is freed (nine clocks, then a stop) before the first
  transfer after a start and before the first after a stuck one. Clock at most 333 kHz (ARITH, unmeasured).
- Programming over SWD and USB; the USB port is covered and is for service only (§10).
- **Sim first:** the frame builder, command parser, slow-word multiplexer and battery logic are plain
  Rust modules tested on the host against a simulated link, before any hardware exists.

## 8. The link, format v1.3 (v1.2 agreed with wl-sync, 2026-12-19)

**This section is the one source of the link format.** v0 went to wl-sync and was checked on
2026-12-19; v1 folded in those corrections; v1.1 adds wl-sync's three review changes of the same day
(CRC-16, PING in place of HELLO, the `n_ch` rule), and wl-sync accepted it. §8.7 records the
details agreed with wl-sync later that day; they change no byte of a v1.1 frame. **v1.2** is v1.1
plus a 16-bit digital word for the lever and the button (§8.8), after the slow word and before the
CRC; the lever's position as channel 8, so `n_ch` = 9 (§8.3); the layout flag for the 12.5 MBd
fallback (§8.3); the command LEVER_THRESH (§8.5); and the slow word's sub-slots 0, 17 and 24–28
(§8.4, §8.7). Agreed with wl-sync the same day; the lever's position, LEVER_THRESH and the fallback's
layout flag were added before any v1.2 frame was built, so they are v1.2 too. On 2026-12-23 wl-sync
confirmed v1.2 against the golden cases at `ebb8856`: its own decoder, written from this section and the
golden README, matched 394 of 394. That confirms the format only; no board firmware exists yet. **v1.1 stays frozen**
as its golden set, `golden/link-v1.1/` (`hub-link-golden`, stable); v1.2's golden set is
`golden/link-v1.2/`, frozen too. **v1.3** (2026-12-25) gives a meaning to eight reserved sub-slots, 18 and 29–35 (§8.4, §8.7: the slow bus's
mode, the booth's air, door and spare switch) and to opcode 4 (SLOW_BUS, §8.5), and changes nothing else: a v1.2 frame's bytes are the same but
for the slow words and the CRC. Its golden set is `golden/link-v1.3/`. The hub speaks v1.3 only; a receiver of v1.2 or later reads it (§8.8).

Physical (Sync, 2026-12-19): AFBR-1624Z transmitter on the board → AFBR-2624Z receiver in the hub
(ticks and commands); AFBR-1624Z in the hub → AFBR-2624Z on the board (data). 1 mm plastic fiber,
Versatile Link connectors, NRZ, UART framing 8N1 (start, 8 data bits LSB first, stop), **light =
logic 1**, so an idle line is lit. **25 MBd both ways**, a named constant `LINK_BAUD` in both
firmwares; 12.5 MBd is the fallback, with v1.2's alternate-frame layout (§4, §8.3; kept or dropped
after L1, XH-008). Every time below is a TARGET.

### 8.1 Frames
- **F = 50,000 frames/s**, set by the board's crystal: one board→hub tick byte per frame.
- **Sample instant:** the falling edge (light → dark) of the tick's start bit (§6). Every channel of
  a frame is sampled then.

### 8.2 Board → hub: the tick byte
- Bits 7..6: `frame_lo`, the low 2 bits of the board's frame counter (the hub detects a lost or
  doubled tick).
- Bits 5..0: one command chunk (§8.5): bit 5 = **command flag**, bits 4..0 = 5 data bits. A chunk
  with the flag clear (`0b0_00000`) is idle, whatever its data bits (§8.7).
- Tick byte on the wire: 0.4 µs (ARITH).

### 8.3 Hub → board: the data frame
| Byte | Content |
|---|---|
| 0 | `0xA5` sync |
| 1 | `seq`: bits 7..2 = hub's 6-bit frame counter (selects the slow-word sub-slot); bits 1..0 = `frame_lo` of the tick answered |
| 2 | **`n_ch`** in bits 4..0: number of 16-bit channel words that follow. **8 in v1.1, 9 in v1.2;** the board accepts 8 ≤ n_ch ≤ 16. **v1.2:** bits 7..6 the layout flag (below), bit 5 zero |
| 3 … 2+2·n_ch | channels, 16-bit two's complement, little-endian, fixed order: 0 mic 1, 1 mic 2, 2 Tilt, 3 joystick X, 4 joystick Y, 5 PD1 waveform, 6 PD2 waveform, 7 ambient, **8 lever position (v1.2, §5.6)** |
| next 2 | the slow word (§8.4), little-endian |
| next 2 | **v1.2:** the digital word (§8.8), little-endian |
| last 2 | **CRC-16/IBM-3740** (also called CRC-16/CCITT-FALSE: polynomial 0x1021, init 0xFFFF; §8.7), little-endian, over every byte from 1 to the one before it |

- **Size (v1.2):** 9 + 2·n_ch bytes; **27 bytes** with 9 channels (bytes 3–20 the channels, 21–22 the
  slow word, 23–24 the digital word, 25–26 the CRC). At 25 MBd, 8N1 is 10 bits a byte: 270 bits,
  **10.8 µs** on the wire, **54 % load** of the 20 µs frame (ARITH). At 12.5 MBd the same frame takes
  21.6 µs and does not fit; the fallback uses the layout flag below. (v1.1 was 7 + 2·n_ch bytes: 23
  bytes with 8 channels, 9.2 µs, 46 %.)
- **The layout flag (v1.2), for the 12.5 MBd fallback** (wl-sync's preference, 2026-12-19; its place
  in byte 2 is this document's **[call]**). Byte 2's bits 7..6 say which words follow the channels,
  so the board never guesses:

  | Bits 7..6 | Layout | Length |
  |---|---|---|
  | `00` | the slow word, then the digital word: the only layout at 25 MBd | 9 + 2·n_ch |
  | `10` | the slow word only | 7 + 2·n_ch |
  | `11` | the digital word only | 7 + 2·n_ch |
  | `01` | none: a bad frame, as is bit 5 set | |

  At 25 MBd byte 2 is therefore n_ch itself (9). At 12.5 MBd the hub alternates `10` and `11`
  frames. `seq`'s counter advances only in frames that carry the slow word, so every sub-slot still
  goes out, each every 2.56 ms (ARITH: 128 frames × 20 µs). The lever and button are read, and their
  transitions reported, only in `11` frames: their timing becomes **40 µs**, and a lockout ends at
  the first `11` frame at or after its end (§8.8). Every channel, the lever's position included,
  stays in every frame at 20 µs. The board parses by the flag alone, never by its own rate. A frame
  of either fallback layout with 9 channels is 25 bytes, 250 bits, **20.0 µs at 12.5 MBd: the whole
  frame period, with no idle between frames** (ARITH). Test L1 measures that margin. With no idle,
  a hub whose clock runs slower than the board's falls behind (ARITH: at 100 ppm, 2 ns a frame, a
  whole frame in 10,000 frames, 0.2 s), so L1 measures the two clocks' difference too. **Keeping
  this fallback, or dropping it, is decided after L1** (XH-008).
- **Why CRC-16** (wl-sync, 2026-12-19): by Koopman's CRC tables, CRC-8 0x07 keeps Hamming distance 4
  only up to about 119 data bits, and this frame's checked span is 176–304 bits in v1.2 (bytes 1 to
  22 with 8 channels, 1 to 24 with 9, 1 to 38 with 16; ARITH; 160–288 in v1.1). The RP2350's DMA
  sniffer computes a CRC-16 with this polynomial (0x1021) in hardware; whether its mode gives
  CRC-16/IBM-3740 exactly is UNVERIFIED, and the firmware computes it with a table (the plan's Call 3).
- **Growth:** later channels are appended as 9, 10, …, in later format versions, up to **n_ch = 16**
  (v1.2: 41 bytes, 16.4 µs, 82 % at 25 MBd, ARITH); the digital word always follows the slow word. A
  rev B board writes channels 0–7 to its DACs and turns channel 8 into the lever's analog line
  (wl-sync's, §8.8 "Downstream"), reads past the rest, and counts them. A frame with n_ch = 8 carries
  no channel 8, which the board then treats as not measured **[call]**. **Any n_ch outside 8–16 is a
  bad frame**, counted and handled like a CRC failure, as is a bad layout flag. At 12.5 MBd only the
  fallback layouts fit, and only up to n_ch = 9.
- **Scaling:** code c means c × 5.000 V / 32768 at the board's DAC output, and is the voltage the hub
  measured at its input (mics: after ×34; photodiodes: at the TIA output; ambient: §5.5; the lever's
  position: at its connector).
- **Board-side mapping (Sync, 2026-12-19):** the DAC81404 is straight binary, so the board flips the
  MSB: two's-complement `0x8000` becomes `0x0000`, which is −5.0 V. All 8 DACs are written, then **one
  LDAC pulse per frame** updates them together.
- **`0x8000` = not measured** for that channel this frame, so it lands on the −5.0 V sentinel. Real
  samples are clamped by the hub to **≥ −31129 (`0x8667`) = −4.7499 V** (ARITH); the board clamps per
  channel too and does not rely on the hub's.
- **Rising edges:** `0xA5` has several, so a frame meets the 0.5 ms obligation many times over.
- **CRC failure or bad `n_ch` (board):** hold the last good value for at most one frame, then the
  sentinel per channel until a good frame; count the errors for the CM5.

### 8.4 The slow word
One 16-bit word per frame; the sub-slot is `seq`'s 6-bit counter, so each of 64 sub-slots refreshes
every 1.28 ms (2.56 ms in the 12.5 MBd fallback, §8.3). **[call]** layout:

| Sub-slot | Content |
|---|---|
| 0 | format version (high byte: `0x13` = 1.3 in v1.3, `0x12` in v1.2, §8.8; `1` in v1.1), firmware major (low byte) |
| 1 | firmware minor, patch |
| 2–3 | unit ID (32 bits) |
| 4 | tick-to-sample delay of this unit, ns (`0xFFFF` = not yet measured) |
| 5 | mic FIR group delay, units of 0.1 µs |
| 6, 7 | bay A, bay B voltage, mV |
| 8 | per bay: present, supplying, low, critical; USB power present |
| 9 | bay A, bay B charge estimate, % (one byte each) |
| 10 | hub temperature, 0.1 °C, signed |
| 11, 12 | PD1, PD2 threshold in force (12 bits) + bit 15: 1 = hub default, 0 = set by command |
| 13 | last command: opcode (bits 15..11), its check (10..6), result (5..4: 0 accepted, 1 bad check, 2 unknown opcode, 3 bad length), commands accepted mod 16 (3..0) |
| 14–15 | ambient raw result: exponent (4 bits) and mantissa (20 bits) |
| 16 | ambient conversion-time setting |
| 17 | **v1.2:** booth-input lockout in force, units of 0.1 ms (§8.8) |
| 18 | **v1.3:** the slow bus: running, light sensor only or stopped, and the seconds until it runs again (§8.5) |
| 19 | channels 0–7: not-measured flags (low byte), clip flags (high byte) |
| 20, 21 | channels 0–7: not-measured reason, 4 bits each (§11) |
| 22 | counts: lost or doubled ticks, command check failures (one byte each, wrapping); the second counts rejected commands of any reason (§8.7) |
| 23 | mic 1, mic 2 phantom current, 0.1 mA (one byte each) |
| 24, 25 | **v1.2:** the lever's threshold in force (15 bits) + bit 15: 1 = hub default, 0 = set by command; the lever's hysteresis in force (15 bits) (§5.6, §8.5) |
| 26 | **v1.2:** channels 8–15: not-measured flags (low byte), clip flags (high byte), as sub-slot 19 |
| 27, 28 | **v1.2:** channels 8–15: not-measured reason, 4 bits each, as sub-slots 20, 21 |
| 29, 30 | **v1.3:** booth temperature, 0.01 °C, signed; relative humidity, 0.01 %, signed |
| 31, 32 | **v1.3:** the air's count of readings and the age of the last; its not-measured reasons (§11) |
| 33, 34 | **v1.3:** the door, the spare switch: state, reason, times seen to open |
| 35 | **v1.3:** the door's and the spare switch's counts of readings |
| 36–44 | reserved, sent as `0x0000`: kept for later sensors on the slow bus |
| 45–63 | reserved, sent as `0x0000` (for later channels' metadata) |

### 8.5 Commands
- **[call] Framing by flag, replacing v0's.** v0 used chunk `0x3F` as "start" and `0x00` as "no
  command", but both can occur inside a payload (a threshold of 4095 sends `0x3F 0x3F`; 64 sends
  `0x01 0x00`), so a hub that lost its place could not tell where a command began. In v1 every chunk
  of a command has bit 5 set, and its data rides in bits 4..0; idle chunks have bit 5 clear. **Start
  and idle therefore cannot occur inside a command.**
- **A command** is one unbroken run of flagged chunks, preceded and followed by at least one idle
  chunk: opcode, then payload (a fixed number of chunks per opcode), then check = (opcode + payload
  values) mod 32. Multi-chunk values are most significant first, padded with leading zero bits.
- **v1.1 opcodes** (unchanged in v1.2): `1 PD_THRESH`, payload 5 chunks = 25 bits: one zero pad bit, then PD1 and PD2, 12
  bits each (7 flagged chunks, 140 µs at 50 kHz frames, ARITH). `2 PING`, no payload: ack only, no
  state change. (v1's HELLO is dropped: it clashed with sub-slots being chosen by `seq`'s counter,
  and the identity sub-slots refresh every 1.28 ms anyway.)
- **v1.2 opcode:** `3 LEVER_THRESH`, the next free opcode; payload 6 chunks = 30 bits, no pad: the
  lever's threshold, then its hysteresis, 15 bits each, in channel 8's codes (0 to 32767, §5.6) (8
  flagged chunks, 160 µs at 50 kHz frames, ARITH). `LEVER_THRESH{16384, 1638}`, the defaults, is
  sent as `23 30 20 20 21 33 26 2d` (ARITH). Every pair is accepted: a hysteresis larger than the
  threshold puts the clearing level below 0 V, which only a negative reading reaches, and a
  hysteresis of 0 lets the comparator chatter at the threshold, held off by the lockout. wl-xcon warns
  on both (§14); the hub does not refuse them.
- **v1.3 opcode:** `4 SLOW_BUS`, for the noise test (§13): payload 2 chunks = 10 bits, no pad: the mode, 2 bits (1 running, 2 the light sensor
  only, 3 stopped), then the seconds it lasts, 8 bits (4 flagged chunks, 80 µs at 50 kHz frames, ARITH). `SLOW_BUS{3, 90}`, stopped for 90 s,
  is sent as `24 3a 3a 38` (ARITH). Mode 0 is a bad check. **It ends by itself** when its time is over, at a restart of the hub, or at
  a mode 1, whose seconds are ignored; 0 seconds is "run now" in any mode, and a repeat of mode 2 or 3 starts the time again. While it lasts sub-slot 18 says so, the values the bus no
  longer reads are not measured with reason 7 (the light, when stopped, turns stale: reason 3), the thresholds the DAC holds stay in force
  unchecked, and a PD_THRESH reaches the DAC only when the bus runs. The board does not keep it in force: it is never resent for having ended.
- **Acceptance:** a command takes effect at the frame boundary after its last chunk and is
  acknowledged in sub-slot 13, with one accepted-commands count for all opcodes. A bad check, an
  unknown opcode or a wrong length is rejected, counted, and acked with its reason; nothing changes.
- **Recovery rule [call].** The hub tracks `frame_lo`; it must advance by exactly 1 (mod 4) per
  tick, and the hub's own timer also requires a tick within 1.5 frames (four lost ticks would wrap
  `frame_lo` unseen). On any break while a command is in progress, the hub **discards** it. After a
  break, at power-up, or at link-up, the hub **ignores flagged chunks until it has seen an idle
  chunk**, so it never starts reading a command partway. The sender learns of a lost command from the
  ack (its count does not advance) and from the thresholds in force (sub-slots 11–12, and 24–25 for
  LEVER_THRESH), and resends.
- **PD_THRESH is wl-xcon's setting (Sync, 2026-12-19):** wl-xcon console → sync box CM5 → I²C →
  board MCU → command chunks → hub. Threshold code t means t × 5.000 V / 4096 at the TIA output,
  i.e. the waveform channel's code shifted right by 3, so wl-xcon sets it in the units it records.
- **Safe local default:** until a command arrives the hub uses **t = 819 (1.00 V), half the nominal
  2.0 V peak white [call]**, and flags it as default in sub-slots 11–12. The hub does not keep a
  received threshold across power-up **[call]**, so after any restart the state is the known default
  and visible as such; wl-xcon, the only sender, resends when it sees the default flag.
- **What "in force" means for the photodiodes [call].** The value is set by the threshold DAC, so sub-slots 11–12
  carry a threshold only once the DAC has read it back: code, reference, gain and power bits. Until then a
  new setting is acknowledged (sub-slot 13) and the old one still reported, for about 0.5 ms (calculated: one
  write and one read at 333 kHz; unmeasured). If the DAC does not answer or holds something else, that threshold is reported as
  **`0x8000`, code 0 with the default bit**: a word the format already allows and the hub sends for nothing
  else. The board's compare then fails and it resends; the hub also retries on its own every 10 ms, and
  checks a confirmed setting every 100 ms. A check that gets no answer changes nothing.
- **LEVER_THRESH is wl-xcon's setting too** (PI, 2026-12-19, via wl-sync), on PD_THRESH's path, and
  follows the same rules: until a command arrives the hub uses the unit block's defaults (§5.6),
  flagged as default in sub-slot 24's bit 15; a received setting is kept across a tick gap and lost
  at power-up; wl-xcon resends when it sees the default flag.

### 8.6 Link states (hub side)
- **Start:** after power-up the hub sends idle bytes; it starts sampling and framing after three
  consecutive ticks with consistent `frame_lo` **[call]**.
- **Ticks stop for 5.5 frame periods (110 µs, pinned in §8.7):** the hub stops sampling and sends only the idle byte `0x55`,
  one every 100 µs **[call]** (a rising edge inside each byte; `0xFF` would have none). The board
  treats "idle and no frames" as link down; its hardware covers a dead hub.
- **Ticks return:** as at start. Thresholds in force are kept (no power was lost).

### 8.7 Details agreed with wl-sync (2026-12-19)
wl-sync agreed these details on 2026-12-19, after accepting v1.1. They pin what §8.2–§8.5 leave
open (the build plan's Calls 3–6) and change no byte of a v1.1 frame, so the version stays 1.1;
where they are more exact than the text above, they govern.

- **The CRC is CRC-16/IBM-3740** (also called CRC-16/CCITT-FALSE): polynomial 0x1021, initial value
  0xFFFF, input and output not reflected, no final XOR (xorout 0x0000); check value **0x29B1** over
  ASCII `123456789`. v1.1's text of §8.3 called it "CRC-16/CCITT", which meant this CRC; in the
  standard catalogue of CRC parameters that bare name is an alias of CRC-16/KERMIT (reflected, initial value 0, check 0x2189), a
  different CRC. It is sent little-endian; the receiver recomputes it over bytes 1 to the one before
  it and compares (no zero-residue check).
- **The command check is the sum of the chunk values:** (opcode + the 5-bit data value of every
  payload chunk) mod 32.
- **A command is judged when the idle chunk that closes its run arrives**, the first point at which
  its length is known, and takes effect at the next frame boundary. Rejections, first match wins:
  an opcode other than 1 or 2 (0 included; in v1.2, other than 1 to 3; in v1.3, 1 to 4) → result 2, unknown
  opcode; a run length other than 2 + the opcode's payload chunks → 3, bad length; a wrong check, or
  a PD_THRESH pad bit not zero, or a SLOW_BUS mode of 0 → 1, bad check. (LEVER_THRESH has no pad bit.)
- **Any chunk with bit 5 clear is idle**, whatever its data bits.
- **The slow word, bit by bit.** Multi-byte values low part first.

  | Sub | Bits |
  |---|---|
  | 0 | 15..8 format version: bits 15..12 major, 11..8 minor (§8.8): `0x13` in v1.3, `0x12` in v1.2; `1` in v1.1; 7..0 firmware major |
  | 1 | 15..8 firmware minor; 7..0 patch |
  | 2, 3 | unit ID bits 15..0, 31..16; `0xFFFF_FFFF` = no valid unit block |
  | 4 | tick-to-sample delay, ns; `0xFFFF` = not yet measured |
  | 5 | mic FIR group delay, 0.1 µs |
  | 6, 7 | bay A, bay B voltage, mV; 0 = absent |
  | 8 | bits 0–3 bay A present, supplying, low, critical; bits 4–7 bay B the same; bit 8 USB power present; rest 0 |
  | 9 | 7..0 bay A charge %, 15..8 bay B; `0xFF` = unknown |
  | 10 | hub temperature, 0.1 °C, two's complement |
  | 11, 12 | 11..0 PD1, PD2 threshold in force; 14..12 zero; 15 = 1 hub default |
  | 13 | as §8.4; all zero before the first command (opcode 0 is never a command) |
  | 14 | ambient mantissa bits 15..0 |
  | 15 | 3..0 ambient mantissa bits 19..16; 7..4 exponent; 15..8 zero |
  | 16 | 3..0 the OPT4001's conversion-time field as written to it; rest 0 |
  | 19 | 7..0 not-measured flags, 15..8 clip flags, bit k = channel k; latched since sub-slot 19 last went out |
  | 20, 21 | 4-bit reason of channels 0–3 and 4–7, channel k (mod 4) in bits 4k+3..4k: the latest reason since last sent, 0 if none |
  | 22 | 7..0 lost or doubled ticks; 15..8 rejected commands of any reason; both wrapping |
  | 23 | 7..0 mic 1 phantom current, 15..8 mic 2, 0.1 mA, saturating at 255 |
  | 17 | **v1.2:** the booth-input lockout in force (§8.8), units of 0.1 ms; `0x0000` in v1.1 |
  | 24 | **v1.2:** 14..0 the lever's threshold in force; 15 = 1 hub default; `0x0000` in v1.1 |
  | 25 | **v1.2:** 14..0 the lever's hysteresis in force; 15 zero; `0x0000` in v1.1 |
  | 26 | **v1.2:** as 19 for channels 8–15: 7..0 not-measured flags, 15..8 clip flags, bit k = channel 8 + k; latched since sub-slot 26 last went out; `0x0000` in v1.1 |
  | 27, 28 | **v1.2:** as 20, 21 for channels 8–11 and 12–15: channel 8 + k (mod 4) in bits 4k+3..4k; `0x0000` in v1.1 |
  | 18 | **v1.3:** 9..8 the slow bus's mode: 1 running, 2 the light sensor only, 3 stopped; 7..0 seconds until it runs again, rounded up, 0 when running; 14..10 zero; **`0x8000` = not known** |
  | 29 | **v1.3:** booth temperature, 0.01 °C, two's complement; **`0x8000` = not measured** |
  | 30 | **v1.3:** relative humidity, 0.01 %, two's complement, as calculated (a little below 0 or above 100 % is not clipped); **`0x8000` = not measured** |
  | 31 | **v1.3:** 7..0 good air readings, 0 to 254 and round again; 15..8 seconds since the last, stopping at 254; **`0xFF` in both = none since the hub started** |
  | 32 | **v1.3:** 3..0 why temperature is not measured, 7..4 humidity (§11), 0 = measured; 15..8 zero |
  | 33, 34 | **v1.3:** the door, the spare switch. 3..0 state: 1 closed, 2 open, 3 lead cut, 4 lead shorted, 5 not known, **15 = not measured**; 7..4 why not (§11), 0 = measured; 15..8 times seen to open since the hub started, wrapping |
  | 35 | **v1.3:** 7..0 good readings of the door, 15..8 of the spare switch, 0 to 254 and round again; **`0xFF` = none since the hub started** |
  | 36–63 (and 18, 29–35 before v1.3) | `0x0000` |

  In v1.3 sub-slots 18 and 29–35 of one round are of one moment, the one 18 goes out at. A count that has not moved for
  **three of its periods** (door 150 ms, spare 300 ms, air 3 s) marks a stale value; a healthy hub's readings come a little over one period apart. **After
  a link drop** the hub takes the climate, and the light's pair 14 and 15, anew in its first frame, though the sub-slots run on from where they
  stopped. **The frames do not say so: the counter runs on unbroken.** The board sees it as **five or more ticks in a row with no good frame**; its reader then
  drops the words it held, and uses a pair or this group once all of it has come since. After four or fewer the hub has kept the round's moment. The flags and reasons of 19–21 and
  26–28 are what their row says, everything since they were last sent, a drop included.
- **The threshold read-back is the board's job.** The board compares sub-slots 11–12 with the
  PD_THRESH it last sent, **bit 15 included**, and watches the accepted-command count in sub-slot
  13; on a mismatch, or a count that did not advance, it resends. The mod-32 check passes some
  two-bit errors: PD_THRESH(819, 2048) is sent as `21 23 26 2e 20 20 38`, and with bit 0 of its
  second and fifth chunks flipped, `21 22 26 2e 21 20 38` passes the check and sets 563 and 2080
  (ARITH), so this compare is what keeps a wrong threshold from staying in force. Bit 15 is in it
  because a setting of exactly 819 (1.00 V) equals the default's code: a compare of the code alone
  would never clear "hub default" after a hub restart. wl-xcon sends its setting at session open and
  on the default flag (§14) and runs no second compare. **v1.2:** the board does the same for
  LEVER_THRESH: it compares sub-slots 24–25 with the pair it last sent, sub-slot 24's bit 15
  included (a setting equal to the unit block's defaults is the same case as 819), watches the same
  count in sub-slot 13, and resends on a mismatch.
- **The board's bad-frame count is per tick, and the board's** (settled with wl-sync the same
  day, after the rest). `bad_frames` counts at most one per tick period: a tick whose answering
  frame (the one whose `seq` carries that tick's `frame_lo`) has not arrived valid before the next
  tick. Each count carries a reason code for the last failure in that period: a CRC failure, an
  `n_ch` outside 8–16, a framing or stop-bit error, a `frame_lo` mismatch, or no frame. §8.3's
  sentinel rule (hold the last good value for at most one frame, then the sentinel) runs on the
  same per-tick clock. A receiver's count of the sync candidates that fail while it hunts for
  `0xA5` (`resync_candidates`, in `golden/link-v1.1/README.md` with the receiver's resync rule) is
  a diagnostic only, never a bad-frame count.
- **Format v1.2** (agreed with wl-sync the same day, after the rest; the hub owner's ruling on the
  PI's lever-and-button decision). Unlike the details above, it changes the frame, so it is a new
  version: the digital word after the slow word (§8.8), sub-slot 0's version `0x12` and sub-slot 17's
  lockout (the table above), and the receiver's `unknown_inputs` count (§8.8). Added to v1.2 before it
  was built, for the PI's "Position + pressed bit": channel 8 and `n_ch` = 9, byte 2's layout flag
  (§8.3), opcode 3 LEVER_THRESH (§8.5) and sub-slots 24–28 (the table above). Every other rule of this
  section holds for v1.2 unchanged.

One hub-side pin goes with these, the hub's own **[call]** and not part of the agreement: the hub
counts the link as Down (§8.6) when no tick has come for 5.5 frame periods (110 µs), five expected
ticks missed with the same half-frame tolerance as the 1.5-frame break timer of §8.5. Four lost
ticks are a break; five are Down. Two more go with it (the plan's Task 8, `firmware/core`'s
`link_state`): a tick whose `frame_lo` is not the one the elapsed periods predict is a break, counted
once and not framed, and the hub keeps the predicted `frame_lo` as its reference, so a flipped bit
costs one frame; the next tick is framed if it follows either that prediction or the `frame_lo`
received, so a board that restarted its counter also costs one frame. A second tick within half a
frame period is a doubled tick: a break, counted once, not framed. Lost ticks are counted from the
elapsed periods, a gap long enough to be Down counting none.

### 8.8 The digital word (v1.2)
The PI decided on 2026-12-19, through wl-sync, that the monkey's lever and button enter at the hub
(§5.6). The word below is the hub owner's ruling, agreed with wl-sync the same day.

- **Place:** two bytes in every frame, after the slow word and before the CRC, little-endian, inside
  the CRC's span (§8.3).
- **Bits:**

  | Bit | Meaning |
  |---|---|
  | 0 | lever: 1 = pressed, derived from channel 8's position (§5.6) |
  | 1 | button: 1 = pressed |
  | 2–7 | reserved, sent as 0 |
  | 8 | lever not measured: mirrors channel 8's not-measured state |
  | 9 | button not measured |
  | 10–15 | reserved, sent as 0 |

  Input k's state is bit k and its not-measured bit is bit k + 8, so a later input takes the next
  pair.
- **Not measured** (§5.6): set while the input's presence pin reads open, or while the input's own
  fault line is low; **bit 8 also whenever channel 8 is not measured for
  another reason** (an ADC fault), since it mirrors channel 8 frame by frame. While it is set, the
  input's state bit is sent as 0, and a receiver reads a state bit as not measured whenever its
  not-measured bit is set, whatever its value. **[call]** The bit sets in the frame the cause is seen
  and clears only after the presence pin and the fault line have read good for one whole lockout (below),
  so a plug being pushed home does not flicker between measured and not; channel 8 clears in the same
  frame. When it clears, the state bit takes the input's level in that frame and a lockout starts, as
  after a transition.
- **The lever's reading** is the output of its comparator with hysteresis on channel 8's code (§5.6):
  pressed once the position is at or above the threshold, released once it is at or below the
  threshold minus the hysteresis, unchanged between. The debounce below treats that output as it
  treats the button's.
- **Debounce, leading edge (the hub's).** Each input is read once per frame, at the sample instant
  (§5.6). A reading that differs from the reported state is a **transition, reported in the frame it
  was sampled in**, so an onset keeps the frame's resolution (20 µs; 40 µs in the 12.5 MBd fallback,
  where the inputs are read only in frames that carry the digital word, §8.3). Further transitions on that input
  are then ignored for the **lockout**: after a transition reported in frame k, frames k + 1 to
  k + N − 1 do not read the input, and frame k + N does; if it differs from the reported state, that
  is a transition again, reported then, with a new lockout **[call]**. A bounce never reads as a
  second press; a press shorter than the lockout reads as one press released at the lockout's end.
  The two inputs debounce independently.
- **The lockout** is a unit-block constant **[call]** in units of 0.1 ms: 0 in the block means the
  default, **5.0 ms** (N = 250 frames, ARITH: 5.0 ms / 20 µs); the hub accepts 1 to 1000 (0.1 ms to
  100 ms), and a block holding another value is not valid, as with implausible Tilt points (plan
  Task 8). The lockout in force goes out in **slow-word sub-slot 17** (§8.4, §8.7), the first free
  sub-slot, in the same units, never 0. In the 12.5 MBd fallback the lockout is the same time, and
  ends at the first frame carrying the digital word at or after its end (§8.3).
- **Four rules of the debounce,** as the reference code (`tools/linkref.py`, `debounce`) and the hub's
  Rust (`firmware/link/src/digital.rs`, `Debounce`) both have them. Case names are the golden
  `debounce` cases of `golden/link-v1.2/`.
  - **Start-up hold.** A hub just started has both inputs not measured, as if a cause had been seen in
    the frame before frame 0: with everything good they are measured from frame N − 1, and a lockout
    starts there. The lever's reason until then is 1, sensor absent. Every `debounce` case starts
    with this hold (`debounce_button_press_and_release`).
  - **A frame with no reading on channel 8** makes the lever not measured for that frame alone, with
    no hold; the comparator rests released, and at the next reading the lever takes that reading's
    level and starts a lockout (`debounce_lever_no_reading`; the lockout's restart there is pinned by
    no golden case, only by the Rust test `test_the_comparator_rests_released_while_not_measured`).
  - **The comparator runs during the lockout.** It takes channel 8's code in every frame the lever is
    measured, so a lockout delays only the report: the frame that ends it reports the comparator's
    output then, hysteresis followed through the locked frames. **No golden case and no Rust test
    pins this:** a debounce that freezes the comparator during the lockout passes them all (tried
    2026-12-23; XH-086).
  - **The lever's reason, by priority:** an open presence pin in this frame (1); else a fault on its line
    seen in this frame (2), since the board holds that line low too while no lever is plugged in (§5.6; the fault came
    first until 2026-12-23, and an unplugged lever then never said 1); else, during the hold after either, the last of those seen; else, with no
    reading, 4. `debounce_lever_plug_pulled_while_pressed`, `debounce_supply_fault_sets_both` and
    `debounce_lever_no_reading` hold each cause alone (a golden "supply fault" is a fault of both inputs' lines at once); the order between causes is pinned only by the
    tests `test_the_hold_keeps_its_cause` (Rust), `an_unplugged_lever_is_absent_and_a_faulty_cable_a_fault` (Rust, both cores) and
    `test_reference_debounce_bit_8_mirrors_channel_8` (Python).
- **What the golden cases do not cover:** the debounce on the 12.5 MBd fallback, whose alternating
  layouts the hub's firmware does not build yet (XH-008), and every per-tick count, `bad_frames`
  (§8.7) and `unknown_inputs` among them, since a case's bytes carry no tick clock.
- **A reserved bit received set** is ignored, and the frame is otherwise used: it is **never a bad
  frame**. The receiver counts it in **`unknown_inputs`**, a per-tick diagnostic: at most one count per
  tick, for a valid answering frame with any reserved bit set. This is forward compatibility, as
  `n_ch` gives for channels: a later hub can add an input without breaking a v1.2 board.
- **Versions** (the rule agreed with wl-sync, written here 2026-12-25; until then a receiver took 1.2 alone). The format version is sub-slot 0's high byte: the
  major version in bits 15..12, the minor in 11..8, **`0x13`** for 1.3. **A receiver accepts a frame of its own major version, 1, with a minor
  of 2 or more**; `0x01`, v1.1's old form, is refused, and so is another major.
  - **Fixed for good within major 1:** the frame's layout and length rule, the CRC, the layout flag, channels 0 to 8 with their scale and
    sentinel, digital bits 0, 1, 8 and 9, slow words 0 to 28 except 18, opcodes 1 to 3 and their acknowledgment.
  - **A new minor may only** give a meaning to reserved words, bits or opcodes, or append channels (§8.3). A meaning once given is never
    changed or reused.
  - **A reader uses a word only from the version that defined it**, and each new word has a "not measured" value that is not 0, so the 0 an
    older hub sends there is never a reading.
  - **A hub it refuses, or one that has stated no version yet:** the board holds every output at −5.0 V and the inputs at "not measured", and gives the
    CM5 the reason and the version byte (wl-sync, 2026-12-25). Sub-slot 0 comes within 1.28 ms of the link's coming up.

  The frames of v1.1 differ in length too (27 bytes with 9 channels, 25 with 8, against v1.1's
  23 with 8), so a v1.1 frame read as v1.2 fails the CRC except by chance.
- **Downstream** (wl-sync's, 2026-12-19, recorded here, not specified): the board wires the lever's
  position (channel 8) to the task PC NI's AI6, and the button's three-level signal (pressed,
  released, not measured) to its AI9; both also go to the recording NI's J45, on AI16 and AI17, at
  60 kS/s. The board's MCU logs the lever-pressed, button and barcode edges. **Correction:** an
  earlier version of this section, following a message from wl-sync that was wrong, named the NIs'
  A_MISC2 and A_MISC3 lines (and A_MISC2_NI, A_MISC3_NI) for the lever and button. Those are sound
  line-out taps, not spare inputs, and carry neither.

## 9. Power

- **Decided (PI): "Two bays, hot swap."** Two NP-F slots; either pack runs the hub; a pack can be
  swapped mid-session with no gap; the console shows each pack's charge and warns when low.
- **[call] Ideal-diode OR** of the two bays (an ideal-diode controller per bay, no priority logic),
  with bulk capacitance sized so pulling the supplying pack causes no reset and no missed frame.
  Task 14 simulates the pull at the full estimated load (every part at its data sheet's maximum, the
  booth's supply shorted and the ambient cable's switch at its current limit: LOADW W, far above the typical load below), the other pack at
  7.2 V and at 6.6 V: each cable's fuse and resistor
  in place (case design §7): the bus stays above the buck's turn-off threshold and every rail within 1 % (SIMULATION, converters as averaged stand-ins; `docs/hardware/parts.md`, "Simulation").
  Test P1 measures it.
- **Load:** about 1.5–2 W (ARITH from assumed currents, unmeasured), about 20 h per large pack. The
  fiber LEDs are a large share; the PD edge LEDs draw only while lit. Test P2 replaces the estimate.
- **Rails [call]:** switching pre-regulators from the pack bus, then low-noise linear regulators for
  the analog rails; switching frequencies well above the audio band, synchronized to a multiple of
  the frame rate if the builder can, so ripple cannot beat into the mics.
- **Reporting:** each bay's voltage measured by the MCU; charge estimated from a voltage table taken
  from a bench discharge at the hub's load (test P2); presence and which bay supplies.
- **Warnings [call], set from that discharge curve:** "low" near 15 % of a pack, "critical" near 5 %,
  each per bay; the hub's own undervoltage lockout above the packs' protection cut-off. *Task 15j:* the
  hub turns itself off when its bus falls to 5.30 V (5.11 to 5.52 V worst case), below "critical" at any load,
  and starts again only on a pack above 7.14 V (6.73 to 7.43 V), so an empty pack cannot make it stop and
  start by itself (ARITH; parts.md, "The rails"). A pack too low to start a hub still carries a running
  one. A pack the hub
  cannot read (no voltage) is reported absent.
- **What the lockout does not do (Task 17; ARITH, `docs/hardware/parts.md`, "The rails"):** a stopped hub still
  drains its pack, about 175 µA typical and 295 µA at most (4 to 7 mAh a day), and nothing on the board ends it. **So the
  pack comes out after a stop** (XH-090). The lowest pack the hub runs on is 5.11 V, 2.55 V a cell: some cells' data sheets
  allow it (2.5 V) and others do not (2.75 V, 3.0 V). So use only packs whose maker states over-discharge
  protection, and end the session at "critical" (XH-010). A stopped hub may not start under 7.14 V typical,
  7.43 V at worst: start on a full pack.

## 10. Case and placement

- **[call]** A metal (aluminum) case behind or under the screen, close to the photodiode patches so
  their coax is short. **Its size is fixed after measuring the space behind and under rig 1's
  screen.**
- **[call] The wall crossing** is chosen at the first install: either continuous fiber through a
  waveguide tube (no break in the run) or a bulkhead coupler at the wall (adds a coupler's loss).
  Either way test L1 checks the link as installed. Connectors on one face: 2 × XLR female (mics), 5 × BNC (Tilt, joystick X,
  joystick Y, PD1, PD2), one locking connector for the ambient sensor cable, two locking booth
  sockets, one for the lever and one for the button (§5.6), 2 Versatile Link ports,
  2 ST ports; the two NP-F bays reachable without moving the box.
- **No light toward the animal:** no indicator LEDs on faces the animal or the sensors can see; any
  status light is on the rear and switchable off. The fiber transmitters are enclosed.
- **Silent:** no fan; no audible coil whine (test B1 listens with the hub's own mics).
- A covered USB-C port for firmware only. Its use during a session is reported (sub-slot 8) and
  shown as a warning in the console.
- **[call]** An expansion header carrying the ADC timing (its own copy of CONVST, on its own pin), a data bus and power (+3.3 V and +5 V; no ±12 V
  since 2026-12-25, and a keyed box header, so no plug can put a worn sensor's ground on a rail; parts.md, "The expansion header, J601"), so a later
  front-end board can add channels 9–15 without a new main board (the main ADC's inputs are all used,
  §6).

## 11. Grounding and failure behavior

**Grounding.** The hub floats: batteries and fiber only. **[call]** One star point at the ADC's
ground; every input's return (XLR pin 1, BNC shells, the ambient sensor's ground) and the case meet
there. Tilt's analog ground becomes the hub's through its BNC shell, as wl-xtilt (formerly
wl-shook) expects. A stud on the case allows one strap to the booth's grounding scheme; it is left open
by default. **Fitting the strap would also end Tilt's floating ground,** through that BNC shell, so
test B2 (neural recording noise with and without it) is judged with Tilt connected, and whether to
fit the strap is a decision for the PI.

**The board's planes** (the PI's ruling of 2026-12-19, "Go straight to 6 layers"; Task 15c). The hub is
a six-layer board, PCBWay's six-layer laminated structure (entry 1), 1.55 mm finished: F.Cu signals over In1.Cu ground; In2.Cu signals
(digital only) and In3.Cu the supply fills; In4.Cu ground under B.Cu signals. Both ground planes are
split alike, AGND under the analog side and GND under the digital, meeting only at the star point;
the analog signals run on the outer layers, each next to its AGND plane. Every net that crosses the
split, signal or supply, crosses within 6 mm of the star point, 8 mm on its rear side (the hardware review's I-5, Task 15e),
and no analog signal runs over the split's gap. The board's generator lays the MCU's fan-out and the ADC's bus escapes before the
router runs; the router (KiCadRoutingTools) lays the rest of the signals on F.Cu, In2.Cu and B.Cu,
the power being the fills (Task 15d).

**Failure behavior**

| Event | What the hub does | What the record shows |
|---|---|---|
| Clock fiber dark, board off | stops sampling, idles (§8.6) | all 9 channels −5.0 V, timed on the NI |
| Hub dead or data fiber pulled | nothing | all 9 −5.0 V (board hardware, ≤ 5 ms); PD edge fibers dark = no light |
| Ambient sensor absent, failing, or stale | `0x8000` on ch 7, reason code | AMB ≤ −4.90 V |
| Ambient board absent or of revision A, or one of its converters silent, or the air sensor unplugged | the booth words it feeds not measured, reason 1; the light and the link go on | slow words 29–35 |
| A converter holding the slow bus, the bus stuck, the ambient cable's supply tripped, the air sensor's humidity wire cut or its supply out of band | the same, reason 2 (a cut supply wire can also give 8 or 1, §5.5); a converter that sticks the bus is tried again after 1, 2, 4 … 32 s, then once a minute, and from 1 s again after a good reading. **Each such try can cost the light channel 13 to 25 ms of "not measured"** (in simulation, the line held for 3 ms) | slow words 29–35 |
| Air sensor's ground or temperature wire cut, or any temperature outside 0 to 50 °C | temperature and humidity not measured, reason 8 (with the ground wire cut also 2 or 1, by the humidity; §5.5) | slow words 29–32 |
| Door's lead cut or shorted | the door's word says so: neither open nor closed | slow word 33 |
| Slow bus quieted by SLOW_BUS (§8.5) | the booth words not measured, reason 7; stopped, the light goes stale (reason 3); it ends by itself | slow word 18 |
| Mic absent (phantom current low) | `0x8000` on that mic, reason code | that mic ≤ −4.90 V |
| ADC fault, stopped converter or self-check failure | `0x8000` on the ADC's channels (all but ch 7), reason 4 or 5; bit 8 set. The button is read from its pin at each tick, both fault lines with it (§5.6), and stays measured, up to two ticks late | those channels ≤ −4.90 V; the button as it is |
| I²C line held low, or a part on it stuck | `0x8000` on ch 7, reason 2; the bus is freed when the line lets go. Thresholds already set stay; from power-up they are never set, and read `0x8000` in sub-slots 11–12 | AMB ≤ −4.90 V; no restart |
| Threshold DAC silent or holding another value | nothing on the channels; `0x8000` in sub-slot 11 or 12 (§8.5); retried | the PD edges are not to be trusted; the waveforms are |
| Bad ticks from the clock fiber | no frame for each tick refused; thresholds kept (§7) | lost ticks counted |
| Tilt unplugged | pull-down: 0 V | Tilt 0 V = dead (its own contract, not "not measured") |
| PD edge fiber dead or pulled | nothing (the waveform is still sent) | no onset (missing, never wrong); "edge line dead" from the board's cross-check (§5.4) |
| One pack low or removed | continues on the other; warns | slow word; console warning |
| Both packs critical | continues to lockout, then dies | as "hub dead", after the console's warnings |
| CRC error | (board) hold ≤ 1 frame, then sentinel | count at the CM5 |
| Lever unplugged, or its presence or return wire broken: the hub cannot tell which (§5.6) | `0x8000` on ch 8, reason 1; bit 8 set, bit 0 sent 0 (§5.6, §8.8) | lever position ≤ −4.90 V |
| Button unplugged | bit 9 set, bit 1 sent 0 (§8.8) | the button's not-measured level (wl-sync) |
| Any other fault of the lever's cable, sensor or supply (§5.6) | `0x8000` on ch 8, reason 2; bit 8 set, bit 0 sent 0 (§8.8) | lever position ≤ −4.90 V |
| The button's cable shorted to ground or 5 V, or broken (§5.6) | bit 9 set, bit 1 sent 0 (§8.8) | the button's not-measured level |
| A wet film from the button's wire to ground, 330 Ω to 3.3 kΩ (§5.6, "Not covered") | nothing: bit 1 stays 0 while the button is held down | released: **a real press is hidden**, not flagged |
| The button's contact closing badly, or its wire on the lever's position wire or 5 V, by damage to both cables or liquid inside the case; or its open socket wet (§5.6, "Not covered") | bit 1 set, bit 9 clear | pressed: **a press that nobody made**, not flagged; steady, from a bad contact |

**With the hub or a fiber down, the chair reads still.** wl-sync's board drives its motion comparator
from Tilt's channel, and the −5.0 V sentinel is below any stillness threshold, so the comparator
reports a still chair and does not gate the task. The record shows the level; during the session the
only live sign is the console's "not measured" warning (§12; wl-xcon tracks its side as XC-893;
wl-xtilt's interface note at `431b0ed`).

Reason codes **[call]**: 1 sensor absent, 2 sensor fault, 3 stale reading, 4 ADC fault, 5 self-check,
6 phantom fault, 7 slow bus quieted by command (v1.3), 8 implausible value (v1.3); others reserved.

## 12. What wl-xcon's console shows

- **Per pack:** charge estimate and voltage, which bay supplies, low and critical warnings.
- **Link:** up or down, CRC errors and lost ticks since session start, format and firmware version,
  unit ID.
- **PD thresholds** in force, in volts, marked "hub default" until wl-xcon's setting is acked; the
  **lever's threshold and hysteresis** in force, in ADC codes, marked the same way.
- Per-channel "not measured" with its reason; mic phantom current; USB-present and temperature
  warnings. All are warnings, not refusals.

## 13. Testing in stages

Results go under the repository's `docs/measurements/`, each from a script in `tools/`.

1. **Host simulation** (before hardware): frame builder, CRC, commands, slow word, the digital word
   and its debounce, the lever's pressed bit from channel 8 with LEVER_THRESH, link states and
   battery logic in Rust tests against a simulated board; the slow bus with its three parts and their failures, and SLOW_BUS.
2. **Front ends on the bench**, read over the link from a stand-in board (an RP2350 dev board running
   the board's decode):
   - **A1 Mic noise (the PI's acceptance test).** Input terminated in 150 Ω **[call]**, A-weighted,
     20 Hz–20 kHz, read from the link: input-referred noise ≤ **2.8 µV rms**, the M23 G2's own 23 dBA
     self-noise (ARITH). Also reported end to end at the NI. A failure goes to the PI (it trades
     against the ×34 gain he chose).
   - **A2 Mic gain and band:** ×34 within ±2 %; 20 Hz–20 kHz flat within ±0.5 dB; tones 30–100 kHz
     ≥ 60 dB down **[call]**; clean clipping at ±5 V.
   - **A3 Tilt DC accuracy.** A calibrated source at the BNC at 0.000, 0.125, 0.250, 1.000, 4.000 and
     5.000 V: error ≤ 2 mV at the link, ≤ 5 mV at the NI; an open BNC reads ≤ 5 mV; the 0 / 0.125 /
     ≥ 0.250 V levels classify correctly through the comparator thresholds.
   - **A4 Photodiodes:** waveform scale; edge delay from an LED step to the board's receiver over
     10⁴ steps, fixed part and spread reported; PD_THRESH round trip and ack; a pulled edge fiber
     raises the board's "edge line dead" flag.
   - **A5 Ambient sensor against the lamps (first unit):** in the dark booth, the reading with the
     850 nm eye lamp and the 940 nm behavior lamps on, at session strength, against all lamps off.
     Pass: a change of at most one resolution step at the conversion time in use, or 1 % of the
     reading if larger **[call]**. A failure goes to the PI, since the OPT4001 was chosen on this
     condition.
   - **A6 Lever and button (booth inputs):** read from the link's channel 8 and digital word. The
     lever input driven by a calibrated source in place of the sensor: channel 8 follows it as A3's
     levels do; swept up and down through the threshold, bit 0 sets at or above the threshold and
     clears at or below the threshold minus the hysteresis, each onset in the frame it was sampled
     in; a LEVER_THRESH round trip, acked, with sub-slots 24–25 following. The button closed and
     opened by a switch: its state bit follows; a contact made to bounce within the lockout gives
     one transition; a press shorter than the lockout reads as one press ending at the lockout's
     end. A plug pulled sets that input's not-measured bit with its state bit 0, and for the lever
     `0x8000` on channel 8 in the same frames; each wire shorted and opened in turn, and the lever's supply shorted, sets that
     input's not-measured bit and leaves the other input measured, with **no press, release or threshold crossing in the
     frames just before it**; sub-slot 17 states the lockout in force.
3. **Link with the rev B board:**
   - **L1 Link margin at 25 MBd** (Sync): scope the eye at both receivers' outputs on the fiber
     lengths and wall crossing as installed; count CRC errors.
     Pass: eye open across the PIO's sampling window with margin, and **zero CRC errors in an 8 h run** **[call]**. If marginal, set `LINK_BAUD` to 12.5 MBd at both
     ends, with v1.2's alternate-frame layout (§8.3), and repeat; there the frames leave no idle
     time, so L1 also measures that margin and the two clocks' difference. Keeping the fallback or
     dropping it is decided from L1 (XH-008).
   - **L2** tick-to-sample delay per unit (into sub-slot 4); jitter against the 10 ns TARGET.
   - **L3** pull each fiber: sentinel on all 9 within 5 ms; recovery on reconnect.
   - **L4 Joystick and lever latency:** a step at the joystick's BNC, and at the lever's input, to
     the board's DAC settled, ≥ 10⁴ steps each; the 99.9th percentile against 100 µs. **L4 also
     measures the ADC's passband at 10 kHz** (wl-sync's ruling 182, 2026-12-19), not only its delay:
     wl-sync's photodiode figure assumes −0.25 dB of ADC droop at 10 kHz, taken from a 3rd-order
     Butterworth fitted at 16 kHz, not from SBAS642A, and its 1 dB limit tolerates 0.23 dB more droop
     with the ADC's cutoff 10 % low, or 0.44 dB at the typical cutoff (XH-021, XH-032).
4. **Power:** **P1** 100 hot swaps under load, no reset, no lost frame; **P2** a full discharge per
   pack type: runtime and the voltage-to-charge table.
5. **In the booth:** **B1** mic noise in situ, hub audible or not; **B2** grounding strap open versus
   closed against the neural recording's noise, with Tilt connected (§11; fitting it is the PI's
   decision); **B3** a full session's record read by wl-xpreproc.

## 14. What other repositories must do

- **wl-sync:** implement format v1.3 as written in §8 (its one source) in the board firmware,
  including the CRC-16/IBM-3740 check (§8.7), the 8 ≤ n_ch ≤ 16 rule and the layout flag (anything else a bad
  frame), and relay `PD_THRESH`, `LEVER_THRESH` and `PING` from the CM5's I²C, comparing the
  read-back of both thresholds and resending on a mismatch (§8.7), and exposing the slow word
  and link counters to the CM5. Add the photodiode waveform-against-edge cross-check on the U78 taps (§5.4). Carry the
  joystick bound, and the same bound for the lever's position, as firmware TARGETs. Read the digital
  word (§8.8): reserved bits ignored and counted in `unknown_inputs`, never a bad frame. Downstream as
  §8.8 records it: the lever's position to the task PC NI's AI6, the button's three-level signal to
  its AI9, both to the recording NI's J45 AI16 and AI17, and the lever-pressed, button and barcode
  edges logged by its MCU (its own design). Fit the 2 Versatile Link and 2 ST spare positions already
  agreed. Build the reconstruction of §3 to the bandwidths given there.
- **wl-xcon:** a console setting for PD1 and PD2 thresholds (volts), and one for the lever's
  threshold and hysteresis (ADC codes, §5.6), each sent at session open and whenever the hub reports
  its default, with a warning when the hysteresis is 0 or larger than the threshold (§8.5); the
  console items of §12; the hub's unit ID, firmware, delays and thresholds in force written into the
  session record; and online, **any hub channel ≤ −4.90 V is "not measured"**: a not-measured
  joystick or lever position must never read as full deflection or rest, and a not-measured
  photodiode or Tilt channel must not read as dark or dead; a button at its not-measured level must
  not read as released. The session-start flash check (XC-644)
  covers dead edge fibers.
- **wl-xtilt** (done 2026-12-23 at `431b0ed`)**:** its owner rewrites the interface note for the hub (input load, pull-down, the −5.0 V
  "not measured" case, distinct from 0 V dead).
- **wl-xpreproc:** read ≤ −4.90 V as not measured per channel, the lever's position included;
  apply the ambient log scale (§5.5);
  take the per-unit delays from the record; optionally check each PD waveform against its edges
  (§5.4).

The link format itself is specified only in §8; this section lists work, not format.

## 15. Open questions for the PI

None. The two ambient-sensor questions were answered on 2026-12-19 (§5.5): the OPT4001's IR figure
"is good enough", and 0.056 lux steps at 100 readings/s are "Fine".
